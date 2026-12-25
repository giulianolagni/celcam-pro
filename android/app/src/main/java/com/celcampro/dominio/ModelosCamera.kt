package com.celcampro.dominio

/*
 * Modelos puros (JVM) do domínio do CelCam Pro. Os campos `valor` das enums são exatamente as
 * strings do contrato em `protocolo/PROTOCOLO.md`, para a serialização NDJSON ser direta.
 */

/** Posição física da câmera (`Camera.posicao`). */
enum class PosicaoCamera(val valor: String) {
    TRASEIRA("traseira"),
    FRONTAL("frontal");

    companion object {
        fun deValor(valor: String): PosicaoCamera? = entries.firstOrNull { it.valor == valor }
    }
}

/** Tipo de lente (`Camera.tipo_lente`). `ABERTA`/`FECHADA` só existem na frontal. */
enum class TipoLente(val valor: String) {
    ULTRA_WIDE("ultra_wide"),
    PRINCIPAL("principal"),
    TELE("tele"),
    ABERTA("aberta"),
    FECHADA("fechada"),
    OUTRA("outra");

    companion object {
        fun deValor(valor: String): TipoLente? = entries.firstOrNull { it.valor == valor }
    }
}

/** IDs estáveis dos perfis obrigatórios (`Camera.id`). */
object IdsCamera {
    const val TRAS_ULTRA_WIDE = "tras_ultra_wide"
    const val TRAS_PRINCIPAL = "tras_principal"
    const val TRAS_TELE = "tras_tele"
    const val FRONTAL_ABERTA = "frontal_aberta"
    const val FRONTAL_FECHADA = "frontal_fechada"
}

/** Resolução de vídeo na orientação do sensor (ex.: 1920x1080 mesmo com o celular em retrato). */
data class Resolucao(val largura: Int, val altura: Int) {
    val area: Long get() = largura.toLong() * altura

    /** Mesma proporção de [outra], com folga para arredondamentos (854x480 conta como 16:9). */
    fun mesmaProporcao(outra: Resolucao): Boolean =
        kotlin.math.abs(largura.toDouble() / altura - outra.largura.toDouble() / outra.altura) < 0.02

    override fun toString(): String = "${largura}x$altura"

    companion object {
        val P480 = Resolucao(640, 480)
        val P720 = Resolucao(1280, 720)
        val P1080 = Resolucao(1920, 1080)
        val UHD_4K = Resolucao(3840, 2160)

        /** Resoluções oferecidas ao encoder (480p/720p/1080p/4K), em ordem crescente. */
        val PADRAO = listOf(P480, P720, P1080, UHD_4K)
    }
}

/** Retângulo inteiro (esquerda/topo inclusivos, direita/base exclusivos), como `android.graphics.Rect`. */
data class Retangulo(val esquerda: Int, val topo: Int, val direita: Int, val base: Int) {
    val largura: Int get() = direita - esquerda
    val altura: Int get() = base - topo

    companion object {
        fun deTamanho(largura: Int, altura: Int) = Retangulo(0, 0, largura, altura)
    }
}

/** Faixa de FPS do AE (`CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES`). */
data class FaixaFps(val minimo: Int, val maximo: Int) {
    operator fun contains(fps: Int): Boolean = fps in minimo..maximo
}

/**
 * Perfil de câmera selecionável (traseira ultra-wide, principal, tele, frontal aberta/fechada...).
 *
 * Campos de protocolo: [id], [rotulo], [posicao], [tipoLente], [zoom], [temFlash],
 * [nivelMaximoFlash], [resolucoes], [fps].
 *
 * Campos técnicos (não vão para o PC): [idCamera] é o ID aberto no `CameraManager`; [idFisico]
 * (API 28+) é a lente física de uma câmera lógica quando o stream precisa ser roteado para ela
 * (`OutputConfiguration.setPhysicalCameraId`); `null` = usar a câmera lógica e só aplicar [zoom].
 * Dois perfis com o mesmo par ([idCamera], [idFisico]) trocam apenas o zoom no `RepeatingRequest`,
 * sem reabrir a câmera.
 */
