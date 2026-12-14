package com.celcampro.camera

import com.celcampro.dominio.Retangulo
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class MapeadorFocoTest {

    // Sensor 4:3 (4000x3000) com stream 16:9 (1920x1080): área visível = faixa central
    // de 4000x2250 a partir de y = 375.
    private val base = GeometriaFoco(larguraArray = 4000, alturaArray = 3000, larguraStream = 1920, alturaStream = 1080)

    private fun centro(r: RegiaoMedicao) = (r.x + r.largura / 2.0) to (r.y + r.altura / 2.0)

    private fun assertCentro(esperadoX: Double, esperadoY: Double, r: RegiaoMedicao) {
        val (cx, cy) = centro(r)
        assertEquals("centro x", esperadoX, cx, 1.0)
        assertEquals("centro y", esperadoY, cy, 1.0)
    }

    @Test
    fun `area visivel recorta o centro do sensor 4x3 para a proporcao 16x9 do stream`() {
        assertEquals(Retangulo(0, 375, 4000, 2625), MapeadorFoco.areaVisivel(base))
        // Stream quadrado: corta as laterais.
        assertEquals(
            Retangulo(500, 0, 3500, 3000),
            MapeadorFoco.areaVisivel(base.copy(larguraStream = 1080, alturaStream = 1080)),
        )
    }

    @Test
    fun `rotacao 0 sem espelho mapeia direto`() {
        assertCentro(2000.0, 1500.0, MapeadorFoco.mapear(0.5, 0.5, base))
        assertCentro(1000.0, 2062.5, MapeadorFoco.mapear(0.25, 0.75, base))
    }

    @Test
    fun `rotacao 90 desfaz o giro horario`() {
        // Tela (0.25, 0.1) -> buffer (0.1, 0.75).
        assertCentro(400.0, 2062.5, MapeadorFoco.mapear(0.25, 0.1, base.copy(rotacaoGraus = 90)))
        // Canto superior direito da tela é o canto superior esquerdo do buffer.
        val r = MapeadorFoco.mapear(1.0, 0.0, base.copy(rotacaoGraus = 90))
        assertEquals(0, r.x)
        assertEquals(375, r.y)
    }

    @Test
    fun `rotacao 180 inverte os dois eixos`() {
        // Tela (0.2, 0.3) -> buffer (0.8, 0.7).
        assertCentro(3200.0, 1950.0, MapeadorFoco.mapear(0.2, 0.3, base.copy(rotacaoGraus = 180)))
    }

    @Test
    fun `rotacao 270 desfaz o giro anti-horario`() {
        // Tela (0.2, 0.3) -> buffer (0.7, 0.2).
        assertCentro(2800.0, 825.0, MapeadorFoco.mapear(0.2, 0.3, base.copy(rotacaoGraus = 270)))
        // Canto inferior esquerdo da tela é o canto superior esquerdo do buffer.
        val r = MapeadorFoco.mapear(0.0, 1.0, base.copy(rotacaoGraus = 270))
        assertEquals(0, r.x)
        assertEquals(375, r.y)
    }

    @Test
    fun `espelho horizontal e vertical sao desfeitos antes da rotacao`() {
        assertCentro(3200.0, 1500.0, MapeadorFoco.mapear(0.2, 0.5, base.copy(espelhoHorizontal = true)))
        assertCentro(2000.0, 2400.0, MapeadorFoco.mapear(0.5, 0.1, base.copy(espelhoVertical = true)))
    }

    @Test
    fun `espelho combinado com rotacao 90 e 270 como na selfie`() {
        // Tela (0.25, 0.1) espelhada -> (0.75, 0.1); rot 90 -> buffer (0.1, 0.25).
        assertCentro(400.0, 937.5, MapeadorFoco.mapear(0.25, 0.1, base.copy(rotacaoGraus = 90, espelhoHorizontal = true)))
        // Mesmo toque com rot 270 (frontal típica) -> buffer (0.9, 0.75).
        assertCentro(3600.0, 2062.5, MapeadorFoco.mapear(0.25, 0.1, base.copy(rotacaoGraus = 270, espelhoHorizontal = true)))
    }

    @Test
    fun `zoom por SCALER_CROP_REGION projeta o toque dentro da regiao recortada`() {
        val corte = MapeadorFoco.regiaoCorteParaZoom(4000, 3000, 2f)
        assertEquals(Retangulo(1000, 750, 3000, 2250), corte)
        val zoom = base.copy(regiaoCorte = corte)
        // Área visível: 2000x1125 a partir de (1000, 937).
        assertEquals(Retangulo(1000, 937, 3000, 2062), MapeadorFoco.areaVisivel(zoom))

        assertCentro(2000.0, 1499.5, MapeadorFoco.mapear(0.5, 0.5, zoom))
        val canto = MapeadorFoco.mapear(0.0, 0.0, zoom)
        assertEquals(1000, canto.x)
        assertEquals(937, canto.y)
        // A região acompanha o zoom: metade do lado sem zoom.
        val semZoom = MapeadorFoco.mapear(0.5, 0.5, base)
        assertEquals(225, semZoom.largura)
        assertEquals(113, MapeadorFoco.mapear(0.5, 0.5, zoom).largura)
    }

    @Test
    fun `zoom abaixo de 1x nao e possivel por recorte e usa o array inteiro`() {
        assertEquals(Retangulo(0, 0, 4000, 3000), MapeadorFoco.regiaoCorteParaZoom(4000, 3000, 0.6f))
    }

    @Test
    fun `entradas fora de 0 a 1 sao limitadas e a regiao fica dentro da area visivel`() {
        val r = MapeadorFoco.mapear(-0.5, 2.0, base)
        assertEquals(0, r.x)
        assertEquals(2625 - r.altura, r.y)
    }

    @Test
    fun `regiao sempre valida em todas as rotacoes espelhamentos e zoom`() {
        val pontos = listOf(0.0, 0.01, 0.37, 0.5, 0.99, 1.0)
        val cortes = listOf(
            Retangulo(0, 0, 4000, 3000),
            MapeadorFoco.regiaoCorteParaZoom(4000, 3000, 3.3f),
            Retangulo(10, 20, 900, 700),
        )
        for (rot in listOf(0, 90, 180, 270)) for (eh in listOf(false, true)) for (ev in listOf(false, true)) {
            for (corte in cortes) for (x in pontos) for (y in pontos) {
                val g = base.copy(rotacaoGraus = rot, espelhoHorizontal = eh, espelhoVertical = ev, regiaoCorte = corte)
                val area = MapeadorFoco.areaVisivel(g)
                val r = MapeadorFoco.mapear(x, y, g)
                val desc = "rot=$rot eh=$eh ev=$ev corte=$corte ($x,$y) -> $r"
                assertTrue(desc, r.largura > 0 && r.altura > 0)
                assertTrue(desc, r.x >= area.esquerda && r.x + r.largura <= area.direita)
                assertTrue(desc, r.y >= area.topo && r.y + r.altura <= area.base)
                assertTrue(desc, r.x >= 0 && r.y >= 0 && r.x + r.largura <= 4000 && r.y + r.altura <= 3000)
                assertEquals(MapeadorFoco.PESO_MAXIMO, r.peso)
            }
        }
    }

    @Test
    fun `ida e volta buffer tela buffer para todas as rotacoes e espelhamentos`() {
        // Transformação direta independente (buffer -> tela): gira no sentido horário e espelha.
        fun bufferParaTela(bx: Double, by: Double, rot: Int, eh: Boolean, ev: Boolean): Pair<Double, Double> {
            var (u, v) = when (rot) {
                0 -> bx to by
                90 -> 1 - by to bx
                180 -> 1 - bx to 1 - by
                else -> by to 1 - bx
            }
            if (eh) u = 1 - u
            if (ev) v = 1 - v
            return u to v
        }
        val grade = (0..10).map { it / 10.0 }
        for (rot in listOf(0, 90, 180, 270)) for (eh in listOf(false, true)) for (ev in listOf(false, true)) {
            for (bx in grade) for (by in grade) {
                val (u, v) = bufferParaTela(bx, by, rot, eh, ev)
                val (rx, ry) = MapeadorFoco.usuarioParaBuffer(u, v, rot, eh, ev)
                assertEquals("rot=$rot eh=$eh ev=$ev bx", bx, rx, 1e-9)
                assertEquals("rot=$rot eh=$eh ev=$ev by", by, ry, 1e-9)
            }
        }
    }

    @Test
    fun `rotacao para exibicao considera SENSOR_ORIENTATION e lado da camera`() {
        // Fórmula da amostra de CaptureRequest.JPEG_ORIENTATION (rotação do OrientationEventListener).
        // Traseira com sensor 90: soma a rotação do aparelho.
        assertEquals(90, MapeadorFoco.rotacaoParaExibicao(90, 0, frontal = false))
        assertEquals(180, MapeadorFoco.rotacaoParaExibicao(90, 90, frontal = false))
        assertEquals(270, MapeadorFoco.rotacaoParaExibicao(90, 180, frontal = false))
        assertEquals(0, MapeadorFoco.rotacaoParaExibicao(90, 270, frontal = false))
        // Frontal com sensor 270: subtrai a rotação do aparelho.
        assertEquals(270, MapeadorFoco.rotacaoParaExibicao(270, 0, frontal = true))
        assertEquals(180, MapeadorFoco.rotacaoParaExibicao(270, 90, frontal = true))
        assertEquals(90, MapeadorFoco.rotacaoParaExibicao(270, 180, frontal = true))
        assertEquals(0, MapeadorFoco.rotacaoParaExibicao(270, 270, frontal = true))
    }

    @Test
    fun `normalizar rotacao arredonda para multiplos de 90`() {
        assertEquals(270, MapeadorFoco.normalizarRotacao(-90))
        assertEquals(0, MapeadorFoco.normalizarRotacao(359))
        assertEquals(0, MapeadorFoco.normalizarRotacao(44))
        assertEquals(90, MapeadorFoco.normalizarRotacao(46))
        assertEquals(90, MapeadorFoco.normalizarRotacao(450))
    }
}
