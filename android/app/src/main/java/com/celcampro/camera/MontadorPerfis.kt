package com.celcampro.camera

import com.celcampro.dominio.FaixaFps
import com.celcampro.dominio.IdsCamera
import com.celcampro.dominio.ModoEstabilizacao
import com.celcampro.dominio.ModoReducaoRuido
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.ZoomCamera
import com.celcampro.dominio.PosicaoCamera
import com.celcampro.dominio.Resolucao
import com.celcampro.dominio.TipoLente
import java.util.Locale
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Características de uma câmera (lógica ou física) lidas do `CameraCharacteristics`, em tipos puros.
 *
 * @property posicao `null` para câmeras externas/desconhecidas (ignoradas).
 * @property focais `LENS_INFO_AVAILABLE_FOCAL_LENGTHS` (mm).
 * @property larguraSensorMm / [alturaSensorMm] `SENSOR_INFO_PHYSICAL_SIZE` (0 se ausente).
 * @property zoomMinimo / [zoomMaximo] `CONTROL_ZOOM_RATIO_RANGE` (API 30+); `null` se ausente.
 * @property zoomDigitalMaximo `SCALER_AVAILABLE_MAX_DIGITAL_ZOOM` (zoom por recorte).
 * @property idsFisicos `physicalCameraIds` (API 28+) de uma câmera lógica multi-lente.
 * @property nivelMaximoFlash já calculado por [MontadorPerfis.nivelMaximoFlashEfetivo].
 * @property resolucoes tamanhos de saída para `MediaCodec`.
 */
data class DadosLente(
    val id: String,
    val posicao: PosicaoCamera?,
    val focais: List<Float>,
    val larguraSensorMm: Float = 0f,
    val alturaSensorMm: Float = 0f,
    val zoomMinimo: Float? = null,
    val zoomMaximo: Float? = null,
    val zoomDigitalMaximo: Float = 1f,
    val idsFisicos: List<String> = emptyList(),
    val temFlash: Boolean = false,
    val nivelMaximoFlash: Int = 0,
    val resolucoes: List<Resolucao> = emptyList(),
    val faixasFps: List<FaixaFps> = emptyList(),
    val orientacaoSensor: Int = 90,
    /** `CONTROL_AE_COMPENSATION_RANGE` (passos) e `CONTROL_AE_COMPENSATION_STEP` (EV por passo). */
    val minEv: Int = 0,
    val maxEv: Int = 0,
    val passoEv: Double = 0.0,
    /** `MANUAL_POST_PROCESSING` + `CONTROL_AWB_AVAILABLE_MODES` com OFF: Kelvin manual. */
    val suportaBalancoManual: Boolean = false,
    /** `MANUAL_SENSOR`: `SENSOR_INFO_SENSITIVITY_RANGE` (ISO) e `SENSOR_INFO_EXPOSURE_TIME_RANGE` (ns); 0 = ausente. */
    val minIso: Int = 0,
    val maxIso: Int = 0,
    val minObturadorNs: Long = 0,
    val maxObturadorNs: Long = 0,
    val suportaExposicaoManual: Boolean = false,
    /** Processamento de imagem; ver [MontadorPerfis.modosEstabilizacao] e [MontadorPerfis.modosReducaoRuido]. */
    val modosEstabilizacao: List<ModoEstabilizacao> = listOf(ModoEstabilizacao.DESLIGADA),
    val modosReducaoRuido: List<ModoReducaoRuido> = listOf(ModoReducaoRuido.DESLIGADA),
    val suportaHdr: Boolean = false,
    /** Foco manual: ver [MontadorPerfis.maxDioptriasFocoManual] (`0.0` = sem suporte). */
    val suportaFocoManual: Boolean = false,
    val maxDioptriasFoco: Double = 0.0,
    /** Ver [MontadorPerfis.fpsMaximo]; só resoluções com duração mínima declarada. */
    val fpsMaximoPorResolucao: Map<Resolucao, Int> = emptyMap(),
) {
    val temFaixaZoom: Boolean get() = zoomMinimo != null && zoomMaximo != null

    /** Focal equivalente em 35 mm (ou focal bruta, se o tamanho do sensor for desconhecido). */
    val focalEquivalente: Double?
        get() {
            val focal = focais.filter { it > 0f }.minOrNull() ?: return null
            val diagonal = sqrt(larguraSensorMm.toDouble().let { it * it } + alturaSensorMm.toDouble().let { it * it })
            return if (diagonal > 0.0) focal * DIAGONAL_35MM / diagonal else focal.toDouble()
        }

    /** Zoom máximo alcançável na câmera (pela faixa de zoom ou pelo recorte digital). */
    val zoomMaximoAlcancavel: Float get() = zoomMaximo ?: zoomDigitalMaximo.coerceAtLeast(1f)

    companion object {
        /** Diagonal do quadro 35 mm (36 x 24 mm). */
        const val DIAGONAL_35MM = 43.2666
    }
}

