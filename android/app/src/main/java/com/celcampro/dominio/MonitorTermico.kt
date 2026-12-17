package com.celcampro.dominio

/** Nível de alerta térmico (`dispositivo.alerta_termico`). */
enum class AlertaTermico(val valor: String) {
    NORMAL("normal"),
    QUENTE("quente"),
    CRITICO("critico");

    companion object {
        fun deValor(valor: String): AlertaTermico? = entries.firstOrNull { it.valor == valor }
    }
}

/** Resultado de [MonitorTermico.avaliar]: o alerta e, se houver mudança, o vídeo a aplicar. */
data class ResultadoTermico(val alerta: AlertaTermico, val novoVideo: ParametrosVideo? = null)

/**
 * Monitor térmico puro (sem Android) com histerese.
 *
 * - `quente` a partir de [LIMITE_QUENTE]; `critico` a partir de [LIMITE_CRITICO];
 * - volta a `normal` só abaixo de [LIMITE_NORMAL]; entre [LIMITE_NORMAL] e [LIMITE_QUENTE] mantém o nível;
 *   `critico` desce para `quente` abaixo de [LIMITE_SAIDA_CRITICO].
 * - Proteção (quando ativa): ao entrar em `critico` reduz FPS (para [FPS_PROTECAO] ou o menor
 *   suportado) e a resolução em um degrau; restaura o vídeo original ao chegar a `normal` ou
 *   quando a proteção é desligada. Se o usuário mudou o vídeo durante a redução, não restaura.
 */
class MonitorTermico {
    var alerta: AlertaTermico = AlertaTermico.NORMAL
        private set

    private var original: ParametrosVideo? = null
    private var reduzido: ParametrosVideo? = null

    val protegendo: Boolean get() = original != null

    fun avaliar(
        temperaturaC: Double,
        protecaoAtiva: Boolean,
        videoAtual: ParametrosVideo,
        resolucoes: List<Resolucao>,
        fpsSuportados: List<Int>,
    ): ResultadoTermico {
        alerta = proximoAlerta(alerta, temperaturaC)
        var novo: ParametrosVideo? = null
        val orig = original
        if (orig != null) {
            val restaurar = !protecaoAtiva || alerta == AlertaTermico.NORMAL
            if (restaurar) {
                if (videoAtual == reduzido) novo = orig
                original = null
                reduzido = null
            }
        } else if (protecaoAtiva && alerta == AlertaTermico.CRITICO) {
            val r = reduzir(videoAtual, resolucoes, fpsSuportados)
            original = videoAtual
            reduzido = r
            if (r != videoAtual) novo = r
        }
        return ResultadoTermico(alerta, novo)
    }

    companion object {
        const val LIMITE_QUENTE = 42.0
        const val LIMITE_CRITICO = 45.0
        const val LIMITE_NORMAL = 40.0
        const val LIMITE_SAIDA_CRITICO = 43.0
        const val FPS_PROTECAO = 15

        fun proximoAlerta(atual: AlertaTermico, t: Double): AlertaTermico = when {
            t.isNaN() -> atual
            t >= LIMITE_CRITICO -> AlertaTermico.CRITICO
            atual == AlertaTermico.CRITICO -> when {
                t < LIMITE_NORMAL -> AlertaTermico.NORMAL
                t < LIMITE_SAIDA_CRITICO -> AlertaTermico.QUENTE
                else -> AlertaTermico.CRITICO
            }
            t >= LIMITE_QUENTE -> AlertaTermico.QUENTE
            atual == AlertaTermico.QUENTE && t >= LIMITE_NORMAL -> AlertaTermico.QUENTE
            else -> AlertaTermico.NORMAL
        }

        /** FPS para [FPS_PROTECAO] (ou o menor suportado) e resolução um degrau abaixo, se existir. */
        fun reduzir(video: ParametrosVideo, resolucoes: List<Resolucao>, fpsSuportados: List<Int>): ParametrosVideo {
            val fps = when {
                fpsSuportados.isEmpty() -> minOf(video.fps, FPS_PROTECAO)
                FPS_PROTECAO in fpsSuportados -> FPS_PROTECAO
                else -> fpsSuportados.min()
            }.coerceAtMost(video.fps)
            val menor = resolucoes.filter { it.area < video.resolucao.area }.maxByOrNull { it.area }
            return video.copy(
                largura = menor?.largura ?: video.largura,
                altura = menor?.altura ?: video.altura,
                fps = fps,
            )
        }
    }
}
