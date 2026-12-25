package com.celcampro.servico

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.hardware.camera2.CameraManager
import android.os.BatteryManager
import android.os.Binder
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import android.view.OrientationEventListener
import android.view.Surface
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.celcampro.R
import com.celcampro.audio.CapturaAudio
import com.celcampro.camera.CodificadorVideo
import com.celcampro.camera.EnumeradorCameras
import com.celcampro.camera.MotorCamera2
import com.celcampro.dominio.CalculadoraRotacao
import com.celcampro.dominio.CodigoErro
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.ControladorRotacao
import com.celcampro.dominio.ErroComando
import com.celcampro.dominio.EstadoDispositivo
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.LeituraBateria
import com.celcampro.dominio.MaquinaEstadoWebcam
import com.celcampro.dominio.MonitorTermico
import com.celcampro.dominio.ModoFoco
import com.celcampro.dominio.ParametrosVideo
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.PontoFoco
import com.celcampro.dominio.Resolucao
import com.celcampro.dominio.TelemetriaBateria
import com.celcampro.dominio.TipoConexao
import com.celcampro.rede.AnunciadorMdns
import com.celcampro.rede.ServidorStream
import com.celcampro.rede.TipoFrame
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.IOException

/** Situação do serviço de webcam. */
sealed interface EstadoServico {
    data object Parado : EstadoServico
    data object Iniciando : EstadoServico
    data object Ativo : EstadoServico
    data class Falha(val mensagem: String) : EstadoServico
}

/**
 * Serviço em primeiro plano (`camera|connectedDevice`) que mantém a webcam viva com a tela
 * apagada ou o app em segundo plano: câmera (Camera2) -> encoder H.264/HEVC -> servidor TCP, mais o
 * anúncio mDNS, `WakeLock` parcial e a telemetria real de bateria/temperatura.
 *
 * A [maquina] é a fonte única de verdade: o serviço observa o estado e traduz cada mudança em
 * ações no [MotorCamera2] e no [CodificadorVideo]; comandos chegam do PC (via [ServidorStream])
 * ou da UI (via `maquina.aplicar`). A UI se conecta por `bindService` ([LocalBinder]).
 *
 * Deve ser iniciado com [iniciar] **com o app visível** e a permissão `CAMERA` já concedida
 * (restrição do Android para serviços de câmera em primeiro plano).
 */
class WebcamService : Service() {

    inner class LocalBinder : Binder() {
        val servico: WebcamService get() = this@WebcamService
    }

    val maquina = MaquinaEstadoWebcam()

    private val _estadoServico = MutableStateFlow<EstadoServico>(EstadoServico.Parado)
    val estadoServico: StateFlow<EstadoServico> = _estadoServico.asStateFlow()

    private val binder = LocalBinder()
    private var escopo = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    private var motor: MotorCamera2? = null
    private var servidor: ServidorStream? = null
    private var anunciador: AnunciadorMdns? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var telemetria: Job? = null
    private val monitorTermico = MonitorTermico()

    /** Ângulo do `OrientationEventListener`; o serviço é o único que escreve o `rotacao_graus`. */
    private val angulo = MutableStateFlow(CalculadoraRotacao.ANGULO_DESCONHECIDO)
    private val controladorRotacao = ControladorRotacao()
    private var ouvinteOrientacao: OrientationEventListener? = null
    private var rotacao: Job? = null
    private var recuperacao: Job? = null

    /** Serializa tudo que mexe nas superfícies/encoder (início, reconfiguração, preview). */
    private val mutexCaptura = Mutex()

    @Volatile
    private var codificador: CodificadorVideo? = null
    private var superficieEncoder: Surface? = null

    @Volatile
    private var superficiePreview: Surface? = null

    /** Parâmetros que o encoder realmente está rodando (podem diferir do pedido por limites do hardware). */
    private var videoAplicado: ParametrosVideo? = null

    @Volatile
    private var ultimoPontoFoco: PontoFoco? = null

    /** Lente para a qual uma troca falha está voltando; uma volta que falha não reverte outra vez. */
    @Volatile
    private var destinoReversao: String? = null

    private val travaDispositivo = Any()
    private var iniciado = false

