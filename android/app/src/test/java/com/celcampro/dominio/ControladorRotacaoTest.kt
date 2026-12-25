package com.celcampro.dominio

import org.junit.Assert.assertEquals
import org.junit.Test

class ControladorRotacaoTest {
    private val traseira = PerfilCamera(
        id = IdsCamera.TRAS_PRINCIPAL,
        posicao = PosicaoCamera.TRASEIRA,
        tipoLente = TipoLente.PRINCIPAL,
        rotulo = "Principal",
        zoom = 1f,
        temFlash = false,
        nivelMaximoFlash = 0,
        resolucoes = Resolucao.PADRAO,
        fps = listOf(30),
        idCamera = "0",
        orientacaoSensor = 90,
    )

    @Test
    fun paisagemComCelularEmRetratoNaoMandaFrameDeLado() {
        val c = ControladorRotacao()
        assertEquals(90, c.atualizar(ModoOrientacao.AUTOMATICO, traseira, 0)) // retrato
        // O PC pede Paisagem sem o aparelho se mexer (app em segundo plano): rotação 0 ou 180.
        assertEquals(0, c.atualizar(ModoOrientacao.PAISAGEM, traseira, 0))
    }

    @Test
    fun paisagemSegueOLadoEmQueOAparelhoEstaDeitado() {
        val c = ControladorRotacao()
        assertEquals(180, c.atualizar(ModoOrientacao.PAISAGEM, traseira, 90))
        assertEquals(180, c.atualizar(ModoOrientacao.PAISAGEM, traseira, 0)) // em pé: mantém o lado
        assertEquals(0, c.atualizar(ModoOrientacao.PAISAGEM, traseira, 270))
        assertEquals(0, c.atualizar(ModoOrientacao.PAISAGEM, traseira, CalculadoraRotacao.ANGULO_DESCONHECIDO))
    }
}
