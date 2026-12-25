package com.celcampro.camera

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Rect
import android.hardware.camera2.CameraAccessException
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.CaptureResult
import android.hardware.camera2.TotalCaptureResult
import android.hardware.camera2.params.ColorSpaceTransform
import android.hardware.camera2.params.MeteringRectangle
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.RggbChannelVector
import android.hardware.camera2.params.SessionConfiguration
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.util.Range
import android.view.Surface
import com.celcampro.dominio.ConversorKelvin
import com.celcampro.dominio.EstadoBalancoBranco
import com.celcampro.dominio.EstadoEspelho
import com.celcampro.dominio.EstadoExposicaoManual
import com.celcampro.dominio.EstadoProcessamento
import com.celcampro.dominio.ExposicaoManualCamera
import com.celcampro.dominio.FaixaFps
import com.celcampro.dominio.ModoBalancoBranco
import com.celcampro.dominio.ModoEstabilizacao
import com.celcampro.dominio.ModoExposicaoManual
import com.celcampro.dominio.ModoReducaoRuido
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.Resolucao
import com.celcampro.dominio.ResultadoFoco
import com.celcampro.dominio.Retangulo
import com.celcampro.dominio.ZoomCamera
import kotlinx.coroutines.android.asCoroutineDispatcher
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.Executor
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Estado do motor de câmera. */
sealed interface EstadoMotor {
    data object Fechado : EstadoMotor
    data object Abrindo : EstadoMotor
    data class Ativo(val perfil: PerfilCamera) : EstadoMotor
    data class Erro(val mensagem: String) : EstadoMotor
}

/**
 * Motor Camera2 (sem CameraX): abre a câmera do [PerfilCamera], mantém um `RepeatingRequest`
 * (TEMPLATE_RECORD) para as superfícies de saída (encoder `MediaCodec` + preview) e aplica, nesse
 * mesmo request, zoom, FPS, flash com força variável e foco.
 *
 * - **Troca fluida de perfil:** perfis com a mesma câmera aberta e o mesmo roteamento físico só
 *   mudam `CONTROL_ZOOM_RATIO` (ou `SCALER_CROP_REGION`) no request, sem reabrir nada. Em lentes
 *   diferentes a câmera é reaberta com as MESMAS superfícies: o encoder continua vivo e o stream
 *   TCP não cai (apenas pausa alguns quadros).
 * - **Flash:** `FLASH_MODE_TORCH` com `CONTROL_AE_MODE_ON` e, na API 35+, `FLASH_STRENGTH_LEVEL`
 *   (abaixo disso só liga/desliga).
 * - **Foco:** ponto com `CONTROL_AF_REGIONS` + `CONTROL_AE_REGIONS` + `CONTROL_AF_TRIGGER_START`
 *   ([focarPonto]), volta a `CONTROL_AF_MODE_CONTINUOUS_VIDEO` ([focoContinuo]) e trava AF/AE
 *   ([travarFoco]). Manual por distância com `LENS_FOCUS_DISTANCE` ([focoManual]).
 * - **Processamento:** EIS/OIS, redução de ruído e HDR ([configurarProcessamento]).
 *
 * Tudo roda numa `HandlerThread` própria; os métodos públicos são `suspend` e serializados.
 * O chamador precisa ter a permissão `CAMERA` concedida antes de [iniciar].
 */
class MotorCamera2(contexto: Context) {

    private val gerenciador = contexto.getSystemService(CameraManager::class.java)
    private val thread = HandlerThread("MotorCamera2").apply { start() }
    private val handler = Handler(thread.looper)
    private val executor = Executor { handler.post(it) }
    private val despachante = handler.asCoroutineDispatcher("MotorCamera2")
    private val mutex = Mutex()

    private val _estado = MutableStateFlow<EstadoMotor>(EstadoMotor.Fechado)
    val estado: StateFlow<EstadoMotor> = _estado.asStateFlow()

    /** Resultado do foco por ponto (chamado na thread da câmera). */
    @Volatile
    var aoResultadoFoco: ((ResultadoFoco) -> Unit)? = null

