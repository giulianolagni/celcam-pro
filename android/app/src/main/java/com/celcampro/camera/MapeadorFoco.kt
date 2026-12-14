package com.celcampro.camera

import com.celcampro.dominio.Retangulo
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Região de medição (AF/AE) em coordenadas do array ativo do sensor, pronta para virar
 * `android.hardware.camera2.params.MeteringRectangle(x, y, largura, altura, peso)`.
 */
data class RegiaoMedicao(val x: Int, val y: Int, val largura: Int, val altura: Int, val peso: Int) {
    val centroX: Int get() = x + largura / 2
    val centroY: Int get() = y + altura / 2
}

/**
 * Geometria da captura usada para converter um ponto da tela em região do sensor.
 *
 * @property larguraArray / [alturaArray] tamanho de `SENSOR_INFO_ACTIVE_ARRAY_SIZE`. As regiões
 *   3A usam o sistema do array ativo com (0,0) no canto superior esquerdo dele.
 * @property regiaoCorte `SCALER_CROP_REGION` efetiva nesse sistema. Com zoom por recorte
 *   (API < 30) é o retângulo do zoom; com `CONTROL_ZOOM_RATIO` (API 30+) as regiões 3A já são
 *   relativas ao campo de visão pós-zoom, então use o array inteiro (padrão).
 * @property larguraStream / [alturaStream] tamanho do buffer de saída (na orientação do sensor,
 *   ex.: 1920x1080). O Camera2 recorta o centro da [regiaoCorte] para essa proporção.
 * @property rotacaoGraus rotação horária aplicada ao buffer para exibi-lo em pé
 *   (`rotacao_graus` do stream; ver [MapeadorFoco.rotacaoParaExibicao]).
 * @property espelhoHorizontal / [espelhoVertical] espelhamento aplicado na exibição, depois da rotação.
 * @property fracaoTamanho lado da região como fração do menor lado da área visível.
 */
data class GeometriaFoco(
    val larguraArray: Int,
    val alturaArray: Int,
    val larguraStream: Int,
    val alturaStream: Int,
    val rotacaoGraus: Int = 0,
    val espelhoHorizontal: Boolean = false,
    val espelhoVertical: Boolean = false,
    val regiaoCorte: Retangulo = Retangulo.deTamanho(larguraArray, alturaArray),
    val fracaoTamanho: Double = 0.1,
)

/**
 * Converte toque (celular) ou clique (PC) normalizado em região de medição do sensor.
 *
 * Referencial de entrada (igual ao `foco_ponto` do protocolo): imagem como o usuário a vê, já
 * rotacionada por `rotacao_graus` e espelhada, com (0,0) no canto superior esquerdo e (1,1) no
 * inferior direito. O caminho inverso é: desfaz o espelhamento -> desfaz a rotação (volta ao
 * buffer, que está na orientação do sensor) -> projeta na área visível do sensor (centro da
 * região de corte com a proporção do stream) -> monta o retângulo, limitado a essa área.
 *
 * Puro (sem Android): testável na JVM.
 */
object MapeadorFoco {

    /** Peso máximo de `MeteringRectangle` (`METERING_WEIGHT_MAX`). */
    const val PESO_MAXIMO = 1000

    fun mapear(x: Double, y: Double, g: GeometriaFoco): RegiaoMedicao {
        require(g.larguraArray > 0 && g.alturaArray > 0) { "Array ativo inválido" }
        require(g.larguraStream > 0 && g.alturaStream > 0) { "Tamanho do stream inválido" }
        val (bx, by) = usuarioParaBuffer(x, y, g.rotacaoGraus, g.espelhoHorizontal, g.espelhoVertical)
        val area = areaVisivel(g)
        val sx = area.esquerda + bx * area.largura
        val sy = area.topo + by * area.altura

        val lado = (min(area.largura, area.altura) * g.fracaoTamanho.coerceIn(0.01, 1.0))
            .roundToInt().coerceIn(1, min(area.largura, area.altura))
        val esquerda = (sx - lado / 2.0).roundToInt().coerceIn(area.esquerda, area.direita - lado)
        val topo = (sy - lado / 2.0).roundToInt().coerceIn(area.topo, area.base - lado)
        return RegiaoMedicao(esquerda, topo, lado, lado, PESO_MAXIMO)
    }

    /**
     * Converte o ponto do usuário para coordenadas normalizadas do buffer (orientação do sensor).
     * Entradas fora de 0..1 são limitadas.
     */
    fun usuarioParaBuffer(
        x: Double,
        y: Double,
        rotacaoGraus: Int,
        espelhoHorizontal: Boolean,
        espelhoVertical: Boolean,
    ): Pair<Double, Double> {
        var u = x.coerceIn(0.0, 1.0)
        var v = y.coerceIn(0.0, 1.0)
        // 1) O espelhamento é aplicado por último na exibição: desfaz primeiro.
        if (espelhoHorizontal) u = 1.0 - u
        if (espelhoVertical) v = 1.0 - v
        // 2) Desfaz a rotação horária R (buffer -> tela):
        //    90:  tela = (1 - by, bx)   => bx = v,     by = 1 - u
        //    180: tela = (1 - bx, 1 - by)
        //    270: tela = (by, 1 - bx)   => bx = 1 - v, by = u
        return when (normalizarRotacao(rotacaoGraus)) {
            0 -> u to v
            90 -> v to 1.0 - u
            180 -> 1.0 - u to 1.0 - v
            else -> 1.0 - v to u
        }
    }