/**
 * Regras puras de montagem da lista unificada e deduplicada de [PerfilCamera].
 *
 * Traseiras: a base é a primeira traseira do `cameraIdList` (a principal, 1x). Cada outra lente
 * (IDs abertos e `physicalCameraIds`) recebe um fator relativo = focal equivalente / focal da base.
 * Lentes com fator até [TOLERANCIA_DUPLICATA] de outra já aceita são a mesma lente (deduplicação).
 * Para alcançar cada lente, em ordem de preferência:
 * 1. `CONTROL_ZOOM_RATIO` na base multi-lente, se o fator cabe na faixa de zoom: a troca fica
 *    fluida, sem reabrir a câmera (caso típico Samsung Galaxy S24, com lentes físicas ocultas);
 * 2. o próprio ID, se estiver aberto no `cameraIdList`;
 * 3. stream físico (`setPhysicalCameraId`) da câmera lógica dona da lente.
 * Se nenhuma ultra-wide aparece mas a faixa de zoom da base começa abaixo de 0.9x, uma ultra-wide
 * é criada no `zoomMinimo`. Classificação: < 0.85x ultra-wide, > 1.5x tele, base = principal.
 *
 * Frontal: sempre `Frontal Aberta (Wide)` (zoom mínimo / sensor completo) e
 * `Frontal Fechada (Padrão)` (1.0x quando o zoom mínimo < 0.9, senão recorte de 1.25x limitado ao
 * zoom máximo), mais as lentes frontais extras com campo de visão diferente.
 */
object MontadorPerfis {

    const val TOLERANCIA_DUPLICATA = 0.12
    const val LIMITE_ULTRA_WIDE = 0.85
    const val LIMITE_TELE = 1.5
    const val ZOOM_FRONTAL_FECHADA = 1.25f
    const val ZOOM_MINIMO_ABERTA_LARGA = 0.9f
    private const val TOLERANCIA_ZOOM = 0.11f
    val FPS_PADRAO = listOf(24, 30, 60)

    /** Nível API em que `CaptureRequest.FLASH_STRENGTH_LEVEL` existe. */
    const val API_FORCA_FLASH = 35

    /**
     * @param abertas câmeras do `cameraIdList`, na ordem original.
     * @param fisicas características das lentes físicas (`physicalCameraIds`), por ID.
     */
    fun montar(abertas: List<DadosLente>, fisicas: Map<String, DadosLente> = emptyMap()): List<PerfilCamera> =
        montarTraseiras(abertas, fisicas) + montarFrontais(abertas, fisicas)

    // ---------------------------------------------------------------- traseiras

    private class Candidata(
        val lente: DadosLente,
        val fator: Double,
        /** ID aberto no `cameraIdList` (pode ser aberto diretamente). */
        val aberta: Boolean,
        /** Câmera lógica dona da lente, quando ela veio de `physicalCameraIds`. */
        val donaLogica: DadosLente?,
    )

