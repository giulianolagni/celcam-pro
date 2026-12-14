package com.celcampro.dominio

import com.celcampro.camera.MapeadorFoco

/**
 * Orientação do aparelho (pura/JVM) para o metadado `rotacao_graus` do stream.
 *
 * O ângulo vem do `OrientationEventListener` (0..359, ou [ANGULO_DESCONHECIDO] com o aparelho
 * deitado). O quadrante físico (0/90/180/270) usa histerese para não oscilar perto de 45°; os
 * modos `Paisagem`/`Retrato` restringem o quadrante efetivo à família escolhida.
 */
object CalculadoraRotacao {

    /** Mesmo valor de `OrientationEventListener.ORIENTATION_UNKNOWN`. */
    const val ANGULO_DESCONHECIDO = -1

    /** O quadrante só muda quando o ângulo passa de 45° + margem em relação ao quadrante atual. */
    const val LIMITE_HISTERESE_GRAUS = 60

    /** Paisagem sem referência física anterior: `OrientationEventListener` 270 = tela em paisagem normal. */
    private const val PAISAGEM_PADRAO = 270
    private const val RETRATO_PADRAO = 0

    data class Resultado(val quadranteFisico: Int, val quadranteEfetivo: Int)

    /** Quadrante físico (0/90/180/270) com histerese; ângulo desconhecido mantém o anterior. */
    fun quadrante(angulo: Int, anterior: Int): Int {
        if (angulo < 0) return anterior
        val a = angulo % 360
        val distancia = distanciaCircular(a, anterior)
        if (distancia <= LIMITE_HISTERESE_GRAUS) return anterior
        return MapeadorFoco.normalizarRotacao(a)
    }

    /** Restringe o quadrante ao modo: `Automático` segue o aparelho; os demais fixam a família. */
    fun quadranteParaModo(modo: ModoOrientacao, fisico: Int, efetivoAnterior: Int): Int = when (modo) {
        ModoOrientacao.AUTOMATICO -> fisico
        ModoOrientacao.PAISAGEM -> when {
            fisico.ehPaisagem() -> fisico
            efetivoAnterior.ehPaisagem() -> efetivoAnterior
            else -> PAISAGEM_PADRAO
        }
        ModoOrientacao.RETRATO -> when {
            !fisico.ehPaisagem() -> fisico
            !efetivoAnterior.ehPaisagem() -> efetivoAnterior
            else -> RETRATO_PADRAO
        }
    }

    fun calcular(modo: ModoOrientacao, angulo: Int, fisicoAnterior: Int, efetivoAnterior: Int): Resultado {
        val fisico = quadrante(angulo, fisicoAnterior)
        return Resultado(fisico, quadranteParaModo(modo, fisico, efetivoAnterior))
    }

    /** `rotacao_graus` do stream: o buffer do sensor girado para ficar em pé com o aparelho no [quadranteEfetivo]. */
    fun rotacaoStream(perfil: PerfilCamera, quadranteEfetivo: Int): Int =
        MapeadorFoco.rotacaoParaExibicao(
            perfil.orientacaoSensor,
            quadranteEfetivo,
            perfil.posicao == PosicaoCamera.FRONTAL,
        )

    private fun Int.ehPaisagem() = this == 90 || this == 270

    private fun distanciaCircular(a: Int, b: Int): Int {
        val d = Math.floorMod(a - b, 360)
        return if (d > 180) 360 - d else d
    }
}