data class PerfilCamera(
    val id: String,
    val rotulo: String,
    val posicao: PosicaoCamera,
    val tipoLente: TipoLente,
    val zoom: Float,
    val temFlash: Boolean,
    val nivelMaximoFlash: Int,
    val resolucoes: List<Resolucao>,
    val fps: List<Int>,
    val idCamera: String,
    val idFisico: String? = null,
    val orientacaoSensor: Int = 90,
    /** `CONTROL_AE_COMPENSATION_RANGE` (em passos); `minEv == maxEv` = sem compensação de exposição. */
    val minEv: Int = 0,
    val maxEv: Int = 0,
    /** `CONTROL_AE_COMPENSATION_STEP`: tamanho de cada passo em EV (ex.: 0.3333, 0.5). */
    val passoEv: Double = 0.0,
    /** Zoom máximo extra do usuário sobre a lente (`1.0` = sem zoom contínuo); ver [ZoomCamera]. */
    val zoomMaximoUsuario: Float = 1f,
    /** Balanço de branco manual (Kelvin): `MANUAL_POST_PROCESSING` + `AWB_MODE_OFF` disponíveis. */
    val suportaBalancoManual: Boolean = false,
    /** Exposição manual: `MANUAL_SENSOR` + `SENSOR_INFO_SENSITIVITY_RANGE`/`EXPOSURE_TIME_RANGE` válidos. */
    val suportaExposicaoManual: Boolean = false,
    val minIso: Int = 0,
    val maxIso: Int = 0,
    val minObturadorNs: Long = 0,
    val maxObturadorNs: Long = 0,
    /** Estabilizações disponíveis (sempre inclui `DESLIGADA`). */
    val modosEstabilizacao: List<ModoEstabilizacao> = listOf(ModoEstabilizacao.DESLIGADA),
    /** Modos de redução de ruído disponíveis. */
    val modosReducaoRuido: List<ModoReducaoRuido> = listOf(ModoReducaoRuido.DESLIGADA),
    val suportaHdr: Boolean = false,
    /** Foco manual: `CONTROL_AF_MODE_OFF` disponível e lente com foco variável. */
    val suportaFocoManual: Boolean = false,
    /** `LENS_INFO_MINIMUM_FOCUS_DISTANCE` em dioptrias; `0.0` = foco fixo. */
    val maxDioptriasFoco: Double = 0.0,
    /** FPS máximo que o sensor entrega ao encoder em cada resolução; sem entrada = sem restrição. */
    val fpsMaximoPorResolucao: Map<Resolucao, Int> = emptyMap(),
) {
    /** FPS de [fps] possíveis em [resolucao] (ao menos o menor, para nunca ficar vazio). */
    fun fpsPara(resolucao: Resolucao): List<Int> {
        val maximo = fpsMaximoPorResolucao[resolucao] ?: return fps
        return fps.filter { it <= maximo }.ifEmpty { listOfNotNull(fps.minOrNull()) }
    }

    /** Mesma câmera aberta e mesmo roteamento físico: troca fluida só por zoom. */
    fun mesmaSessaoQue(outro: PerfilCamera?): Boolean =
        outro != null && outro.idCamera == idCamera && outro.idFisico == idFisico
}

/** Temperatura de cor do Ring Light. */
enum class TemperaturaCor(val valor: String, val kelvin: Int) {
    QUENTE("quente", 3200),
    NEUTRA("neutra", 5000),
    FRIA("fria", 6500);

    companion object {
        fun deValor(valor: String): TemperaturaCor? = entries.firstOrNull { it.valor == valor }
    }
}

/** Flash/lanterna. `maximo` = 0 (e `ligado` = false) quando a câmera ativa não tem flash. */
data class EstadoFlash(val ligado: Boolean = false, val nivel: Int = 1, val maximo: Int = 0)

data class EstadoRingLight(
    val ligado: Boolean = false,
    val brilho: Int = 80,
    val espessura: Int = 40,
    val temperatura: TemperaturaCor = TemperaturaCor.NEUTRA,
) {
    val kelvin: Int get() = temperatura.kelvin

    companion object {
        val FAIXA_BRILHO = 10..100
        val FAIXA_ESPESSURA = 1..100
    }
}

enum class EixoEspelho(val valor: String) {
    HORIZONTAL("horizontal"),
    VERTICAL("vertical");

    companion object {
        fun deValor(valor: String): EixoEspelho? = entries.firstOrNull { it.valor == valor }
    }
}

