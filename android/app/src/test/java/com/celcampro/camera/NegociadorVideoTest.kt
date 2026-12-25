package com.celcampro.camera

import com.celcampro.dominio.CodecVideo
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
    fun hevcSuportadoEMantido() {
        val pedido = ParametrosVideo(3840, 2160, 60, 30000, CodecVideo.HEVC)
        assertEquals(pedido, NegociadorVideo.negociarComCodec(pedido, todas, fps) { _, _, _, _ -> true })
    }

    @Test
    fun hevcSemACombinacaoCaiParaH264NaMesmaResolucaoEFps() {
        val pedido = ParametrosVideo(3840, 2160, 60, 30000, CodecVideo.HEVC)
        val r = NegociadorVideo.negociarComCodec(pedido, todas, fps) { c, l, _, f ->
            c == CodecVideo.H264 || l < 3840 || f <= 30
        }
        assertEquals(pedido.copy(codec = CodecVideo.H264), r)
    }

    @Test
    fun quatroKaSessentaDesceAEscadaAteOQueOHardwareAceita() {
        val pedido = ParametrosVideo(3840, 2160, 60, 45000, CodecVideo.HEVC)
        fun negociar(aceita: (Int, Int) -> Boolean) =
            NegociadorVideo.negociarComCodec(pedido, todas, fps) { _, l, _, f -> aceita(l, f) }
        assertEquals(pedido.copy(fps = 30), negociar { l, f -> l < 3840 || f <= 30 })
        assertEquals(pedido.copy(largura = 1920, altura = 1080), negociar { l, _ -> l <= 1920 })
        assertEquals(pedido.copy(largura = 1920, altura = 1080, fps = 30), negociar { l, f -> l <= 1920 && f <= 30 })
        assertNull(negociar { _, _ -> false })
    }

    @Test
    fun pedidoH264NuncaViraHevc() {
        val pedido = ParametrosVideo(1920, 1080, 30, 5000)
        val r = NegociadorVideo.negociarComCodec(pedido, todas, fps) { c, _, _, _ -> c == CodecVideo.HEVC }
        assertNull(r)
    }

    @Test
    fun nadaSuportadoDevolveNulo() {
        assertNull(NegociadorVideo.negociar(ParametrosVideo(), todas, fps) { _, _, _ -> false })
    }
}
