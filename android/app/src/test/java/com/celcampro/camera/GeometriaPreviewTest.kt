package com.celcampro.camera

import com.celcampro.dominio.EstadoEspelho
import com.celcampro.dominio.Resolucao
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class GeometriaPreviewTest {

    private val rotacoes = listOf(0, 90, 180, 270)
    private val espelhos = listOf(
        EstadoEspelho(false, false),
        EstadoEspelho(true, false),
        EstadoEspelho(false, true),
        EstadoEspelho(true, true),
    )

    @Test
    fun `bufferParaUsuario e o inverso exato de usuarioParaBuffer em todas as rotacoes e espelhos`() {
        val pontos = listOf(0.0 to 0.0, 0.25 to 0.75, 0.5 to 0.5, 1.0 to 0.3, 0.9 to 1.0)
        for (rot in rotacoes) for (e in espelhos) for ((x, y) in pontos) {
            val (bx, by) = MapeadorFoco.usuarioParaBuffer(x, y, rot, e.horizontal, e.vertical)
            val (u, v) = MapeadorFoco.bufferParaUsuario(bx, by, rot, e.horizontal, e.vertical)
            assertEquals("x rot=$rot esp=$e", x, u, 1e-9)
            assertEquals("y rot=$rot esp=$e", y, v, 1e-9)
        }
    }

    @Test
    fun `bufferParaUsuario gira o buffer no sentido horario`() {
        // Rotação 90: a borda esquerda do buffer vai para o topo da imagem em pé.
        val (u, v) = MapeadorFoco.bufferParaUsuario(0.0, 0.5, 90, false, false)
        assertEquals(0.5, u, 1e-9)
        assertEquals(0.0, v, 1e-9)
    }

    @Test
    fun `dimensoes do conteudo trocam de eixo com sensor 90 ou 270`() {
        assertEquals(1080 to 1920, GeometriaPreview.dimensoesConteudo(Resolucao.P1080, 90))
        assertEquals(1080 to 1920, GeometriaPreview.dimensoesConteudo(Resolucao.P1080, 270))
        assertEquals(1920 to 1080, GeometriaPreview.dimensoesConteudo(Resolucao.P1080, 0))
    }

    @Test
    fun `area Fit deixa barras e Fill cobre a view`() {
        // Conteúdo 1080x1920 (9:16) numa view 1080x1500.
        val fit = GeometriaPreview.areaImagem(1080, 1500, 1080, 1920, preencher = false)
        assertEquals(1500.0, fit.altura, 1e-6)
        assertEquals(843.75, fit.largura, 1e-6)
        assertEquals((1080 - 843.75) / 2, fit.esquerda, 1e-6)
        assertEquals(0.0, fit.topo, 1e-6)

        val fill = GeometriaPreview.areaImagem(1080, 1500, 1080, 1920, preencher = true)
        assertEquals(1080.0, fill.largura, 1e-6)
        assertEquals(1920.0, fill.altura, 1e-6)
        assertEquals(-210.0, fill.topo, 1e-6)
    }

    @Test
    fun `buffer do preview limita a 720p e preserva a proporcao`() {
        assertEquals(Resolucao.P720, GeometriaPreview.tamanhoBufferPreview(Resolucao.UHD_4K))
        assertEquals(Resolucao.P720, GeometriaPreview.tamanhoBufferPreview(Resolucao.P1080))
        assertEquals(Resolucao.P720, GeometriaPreview.tamanhoBufferPreview(Resolucao.P720))
        assertEquals(Resolucao.P480, GeometriaPreview.tamanhoBufferPreview(Resolucao.P480))
        assertEquals(Resolucao(1280, 960), GeometriaPreview.tamanhoBufferPreview(Resolucao(4000, 3000)))
    }

    @Test
    fun `toque fora da imagem no Fit nao gera foco`() {
        val area = GeometriaPreview.areaImagem(1080, 1500, 1080, 1920, preencher = false)
        assertNull(GeometriaPreview.viewParaProtocolo(10.0, 700.0, area, 90, 90, EstadoEspelho(), false, 0))
        assertNotNull(GeometriaPreview.viewParaProtocolo(540.0, 700.0, area, 90, 90, EstadoEspelho(), false, 0))
    }

    @Test
    fun `com aparelho em pe o toque na view e o ponto do protocolo coincidem`() {
        // Sensor 90 e rotação do stream 90 (aparelho em retrato): view e stream mostram a mesma imagem.
        val area = GeometriaPreview.areaImagem(1000, 2000, 1000, 2000, preencher = false)
        val (x, y) = GeometriaPreview.viewParaProtocolo(250.0, 500.0, area, 90, 90, EstadoEspelho(), false, 0)!!
        assertEquals(0.25, x, 1e-9)
        assertEquals(0.25, y, 1e-9)
        // Espelho horizontal: o preview e o stream espelham juntos, o ponto continua o mesmo.
        val (xe, ye) = GeometriaPreview.viewParaProtocolo(250.0, 500.0, area, 90, 90, EstadoEspelho(horizontal = true), false, 0)!!
        assertEquals(0.25, xe, 1e-9)
        assertEquals(0.25, ye, 1e-9)
    }

    @Test
    fun `aparelho girado - o toque no topo do preview vira o lado correto da imagem do stream`() {
        // Sensor 90, aparelho em paisagem (stream gira 180): o topo da view (conteúdo em pé do
        // aparelho) é o lado esquerdo do buffer, e a imagem do stream mostra o buffer de ponta-cabeça.
        val area = GeometriaPreview.areaImagem(1000, 2000, 1000, 2000, preencher = false)
        val (x, y) = GeometriaPreview.viewParaProtocolo(500.0, 0.0, area, 90, 180, EstadoEspelho(), false, 90)!!
        // Topo do conteúdo -> borda esquerda do buffer (bx=0, by=0.5) -> rotação 180: (1, 0.5).
        assertEquals(1.0, x, 1e-9)
        assertEquals(0.5, y, 1e-9)
    }

    @Test
    fun `ida e volta view protocolo view em todas as rotacoes, sensores, espelhos e quadrantes`() {
        val area = GeometriaPreview.areaImagem(1080, 1700, 1080, 1920, preencher = false)
        val pontos = listOf(300.0 to 400.0, 540.0 to 850.0, 900.0 to 1500.0, 250.0 to 100.0)
        for (sensor in listOf(90, 270)) for (rot in rotacoes) for (e in espelhos) for (q in rotacoes) {
            val frontal = sensor == SENSOR_FRONTAL
            for ((px, py) in pontos) {
                val protocolo = GeometriaPreview.viewParaProtocolo(px, py, area, sensor, rot, e, frontal, q) ?: continue
                val (rx, ry) = GeometriaPreview.protocoloParaView(
                    protocolo.first, protocolo.second, area, sensor, rot, e, frontal, q,
                )
                assertEquals("x sensor=$sensor rot=$rot esp=$e q=$q", px, rx, 1e-6)
                assertEquals("y sensor=$sensor rot=$rot esp=$e q=$q", py, ry, 1e-6)
            }
        }
    }

    // ================================================================ orientação do preview (S24+)

    @Test
    fun `retrato - matriz igual a de antes (sem regressao) na traseira e na frontal`() {
        // Aparelho em pé (0) ou de cabeça para baixo (180): cancela o espelho nativo da frontal
        // no X da tela e aplica o espelho do usuário nos próprios eixos.
        for (q in listOf(0, 180)) for (e in espelhos) {
            assertEquals("traseira q=$q esp=$e", e, GeometriaPreview.espelhoMatriz(false, e, q))
            assertEquals(
                "frontal q=$q esp=$e",
                EstadoEspelho(!e.horizontal, e.vertical),
                GeometriaPreview.espelhoMatriz(true, e, q),
            )
        }
    }

    @Test
    fun `paisagem - frontal sem espelho cancela o nativo no eixo Y da tela`() {
        // Antes: escala (-1, 1) também deitado, o que vira a imagem de ponta-cabeça para quem olha.
        for (q in listOf(90, 270)) {
            assertEquals(EstadoEspelho(false, true), GeometriaPreview.espelhoMatriz(true, EstadoEspelho(), q))
            assertEquals(EstadoEspelho(true, true), GeometriaPreview.espelhoConteudo(true, EstadoEspelho(), q))
        }
    }

    @Test
    fun `paisagem - traseira sem espelho nao mexe na matriz e espelho do usuario troca de eixo`() {
        for (q in listOf(90, 270)) {
            assertEquals(EstadoEspelho(), GeometriaPreview.espelhoMatriz(false, EstadoEspelho(), q))
            assertEquals(
                EstadoEspelho(false, true),
                GeometriaPreview.espelhoMatriz(false, EstadoEspelho(horizontal = true), q),
            )
            assertEquals(
                EstadoEspelho(true, false),
                GeometriaPreview.espelhoMatriz(false, EstadoEspelho(vertical = true), q),
            )
        }
    }

    @Test
    fun `quem segura o aparelho ve no preview a mesma imagem do PC - traseira 90 e frontal 270, retrato e paisagem`() {
        // Simulação física (modo Automático: o stream usa o quadrante físico q):
        // - o PC mostra o buffer girado por `rotacao_graus` (CalculadoraRotacao) e depois espelhado;
        // - o celular mostra o conteúdo em pé (buffer girado pelo sensor) com [espelhoConteudo];
        // - quem segura o aparelho no quadrante q vê a tela girada q graus no sentido horário.
        // Para cada ponto P da imagem do PC, o pixel do buffer que o PC desenha em P tem que
        // aparecer para quem olha o celular exatamente em P.
        val pontos = listOf(0.1 to 0.2, 0.5 to 0.5, 0.8 to 0.3, 0.25 to 0.9)
        for ((sensor, frontal) in listOf(SENSOR_TRASEIRA to false, SENSOR_FRONTAL to true)) {
            for (q in rotacoes) for (e in espelhos) for ((px, py) in pontos) {
                val rotStream = MapeadorFoco.rotacaoParaExibicao(sensor, q, frontal)
                // Pixel do buffer que o PC desenha em P.
                val (bx, by) = MapeadorFoco.usuarioParaBuffer(px, py, rotStream, e.horizontal, e.vertical)
                // Onde esse pixel fica na view do celular.
                val (cu, cv) = MapeadorFoco.bufferParaUsuario(bx, by, sensor, false, false)
                val ev = GeometriaPreview.espelhoConteudo(frontal, e, q)
                val vu = if (ev.horizontal) 1.0 - cu else cu
                val vv = if (ev.vertical) 1.0 - cv else cv
                // Como quem segura o aparelho no quadrante q enxerga esse ponto da tela.
                val (ou, ov) = MapeadorFoco.bufferParaUsuario(vu, vv, q, false, false)
                val rotulo = "sensor=$sensor q=$q esp=$e P=($px,$py)"
                assertEquals("x $rotulo", px, ou, 1e-9)
                assertEquals("y $rotulo", py, ov, 1e-9)
            }
        }
    }

    @Test
    fun `toque no preview cai no mesmo ponto da imagem do PC em retrato e paisagem`() {
        // O ponto do protocolo sob o dedo é a posição que quem segura o aparelho vê na tela.
        val area = GeometriaPreview.areaImagem(1000, 2000, 1000, 2000, preencher = false)
        val pontos = listOf(100.0 to 300.0, 500.0 to 1000.0, 900.0 to 1700.0)
        for ((sensor, frontal) in listOf(SENSOR_TRASEIRA to false, SENSOR_FRONTAL to true)) {
            for (q in rotacoes) for (e in espelhos) for ((px, py) in pontos) {
                val rotStream = MapeadorFoco.rotacaoParaExibicao(sensor, q, frontal)
                val (x, y) = GeometriaPreview.viewParaProtocolo(px, py, area, sensor, rotStream, e, frontal, q)!!
                val (esperadoX, esperadoY) = MapeadorFoco.bufferParaUsuario(px / 1000.0, py / 2000.0, q, false, false)
                val rotulo = "sensor=$sensor q=$q esp=$e"
                assertEquals("x $rotulo", esperadoX, x, 1e-9)
                assertEquals("y $rotulo", esperadoY, y, 1e-9)
            }
        }
    }

    private companion object {
        /** `SENSOR_ORIENTATION` do Galaxy S24+. */
        const val SENSOR_TRASEIRA = 90
        const val SENSOR_FRONTAL = 270
    }
}
