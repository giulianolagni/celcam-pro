package com.celcampro.camera

import com.celcampro.dominio.ParametrosVideo
import com.celcampro.dominio.Resolucao
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class NegociadorVideoTest {

    private val todas = Resolucao.PADRAO
    private val fps = listOf(24, 30, 60)

    @Test
    fun pedidoSuportadoPassaIntacto() {
        val pedido = ParametrosVideo(1920, 1080, 60, 10000)
        assertEquals(pedido, NegociadorVideo.negociar(pedido, todas, fps) { _, _, _ -> true })
    }

    @Test
    fun quatroKaSessentaCaiParaTrintaMantendoResolucaoEBitrate() {
        val pedido = ParametrosVideo(3840, 2160, 60, 18000)
        val r = NegociadorVideo.negociar(pedido, todas, fps) { l, _, f -> l < 3840 || f <= 30 }
        assertEquals(ParametrosVideo(3840, 2160, 30, 18000), r)
    }

    @Test
    fun semSuporteParaResolucaoCaiParaAMenorSuportada() {
        val pedido = ParametrosVideo(3840, 2160, 30, 5000)
        val r = NegociadorVideo.negociar(pedido, todas, fps) { l, _, _ -> l <= 1280 }
        assertEquals(ParametrosVideo(1280, 720, 30, 5000), r)
    }

    @Test
    fun soConsideraResolucoesOferecidasPelaCamera() {
        val pedido = ParametrosVideo(1920, 1080, 30, 5000)
        val r = NegociadorVideo.negociar(pedido, listOf(Resolucao.P480, Resolucao.P1080), fps) { l, _, _ -> l != 1920 }
        assertEquals(ParametrosVideo(640, 480, 30, 5000), r)
    }

    @Test
    fun nuncaSobeAcimaDoPedido() {
        val pedido = ParametrosVideo(1280, 720, 24, 2000)
        val r = NegociadorVideo.negociar(pedido, todas, fps) { _, _, _ -> true }
        assertEquals(pedido, r)
    }

    @Test
    fun nadaSuportadoDevolveNulo() {
        assertNull(NegociadorVideo.negociar(ParametrosVideo(), todas, fps) { _, _, _ -> false })
    }
}
