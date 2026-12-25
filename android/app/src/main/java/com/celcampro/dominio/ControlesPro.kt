package com.celcampro.dominio

import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.ln

/*
 * Controles Pro da câmera: balanço de branco (AWB lock + Kelvin manual) e exposição manual
 * (AE lock + ISO/obturador). Modelos e regras puros (JVM); o `MotorCamera2` só traduz estes
 * valores para `CaptureRequest`. Contrato em `protocolo/PROTOCOLO.md` (`balanco_branco`,
 * `exposicao_manual`, `config_balanco_branco`, `config_exposicao_manual`).
 */

/** `balanco_branco.modo`: AWB automático, AWB travado (`CONTROL_AWB_LOCK`) ou temperatura manual. */
enum class ModoBalancoBranco(val valor: String) {
    AUTO("auto"),
    TRAVADO("travado"),
    MANUAL("manual");

    companion object {
        fun deValor(valor: String): ModoBalancoBranco? = entries.firstOrNull { it.valor == valor }
    }
}

/** `exposicao_manual.modo`: AE automático (com ou sem lock) ou ISO/obturador manuais. */
enum class ModoExposicaoManual(val valor: String) {
    AUTO("auto"),
    MANUAL("manual");

    companion object {
        fun deValor(valor: String): ModoExposicaoManual? = entries.firstOrNull { it.valor == valor }
    }
}

/**
 * Balanço de branco (`estado_sync.balanco_branco`). [kelvin] é a temperatura manual escolhida
 * (só tem efeito em [ModoBalancoBranco.MANUAL]); sem [suportadoManual] a faixa vem zerada.
 */
data class EstadoBalancoBranco(
    val modo: ModoBalancoBranco = ModoBalancoBranco.AUTO,
    val kelvin: Int = 0,
    val minKelvin: Int = 0,
    val maxKelvin: Int = 0,
    val suportadoManual: Boolean = false,
) {
    companion object {
        /** Estado inicial (modo auto) de uma câmera, com a faixa Kelvin padrão se o manual é suportado. */
        fun paraCamera(suportadoManual: Boolean, kelvin: Int = ConversorKelvin.KELVIN_PADRAO): EstadoBalancoBranco =
            if (suportadoManual) {
                EstadoBalancoBranco(
                    kelvin = kelvin.coerceIn(ConversorKelvin.KELVIN_MIN, ConversorKelvin.KELVIN_MAX),
                    minKelvin = ConversorKelvin.KELVIN_MIN,
                    maxKelvin = ConversorKelvin.KELVIN_MAX,
                    suportadoManual = true,
                )
            } else {
                EstadoBalancoBranco()
            }
    }
}

/**
 * Exposição manual (`estado_sync.exposicao_manual`). [aeTravado] (`CONTROL_AE_LOCK`) só vale no
 * modo auto; [iso] e [obturadorNs] só têm efeito em [ModoExposicaoManual.MANUAL]. Sem
 * [suportadoManual] (câmera sem `MANUAL_SENSOR`) as faixas vêm zeradas.
 */
data class EstadoExposicaoManual(
    val aeTravado: Boolean = false,
    val modo: ModoExposicaoManual = ModoExposicaoManual.AUTO,
    val iso: Int = 0,
    val minIso: Int = 0,
    val maxIso: Int = 0,
    val obturadorNs: Long = 0,
    val minObturadorNs: Long = 0,
    val maxObturadorNs: Long = 0,
    val suportadoManual: Boolean = false,
) {
    /** Rótulo do obturador para a UI ("1/60s"). */
    val rotuloObturador: String get() = ExposicaoManualCamera.formatarObturador(obturadorNs)
}

/** `processamento.estabilizacao`: desligada, óptica (OIS) ou eletrônica (EIS). */
enum class ModoEstabilizacao(val valor: String) {
    DESLIGADA("desligada"),
    OIS("ois"),
    EIS("eis");

