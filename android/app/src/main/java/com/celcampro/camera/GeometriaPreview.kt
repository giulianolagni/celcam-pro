package com.celcampro.camera

import com.celcampro.dominio.EstadoEspelho
import com.celcampro.dominio.Resolucao

/**
 * Geometria do preview local (pura/JVM).
 *
 * O Camera2 entrega ao `SurfaceTexture` um buffer já girado pela `SENSOR_ORIENTATION` em relação
 * à orientação natural do aparelho (e, na frontal, espelhado). Com a `Activity` travada em retrato
 * (`display.rotation` sempre `ROTATION_0`), esse "conteúdo em pé" é solidário à tela: só precisa de
 * ajuste de proporção (Fit/Fill) e de espelhamento. Este objeto cuida desse ajuste e da conversão
 * entre pixels da view e as coordenadas normalizadas do protocolo (`foco_ponto`/`evento_foco`:
 * imagem após `rotacao_graus` e espelho).
 *
 * Espelhar é sempre relativo a quem olha o aparelho: com o celular deitado (quadrante físico
 * 90/270), o eixo X da tela é o eixo vertical do mundo. Por isso os eixos do espelho dependem do
 * quadrante físico (ver [espelhoConteudo]); espelhar sempre no X da tela deixava o preview da
 * frontal (e o espelho do usuário) de ponta-cabeça com o aparelho na horizontal.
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
     * Espelhamento, nos eixos da view, aplicado ao conteúdo em pé **sem** o espelho nativo da
     * frontal (buffer girado por `SENSOR_ORIENTATION`), para quem segura o aparelho no
     * [quadranteFisico] (0/90/180/270 do `OrientationEventListener`) ver a mesma imagem do PC:
     * - aparelho deitado (90/270): o espelho do usuário troca de eixo (X da tela = vertical do mundo);
     * - frontal deitada: soma 180° (espelho nos dois eixos). O conteúdo da frontal é solidário a uma
     *   câmera que olha para o usuário, então girar o aparelho 90° gira a imagem 180° para quem olha.
     *
     * Em retrato (0/180) devolve o próprio [espelho].
     */
    fun espelhoConteudo(frontal: Boolean, espelho: EstadoEspelho, quadranteFisico: Int): EstadoEspelho {
        val deitado = MapeadorFoco.normalizarRotacao(quadranteFisico) % 180 == 90
        if (!deitado) return espelho
        val corrigir180 = frontal
        return EstadoEspelho(
            horizontal = espelho.vertical xor corrigir180,
            vertical = espelho.horizontal xor corrigir180,
        )
    }

    /**
     * Escalas (-1 = espelhar) da matriz do `TextureView`. O `SurfaceTexture` da frontal já chega
     * espelhado no eixo X da tela (espelho nativo do Camera2): ele é cancelado aqui e substituído
     * por [espelhoConteudo].
     */
    fun espelhoMatriz(frontal: Boolean, espelho: EstadoEspelho, quadranteFisico: Int): EstadoEspelho {
        val conteudo = espelhoConteudo(frontal, espelho, quadranteFisico)
        return EstadoEspelho(horizontal = conteudo.horizontal xor frontal, vertical = conteudo.vertical)
    }

    /**
     * Ponto da view -> coordenadas do protocolo (imagem após [rotacaoStream] e [espelho]).
     * `null` se o ponto cai fora da imagem (barras do Fit). [frontal] e [quadranteFisico] precisam
     * ser os mesmos usados na matriz do preview ([espelhoMatriz]).
     */
    fun viewParaProtocolo(
        px: Double,
        py: Double,
        area: Area,
        orientacaoSensor: Int,
        rotacaoStream: Int,
        espelho: EstadoEspelho,
        frontal: Boolean,
        quadranteFisico: Int,
    ): Pair<Double, Double>? {
        val u = (px - area.esquerda) / area.largura
        val v = (py - area.topo) / area.altura
        if (u !in 0.0..1.0 || v !in 0.0..1.0) return null
        // View -> conteúdo em pé sem espelho -> buffer do sensor -> imagem do stream.
        val ev = espelhoConteudo(frontal, espelho, quadranteFisico)
        val (cu, cv) = (if (ev.horizontal) 1.0 - u else u) to (if (ev.vertical) 1.0 - v else v)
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
        frontal: Boolean,
        quadranteFisico: Int,
    ): Pair<Double, Double> {
        val (bx, by) = MapeadorFoco.usuarioParaBuffer(x, y, rotacaoStream, espelho.horizontal, espelho.vertical)
        var (u, v) = MapeadorFoco.bufferParaUsuario(bx, by, orientacaoSensor, false, false)
        val ev = espelhoConteudo(frontal, espelho, quadranteFisico)
        if (ev.horizontal) u = 1.0 - u
        if (ev.vertical) v = 1.0 - v
        return (area.esquerda + u * area.largura) to (area.topo + v * area.altura)
    }
}