    private fun montarTraseiras(abertas: List<DadosLente>, fisicas: Map<String, DadosLente>): List<PerfilCamera> {
        val traseiras = abertas.filter { it.posicao == PosicaoCamera.TRASEIRA }
        val base = traseiras.firstOrNull() ?: return emptyList()
        val candidatas = coletarCandidatas(base, traseiras, fisicas, PosicaoCamera.TRASEIRA)
        val aceitas = deduplicar(candidatas)

        val multiLente = base.idsFisicos.isNotEmpty() || (base.zoomMinimo ?: 1f) < ZOOM_MINIMO_ABERTA_LARGA
        val lentes = aceitas.map { c ->
            val acesso = resolverAcesso(c, base, multiLente)
            LenteTraseira(c.fator, acesso.first, acesso.second, acesso.third)
        }.toMutableList()

        val zoomMin = base.zoomMinimo
        if (lentes.none { it.fator < LIMITE_ULTRA_WIDE } && zoomMin != null && zoomMin < ZOOM_MINIMO_ABERTA_LARGA) {
            lentes += LenteTraseira(zoomMin.toDouble(), base, null, zoomMin)
        }

        val contagem = mutableMapOf<TipoLente, Int>()
        return lentes.sortedBy { it.fator }.map { l ->
            val tipo = when {
                l.fator < LIMITE_ULTRA_WIDE -> TipoLente.ULTRA_WIDE
                l.fator > LIMITE_TELE -> TipoLente.TELE
                l.camera === base && l.zoom == 1f && l.idFisico == null -> TipoLente.PRINCIPAL
                abs(l.fator - 1.0) < TOLERANCIA_DUPLICATA -> TipoLente.PRINCIPAL
                else -> TipoLente.OUTRA
            }
            val n = (contagem[tipo] ?: 0) + 1
            contagem[tipo] = n
            val fatorRotulo = arredondarFator(l.fator)
            val (idBase, nome) = when (tipo) {
                TipoLente.ULTRA_WIDE -> IdsCamera.TRAS_ULTRA_WIDE to "Traseira Ultra-Wide"
                TipoLente.PRINCIPAL -> IdsCamera.TRAS_PRINCIPAL to "Traseira Principal"
                TipoLente.TELE -> IdsCamera.TRAS_TELE to "Traseira Telefoto"
                else -> "tras_outra" to "Traseira Lente"
            }
            val dadosStream = l.fisica ?: l.camera
            perfil(
                id = if (n == 1) idBase else "${idBase}_$n",
                rotulo = "$nome ${formatarFator(fatorRotulo)}",
                posicao = PosicaoCamera.TRASEIRA,
                tipo = tipo,
                zoom = l.zoom,
                camera = l.camera,
                dadosStream = dadosStream,
                idFisico = l.idFisico,
            )
        }
    }

    private class LenteTraseira(
        val fator: Double,
        /** Câmera aberta no `CameraManager`. */
        val camera: DadosLente,
        /** Lente física roteada por `setPhysicalCameraId` (ou `null`). */
        val fisica: DadosLente?,
        val zoom: Float,
    ) {
        val idFisico: String? get() = fisica?.id
    }

    /** Devolve (câmera a abrir, lente física roteada ou null, zoom aplicado). */
    private fun resolverAcesso(c: Candidata, base: DadosLente, multiLente: Boolean): Triple<DadosLente, DadosLente?, Float> {
        if (c.lente === base) return Triple(base, null, 1f)
        val zoomMin = base.zoomMinimo
        val zoomMax = base.zoomMaximo
        if (multiLente && zoomMin != null && zoomMax != null) {
            val alvo = arredondarFator(c.fator).toFloat()
            // Tolerância de ~0.1x: a ultra-wide de 0.57x é alcançada pelo zoom mínimo 0.6x.
            if (alvo >= zoomMin - TOLERANCIA_ZOOM && alvo <= zoomMax) {
                val zoom = if (abs(alvo - zoomMin) <= TOLERANCIA_ZOOM) zoomMin else alvo.coerceIn(zoomMin, zoomMax)
                return Triple(base, null, zoom)
            }
        }
        if (c.aberta) return Triple(c.lente, null, 1f)
        val dona = c.donaLogica ?: base
        return Triple(dona, c.lente, 1f)
    }

    // ---------------------------------------------------------------- frontais