    /**
     * Caminho inverso de [usuarioParaBuffer]: ponto normalizado do buffer (orientação do sensor)
     * para a imagem como o usuário a vê (rotacionada por [rotacaoGraus] e depois espelhada).
     */
    fun bufferParaUsuario(
        bx: Double,
        by: Double,
        rotacaoGraus: Int,
        espelhoHorizontal: Boolean,
        espelhoVertical: Boolean,
    ): Pair<Double, Double> {
        val x = bx.coerceIn(0.0, 1.0)
        val y = by.coerceIn(0.0, 1.0)
        var (u, v) = when (normalizarRotacao(rotacaoGraus)) {
            0 -> x to y
            90 -> 1.0 - y to x
            180 -> 1.0 - x to 1.0 - y
            else -> y to 1.0 - x
        }
        if (espelhoHorizontal) u = 1.0 - u
        if (espelhoVertical) v = 1.0 - v
        return u to v
    }

    /**
     * Área do sensor que aparece no stream: centro da [GeometriaFoco.regiaoCorte] recortado para
     * a proporção do stream (regra do Camera2 para saídas com proporção diferente do corte).
     */
    fun areaVisivel(g: GeometriaFoco): Retangulo {
        val corte = limitarAoArray(g.regiaoCorte, g.larguraArray, g.alturaArray)
        val proporcaoStream = g.larguraStream.toDouble() / g.alturaStream
        val proporcaoCorte = corte.largura.toDouble() / corte.altura
        return if (proporcaoStream >= proporcaoCorte) {
            val altura = (corte.largura / proporcaoStream).roundToInt().coerceIn(1, corte.altura)
            val topo = corte.topo + (corte.altura - altura) / 2
            Retangulo(corte.esquerda, topo, corte.direita, topo + altura)
        } else {
            val largura = (corte.altura * proporcaoStream).roundToInt().coerceIn(1, corte.largura)
            val esquerda = corte.esquerda + (corte.largura - largura) / 2
            Retangulo(esquerda, corte.topo, esquerda + largura, corte.base)
        }
    }

    /**
     * `SCALER_CROP_REGION` para zoom por recorte (API < 30): retângulo central de tamanho
     * `array / zoom`. Zoom abaixo de 1 não é possível por recorte e vira 1.
     */
    fun regiaoCorteParaZoom(larguraArray: Int, alturaArray: Int, zoom: Float): Retangulo {
        val z = zoom.coerceAtLeast(1f).toDouble()
        val largura = (larguraArray / z).roundToInt().coerceIn(1, larguraArray)
        val altura = (alturaArray / z).roundToInt().coerceIn(1, alturaArray)
        val esquerda = (larguraArray - largura) / 2
        val topo = (alturaArray - altura) / 2
        return Retangulo(esquerda, topo, esquerda + largura, topo + altura)
    }

    /**
     * Rotação horária que deixa o buffer em pé, a partir de `SENSOR_ORIENTATION` e da rotação
     * física do aparelho (0/90/180/270, sentido horário, como no `OrientationEventListener`).
     * Traseira: `(sensor + aparelho)`; frontal: `(sensor - aparelho)` — mesma fórmula da amostra
     * de `CaptureRequest.JPEG_ORIENTATION` (que inverte o sinal do aparelho na frontal).
     */
    fun rotacaoParaExibicao(orientacaoSensor: Int, rotacaoAparelho: Int, frontal: Boolean): Int {
        val sensor = normalizarRotacao(orientacaoSensor)
        val aparelho = normalizarRotacao(rotacaoAparelho)
        return if (frontal) (sensor - aparelho + 360) % 360 else (sensor + aparelho) % 360
    }

    /** Arredonda qualquer ângulo para o múltiplo de 90 mais próximo em 0..270. */
    fun normalizarRotacao(graus: Int): Int {
        val positivo = ((graus % 360) + 360) % 360
        return ((positivo + 45) / 90 % 4) * 90
    }

    private fun limitarAoArray(r: Retangulo, largura: Int, altura: Int): Retangulo {
        val esquerda = r.esquerda.coerceIn(0, largura - 1)
        val topo = r.topo.coerceIn(0, altura - 1)
        return Retangulo(
            esquerda,
            topo,
            r.direita.coerceIn(esquerda + 1, largura),
            r.base.coerceIn(topo + 1, altura),
        )
    }
}
