package com.celcampro.dominio

import org.junit.Assert.assertEquals
import org.junit.Test

class CalculadoraRotacaoTest {

    private fun perfil(posicao: PosicaoCamera, sensor: Int) = PerfilCamera(
        id = "x", rotulo = "x", posicao = posicao, tipoLente = TipoLente.PRINCIPAL, zoom = 1f,
        temFlash = false, nivelMaximoFlash = 0, resolucoes = emptyList(), fps = emptyList(),
        idCamera = "0", orientacaoSensor = sensor,
    )

    @Test
    fun `quadrante arredonda para o multiplo de 90 mais proximo fora da histerese`() {
        assertEquals(90, CalculadoraRotacao.quadrante(95, 0))
        assertEquals(180, CalculadoraRotacao.quadrante(170, 90))
        assertEquals(270, CalculadoraRotacao.quadrante(265, 180))
        assertEquals(0, CalculadoraRotacao.quadrante(350, 270))
    }

    @Test
    fun `histerese evita oscilar perto de 45 graus`() {
        assertEquals(0, CalculadoraRotacao.quadrante(50, 0))
        assertEquals(0, CalculadoraRotacao.quadrante(59, 0))
        assertEquals(90, CalculadoraRotacao.quadrante(61, 0))
        assertEquals(90, CalculadoraRotacao.quadrante(40, 90))
        assertEquals(0, CalculadoraRotacao.quadrante(330, 0))
    }

    @Test
    fun `angulo desconhecido mantem o quadrante`() {
        assertEquals(270, CalculadoraRotacao.quadrante(CalculadoraRotacao.ANGULO_DESCONHECIDO, 270))
    }

    @Test
    fun `automatico segue o aparelho`() {
        val r = CalculadoraRotacao.calcular(ModoOrientacao.AUTOMATICO, 180, 0, 0)
        assertEquals(CalculadoraRotacao.Resultado(180, 180), r)
    }

    @Test
    fun `paisagem fixa a familia 90 ou 270`() {
        // Aparelho em retrato: usa o padrão de paisagem.
        assertEquals(270, CalculadoraRotacao.calcular(ModoOrientacao.PAISAGEM, 0, 0, 0).quadranteEfetivo)
        // Já estava em 90: permanece nele com o aparelho de volta em retrato.
        assertEquals(90, CalculadoraRotacao.calcular(ModoOrientacao.PAISAGEM, 0, 90, 90).quadranteEfetivo)
        // Aparelho em paisagem: segue o lado físico.
        assertEquals(90, CalculadoraRotacao.calcular(ModoOrientacao.PAISAGEM, 90, 0, 270).quadranteEfetivo)
    }

    @Test
    fun `retrato fixa a familia 0 ou 180`() {
        assertEquals(0, CalculadoraRotacao.calcular(ModoOrientacao.RETRATO, 90, 0, 0).quadranteEfetivo)
        assertEquals(180, CalculadoraRotacao.calcular(ModoOrientacao.RETRATO, 270, 90, 180).quadranteEfetivo)
        assertEquals(180, CalculadoraRotacao.calcular(ModoOrientacao.RETRATO, 180, 0, 0).quadranteEfetivo)
    }

    @Test
    fun `rotacao do stream traseira e frontal usam sensor mais ou menos o aparelho`() {
        val traseira = perfil(PosicaoCamera.TRASEIRA, 90)
        val frontal = perfil(PosicaoCamera.FRONTAL, 270)
        assertEquals(90, CalculadoraRotacao.rotacaoStream(traseira, 0))
        assertEquals(180, CalculadoraRotacao.rotacaoStream(traseira, 90))
        assertEquals(270, CalculadoraRotacao.rotacaoStream(frontal, 0))
        // Frontal troca o sinal do aparelho: sensor 270 - 90.
        assertEquals(180, CalculadoraRotacao.rotacaoStream(frontal, 90))
    }

    @Test
    fun `trocar de camera muda a rotacao com o mesmo aparelho`() {
        val traseira = perfil(PosicaoCamera.TRASEIRA, 90)
        val frontal = perfil(PosicaoCamera.FRONTAL, 270)
        assertEquals(90, CalculadoraRotacao.rotacaoStream(traseira, 0))
        assertEquals(270, CalculadoraRotacao.rotacaoStream(frontal, 0))
    }
}