    private fun montarFrontais(abertas: List<DadosLente>, fisicas: Map<String, DadosLente>): List<PerfilCamera> {
        val frontais = abertas.filter { it.posicao == PosicaoCamera.FRONTAL }
        val base = frontais.firstOrNull() ?: return emptyList()
        val zoomMin = base.zoomMinimo ?: 1f
        val zoomAberta = if (base.temFaixaZoom) zoomMin else 1f
        val zoomFechada = if (zoomAberta < ZOOM_MINIMO_ABERTA_LARGA) {
            1f
        } else {
            min(ZOOM_FRONTAL_FECHADA, base.zoomMaximoAlcancavel).coerceAtLeast(zoomAberta)
        }
        val perfis = mutableListOf(
            perfil(
                IdsCamera.FRONTAL_ABERTA, "Frontal Aberta (Wide)", PosicaoCamera.FRONTAL, TipoLente.ABERTA,
                zoomAberta, base, base, null,
            ),
            perfil(
                IdsCamera.FRONTAL_FECHADA, "Frontal Fechada (Padrão)", PosicaoCamera.FRONTAL, TipoLente.FECHADA,
                zoomFechada, base, base, null,
            ),
        )

        // Lentes frontais extras: campo de visão diferente do alcançado pela Aberta/Fechada.
        val ocupados = mutableListOf(zoomAberta.toDouble(), zoomFechada.toDouble())
        val candidatas = coletarCandidatas(base, frontais, fisicas, PosicaoCamera.FRONTAL)
            .filter { it.lente !== base }
        var n = 0
        for (c in candidatas) {
            if (ocupados.any { mesmoCampo(it, c.fator) }) continue
            ocupados += c.fator
            n++
            val (camera, fisica) = when {
                c.aberta -> c.lente to null
                else -> (c.donaLogica ?: base) to c.lente
            }
            perfis += perfil(
                id = if (n == 1) "frontal_extra" else "frontal_extra_$n",
                rotulo = "Frontal Extra ${formatarFator(arredondarFator(c.fator))}",
                posicao = PosicaoCamera.FRONTAL,
                tipo = TipoLente.OUTRA,
                zoom = 1f,
                camera = camera,
                dadosStream = fisica ?: camera,
                idFisico = fisica?.id,
            )
        }
        return perfis
    }

    // ---------------------------------------------------------------- comuns

    /** Base, demais IDs abertos do lado e lentes físicas de todas as câmeras lógicas do lado. */
    private fun coletarCandidatas(
        base: DadosLente,
        doLado: List<DadosLente>,
        fisicas: Map<String, DadosLente>,
        posicao: PosicaoCamera,
    ): List<Candidata> {
        val focalBase = base.focalEquivalente
        fun fator(l: DadosLente): Double? {
            val f = l.focalEquivalente ?: return null
            return if (focalBase == null || focalBase <= 0.0) null else f / focalBase
        }
        val idsAbertos = doLado.map { it.id }.toSet()
        val lista = mutableListOf(Candidata(base, 1.0, aberta = true, donaLogica = null))
        doLado.filter { it !== base }.forEach { l ->
            fator(l)?.let { lista += Candidata(l, it, aberta = true, donaLogica = null) }
        }
        doLado.forEach { logica ->
            logica.idsFisicos.forEach { idFisico ->
                if (idFisico in idsAbertos) return@forEach
                val lente = fisicas[idFisico] ?: return@forEach
                if (lente.posicao != null && lente.posicao != posicao) return@forEach
                fator(lente)?.let { lista += Candidata(lente, it, aberta = false, donaLogica = logica) }
            }
        }
        return lista
    }

    /** Mantém a primeira candidata de cada campo de visão (a ordem define a preferência). */
    private fun deduplicar(candidatas: List<Candidata>): List<Candidata> {
        val aceitas = mutableListOf<Candidata>()
        val idsVistos = mutableSetOf<String>()
        for (c in candidatas) {
            if (!idsVistos.add(c.lente.id)) continue
            if (aceitas.any { mesmoCampo(it.fator, c.fator) }) continue
            aceitas += c
        }
        return aceitas
    }

    private fun mesmoCampo(a: Double, b: Double): Boolean = abs(a / b - 1.0) < TOLERANCIA_DUPLICATA

