package com.celcampro.camera

import com.celcampro.dominio.EstadoEspelho
import com.celcampro.dominio.Resolucao

/**
 * Geometria do preview local (pura/JVM).
 *
 * O Camera2 entrega ao `SurfaceTexture` um buffer já girado pela `SENSOR_ORIENTATION` em relação
 * à orientação natural do aparelho. Com a `Activity` travada em retrato, o conteúdo do
 * `TextureView` já aparece em pé e só precisa de ajuste de proporção (Fit/Fill) e do espelhamento
 * escolhido. Este objeto cuida desse ajuste e da conversão entre pixels da view e as coordenadas
 * normalizadas do protocolo (`foco_ponto`/`evento_foco`: imagem após `rotacao_graus` e espelho).
 */
object GeometriaPreview {

    /** Retângulo da imagem exibida, em pixels da view (pode ultrapassar a view no modo Fill). */
    data class Area(val esquerda: Double, val topo: Double, val largura: Double, val altura: Double) {
        val direita: Double get() = esquerda + largura
        val base: Double get() = topo + altura
    }

    /** Dimensões do conteúdo em pé: o buffer (orientação do sensor) trocado de eixo se o sensor é 90/270. */
    fun dimensoesConteudo(buffer: Resolucao, orientacaoSensor: Int): Pair<Int, Int> =
        if (MapeadorFoco.normalizarRotacao(orientacaoSensor) % 180 == 90) {
            buffer.altura to buffer.largura
        } else {
            buffer.largura to buffer.altura
        }

    /** Maior imagem que cabe (Fit) ou menor que cobre (Fill) a view, centralizada. */
    fun areaImagem(
        larguraView: Int,
        alturaView: Int,
        larguraConteudo: Int,
        alturaConteudo: Int,
        preencher: Boolean,
    ): Area {
        val ex = larguraView.toDouble() / larguraConteudo
        val ey = alturaView.toDouble() / alturaConteudo
        val escala = if (preencher) maxOf(ex, ey) else minOf(ex, ey)
        val l = larguraConteudo * escala
        val a = alturaConteudo * escala
        return Area((larguraView - l) / 2, (alturaView - a) / 2, l, a)
    }

    /**
     * Tamanho do buffer do preview: o do vídeo, limitado a 720p (mesma proporção). Para enquadrar
     * na tela do celular 720p basta, e um tamanho que só muda com a proporção evita refazer a
     * sessão compartilhada com o encoder a cada troca 720p/1080p/4K.
     */
    fun tamanhoBufferPreview(video: Resolucao): Resolucao {
        if (video.area <= Resolucao.P720.area) return video
        val altura = (Resolucao.P720.largura.toLong() * video.altura / video.largura).toInt() and 1.inv()
        return Resolucao(Resolucao.P720.largura, altura.coerceAtLeast(2))
    }

    /**
     * Ponto da view -> coordenadas do protocolo (imagem após [rotacaoStream] e [espelho]).
     * `null` se o ponto cai fora da imagem (barras do Fit).
     */
    fun viewParaProtocolo(
        px: Double,
        py: Double,
        area: Area,
        orientacaoSensor: Int,
        rotacaoStream: Int,
        espelho: EstadoEspelho,
    ): Pair<Double, Double>? {
        val u = (px - area.esquerda) / area.largura
        val v = (py - area.topo) / area.altura
        if (u !in 0.0..1.0 || v !in 0.0..1.0) return null
        // View -> conteúdo em pé sem espelho -> buffer do sensor -> imagem do stream.
        val (cu, cv) = (if (espelho.horizontal) 1.0 - u else u) to (if (espelho.vertical) 1.0 - v else v)
        val (bx, by) = MapeadorFoco.usuarioParaBuffer(cu, cv, orientacaoSensor, false, false)
        return MapeadorFoco.bufferParaUsuario(bx, by, rotacaoStream, espelho.horizontal, espelho.vertical)
    }

    /** Caminho inverso de [viewParaProtocolo]: ponto do protocolo -> pixels da view. */
    fun protocoloParaView(
        x: Double,
        y: Double,
        area: Area,
        orientacaoSensor: Int,
        rotacaoStream: Int,
        espelho: EstadoEspelho,
    ): Pair<Double, Double> {
        val (bx, by) = MapeadorFoco.usuarioParaBuffer(x, y, rotacaoStream, espelho.horizontal, espelho.vertical)
        var (u, v) = MapeadorFoco.bufferParaUsuario(bx, by, orientacaoSensor, false, false)
        if (espelho.horizontal) u = 1.0 - u
        if (espelho.vertical) v = 1.0 - v
        return (area.esquerda + u * area.largura) to (area.topo + v * area.altura)
    }
}