    /** A câmera já aberta caiu (desconectada ou com erro): sem ação, o stream ficaria congelado. */
    @Volatile
    var aoPerderCamera: ((mensagem: String) -> Unit)? = null

    private var dispositivo: CameraDevice? = null
    private var sessao: CameraCaptureSession? = null
    private var caracteristicas: CameraCharacteristics? = null
    private var perfil: PerfilCamera? = null
    private var superficies: List<Surface> = emptyList()
    private var resolucaoStream = Resolucao.P1080

    // Parâmetros correntes do RepeatingRequest.
    private var fps = 30
    private var flashLigado = false
    private var nivelFlash = 1
    private var ev = 0
    private var zoomUsuario = 1f
    private var modoFoco = ModoFocoMotor.CONTINUO
    private var regiao: MeteringRectangle? = null
    private var aeTravado = false

    // Controles Pro: AWB lock/Kelvin e AE lock/ISO/obturador (o lock do AE do usuário vive em
    // `exposicaoManual.aeTravado`, separado de `aeTravado` do foco, que o toque na tela reinicia).
    private var balanco = EstadoBalancoBranco()
    private var exposicaoManual = EstadoExposicaoManual()

    private var distanciaFocoDioptrias = 0f
    private var processamento = EstadoProcessamento()

    /** Última matriz de cor (CCM) que o AWB automático usou; reaproveitada no balanço manual. */
    @Volatile
    private var ultimaTransformacaoCor: ColorSpaceTransform? = null

    // Acompanhamento do resultado do AF por ponto.
    @Volatile
    private var aguardandoFoco = false
    private var quadrosAguardandoFoco = 0

    private enum class ModoFocoMotor { CONTINUO, PONTO, MANUAL }

    // ---------------------------------------------------------------- ciclo de vida

    /**
     * Abre a câmera do [perfil] e começa a enviar quadros para [superficies].
     * @param resolucao tamanho do buffer do encoder (para o mapeamento do foco).
     */
    suspend fun iniciar(perfil: PerfilCamera, superficies: List<Surface>, resolucao: Resolucao, fps: Int) =
        executar {
            this.superficies = superficies
            this.resolucaoStream = resolucao
            this.fps = fps
            processamento = EstadoProcessamento.paraCamera(perfil)
            abrir(perfil)
        }

    /** Troca de lente/perfil sem derrubar as superfícies (stream contínuo). */
    suspend fun trocarPerfil(novo: PerfilCamera) = executar {
        val atual = perfil
        val sessaoAtual = sessao
        // A máquina de estado volta a compensação para 0 ao trocar de lente.
        ev = 0
        zoomUsuario = 1f
        // Balanço de branco e exposição manual também voltam ao auto (a máquina de estado faz o mesmo).
        balanco = EstadoBalancoBranco()
        exposicaoManual = EstadoExposicaoManual()
        ultimaTransformacaoCor = null
        processamento = EstadoProcessamento.paraCamera(novo)
        if (sessaoAtual != null && novo.mesmaSessaoQue(atual)) {
            perfil = novo
            resetarFoco()
            if (!novo.temFlash) flashLigado = false
            atualizarRepeticao()
            _estado.value = EstadoMotor.Ativo(novo)
        } else {
            if (!novo.temFlash) flashLigado = false
            resetarFoco()
            fecharInterno()
            abrir(novo)
        }
    }

    /** Substitui as superfícies (ex.: encoder reconfigurado para outra resolução). */
    suspend fun trocarSuperficies(novas: List<Surface>, resolucao: Resolucao) = executar {
        superficies = novas
        resolucaoStream = resolucao
        val p = perfil ?: return@executar
        val d = dispositivo
        if (d == null) {
            abrir(p)
        } else {
            sessao?.close()
            sessao = null
            sessao = criarSessao(d, novas, p.idFisico)
            atualizarRepeticao()
        }
    }

    suspend fun configurarFps(novoFps: Int) = executar {
        fps = novoFps
        atualizarRepeticao()
    }

    suspend fun parar() = executar { fecharInterno() }

    /** Fecha a câmera e encerra a thread. O motor não pode ser reutilizado depois. */
    suspend fun liberar() {
        parar()
        thread.quitSafely()
    }

    // ---------------------------------------------------------------- flash