    companion object {
        fun deValor(valor: String): ModoEstabilizacao? = entries.firstOrNull { it.valor == valor }
    }
}

/** `processamento.reducao_ruido`: desligada, rápida ou alta qualidade. */
enum class ModoReducaoRuido(val valor: String) {
    DESLIGADA("desligada"),
    RAPIDA("rapida"),
    ALTA("alta");

    companion object {
        fun deValor(valor: String): ModoReducaoRuido? = entries.firstOrNull { it.valor == valor }
    }
}

/** Processamento de imagem (`estado_sync.processamento`) da câmera ativa. */
data class EstadoProcessamento(
    val estabilizacao: ModoEstabilizacao = ModoEstabilizacao.DESLIGADA,
    val modosEstabilizacao: List<ModoEstabilizacao> = listOf(ModoEstabilizacao.DESLIGADA),
    val reducaoRuido: ModoReducaoRuido = ModoReducaoRuido.DESLIGADA,
    val modosReducaoRuido: List<ModoReducaoRuido> = listOf(ModoReducaoRuido.DESLIGADA),
    val hdr: Boolean = false,
    val hdrSuportado: Boolean = false,
) {
    companion object {
        /**
         * Capacidades de [perfil] com as escolhas de [base] preservadas quando suportadas; sem
         * [base] (troca de câmera) vale o padrão: estabilização desligada, redução de ruído
         * rápida (se houver) e HDR desligado.
         */
        fun paraCamera(perfil: PerfilCamera, base: EstadoProcessamento? = null): EstadoProcessamento {
            val ruidoPadrao = if (ModoReducaoRuido.RAPIDA in perfil.modosReducaoRuido) {
                ModoReducaoRuido.RAPIDA
            } else {
                ModoReducaoRuido.DESLIGADA
            }
            return EstadoProcessamento(
                estabilizacao = base?.estabilizacao?.takeIf { it in perfil.modosEstabilizacao }
                    ?: ModoEstabilizacao.DESLIGADA,
                modosEstabilizacao = perfil.modosEstabilizacao,
                reducaoRuido = base?.reducaoRuido?.takeIf { it in perfil.modosReducaoRuido } ?: ruidoPadrao,
                modosReducaoRuido = perfil.modosReducaoRuido,
                hdr = perfil.suportaHdr && base?.hdr == true,
                hdrSuportado = perfil.suportaHdr,
            )
        }
    }
}

/** Regras puras do foco manual por distância (`LENS_FOCUS_DISTANCE`, em dioptrias). */
object FocoManualCamera {
    /**
     * Rótulo da distância: "∞", "1.5 m" ou "25 cm". Empates arredondam para o par, como no
     * `formatar_distancia_foco` do Desktop.
     */
    fun formatarDistancia(dioptrias: Double): String {
        if (dioptrias <= 0.01) return "∞"
        val metros = 1.0 / dioptrias
        return if (metros >= 1.0) {
            "${java.math.BigDecimal(metros).setScale(1, java.math.RoundingMode.HALF_EVEN).toPlainString()} m"
        } else {
            "${Math.rint(100.0 / dioptrias).toInt()} cm"
        }
    }

    /**
     * Estado do foco com a faixa da lente de [perfil]. Com [manterModo] (mesma câmera) preserva o
     * modo e a distância de [base]; senão volta ao AF contínuo com distância no infinito.
     */
    fun paraCamera(perfil: PerfilCamera, base: EstadoFoco?, manterModo: Boolean): EstadoFoco {
        val suportado = perfil.suportaFocoManual && perfil.maxDioptriasFoco > 0.0
        val maximo = if (suportado) perfil.maxDioptriasFoco else 0.0
        val anterior = base?.takeIf { manterModo } ?: EstadoFoco()
        val modo = if (anterior.modo == ModoFoco.MANUAL && !suportado) ModoFoco.CONTINUO else anterior.modo
        return anterior.copy(
            modo = modo,
            distanciaDioptrias = anterior.distanciaDioptrias.coerceIn(0.0, maximo),
            maxDioptrias = maximo,
            suportadoManual = suportado,
        )
    }
}

