package com.celcampro.dominio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class MonitorTermicoTest {
    private val resolucoes = Resolucao.PADRAO
    private val fps = listOf(24, 30, 60)
    private val v1080 = ParametrosVideo(1920, 1080, 30)

    private fun MonitorTermico.aval(t: Double, protecao: Boolean = true, video: ParametrosVideo = v1080) =
        avaliar(t, protecao, video, resolucoes, fps)

    @Test
    fun histereseDoAlerta() {
        val m = MonitorTermico()
        assertEquals(AlertaTermico.NORMAL, m.aval(41.9).alerta)
        assertEquals(AlertaTermico.QUENTE, m.aval(42.0).alerta)
        assertEquals(AlertaTermico.QUENTE, m.aval(40.5).alerta) // histerese: segura até < 40
        assertEquals(AlertaTermico.NORMAL, m.aval(39.9).alerta)
        assertEquals(AlertaTermico.CRITICO, m.aval(45.0).alerta)
        assertEquals(AlertaTermico.CRITICO, m.aval(43.5).alerta)
        assertEquals(AlertaTermico.QUENTE, m.aval(42.5).alerta)
        assertEquals(AlertaTermico.NORMAL, m.aval(39.0).alerta)
    }

    @Test
    fun criticoReduzFpsEResolucaoERestauraAbaixoDe40() {
        val m = MonitorTermico()
        assertNull(m.aval(44.0).novoVideo)
        val reduzido = m.aval(45.5).novoVideo!!
        assertEquals(ParametrosVideo(1280, 720, 24), reduzido)
        assertNull(m.aval(46.0, video = reduzido).novoVideo) // já reduzido: não repete
        assertNull(m.aval(41.0, video = reduzido).novoVideo) // ainda não < 40
        assertEquals(v1080, m.aval(39.5, video = reduzido).novoVideo)
    }

    @Test
    fun usa15FpsQuandoSuportado() {
        val r = MonitorTermico.reduzir(v1080, resolucoes, listOf(15, 24, 30))
        assertEquals(15, r.fps)
    }

    @Test
    fun protecaoDesligadaNaoReduzELigarDesligarRestaura() {
        val m = MonitorTermico()
        assertNull(m.aval(47.0, protecao = false).novoVideo)
        assertEquals(AlertaTermico.CRITICO, m.alerta)
        val reduzido = m.aval(47.0, protecao = true).novoVideo!!
        assertEquals(v1080, m.aval(47.0, protecao = false, video = reduzido).novoVideo)
    }

    @Test
    fun bitrateDoAbrDuranteReducaoNaoBloqueiaARestauracao() {
        val m = MonitorTermico()
        val reduzido = m.aval(46.0).novoVideo!!
        val comAbr = reduzido.copy(bitrateKbps = 2000)
        assertEquals(v1080.copy(bitrateKbps = 2000), m.aval(38.0, video = comAbr).novoVideo)
    }

    @Test
    fun reducaoPaisagemMantemAProporcao() {
        val v720 = ParametrosVideo(1280, 720, 30)
        // O degrau abaixo de 720p na lista padrão é 640x480 (4:3): criaria barras no PC.
        val r = MonitorTermico.reduzir(v720, resolucoes, listOf(15, 30))
        assertEquals(ParametrosVideo(1280, 720, 15), r)
        val com480p = MonitorTermico.reduzir(v720, resolucoes + Resolucao(854, 480), listOf(15, 30))
        assertEquals(854 to 480, com480p.largura to com480p.altura)
    }

    @Test
    fun mudancaManualDuranteReducaoNaoERestaurada() {
        val m = MonitorTermico()
        m.aval(46.0)
        val manual = ParametrosVideo(640, 480, 24)
        assertNull(m.aval(38.0, video = manual).novoVideo)
    }
}