    /**
     * Liga/desliga o torch e ajusta a força (1..[PerfilCamera.nivelMaximoFlash]). Na API < 35
     * o nível é ignorado (apenas liga/desliga), conforme o protocolo.
     */
    suspend fun configurarFlash(ligado: Boolean, nivel: Int) = executar {
        val p = perfil
        flashLigado = ligado && p?.temFlash == true
        nivelFlash = nivel.coerceIn(1, (p?.nivelMaximoFlash ?: 1).coerceAtLeast(1))
        atualizarRepeticao()
    }

    // ---------------------------------------------------------------- exposição

    /**
     * Aplica a compensação de exposição ([novoEv], em passos) no `RepeatingRequest` e em todos os
     * requests avulsos (foco por ponto e trava de foco passam por [construir]). Limitada à faixa
     * `CONTROL_AE_COMPENSATION_RANGE` da câmera aberta.
     */
    suspend fun configurarExposicao(novoEv: Int) = executar {
        ev = novoEv
        atualizarRepeticao()
    }

    // ---------------------------------------------------------------- balanço de branco e exposição manual

    /**
     * Aplica o balanço de branco no `RepeatingRequest`: `CONTROL_AWB_LOCK` (travado) ou, no
     * manual, `CONTROL_AWB_MODE_OFF` + `COLOR_CORRECTION_MODE_TRANSFORM_MATRIX` com os ganhos de
     * [ConversorKelvin]. O manual só vale se o perfil o suporta (`MANUAL_POST_PROCESSING`).
     */
    suspend fun configurarBalancoBranco(novo: EstadoBalancoBranco) = executar {
        balanco = novo
        atualizarRepeticao()
    }

    /**
     * Aplica o AE lock (`CONTROL_AE_LOCK`) ou, no manual, `CONTROL_AE_MODE_OFF` +
     * `SENSOR_SENSITIVITY` + `SENSOR_EXPOSURE_TIME` (+ `SENSOR_FRAME_DURATION` para manter o FPS).
     * O manual só vale se o perfil o suporta (`MANUAL_SENSOR`).
     */
    suspend fun configurarExposicaoManual(novo: EstadoExposicaoManual) = executar {
        exposicaoManual = novo
        atualizarRepeticao()
    }

    // ---------------------------------------------------------------- processamento de imagem

    /**
     * Aplica estabilização (EIS/OIS), redução de ruído e HDR (`CONTROL_SCENE_MODE_HDR`) no
     * `RepeatingRequest`. Cada chave só é definida se a câmera aberta a suporta. O HDR fica
     * suspenso com exposição, balanço de branco ou foco manuais (o scene mode os ignoraria).
     */
    suspend fun configurarProcessamento(novo: EstadoProcessamento) = executar {
        processamento = novo
        atualizarRepeticao()
    }

    // ---------------------------------------------------------------- zoom

    /**
     * Aplica o zoom contínuo ([novoZoom], razão sobre a lente do perfil) no `RepeatingRequest`:
     * `CONTROL_ZOOM_RATIO` na API 30+ ou `SCALER_CROP_REGION` centralizado na API 26–29. O foco
     * por ponto seguinte já usa o recorte atual (ver [regiaoCorteAtual]).
     */
    suspend fun configurarZoom(novoZoom: Float) = executar {
        zoomUsuario = novoZoom.coerceAtLeast(1f)
        atualizarRepeticao()
    }

    // ---------------------------------------------------------------- foco

    /**
     * Foco e exposição no ponto (x, y) normalizado, no referencial da imagem vista pelo usuário
     * (após [rotacaoGraus] e [espelho]). Retorna a região aplicada, ou `null` sem sessão ativa.
     * O resultado (focado/falhou) chega por [aoResultadoFoco].
     */
    suspend fun focarPonto(x: Double, y: Double, rotacaoGraus: Int, espelho: EstadoEspelho): RegiaoMedicao? =
        executar {
            val s = sessao ?: return@executar null
            val c = caracteristicas ?: return@executar null
            val array = c.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE) ?: return@executar null
            val geometria = GeometriaFoco(
                larguraArray = array.width(),
                alturaArray = array.height(),
                larguraStream = resolucaoStream.largura,
                alturaStream = resolucaoStream.altura,
                rotacaoGraus = rotacaoGraus,
                espelhoHorizontal = espelho.horizontal,
                espelhoVertical = espelho.vertical,
                regiaoCorte = regiaoCorteAtual(c),
            )
            val r = MapeadorFoco.mapear(x, y, geometria)
            regiao = MeteringRectangle(r.x, r.y, r.largura, r.altura, r.peso)
            aeTravado = false
            modoFoco = ModoFocoMotor.PONTO

