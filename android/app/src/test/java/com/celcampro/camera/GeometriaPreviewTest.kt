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
        assertNull(GeometriaPreview.viewParaProtocolo(10.0, 700.0, area, 90, 90, EstadoEspelho()))
        assertNotNull(GeometriaPreview.viewParaProtocolo(540.0, 700.0, area, 90, 90, EstadoEspelho()))
    }

    @Test
    fun `com aparelho em pe o toque na view e o ponto do protocolo coincidem`() {
        // Sensor 90 e rotação do stream 90 (aparelho em retrato): view e stream mostram a mesma imagem.
        val area = GeometriaPreview.areaImagem(1000, 2000, 1000, 2000, preencher = false)
        val (x, y) = GeometriaPreview.viewParaProtocolo(250.0, 500.0, area, 90, 90, EstadoEspelho())!!
        assertEquals(0.25, x, 1e-9)
        assertEquals(0.25, y, 1e-9)
        // Espelho horizontal: o preview e o stream espelham juntos, o ponto continua o mesmo.
        val (xe, ye) = GeometriaPreview.viewParaProtocolo(250.0, 500.0, area, 90, 90, EstadoEspelho(horizontal = true))!!
        assertEquals(0.25, xe, 1e-9)
        assertEquals(0.25, ye, 1e-9)
    }

    @Test
    fun `aparelho girado - o toque no topo do preview vira o lado correto da imagem do stream`() {
        // Sensor 90, aparelho em paisagem (stream gira 180): o topo da view (conteúdo em pé do
        // aparelho) é o lado esquerdo do buffer, e a imagem do stream mostra o buffer de ponta-cabeça.
        val area = GeometriaPreview.areaImagem(1000, 2000, 1000, 2000, preencher = false)
        val (x, y) = GeometriaPreview.viewParaProtocolo(500.0, 0.0, area, 90, 180, EstadoEspelho())!!
        // Topo do conteúdo -> borda esquerda do buffer (bx=0, by=0.5) -> rotação 180: (1, 0.5).
        assertEquals(1.0, x, 1e-9)
        assertEquals(0.5, y, 1e-9)
    }

    @Test
    fun `ida e volta view protocolo view em todas as rotacoes, sensores e espelhos`() {
        val area = GeometriaPreview.areaImagem(1080, 1700, 1080, 1920, preencher = false)
        val pontos = listOf(300.0 to 400.0, 540.0 to 850.0, 900.0 to 1500.0, 250.0 to 100.0)
        for (sensor in listOf(90, 270)) for (rot in rotacoes) for (e in espelhos) for ((px, py) in pontos) {
            val protocolo = GeometriaPreview.viewParaProtocolo(px, py, area, sensor, rot, e) ?: continue
            val (rx, ry) = GeometriaPreview.protocoloParaView(protocolo.first, protocolo.second, area, sensor, rot, e)
            assertEquals("x sensor=$sensor rot=$rot esp=$e", px, rx, 1e-6)
            assertEquals("y sensor=$sensor rot=$rot esp=$e", py, ry, 1e-6)
        }
    }
}