/** Espelhamento aplicado só na exibição (preview e webcam virtual); nunca no H.264. */
data class EstadoEspelho(val horizontal: Boolean = false, val vertical: Boolean = false)

/** Grid de enquadramento (estritamente visual). */
enum class ModoGrid(val valor: String) {
    DESLIGADO("desligado"),
    TERCOS("tercos"),
    MIRA_TERCOS("mira_tercos");

    /** Ciclo do `alternar_grid` sem `modo`: desligado -> tercos -> mira_tercos -> desligado. */
    fun proximo(): ModoGrid = entries[(ordinal + 1) % entries.size]

    companion object {
        fun deValor(valor: String): ModoGrid? = entries.firstOrNull { it.valor == valor }
    }
}

/** Codec do stream de vídeo (`video.codec`). */
enum class CodecVideo(val valor: String) {
    H264("h264"),
    HEVC("hevc");

    companion object {
        fun deValor(valor: String): CodecVideo? = entries.firstOrNull { it.valor == valor }
    }
}

/** Parâmetros efetivos do encoder (`estado_sync.video`). */
data class ParametrosVideo(
    val largura: Int = 1920,
    val altura: Int = 1080,
    val fps: Int = 30,
    val bitrateKbps: Int = 5000,
    val codec: CodecVideo = CodecVideo.H264,
    /** Codecs que o aparelho codifica; sempre inclui H.264. */
    val codecsSuportados: List<CodecVideo> = listOf(CodecVideo.H264),
) {
    val resolucao: Resolucao get() = Resolucao(largura, altura)

    companion object {
        val FPS_PERMITIDOS = listOf(24, 30, 60)
        val BITRATES_KBPS = listOf(2000, 5000, 10000, 18000, 30000, 45000)

        /** Faixa aceita por `config_bitrate` (ABR). */
        val FAIXA_BITRATE_ABR_KBPS = 500..50000
    }
}

enum class ModoOrientacao(val valor: String) {
    AUTOMATICO("automatico"),
    PAISAGEM("paisagem"),
    RETRATO("retrato");

    companion object {
        fun deValor(valor: String): ModoOrientacao? = entries.firstOrNull { it.valor == valor }
    }
}

enum class Enquadramento(val valor: String) {
    FIT("fit"),
    FILL("fill");

    companion object {
        fun deValor(valor: String): Enquadramento? = entries.firstOrNull { it.valor == valor }
    }
}

data class EstadoOrientacao(
    val modo: ModoOrientacao = ModoOrientacao.AUTOMATICO,
    val enquadramento: Enquadramento = Enquadramento.FIT,
    /** Rotação horária que o PC aplica ao frame (metadado `rotacao_graus` do stream). */
    val rotacaoGraus: Int = 0,
) {
    companion object {
        val ROTACOES_VALIDAS = listOf(0, 90, 180, 270)
    }
}

/** Dim Screen (tela preta OLED mantendo câmera e stream). `timerS` = 0 significa sem timer. */
data class EstadoDim(val ligado: Boolean = false, val timerS: Int = 0) {
    companion object {
        val TIMERS_VALIDOS = listOf(0, 30, 60)
    }
}

enum class ModoFoco(val valor: String) {
    CONTINUO("continuo"),
    TRAVADO("travado"),
    PONTO("ponto"),
    MANUAL("manual"),
}

/** Quem pediu o foco por ponto (`evento_foco.origem`). */
enum class OrigemFoco(val valor: String) {
    PC("pc"),
    CELULAR("celular"),
}

/** `evento_foco.resultado`. */
enum class ResultadoFoco(val valor: String) {
    INICIADO("iniciado"),
    FOCADO("focado"),
    FALHOU("falhou"),
}

/**
 * Ponto de foco pedido, em coordenadas normalizadas da imagem como o usuário a vê (ver
 * `MapeadorFoco`). [sequencia] cresce a cada pedido, então dois toques no mesmo lugar
 * ainda geram estados diferentes (e o motor refaz o foco).
 */
data class PontoFoco(val x: Double, val y: Double, val origem: OrigemFoco, val sequencia: Long)