    private fun perfil(
        id: String,
        rotulo: String,
        posicao: PosicaoCamera,
        tipo: TipoLente,
        zoom: Float,
        camera: DadosLente,
        dadosStream: DadosLente,
        idFisico: String?,
    ): PerfilCamera {
        val resolucoes = filtrarResolucoes(dadosStream.resolucoes.ifEmpty { camera.resolucoes })
        val faixas = dadosStream.faixasFps.ifEmpty { camera.faixasFps }
        return PerfilCamera(
            id = id,
            rotulo = rotulo,
            posicao = posicao,
            tipoLente = tipo,
            zoom = zoom,
            temFlash = camera.temFlash,
            nivelMaximoFlash = if (camera.temFlash) camera.nivelMaximoFlash.coerceAtLeast(1) else 0,
            resolucoes = resolucoes,
            fps = fpsSuportados(faixas),
            // Mesma fonte das resoluções: stream físico, com reserva na câmera aberta.
            fpsMaximoPorResolucao = (if (dadosStream.resolucoes.isEmpty()) camera else dadosStream)
                .fpsMaximoPorResolucao,
            idCamera = camera.id,
            idFisico = idFisico,
            orientacaoSensor = dadosStream.orientacaoSensor,
            // A compensação de exposição vale para a câmera aberta (lógica), não para o stream físico.
            minEv = camera.minEv,
            maxEv = camera.maxEv,
            passoEv = camera.passoEv,
            // Balanço de branco e exposição manual também valem para a câmera aberta (lógica).
            suportaBalancoManual = camera.suportaBalancoManual,
            suportaExposicaoManual = camera.suportaExposicaoManual,
            minIso = camera.minIso,
            maxIso = camera.maxIso,
            minObturadorNs = camera.minObturadorNs,
            maxObturadorNs = camera.maxObturadorNs,
            // Processamento de imagem e foco manual: capacidades da câmera aberta (lógica).
            modosEstabilizacao = camera.modosEstabilizacao,
            modosReducaoRuido = camera.modosReducaoRuido,
            suportaHdr = camera.suportaHdr,
            suportaFocoManual = camera.suportaFocoManual,
            maxDioptriasFoco = camera.maxDioptriasFoco,
            zoomMaximoUsuario = ZoomCamera.maximoUsuario(
                camera.zoomMaximoAlcancavel,
                if (camera.temFaixaZoom) zoom else zoom.coerceAtLeast(1f),
            ),
        )
    }

    /**
     * Filtra as resoluções padrão (480p/720p/1080p/4K) disponíveis. Sem nenhuma delas, usa a
     * maior resolução de até 1920 de largura (ou a menor de todas) para nunca ficar vazio.
     */
    fun filtrarResolucoes(disponiveis: List<Resolucao>): List<Resolucao> {
        val padrao = Resolucao.PADRAO.filter { it in disponiveis }
        if (padrao.isNotEmpty() || disponiveis.isEmpty()) return padrao
        val reserva = disponiveis.filter { it.largura <= 1920 }.maxByOrNull { it.area }
            ?: disponiveis.minBy { it.area }
        return listOf(reserva)
    }

    /** Subconjunto de 24/30/60 coberto por alguma faixa do AE (padrão 30 se não houver dados). */
    fun fpsSuportados(faixas: List<FaixaFps>): List<Int> {
        if (faixas.isEmpty()) return listOf(30)
        return FPS_PADRAO.filter { fps -> faixas.any { fps in it } }.ifEmpty { listOf(30) }
    }

    /**
     * FPS máximo a partir de `getOutputMinFrameDuration` (ns). Arredondado (16_666_667 ns = 60 fps);
     * `null` quando o aparelho não informa (0).
     */
    fun fpsMaximo(duracaoMinimaNs: Long): Int? =
        if (duracaoMinimaNs > 0) (1_000_000_000.0 / duracaoMinimaNs).roundToInt() else null

    /**
     * Faixa para `CONTROL_AE_TARGET_FPS_RANGE`: prefere [fps, fps] (taxa fixa, ideal para o
     * encoder); depois a de máximo = fps com o maior mínimo; depois a mais estreita que contém fps.
     */
    fun escolherFaixaFps(faixas: List<FaixaFps>, fps: Int): FaixaFps? =
        faixas.firstOrNull { it.minimo == fps && it.maximo == fps }
            ?: faixas.filter { it.maximo == fps }.maxByOrNull { it.minimo }
            ?: faixas.filter { fps in it }.minByOrNull { it.maximo - it.minimo }