/** Ganhos por canal do Bayer RGGB (espelha `android.hardware.camera2.params.RggbChannelVector`). */
data class GanhosRggb(val vermelho: Float, val verdePar: Float, val verdeImpar: Float, val azul: Float)

/**
 * Conversão pura de temperatura de cor (Kelvin) em ganhos RGGB para o balanço de branco manual
 * (`CONTROL_AWB_MODE_OFF` + `COLOR_CORRECTION_MODE_TRANSFORM_MATRIX`).
 *
 * Modelo: cor do corpo negro (aproximação de Tanner Helland) da luz de [kelvin]; os ganhos que a
 * neutralizam são relativos à luz do dia (6500 K) e aplicados sobre ganhos-base típicos de sensor
 * ([BASE_VERMELHO]/[BASE_AZUL], verde = 1). O resultado é normalizado para o menor ganho valer 1.0
 * (nenhum ganho abaixo de 1, exigido por vários HALs). É uma calibração genérica, sem profile do
 * sensor: o Kelvin é uma referência de ajuste fino, não uma medida colorimétrica.
 */
object ConversorKelvin {
    const val KELVIN_MIN = 2500
    const val KELVIN_MAX = 10000
    const val KELVIN_PADRAO = 5000
    private const val KELVIN_REFERENCIA = 6500
    private const val BASE_VERMELHO = 2.0
    private const val BASE_AZUL = 1.6

    /** Ganhos RGGB para [kelvin] (limitado a [KELVIN_MIN]..[KELVIN_MAX]). Verdes sempre iguais. */
    fun paraGanhos(kelvin: Int): GanhosRggb {
        val k = kelvin.coerceIn(KELVIN_MIN, KELVIN_MAX)
        val (r, g, b) = corCorpoNegro(k)
        val (rRef, gRef, bRef) = corCorpoNegro(KELVIN_REFERENCIA)
        val relVermelho = (g / r) / (gRef / rRef)
        val relAzul = (g / b) / (gRef / bRef)
        val ganhoR = BASE_VERMELHO * relVermelho
        val ganhoG = 1.0
        val ganhoB = BASE_AZUL * relAzul
        val menor = min(ganhoR, min(ganhoG, ganhoB))
        val verde = (ganhoG / menor).toFloat()
        return GanhosRggb((ganhoR / menor).toFloat(), verde, verde, (ganhoB / menor).toFloat())
    }

    /** RGB (0..255) aproximado da luz de um corpo negro a [k] Kelvin (válido para 1000..40000 K). */
    private fun corCorpoNegro(k: Int): Triple<Double, Double, Double> {
        val t = k / 100.0
        val r = if (t <= 66) 255.0 else 329.698727446 * (t - 60).pow(-0.1332047592)
        val g = if (t <= 66) 99.4708025861 * ln(t) - 161.1195681661 else 288.1221695283 * (t - 60).pow(-0.0755148492)
        val b = when {
            t >= 66 -> 255.0
            t <= 19 -> 0.0
            else -> 138.5177312231 * ln(t - 10) - 305.0447927307
        }
        return Triple(limitar(r), limitar(g), limitar(b))
    }

    private fun limitar(v: Double) = max(1.0, min(255.0, v))
}

/** Regras puras da exposição manual (limites por FPS, passos de obturador e rótulos). */
object ExposicaoManualCamera {
    const val ISO_PADRAO = 400
    const val OBTURADOR_PADRAO_NS = 16_666_667L // 1/60 s

    /** Obturadores "de fotografia" oferecidos nos sliders, do mais rápido ao mais lento (ns). */
    val OBTURADORES_PADRAO_NS: List<Long> = listOf(
        8000, 4000, 2000, 1000, 500, 250, 125, 100, 60, 50, 30, 25, 15, 10, 8, 4, 2, 1,
    ).map { 1_000_000_000L / it }