data class EstadoFoco(
    val modo: ModoFoco = ModoFoco.CONTINUO,
    val ponto: PontoFoco? = null,
    /** Última distância manual (`0.0` = infinito). */
    val distanciaDioptrias: Double = 0.0,
    /** Limite da lente ativa (foco mais próximo); `0.0` = foco fixo. */
    val maxDioptrias: Double = 0.0,
    val suportadoManual: Boolean = false,
)

/**
 * Compensação de exposição (`estado_sync.exposicao`). [ev] é o índice em passos
 * (`min_ev..max_ev`); o valor em EV é `ev * passo`. `minEv == maxEv` = não suportada.
 */
data class EstadoExposicao(
    val ev: Int = 0,
    val minEv: Int = 0,
    val maxEv: Int = 0,
    val passo: Double = 0.0,
) {
    val suportada: Boolean get() = maxEv > minEv

    /** Valor da compensação em EV (`ev * passo`). */
    val valorEv: Double get() = ev * passo

    /** Rótulo para a UI: "+0.5 EV", "-1.0 EV" ou "0.0 EV" (ponto decimal, uma casa). */
    val rotulo: String get() = formatarEv(valorEv)

    companion object {
        /** Formata EV com sinal explícito e uma casa; valores que arredondam para zero viram "0.0 EV". */
        fun formatarEv(valorEv: Double): String {
            val arredondado = Math.round(valorEv * 10.0) / 10.0
            if (arredondado == 0.0) return "0.0 EV"
            return String.format(java.util.Locale.ROOT, "%+.1f EV", arredondado)
        }
    }
}

/**
 * Zoom contínuo (`estado_sync.zoom`), relativo à lente ativa. `min == max` = não suportado.
 */
data class EstadoZoom(
    val atual: Double = 1.0,
    val min: Double = 1.0,
    val max: Double = 1.0,
) {
    val suportado: Boolean get() = max > min

    val rotulo: String get() = ZoomCamera.formatar(atual)
}

enum class TipoConexao(val valor: String) {
    USB("usb"),
    WIFI("wifi"),
    DESCONHECIDA("desconhecida"),
}

data class EstadoDispositivo(
    val bateriaPct: Int = 100,
    val carregando: Boolean = false,
    val temperaturaC: Double = 0.0,
    val conexao: TipoConexao = TipoConexao.DESCONHECIDA,
    val alertaTermico: AlertaTermico = AlertaTermico.NORMAL,
    val protecaoTermicaAtiva: Boolean = true,
)

/** Estado completo (fonte única de verdade), espelhado no `estado_sync`. */
data class EstadoWebcam(
    val cameras: List<PerfilCamera> = emptyList(),
    val cameraAtiva: String = "",
    val flash: EstadoFlash = EstadoFlash(),
    val ringLight: EstadoRingLight = EstadoRingLight(),
    val espelho: EstadoEspelho = EstadoEspelho(),
    val grid: ModoGrid = ModoGrid.DESLIGADO,
    val video: ParametrosVideo = ParametrosVideo(),
    val orientacao: EstadoOrientacao = EstadoOrientacao(),
    val dim: EstadoDim = EstadoDim(),
    val foco: EstadoFoco = EstadoFoco(),
    val exposicao: EstadoExposicao = EstadoExposicao(),
    val zoom: EstadoZoom = EstadoZoom(),
    val balancoBranco: EstadoBalancoBranco = EstadoBalancoBranco(),
    val exposicaoManual: EstadoExposicaoManual = EstadoExposicaoManual(),
    val audio: EstadoAudio = EstadoAudio(),
    val dispositivo: EstadoDispositivo = EstadoDispositivo(),
    val processamento: EstadoProcessamento = EstadoProcessamento(),
) {
    val perfilAtivo: PerfilCamera? get() = cameras.firstOrNull { it.id == cameraAtiva }

    /**
     * Brilho de tela exigido pela regra Ring Light × Dim Screen (`WindowManager.LayoutParams.
     * screenBrightness`): 1.0 com Ring Light, 0.01 com Dim Screen e `null` (brilho do sistema)
     * nos demais casos. As duas nunca ficam ligadas juntas.
     */
    val brilhoTelaDesejado: Float?
        get() = when {
            ringLight.ligado -> BRILHO_RING_LIGHT
            dim.ligado -> BRILHO_DIM
            else -> null
        }

    companion object {
        const val BRILHO_RING_LIGHT = 1.0f
        const val BRILHO_DIM = 0.01f
    }
}