            val suportaAfAuto = suportaModoAf(c, CaptureRequest.CONTROL_AF_MODE_AUTO)
            atualizarRepeticao()
            if (suportaAfAuto) {
                // Cancela um trigger anterior e dispara um novo ciclo de AF na região.
                s.capture(construir(gatilhoAf = CaptureRequest.CONTROL_AF_TRIGGER_CANCEL), null, handler)
                s.capture(construir(gatilhoAf = CaptureRequest.CONTROL_AF_TRIGGER_START), null, handler)
                quadrosAguardandoFoco = 0
                aguardandoFoco = true
                aoResultadoFoco?.invoke(ResultadoFoco.INICIADO)
            } else {
                // Foco fixo (comum em frontais): só a exposição muda.
                aoResultadoFoco?.invoke(ResultadoFoco.FOCADO)
            }
            r
        }

    /** Volta ao AF contínuo de vídeo, sem regiões e com AF/AE destravados. */
    suspend fun focoContinuo() = executar {
        val s = sessao
        resetarFoco()
        if (s != null) {
            s.capture(construir(gatilhoAf = CaptureRequest.CONTROL_AF_TRIGGER_CANCEL), null, handler)
            atualizarRepeticao()
        }
    }

    /**
     * Foco manual: `CONTROL_AF_MODE_OFF` + `LENS_FOCUS_DISTANCE` ([dioptrias], `0` = infinito),
     * limitado à faixa da lente. Ignorado se o perfil não suporta foco manual.
     */
    suspend fun focoManual(dioptrias: Float) = executar {
        if (perfil?.suportaFocoManual != true) return@executar
        regiao = null
        aeTravado = false
        aguardandoFoco = false
        modoFoco = ModoFocoMotor.MANUAL
        distanciaFocoDioptrias = dioptrias
        atualizarRepeticao()
    }

    /** Trava ([travar] = true) ou destrava AF e AE no estado atual. */
    suspend fun travarFoco(travar: Boolean) = executar {
        if (!travar) {
            val s = sessao
            resetarFoco()
            s?.capture(construir(gatilhoAf = CaptureRequest.CONTROL_AF_TRIGGER_CANCEL), null, handler)
            atualizarRepeticao()
            return@executar
        }
        val s = sessao ?: return@executar
        aeTravado = true
        atualizarRepeticao()
        // No AF contínuo, o TRIGGER_START trava a lente na posição atual. No modo por ponto a
        // lente já fica parada após o ciclo de AF, então não é preciso disparar de novo. No manual
        // a lente já está fixa: só o AE é travado.
        if (modoFoco == ModoFocoMotor.CONTINUO) {
            s.capture(construir(gatilhoAf = CaptureRequest.CONTROL_AF_TRIGGER_START), null, handler)
        }
    }

    // ---------------------------------------------------------------- interno

    private suspend fun <T> executar(bloco: suspend () -> T): T = withContext(despachante) {
        mutex.withLock {
            try {
                bloco()
            } catch (e: CameraAccessException) {
                falhar("Câmera inacessível: ${e.message}", e)
                throw e
            } catch (e: IllegalStateException) {
                falhar("Estado inválido da câmera: ${e.message}", e)
                throw e
            }
        }
    }

    private fun falhar(mensagem: String, e: Throwable) {
        Log.e(TAG, mensagem, e)
        _estado.value = EstadoMotor.Erro(mensagem)
    }

    private suspend fun abrir(novo: PerfilCamera) {
        _estado.value = EstadoMotor.Abrindo
        perfil = novo
        caracteristicas = gerenciador.getCameraCharacteristics(novo.idCamera)
        val d = abrirDispositivo(novo.idCamera)
        dispositivo = d
        if (superficies.isNotEmpty()) {
            sessao = criarSessao(d, superficies, novo.idFisico)
            atualizarRepeticao()
        }
        _estado.value = EstadoMotor.Ativo(novo)
    }

    private fun fecharInterno() {
        aguardandoFoco = false
        try {
            sessao?.close()
        } catch (e: IllegalStateException) {
            Log.w(TAG, "Sessão já fechada", e)
        }
        sessao = null
        dispositivo?.close()
        dispositivo = null
        _estado.value = EstadoMotor.Fechado
    }

    private fun resetarFoco() {
        modoFoco = ModoFocoMotor.CONTINUO
        regiao = null
        aeTravado = false
        aguardandoFoco = false
        distanciaFocoDioptrias = 0f
    }

    @SuppressLint("MissingPermission") // Permissão CAMERA verificada pelo chamador antes de iniciar.
    private suspend fun abrirDispositivo(id: String): CameraDevice =
        // `withTimeoutOrNull` + IllegalStateException: um TimeoutCancellationException seria tratado
        // como cancelamento pelo serviço. Sem limite, um callback que nunca chega prende os mutexes.
        withTimeoutOrNull(TIMEOUT_CAMERA_MS) { aguardarDispositivo(id) }
            ?: throw IllegalStateException("Tempo esgotado ao abrir a câmera $id")

    @SuppressLint("MissingPermission")
    private suspend fun aguardarDispositivo(id: String): CameraDevice = suspendCancellableCoroutine { cont ->
        gerenciador.openCamera(
            id,
            object : CameraDevice.StateCallback() {
                override fun onOpened(camera: CameraDevice) {
                    if (cont.isActive) cont.resume(camera) else camera.close()
                }

                override fun onDisconnected(camera: CameraDevice) {
                    camera.close()
                    if (cont.isActive) {
                        cont.resumeWithException(CameraAccessException(CameraAccessException.CAMERA_DISCONNECTED))
                    } else if (dispositivo === camera) {
                        dispositivo = null
                        sessao = null
                        _estado.value = EstadoMotor.Erro("Câmera $id desconectada")
                        aoPerderCamera?.invoke("Câmera $id desconectada")
                    }
                }

                override fun onError(camera: CameraDevice, erro: Int) {
                    camera.close()
                    if (cont.isActive) {
                        cont.resumeWithException(IllegalStateException("Erro $erro ao abrir a câmera $id"))
                    } else if (dispositivo === camera) {
                        dispositivo = null
                        sessao = null
                        _estado.value = EstadoMotor.Erro("Erro $erro na câmera $id")
                        aoPerderCamera?.invoke("Erro $erro na câmera $id")
                    }
                }
            },
            handler,
        )
    }

    private suspend fun criarSessao(
        d: CameraDevice,
        alvos: List<Surface>,
        idFisico: String?,
    ): CameraCaptureSession =
        withTimeoutOrNull(TIMEOUT_CAMERA_MS) { aguardarSessao(d, alvos, idFisico) }
            ?: throw IllegalStateException("Tempo esgotado ao configurar a sessão")

    private suspend fun aguardarSessao(
        d: CameraDevice,
        alvos: List<Surface>,
        idFisico: String?,
    ): CameraCaptureSession = suspendCancellableCoroutine { cont ->
        val callback = object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(session: CameraCaptureSession) {
                if (cont.isActive) cont.resume(session) else session.close()
            }

            override fun onConfigureFailed(session: CameraCaptureSession) {
                if (cont.isActive) cont.resumeWithException(IllegalStateException("Falha ao configurar a sessão"))
            }
        }
        val saidas = alvos.map { superficie ->
            OutputConfiguration(superficie).also { saida ->
                if (idFisico != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                    saida.setPhysicalCameraId(idFisico)
                }
            }
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            d.createCaptureSession(
                SessionConfiguration(SessionConfiguration.SESSION_REGULAR, saidas, executor, callback),
            )
        } else {
            @Suppress("DEPRECATION")
            d.createCaptureSessionByOutputConfigurations(saidas, callback, handler)
        }
    }

    /** (Re)aplica o RepeatingRequest com todos os parâmetros correntes. */
    private fun atualizarRepeticao() {
        val s = sessao ?: return
        s.setRepeatingRequest(construir(gatilhoAf = null), callbackCaptura, handler)
    }

    private fun construir(gatilhoAf: Int?): CaptureRequest {
        val d = checkNotNull(dispositivo) { "Câmera fechada" }
        val c = checkNotNull(caracteristicas)
        val p = checkNotNull(perfil)
        val b = d.createCaptureRequest(CameraDevice.TEMPLATE_RECORD)
        superficies.forEach(b::addTarget)

        b.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO)
        // AE_MODE_ON (e não ON_AUTO_FLASH): exigido para o FLASH_MODE_TORCH funcionar.
        b.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON)
        faixaFps(c)?.let { b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, Range(it.minimo, it.maximo)) }

        // Compensação de exposição (EV): só quando a câmera suporta (faixa não vazia).
        val faixaEv = c.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE)
        if (faixaEv != null && faixaEv.upper > faixaEv.lower) {
            b.set(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, ev.coerceIn(faixaEv.lower, faixaEv.upper))
        }

        // Zoom do perfil.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R &&
            c.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE) != null
        ) {
            val faixa = c.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE)!!
            b.set(
                CaptureRequest.CONTROL_ZOOM_RATIO,
                ZoomCamera.razaoEfetiva(p.zoom, zoomUsuario).coerceIn(faixa.lower, faixa.upper),
            )
        } else {
            b.set(CaptureRequest.SCALER_CROP_REGION, regiaoCorteAtual(c).paraRect())
        }

        // Flash (torch) com força variável na API 35+.
        if (flashLigado) {
            b.set(CaptureRequest.FLASH_MODE, CaptureRequest.FLASH_MODE_TORCH)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.VANILLA_ICE_CREAM && p.nivelMaximoFlash > 1) {
                b.set(CaptureRequest.FLASH_STRENGTH_LEVEL, nivelFlash.coerceIn(1, p.nivelMaximoFlash))
            }
        } else {
            b.set(CaptureRequest.FLASH_MODE, CaptureRequest.FLASH_MODE_OFF)
        }

        // Foco e exposição.
        val r = regiao
        when (modoFoco) {
            ModoFocoMotor.CONTINUO -> {
                b.set(CaptureRequest.CONTROL_AF_MODE, modoAfContinuo(c))
            }
            ModoFocoMotor.PONTO -> {
                val afAuto = suportaModoAf(c, CaptureRequest.CONTROL_AF_MODE_AUTO)
                b.set(CaptureRequest.CONTROL_AF_MODE, if (afAuto) CaptureRequest.CONTROL_AF_MODE_AUTO else modoAfContinuo(c))
                if (r != null) {
                    if ((c.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AF) ?: 0) > 0) {
                        b.set(CaptureRequest.CONTROL_AF_REGIONS, arrayOf(r))
                    }
                    if ((c.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AE) ?: 0) > 0) {
                        b.set(CaptureRequest.CONTROL_AE_REGIONS, arrayOf(r))
                    }
                }
            }
            ModoFocoMotor.MANUAL -> if (p.suportaFocoManual) {
                b.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_OFF)
                b.set(
                    CaptureRequest.LENS_FOCUS_DISTANCE,
                    distanciaFocoDioptrias.coerceIn(0f, p.maxDioptriasFoco.toFloat()),
                )
            }
        }
        aplicarProcessamento(b, c, p)
        aplicarControlesPro(b, c, p)
        if (gatilhoAf != null) b.set(CaptureRequest.CONTROL_AF_TRIGGER, gatilhoAf)
        return b.build()
    }

    /** Estabilização, redução de ruído e HDR; cada chave só se a câmera aberta a suporta. */
    private fun aplicarProcessamento(b: CaptureRequest.Builder, c: CameraCharacteristics, p: PerfilCamera) {
        val eis = processamento.estabilizacao == ModoEstabilizacao.EIS
        val ois = processamento.estabilizacao == ModoEstabilizacao.OIS
        if (c.get(CameraCharacteristics.CONTROL_AVAILABLE_VIDEO_STABILIZATION_MODES)
                ?.contains(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE_ON) == true
        ) {
            b.set(
                CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE,
                if (eis) CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE_ON else CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE_OFF,
            )
        }
        if (c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_OPTICAL_STABILIZATION)
                ?.contains(CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE_ON) == true
        ) {
            b.set(
                CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE,
                if (ois) CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE_ON else CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE_OFF,
            )
        }

        val ruido = when (processamento.reducaoRuido) {
            ModoReducaoRuido.DESLIGADA -> CaptureRequest.NOISE_REDUCTION_MODE_OFF
            ModoReducaoRuido.RAPIDA -> CaptureRequest.NOISE_REDUCTION_MODE_FAST
            ModoReducaoRuido.ALTA -> CaptureRequest.NOISE_REDUCTION_MODE_HIGH_QUALITY
        }
        if (c.get(CameraCharacteristics.NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES)?.contains(ruido) == true) {
            b.set(CaptureRequest.NOISE_REDUCTION_MODE, ruido)
        }

        // CONTROL_MODE já é AUTO; o scene mode HDR passa por cima de AE/AWB/AF.
        val hdr = processamento.hdr && p.suportaHdr &&
            exposicaoManual.modo != ModoExposicaoManual.MANUAL &&
            balanco.modo != ModoBalancoBranco.MANUAL &&
            modoFoco != ModoFocoMotor.MANUAL
        if (hdr) {
            b.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_USE_SCENE_MODE)
            b.set(CaptureRequest.CONTROL_SCENE_MODE, CaptureRequest.CONTROL_SCENE_MODE_HDR)
        } else {
            b.set(CaptureRequest.CONTROL_SCENE_MODE, CaptureRequest.CONTROL_SCENE_MODE_DISABLED)
        }
    }

    /**
     * AE lock (do foco travado ou do usuário), exposição manual e balanço de branco. No manual o AE
     * fica em `OFF`: o FPS passa a depender de `SENSOR_FRAME_DURATION` (o `AE_TARGET_FPS_RANGE` é
     * ignorado) e o obturador nunca excede a duração do quadro, para não derrubar o stream.
     */
    private fun aplicarControlesPro(b: CaptureRequest.Builder, c: CameraCharacteristics, p: PerfilCamera) {
        val manual = exposicaoManual
        if (manual.modo == ModoExposicaoManual.MANUAL && p.suportaExposicaoManual) {
            val quadroNs = ExposicaoManualCamera.duracaoQuadroNs(fps)
            val obturadorNs = manual.obturadorNs.coerceIn(p.minObturadorNs, maxOf(p.minObturadorNs, minOf(p.maxObturadorNs, quadroNs)))
            b.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_OFF)
            b.set(CaptureRequest.SENSOR_SENSITIVITY, manual.iso.coerceIn(p.minIso, p.maxIso))
            b.set(CaptureRequest.SENSOR_EXPOSURE_TIME, obturadorNs)
            b.set(CaptureRequest.SENSOR_FRAME_DURATION, maxOf(quadroNs, obturadorNs))
            b.set(CaptureRequest.CONTROL_AE_LOCK, false)
        } else {
            b.set(CaptureRequest.CONTROL_AE_LOCK, aeTravado || manual.aeTravado)
        }

        when (balanco.modo) {
            ModoBalancoBranco.AUTO -> Unit
            ModoBalancoBranco.TRAVADO -> b.set(CaptureRequest.CONTROL_AWB_LOCK, true)
            ModoBalancoBranco.MANUAL -> if (p.suportaBalancoManual) {
                val g = ConversorKelvin.paraGanhos(balanco.kelvin)
                b.set(CaptureRequest.CONTROL_AWB_MODE, CaptureRequest.CONTROL_AWB_MODE_OFF)
                b.set(CaptureRequest.COLOR_CORRECTION_MODE, CaptureRequest.COLOR_CORRECTION_MODE_TRANSFORM_MATRIX)
                b.set(CaptureRequest.COLOR_CORRECTION_GAINS, RggbChannelVector(g.vermelho, g.verdePar, g.verdeImpar, g.azul))
                b.set(CaptureRequest.COLOR_CORRECTION_TRANSFORM, ultimaTransformacaoCor ?: TRANSFORMACAO_IDENTIDADE)
            }
        }
    }

    /** Região de corte efetiva (recorte central `array / razão do zoom`) no sistema do array ativo. */
    private fun regiaoCorteAtual(c: CameraCharacteristics): Retangulo {
        val array = c.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE)
            ?: return Retangulo.deTamanho(resolucaoStream.largura, resolucaoStream.altura)
        val usaZoomRatio = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R &&
            c.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE) != null
        val razao = ZoomCamera.razaoEfetiva(perfil?.zoom ?: 1f, zoomUsuario)
        // Com CONTROL_ZOOM_RATIO o SCALER_CROP_REGION fica livre (array inteiro), mas o campo visto
        // é o recorte central array/razão: o foco por toque/clique usa esse mesmo recorte.
        val limite = if (usaZoomRatio) {
            c.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE)?.upper ?: razao
        } else {
            c.get(CameraCharacteristics.SCALER_AVAILABLE_MAX_DIGITAL_ZOOM) ?: 1f
        }
        return MapeadorFoco.regiaoCorteParaZoom(array.width(), array.height(), razao.coerceIn(1f, limite.coerceAtLeast(1f)))
    }

    /** `SCALER_CROP_REGION` usa o sistema do array ativo; o Rect fica nesse mesmo sistema. */
    private fun Retangulo.paraRect() = Rect(esquerda, topo, direita, base)

    private fun faixaFps(c: CameraCharacteristics): FaixaFps? {
        val faixas = c.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES)
            ?.map { FaixaFps(it.lower, it.upper) }
            .orEmpty()
        return MontadorPerfis.escolherFaixaFps(faixas, fps)
    }

    private fun suportaModoAf(c: CameraCharacteristics, modo: Int): Boolean =
        c.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES)?.contains(modo) == true

    private fun modoAfContinuo(c: CameraCharacteristics): Int = when {
        suportaModoAf(c, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO) -> CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO
        suportaModoAf(c, CaptureRequest.CONTROL_AF_MODE_AUTO) -> CaptureRequest.CONTROL_AF_MODE_AUTO
        else -> CaptureRequest.CONTROL_AF_MODE_OFF
    }

    private val callbackCaptura = object : CameraCaptureSession.CaptureCallback() {
        override fun onCaptureCompleted(session: CameraCaptureSession, request: CaptureRequest, result: TotalCaptureResult) {
            // Guarda a matriz de cor do AWB automático para o balanço manual reaproveitar.
            if (request.get(CaptureRequest.CONTROL_AWB_MODE) != CaptureRequest.CONTROL_AWB_MODE_OFF) {
                result.get(CaptureResult.COLOR_CORRECTION_TRANSFORM)?.let { ultimaTransformacaoCor = it }
            }
            if (!aguardandoFoco) return
            quadrosAguardandoFoco++
            val resultado = when (result.get(CaptureResult.CONTROL_AF_STATE)) {
                CaptureResult.CONTROL_AF_STATE_FOCUSED_LOCKED -> ResultadoFoco.FOCADO
                CaptureResult.CONTROL_AF_STATE_NOT_FOCUSED_LOCKED -> ResultadoFoco.FALHOU
                else -> if (quadrosAguardandoFoco > LIMITE_QUADROS_FOCO) ResultadoFoco.FALHOU else null
            }
            if (resultado != null) {
                aguardandoFoco = false
                aoResultadoFoco?.invoke(resultado)
            }
        }
    }

    private companion object {
        const val TAG = "MotorCamera2"
        const val TIMEOUT_CAMERA_MS = 5_000L

        /** ~3 s a 30 fps sem travar o AF = falhou. */
        const val LIMITE_QUADROS_FOCO = 90

        /** Matriz de cor identidade (9 racionais num/den), usada até o AWB automático informar a sua. */
        val TRANSFORMACAO_IDENTIDADE = ColorSpaceTransform(
            intArrayOf(1, 1, 0, 1, 0, 1, 0, 1, 1, 1, 0, 1, 0, 1, 0, 1, 1, 1),
        )
    }
}
