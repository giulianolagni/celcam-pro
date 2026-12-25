package com.celcampro.dominio

/**
 * Mantém o histórico de quadrantes e devolve o `rotacao_graus` do stream (puro/JVM).
 *
 * Vive no serviço de câmera, e não na tela: com o app em segundo plano ou a tela apagada o PC
 * ainda pode mudar a orientação ou a lente, e o aparelho ainda pode girar. Não é thread-safe.
 */
class ControladorRotacao {
    private var quadranteFisico = 0
    private var quadranteEfetivo = 0

    /** [angulo] do `OrientationEventListener` (ou [CalculadoraRotacao.ANGULO_DESCONHECIDO]). */
    fun atualizar(modo: ModoOrientacao, perfil: PerfilCamera, angulo: Int): Int {
        val r = CalculadoraRotacao.calcular(modo, angulo, quadranteFisico, quadranteEfetivo)
        quadranteFisico = r.quadranteFisico
        quadranteEfetivo = r.quadranteEfetivo
        return CalculadoraRotacao.rotacaoStream(perfil, r.quadranteEfetivo)
    }
}