    /** Captura do microfone (opcional): só existe com `audio.ativo` e a permissão `RECORD_AUDIO`. */
    private var capturaAudio: CapturaAudio? = null

    /** O tipo `microphone` já está declarado no primeiro plano (só possível com `RECORD_AUDIO` concedida). */
    private var microfoneNoPrimeiroPlano = false

    // ================================================================ ciclo de vida

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACAO_PARAR -> encerrar()
            else -> iniciarServico()
        }
        return START_NOT_STICKY // serviço de câmera não pode ser religado em segundo plano
    }

    private fun iniciarServico() {
        val permissaoCamera = ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) ==
            PackageManager.PERMISSION_GRANTED
        // startForeground precisa vir logo após startForegroundService, mesmo se formos desistir.
        // O tipo `microphone` só entra se a permissão já existe (senão o sistema lança SecurityException
        // e derrubaria o vídeo): o áudio é opcional e pode ser promovido depois, ao ser ativado.
        iniciarPrimeiroPlano(
            textoStatus(),
            comCamera = permissaoCamera,
            comMicrofone = microfoneNoPrimeiroPlano || temPermissaoMicrofone(),
        )
        if (iniciado) {
            // A permissão de rede local pode ter sido concedida depois: tenta o mDNS de novo.
            anunciador?.let { a -> escopo.launch { a.iniciar() } }
            return
        }
        if (!permissaoCamera) {
            _estadoServico.value = EstadoServico.Falha(getString(R.string.notificacao_sem_permissao_camera))
            encerrar()
            return
        }
        iniciado = true
        _estadoServico.value = EstadoServico.Iniciando
        adquirirWakeLock()
        escopo.launch { montar() }
    }

    private fun encerrar() {
        // Avisa a UI vinculada (que mantém o serviço vivo) para largá-lo.
        if (_estadoServico.value !is EstadoServico.Falha) _estadoServico.value = EstadoServico.Parado
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        escopo.cancel()
        pararRotacao()
        pararAudio()
        anunciador?.parar()
        servidor?.parar()
        try {
            runBlocking(Dispatchers.Default) { motor?.liberar() }
        } catch (e: Exception) {
            Log.w(TAG, "Falha ao liberar a câmera", e)
        }
        codificador?.parar()
        codificador = null
        liberarWakeLock()
        if (_estadoServico.value !is EstadoServico.Falha) _estadoServico.value = EstadoServico.Parado
        iniciado = false
        super.onDestroy()
    }

    // ================================================================ montagem

    /**
     * Ordem pensada para que nada opcional derrube o essencial:
     * 1. telemetria (bateria/temperatura reais no `estado_sync` desde o primeiro instante);
     * 2. servidor TCP (se as portas falharem, o preview local continua e o erro aparece na UI);
     * 3. encoder + câmera (preview no celular e SPS/PPS + IDR para o PC);
     * 4. anúncio mDNS por último e opcional (no Android 17 pode ser recusado por falta da
     *    permissão de rede local; antes isso abortava a montagem e a câmera nunca abria).
     */
    private suspend fun montar() {
        iniciarTelemetria()
        try {
            val gerenciador = getSystemService(CameraManager::class.java)
            maquina.definirCameras(EnumeradorCameras(gerenciador).enumerar())
            if (maquina.atual.perfilAtivo == null) {
                abortar(getString(R.string.notificacao_sem_camera))
                return
            }

            maquina.definirCodecsSuportados(CodificadorVideo.codecsDisponiveis())
            iniciarRotacao() // antes da captura: os primeiros frames já saem com a rotação certa

            val pin = PinDoAparelho.obter(this)
            val novoServidor = ServidorStream(
                maquina,
                aoPrecisarQuadroChave = { codificador?.solicitarQuadroChave() },
                pinAtual = { pin.pin.value },
            )
            val servidorAtivo = try {
                novoServidor.iniciar()
                true
            } catch (e: IOException) {
                Log.e(TAG, "Portas 5544/5545 indisponíveis", e)
                false
            }
            if (servidorAtivo) {
                servidor = novoServidor
                escopo.launch { acompanharConexao(novoServidor) }
            }

            val novoMotor = MotorCamera2(this)
            novoMotor.aoResultadoFoco = { resultado ->
                ultimoPontoFoco?.let { servidor?.enviarEventoFoco(it.x, it.y, it.origem, resultado) }
            }
            novoMotor.aoPerderCamera = { agendarRecuperacao(it) }
            motor = novoMotor

            mutexCaptura.withLock { iniciarCaptura(novoMotor) }
            if (servidorAtivo) {
                _estadoServico.value = EstadoServico.Ativo
                atualizarNotificacao()
                anunciador = AnunciadorMdns(this).also { it.iniciar() }
            } else {
                // Sem portas não há PC, mas o preview e os controles locais seguem funcionando.
                falhar(getString(R.string.notificacao_porta_ocupada))
            }

            reagirAoEstado(novoMotor)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.e(TAG, "Falha ao iniciar a webcam", e)
            abortar(e.message ?: e.javaClass.simpleName)
        }
    }

    private fun falhar(mensagem: String) {
        _estadoServico.value = EstadoServico.Falha(mensagem)
        notificar(criarNotificacao(mensagem))
    }

    /**
     * Falha fatal na montagem: solta câmera/encoder/portas e deixa de ser serviço iniciado. A UI
     * vinculada mostra a falha; ao voltar ao app (novo `onStart`) uma instância nova tenta de novo,
     * em vez de ficar presa a um serviço "iniciado" sem câmera.
     */
    private suspend fun abortar(mensagem: String) {
        falhar(mensagem)
        liberarRecursos()
        liberarWakeLock()
        iniciado = false
        encerrar()
    }

    /** Solta tudo que a montagem pode ter alocado. Idempotente. */
    private suspend fun liberarRecursos() {
        recuperacao?.cancel()
        pararRotacao()
        pararAudio()
        anunciador?.parar()
        anunciador = null
        servidor?.parar()
        servidor = null
        val m = motor
        motor = null
        try {
            m?.liberar()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "Falha ao liberar a câmera", e)
        }
        codificador?.parar()
        codificador = null
        superficieEncoder = null
        videoAplicado = null
    }

    /** Sobe o encoder e abre a câmera ativa. Chamar com [mutexCaptura] retido. */
    private suspend fun iniciarCaptura(motor: MotorCamera2) {
        val estado = maquina.atual
        val perfil = checkNotNull(estado.perfilAtivo) { "Sem câmera ativa" }
        val sessao = novoCodificador().let { enc ->
            val s = iniciarCodificador(enc, estado.video, perfil)
            codificador = enc
            s
        }
        superficieEncoder = sessao.superficie
        motor.iniciar(perfil, superficies(), sessao.efetivo.resolucao, sessao.efetivo.fps)
        // Só conta como aplicado depois que a câmera aceitou a superfície.
        videoAplicado = sessao.efetivo
        aplicarVideoEfetivo(estado.video, sessao.efetivo)
        codificador?.ativarPublicacao()
        // Estado inicial de flash/foco já na câmera recém-aberta.
        motor.configurarFlash(estado.flash.ligado, estado.flash.nivel)
        motor.configurarExposicao(estado.exposicao.ev)
        motor.configurarZoom(estado.zoom.atual.toFloat())
        motor.configurarBalancoBranco(estado.balancoBranco)
        motor.configurarExposicaoManual(estado.exposicaoManual)
        motor.configurarProcessamento(estado.processamento)
        if (estado.foco.modo == ModoFoco.MANUAL) motor.focoManual(estado.foco.distanciaDioptrias.toFloat())
    }

    private fun novoCodificador() = CodificadorVideo(
        aoSaida = { tipo: TipoFrame, ts: Long, bytes: ByteArray -> servidor?.publicarFrame(tipo, ts, bytes) },
        aoErro = { servidor?.enviarErro(ErroComando(CodigoErro.INTERNO, it)) },
        // Um encoder já substituído pode reclamar ao ser parado: só o corrente dispara a recuperação.
        aoFalhaFatal = { if (it === codificador) agendarRecuperacao("Falha no encoder de vídeo") },
    )

    // ================================================================ rotação do stream

    /**
     * Calcula o `rotacao_graus` no serviço, e não na tela: em segundo plano ou com a tela apagada o
     * PC ainda troca a orientação/lente e o aparelho ainda gira.
     */
    private fun iniciarRotacao() {
        ouvinteOrientacao = object : OrientationEventListener(this) {
            override fun onOrientationChanged(orientation: Int) {
                angulo.value = orientation
            }
        }.also { if (it.canDetectOrientation()) it.enable() }
        rotacao = escopo.launch {
            val configuracao = maquina.estado
                .map { it.orientacao.modo to it.perfilAtivo }
                .distinctUntilChanged()
            combine(configuracao, angulo) { c, a -> c to a }.collect { (c, a) ->
                val (modo, perfil) = c
                if (perfil == null) return@collect
                val graus = controladorRotacao.atualizar(modo, perfil, a)
                if (graus != maquina.atual.orientacao.rotacaoGraus) maquina.atualizarRotacao(graus)
            }
        }
    }

    private fun pararRotacao() {
        ouvinteOrientacao?.disable()
        ouvinteOrientacao = null
        rotacao?.cancel()
        rotacao = null
    }

    // ================================================================ recuperação da captura

    /** A câmera ou o encoder morreu: reabre tudo com espera crescente (uma recuperação por vez). */
    @Synchronized
    private fun agendarRecuperacao(motivo: String) {
        if (recuperacao?.isActive == true) return
        Log.w(TAG, "Recuperando a captura: $motivo")
        recuperacao = escopo.launch { recuperarCaptura(motivo) }
    }

    /** Não desiste: outro app (ou o calor) pode segurar a câmera por minutos. */
    private suspend fun recuperarCaptura(motivo: String) {
        var tentativa = 0
        while (true) {
            delay(ESPERAS_RECUPERACAO_MS[minOf(tentativa, ESPERAS_RECUPERACAO_MS.lastIndex)])
            tentativa++
            val m = motor ?: return
            try {
                mutexCaptura.withLock {
                    m.parar()
                    codificador?.parar()
                    codificador = null
                    superficieEncoder = null
                    videoAplicado = null
                    iniciarCaptura(m)
                }
                return
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "Recuperação da captura falhou", e)
            }
            // Avisa o PC uma vez, ao fim das esperas crescentes; depois segue tentando em silêncio.
            if (tentativa == ESPERAS_RECUPERACAO_MS.size) {
                servidor?.enviarErro(ErroComando(CodigoErro.CAMERA_INDISPONIVEL, motivo))
            }
        }
    }

    private fun iniciarCodificador(
        codificador: CodificadorVideo,
        pedido: ParametrosVideo,
        perfil: PerfilCamera,
        fallbackH264: Boolean = true,
    ) = codificador.iniciar(
        pedido,
        resolucoesDe(perfil),
        fpsDe(perfil),
        cameraSuporta = { resolucao, fps -> perfil.fps.isEmpty() || fps in perfil.fpsPara(resolucao) },
        fallbackH264 = fallbackH264,
    )

    private fun superficies(): List<Surface> = listOfNotNull(superficieEncoder, superficiePreview)

    private fun resolucoesDe(p: PerfilCamera) = p.resolucoes.ifEmpty { Resolucao.PADRAO }

    private fun fpsDe(p: PerfilCamera) = p.fps.ifEmpty { ParametrosVideo.FPS_PERMITIDOS }

    /** Se o hardware recusou o pedido, o estado (e portanto o PC) passa a refletir o que vale. */
    private fun aplicarVideoEfetivo(pedido: ParametrosVideo, efetivo: ParametrosVideo) {
        if (efetivo != pedido) maquina.atualizarVideoEfetivo(efetivo)
    }

    // ================================================================ reação ao estado

    /** Traduz cada mudança da máquina de estado em ações no hardware, em ordem. */
    private suspend fun reagirAoEstado(motor: MotorCamera2) {
        var anterior = maquina.atual
        maquina.estado.collect { novo ->
            try {
                aplicarDiferencas(motor, anterior, novo)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.e(TAG, "Falha ao aplicar o estado", e)
                servidor?.enviarErro(ErroComando(CodigoErro.INTERNO, e.message ?: "Falha ao aplicar o estado"))
            }
            anterior = novo
        }
    }

    private suspend fun aplicarDiferencas(motor: MotorCamera2, a: EstadoWebcam, n: EstadoWebcam) {
        val trocouCamera = n.cameraAtiva != a.cameraAtiva
        if (trocouCamera) trocarCamera(motor, a, n)
        if (n.dispositivo.protecaoTermicaAtiva != a.dispositivo.protecaoTermicaAtiva) avaliarTermico()
        // Sem vídeo aplicado (captura caída), só uma mudança pedida tenta de novo aqui.
        if (n.video != videoAplicado && (videoAplicado != null || n.video != a.video)) {
            mutexCaptura.withLock { reconfigurarVideo(motor, n) }
        }
        if (trocouCamera || n.flash != a.flash) motor.configurarFlash(n.flash.ligado, n.flash.nivel)
        if (trocouCamera || n.exposicao.ev != a.exposicao.ev) motor.configurarExposicao(n.exposicao.ev)
        if (trocouCamera || n.zoom.atual != a.zoom.atual) motor.configurarZoom(n.zoom.atual.toFloat())
        if (trocouCamera || n.balancoBranco != a.balancoBranco) motor.configurarBalancoBranco(n.balancoBranco)
        if (trocouCamera || n.exposicaoManual != a.exposicaoManual) motor.configurarExposicaoManual(n.exposicaoManual)
        if (trocouCamera || n.processamento != a.processamento) motor.configurarProcessamento(n.processamento)
        if (trocouCamera || n.foco != a.foco) aplicarFoco(motor, a, n)
        if (n.audio != a.audio) aplicarAudio(n)
    }

    // ================================================================ áudio (opcional)

    private fun temPermissaoMicrofone(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /**
     * Liga/desliga a captura do microfone conforme `audio` do estado. Qualquer falha (sem
     * permissão, sistema recusa o tipo `microphone`, microfone ocupado) desliga só o áudio e avisa
     * o PC com `erro`; câmera, encoder e rede não são tocados.
     */
    private fun aplicarAudio(n: EstadoWebcam) {
        if (!n.audio.ativo) {
            pararAudio()
            return
        }
        val captura = capturaAudio
        if (captura != null) {
            captura.mudo = n.audio.mudo
            return
        }
        if (!temPermissaoMicrofone()) {
            recusarAudio("Permissão do microfone não concedida no celular")
            return
        }
        if (!promoverPrimeiroPlanoParaMicrofone()) {
            recusarAudio("O sistema não permitiu usar o microfone em segundo plano")
            return
        }
        val nova = CapturaAudio(
            aoPacote = { ts, pcm -> servidor?.publicarAudio(ts, pcm) },
            aoErro = { mensagem -> recusarAudio(mensagem) },
        )
        capturaAudio = nova
        nova.iniciar(n.audio.mudo)
    }

    private fun pararAudio() {
        capturaAudio?.parar()
        capturaAudio = null
    }

    /** Volta `audio.ativo` para `false` e informa o PC (`erro` `nao_suportado` + `estado_sync`). */
    private fun recusarAudio(motivo: String) {
        maquina.aplicar(ComandoWebcam.ConfigAudio(ativo = false))
        servidor?.enviarErro(ErroComando(CodigoErro.NAO_SUPORTADO, motivo, "config_audio"))
    }

    /** Declara o tipo `microphone` no primeiro plano (Android 11+). `false` se o sistema recusar. */
    private fun promoverPrimeiroPlanoParaMicrofone(): Boolean {
        if (microfoneNoPrimeiroPlano || Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return true
        return try {
            iniciarPrimeiroPlano(textoStatus(), comCamera = true, comMicrofone = true)
            true
        } catch (e: Exception) { // SecurityException / ForegroundServiceStartNotAllowedException
            Log.w(TAG, "Não foi possível declarar o tipo microphone", e)
            false
        }
    }

    private suspend fun trocarCamera(motor: MotorCamera2, a: EstadoWebcam, n: EstadoWebcam) {
        val perfil = n.perfilAtivo ?: return
        val ehReversao = perfil.id == destinoReversao
        try {
            motor.trocarPerfil(perfil)
            if (ehReversao) destinoReversao = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.e(TAG, "Falha ao abrir ${perfil.id}", e)
            servidor?.enviarErro(
                ErroComando(CodigoErro.CAMERA_INDISPONIVEL, "Falha ao abrir a câmera ${perfil.id}", "trocar_camera"),
            )
            if (ehReversao) {
                // A volta também falhou: não reverte de novo (evitaria um vai-e-volta infinito).
                destinoReversao = null
                return
            }
            // Volta para a lente anterior, que estava funcionando.
            if (a.cameraAtiva.isNotEmpty()) {
                destinoReversao = a.cameraAtiva
                maquina.aplicar(ComandoWebcam.TrocarCamera(a.cameraAtiva))
            }
        }
    }

    private suspend fun aplicarFoco(motor: MotorCamera2, a: EstadoWebcam, n: EstadoWebcam) {
        when (n.foco.modo) {
            ModoFoco.PONTO -> n.foco.ponto?.takeIf { it != a.foco.ponto }?.let {
                ultimoPontoFoco = it
                motor.focarPonto(it.x, it.y, n.orientacao.rotacaoGraus, n.espelho)
            }
            ModoFoco.CONTINUO -> if (a.foco.modo != ModoFoco.CONTINUO) motor.focoContinuo()
            ModoFoco.TRAVADO -> if (a.foco.modo != ModoFoco.TRAVADO) motor.travarFoco(true)
            ModoFoco.MANUAL -> motor.focoManual(n.foco.distanciaDioptrias.toFloat())
        }
    }

    /** Chamar com [mutexCaptura] retido. */
    private suspend fun reconfigurarVideo(motor: MotorCamera2, n: EstadoWebcam) {
        val pedido = n.video
        val atual = videoAplicado
        val atualEnc = codificador
        // Só o bitrate mudou: ajuste ao vivo, sem tocar na câmera nem derrubar o stream.
        if (atual != null && atualEnc != null && pedido.copy(bitrateKbps = atual.bitrateKbps) == atual) {
            atualEnc.alterarBitrate(pedido.bitrateKbps)
            videoAplicado = pedido
            return
        }
        val perfil = n.perfilAtivo ?: return
        val antigo = codificador
        val novo = novoCodificador()
        val sessao = try {
            // Ideal: o novo encoder sobe com o antigo ainda vivo (stream sem buraco). Sem fallback de
            // codec aqui: a falha pode ser só falta de um segundo encoder.
            iniciarCodificador(novo, pedido, perfil, fallbackH264 = false)
        } catch (e: Exception) {
            // Hardware com um único encoder disponível: libera o antigo e tenta de novo.
            antigo?.parar()
            codificador = null
            try {
                iniciarCodificador(novo, pedido, perfil)
            } catch (e2: Exception) {
                restaurarVideo(motor, atual, perfil)
                throw e2
            }
        }
        codificador = novo
        val fpsMudou = sessao.efetivo.fps != atual?.fps
        superficieEncoder = sessao.superficie
        antigo?.pausarPublicacao()
        novo.ativarPublicacao()
        try {
            motor.trocarSuperficies(superficies(), sessao.efetivo.resolucao)
            // O FPS só depois da troca: o pedido antigo ainda apontaria para a superfície do encoder parado.
            if (fpsMudou) motor.configurarFps(sessao.efetivo.fps)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // A sessão ficou sem câmera: sem voltar ao vídeo anterior o stream congela para sempre.
            novo.parar()
            antigo?.parar()
            codificador = null
            restaurarVideo(motor, atual, perfil)
            throw e
        }
        antigo?.parar()
        videoAplicado = sessao.efetivo
        aplicarVideoEfetivo(pedido, sessao.efetivo)
    }

    /** A reconfiguração falhou de vez: volta ao último vídeo que funcionava e o estado volta com ele. */
    private suspend fun restaurarVideo(motor: MotorCamera2, anterior: ParametrosVideo?, perfil: PerfilCamera) {
        if (anterior == null) return
        val recuperado = novoCodificador()
        try {
            val s = iniciarCodificador(recuperado, anterior, perfil)
            codificador = recuperado
            superficieEncoder = s.superficie
            recuperado.ativarPublicacao()
            motor.trocarSuperficies(superficies(), s.efetivo.resolucao)
            motor.configurarFps(s.efetivo.fps)
            videoAplicado = s.efetivo
            maquina.atualizarVideoEfetivo(s.efetivo)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.e(TAG, "Não foi possível restaurar o encoder anterior", e)
            videoAplicado = null
            maquina.atualizarVideoEfetivo(anterior) // a recuperação reabre com o que funcionava
            agendarRecuperacao("Não foi possível restaurar o vídeo")
        }
    }

    /**
     * Define (ou remove, com `null`) a superfície do preview local; a sessão da câmera é refeita
     * com o encoder + preview. Se o serviço ainda não iniciou a captura, vale na partida.
     */
    suspend fun definirSuperficiePreview(superficie: Surface?) {
        mutexCaptura.withLock {
            superficiePreview = superficie
            val m = motor ?: return
            val res = videoAplicado?.resolucao ?: return
            if (superficieEncoder == null) return
            try {
                m.trocarSuperficies(superficies(), res)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "Falha ao trocar a superfície do preview", e)
                agendarRecuperacao("Falha ao configurar a câmera")
            }
        }
    }

    // ================================================================ telemetria

    /** Liga o laço de telemetria uma única vez por instância do serviço. */
    private fun iniciarTelemetria() {
        if (telemetria?.isActive == true) return
        telemetria = escopo.launch { monitorarDispositivo() }
    }

    private suspend fun monitorarDispositivo() {
        while (escopo.isActive) {
            try {
                lerBateria()?.let { l ->
                    atualizarDispositivo {
                        it.copy(bateriaPct = l.pct, carregando = l.carregando, temperaturaC = l.temperaturaC)
                    }
                    avaliarTermico()
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "Falha ao ler a bateria", e)
            }
            delay(INTERVALO_TELEMETRIA_MS)
        }
    }

    /** Reavalia o alerta térmico (histerese) e, com a proteção ativa, reduz/restaura FPS e resolução. */
    private fun avaliarTermico() {
        val e = maquina.atual
        val perfil = e.perfilAtivo
        val r = monitorTermico.avaliar(
            temperaturaC = e.dispositivo.temperaturaC,
            protecaoAtiva = e.dispositivo.protecaoTermicaAtiva,
            videoAtual = e.video,
            resolucoes = perfil?.let(::resolucoesDe) ?: Resolucao.PADRAO,
            fpsSuportados = perfil?.let(::fpsDe) ?: ParametrosVideo.FPS_PERMITIDOS,
        )
        atualizarDispositivo { it.copy(alertaTermico = r.alerta) }
        r.novoVideo?.let { maquina.atualizarVideoEfetivo(it) }
    }

    private suspend fun acompanharConexao(servidor: ServidorStream) {
        servidor.conexao.collect { tipo -> atualizarDispositivo { it.copy(conexao = tipo) } }

    }

    /** Leitura-modificação-escrita atômica do bloco `dispositivo` (telemetria e rede escrevem nele). */
    private fun atualizarDispositivo(alterar: (EstadoDispositivo) -> EstadoDispositivo) {
        synchronized(travaDispositivo) {
            maquina.atualizarDispositivo(alterar(maquina.atual.dispositivo))
        }
    }

    /** `ACTION_BATTERY_CHANGED` é sticky: o `registerReceiver(null, ...)` devolve a última leitura. */
    private fun lerBateria(): LeituraBateria? {
        val intent = ContextCompat.registerReceiver(
            this,
            null,
            IntentFilter(Intent.ACTION_BATTERY_CHANGED),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        ) ?: return null
        val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        val naTomada = intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0
        val carregando = naTomada || status == BatteryManager.BATTERY_STATUS_CHARGING ||
            status == BatteryManager.BATTERY_STATUS_FULL
        return TelemetriaBateria.interpretar(
            nivel = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1),
            escala = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1),
            carregando = carregando,
            decimosTemperatura = intent.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, TelemetriaBateria.SEM_TEMPERATURA),
            temperaturaAnterior = maquina.atual.dispositivo.temperaturaC,
        )
    }

    // ================================================================ WakeLock

    private fun adquirirWakeLock() {
        if (wakeLock?.isHeld == true) return
        val pm = getSystemService(PowerManager::class.java)
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "CelCamPro:Webcam").apply {
            setReferenceCounted(false)
            acquire(DURACAO_MAXIMA_WAKELOCK_MS)
        }
    }

    private fun liberarWakeLock() {
        wakeLock?.takeIf { it.isHeld }?.release()
        wakeLock = null
    }

    // ================================================================ notificação

    private fun iniciarPrimeiroPlano(texto: String, comCamera: Boolean, comMicrofone: Boolean = false) {
        val tipos = when {
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.R ->
                ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE or
                    (if (comCamera) ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA else 0) or
                    (if (comMicrofone) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0)
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q -> ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
            else -> 0
        }
        ServiceCompat.startForeground(this, ID_NOTIFICACAO, criarNotificacao(texto), tipos)
        if (comMicrofone) microfoneNoPrimeiroPlano = true
    }

    private fun criarNotificacao(texto: String): Notification {
        val gerenciador = getSystemService(NotificationManager::class.java)
        if (gerenciador.getNotificationChannel(ID_CANAL) == null) {
            gerenciador.createNotificationChannel(
                NotificationChannel(
                    ID_CANAL,
                    getString(R.string.notificacao_canal_nome),
                    NotificationManager.IMPORTANCE_LOW,
                ).apply { description = getString(R.string.notificacao_canal_descricao) },
            )
        }
        val parar = PendingIntent.getService(
            this,
            0,
            Intent(this, WebcamService::class.java).setAction(ACAO_PARAR),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val abrirApp = packageManager.getLaunchIntentForPackage(packageName)?.let {
            PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        return NotificationCompat.Builder(this, ID_CANAL)
            .setSmallIcon(R.drawable.ic_notificacao)
            .setContentTitle(getString(R.string.notificacao_titulo))
            .setContentText(texto)
            .setContentIntent(abrirApp)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .addAction(0, getString(R.string.notificacao_acao_parar), parar)
            .build()
    }

    private fun notificar(notificacao: Notification) {
        getSystemService(NotificationManager::class.java).notify(ID_NOTIFICACAO, notificacao)
    }

    private fun textoStatus(): String {
        val s = servidor
        if (s == null || !s.controleConectado.value) return getString(R.string.notificacao_aguardando)
        val v = (videoAplicado ?: maquina.atual.video).let { "${it.largura}x${it.altura} · ${it.fps} fps" }
        return when (s.conexao.value) {
            TipoConexao.USB -> getString(R.string.notificacao_conectado_usb, v)
            else -> getString(R.string.notificacao_conectado_wifi, v)
        }
    }

    private fun atualizarNotificacao() {
        val s = servidor ?: return
        escopo.launch {
            combine(
                s.controleConectado,
                s.conexao,
                maquina.estado.map { it.video }.distinctUntilChanged(),
            ) { _, _, _ -> textoStatus() }
                .distinctUntilChanged()
                .collect { notificar(criarNotificacao(it)) }
        }
    }

    companion object {
        private const val TAG = "WebcamService"
        private const val ID_CANAL = "webcam_stream"
        private const val ID_NOTIFICACAO = 5544
        private const val ACAO_INICIAR = "com.celcampro.acao.INICIAR"
        private const val ACAO_PARAR = "com.celcampro.acao.PARAR"
        private const val INTERVALO_TELEMETRIA_MS = 5_000L
        private val ESPERAS_RECUPERACAO_MS = longArrayOf(1_000, 2_000, 4_000, 8_000, 15_000)
        private const val DURACAO_MAXIMA_WAKELOCK_MS = 12L * 60 * 60 * 1000

        /** Inicia o serviço em primeiro plano. Chamar com o app visível e `CAMERA` concedida. */
        fun iniciar(contexto: Context) {
            ContextCompat.startForegroundService(
                contexto,
                Intent(contexto, WebcamService::class.java).setAction(ACAO_INICIAR),
            )
        }

        fun parar(contexto: Context) {
            contexto.startService(Intent(contexto, WebcamService::class.java).setAction(ACAO_PARAR))
        }
    }
}