    /** Duração de um quadro ([fps] > 0) em ns: o teto do obturador para não derrubar o FPS. */
    fun duracaoQuadroNs(fps: Int): Long = 1_000_000_000L / fps.coerceAtLeast(1)

    /**
     * Passos de obturador entre [minimoNs] e [maximoNs]: os valores padrão dentro da faixa e,
     * se nenhum couber, os próprios limites. Do obturador mais rápido ao mais lento (ns
     * crescente) e sem repetições.
     */
    fun passosObturador(minimoNs: Long, maximoNs: Long): List<Long> {
        if (maximoNs <= 0 || maximoNs < minimoNs) return emptyList()
        val dentro = OBTURADORES_PADRAO_NS.filter { it in minimoNs..maximoNs }
        return if (dentro.isNotEmpty()) dentro else listOf(minimoNs, maximoNs).distinct()
    }

    /** Índice, em [passos], do obturador mais próximo de [obturadorNs] (escala logarítmica). */
    fun indiceMaisProximo(passos: List<Long>, obturadorNs: Long): Int {
        if (passos.isEmpty()) return 0
        val alvo = ln(obturadorNs.coerceAtLeast(1).toDouble())
        return passos.indices.minBy { kotlin.math.abs(ln(passos[it].toDouble()) - alvo) }
    }

    /**
     * Rótulo do obturador como fração: "1/60s" para tempos até 1/2 s, "0.8s" / "2s" acima disso.
     * O denominador é arredondado (16 666 667 ns = "1/60s").
     */
    fun formatarObturador(ns: Long): String {
        if (ns <= 0) return "—"
        val segundos = ns / 1_000_000_000.0
        if (segundos > 0.5 + 1e-6) {
            val texto = if (segundos >= 1 && segundos == Math.rint(segundos)) {
                segundos.roundToInt().toString()
            } else {
                String.format(java.util.Locale.ROOT, "%.1f", segundos)
            }
            return "${texto}s"
        }
        return "1/${(1.0 / segundos).roundToInt()}s"
    }

    /** Rótulo do ISO ("ISO 400"). */
    fun formatarIso(iso: Int): String = "ISO $iso"

    /**
     * Estado (modo auto) de [perfil] com [fps] corrente: ranges do sensor, o obturador máximo
     * limitado à duração do quadro, e os valores de [base] (se houver) ajustados à faixa.
     * Sem `MANUAL_SENSOR` só o AE lock é preservado.
     */
    fun paraCamera(
        perfil: PerfilCamera,
        fps: Int,
        base: EstadoExposicaoManual?,
    ): EstadoExposicaoManual {
        // O AE lock não depende do MANUAL_SENSOR: sobrevive mesmo sem ISO/obturador manuais.
        if (!perfil.suportaExposicaoManual) return EstadoExposicaoManual(aeTravado = base?.aeTravado ?: false)
        val maximoNs = min(perfil.maxObturadorNs, duracaoQuadroNs(fps)).coerceAtLeast(perfil.minObturadorNs)
        val isoBase = base?.iso?.takeIf { it > 0 } ?: ISO_PADRAO
        val obturadorBase = base?.obturadorNs?.takeIf { it > 0 } ?: OBTURADOR_PADRAO_NS
        return EstadoExposicaoManual(
            aeTravado = base?.aeTravado ?: false,
            modo = base?.modo ?: ModoExposicaoManual.AUTO,
            iso = isoBase.coerceIn(perfil.minIso, perfil.maxIso),
            minIso = perfil.minIso,
            maxIso = perfil.maxIso,
            obturadorNs = obturadorBase.coerceIn(perfil.minObturadorNs, maximoNs),
            minObturadorNs = perfil.minObturadorNs,
            maxObturadorNs = maximoNs,
            suportadoManual = true,
        )
    }
}