    /** Balanço de branco manual: precisa de `MANUAL_POST_PROCESSING` e de `CONTROL_AWB_MODE_OFF` disponível. */
    fun balancoManualSuportado(manualPosProcessamento: Boolean, awbOffDisponivel: Boolean): Boolean =
        manualPosProcessamento && awbOffDisponivel

    /**
     * ISO/obturador manuais: precisam de `MANUAL_SENSOR` e de faixas de ISO e de exposição válidas
     * (positivas e com máximo > mínimo); faixa ausente ou degenerada = sem suporte.
     */
    fun exposicaoManualSuportada(
        manualSensor: Boolean,
        isoMin: Int?,
        isoMax: Int?,
        obturadorMinNs: Long?,
        obturadorMaxNs: Long?,
    ): Boolean = manualSensor &&
        isoMin != null && isoMax != null && isoMin > 0 && isoMax > isoMin &&
        obturadorMinNs != null && obturadorMaxNs != null && obturadorMinNs > 0 && obturadorMaxNs > obturadorMinNs

    /** Estabilizações oferecidas: `DESLIGADA` sempre; OIS/EIS só se o modo ligado existe. */
    fun modosEstabilizacao(oisDisponivel: Boolean, eisDisponivel: Boolean): List<ModoEstabilizacao> = buildList {
        add(ModoEstabilizacao.DESLIGADA)
        if (oisDisponivel) add(ModoEstabilizacao.OIS)
        if (eisDisponivel) add(ModoEstabilizacao.EIS)
    }

    /** Modos de redução de ruído presentes no hardware; sem nenhum, só `DESLIGADA`. */
    fun modosReducaoRuido(desligada: Boolean, rapida: Boolean, alta: Boolean): List<ModoReducaoRuido> = buildList {
        if (desligada) add(ModoReducaoRuido.DESLIGADA)
        if (rapida) add(ModoReducaoRuido.RAPIDA)
        if (alta) add(ModoReducaoRuido.ALTA)
    }.ifEmpty { listOf(ModoReducaoRuido.DESLIGADA) }

    /**
     * Foco mais próximo (dioptrias) para o foco manual: precisa de `CONTROL_AF_MODE_OFF` e de lente
     * com foco variável (`LENS_INFO_MINIMUM_FOCUS_DISTANCE > 0`). `0.0` = sem suporte.
     */
    fun maxDioptriasFocoManual(distanciaMinima: Float?, afOffDisponivel: Boolean): Double =
        if (afOffDisponivel && distanciaMinima != null && distanciaMinima > 0f) distanciaMinima.toDouble() else 0.0

    /**
     * Nível máximo de força do flash (torch) controlável durante a sessão.
     * `CaptureRequest.FLASH_STRENGTH_LEVEL` só existe na API 35+ (`FLASH_TORCH_STRENGTH_MAX_LEVEL`);
     * `FLASH_INFO_STRENGTH_MAXIMUM_LEVEL` (API 33+) é usado como reserva. Abaixo da API 35 o torch
     * da sessão só liga/desliga: máximo 1. Sem flash: 0.
     */
    fun nivelMaximoFlashEfetivo(sdk: Int, temFlash: Boolean, maximoTorchApi35: Int?, maximoInfoApi33: Int?): Int {
        if (!temFlash) return 0
        if (sdk < API_FORCA_FLASH) return 1
        return (maximoTorchApi35 ?: maximoInfoApi33 ?: 1).coerceAtLeast(1)
    }

    /** Fator de rótulo: passos de 0.1x abaixo de 2x e de 0.5x a partir de 2x (0.6x, 3x, 5x). */
    fun arredondarFator(fator: Double): Double =
        if (fator >= 2.0) (fator * 2).roundToInt() / 2.0 else (fator * 10).roundToInt() / 10.0

    /** "0.6x", "1x", "3x", "1.3x" (ponto decimal, sem zeros sobrando). */
    fun formatarFator(fator: Double): String {
        val inteiro = fator.roundToInt()
        return if (abs(fator - inteiro) < 1e-6) {
            "${inteiro}x"
        } else {
            String.format(Locale.ROOT, "%.2f", fator).trimEnd('0').trimEnd('.') + "x"
        }
    }
}
