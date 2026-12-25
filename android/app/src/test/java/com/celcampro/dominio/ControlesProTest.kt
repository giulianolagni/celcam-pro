package com.celcampro.dominio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Regras puras dos controles Pro: Kelvin -> ganhos RGGB, limites do obturador e rótulos. */
class ControlesProTest {

    private fun ganhos(k: Int) = ConversorKelvin.paraGanhos(k)

    @Test
    fun `ganhos RGGB tem verdes iguais e nenhum ganho abaixo de 1 com o menor valendo 1`() {
        for (k in ConversorKelvin.KELVIN_MIN..ConversorKelvin.KELVIN_MAX step 250) {
            val g = ganhos(k)
            assertEquals("verdes iguais em $k K", g.verdePar, g.verdeImpar, 0f)
            val menor = minOf(g.vermelho, g.verdePar, g.azul)
            assertEquals("o menor ganho vale 1 em $k K", 1f, menor, 1e-4f)
            assertTrue("nenhum ganho < 1 em $k K: $g", g.vermelho >= 1f && g.verdePar >= 1f && g.azul >= 1f)
        }
    }

    @Test
    fun `quanto maior o kelvin mais vermelho e menos azul no balanco`() {
        var anterior = ganhos(ConversorKelvin.KELVIN_MIN)
        for (k in ConversorKelvin.KELVIN_MIN + 250..ConversorKelvin.KELVIN_MAX step 250) {
            val g = ganhos(k)
            // A razão R/B cresce com a temperatura (luz mais fria exige compensar com vermelho).
            assertTrue("R/B deve crescer em $k K", g.vermelho / g.azul >= anterior.vermelho / anterior.azul - 1e-5f)
            anterior = g
        }
        // Extremos: luz de tungstênio pede mais azul do que vermelho; céu aberto o contrário.
        assertTrue(ganhos(2500).azul > ganhos(2500).vermelho)
        assertTrue(ganhos(10000).vermelho > ganhos(10000).azul)
    }

    @Test
    fun `luz do dia a 6500K mantem a razao dos ganhos base do sensor`() {
        val g = ganhos(6500)
        // Base: vermelho 2.0, verde 1.0, azul 1.6 (normalizada para o menor, o verde, valer 1).
        assertEquals(2.0f, g.vermelho, 0.05f)
        assertEquals(1.0f, g.verdePar, 0.05f)
        assertEquals(1.6f, g.azul, 0.05f)
    }

    @Test
    fun `kelvin fora da faixa e limitado aos extremos`() {
        assertEquals(ganhos(ConversorKelvin.KELVIN_MIN), ganhos(0))
        assertEquals(ganhos(ConversorKelvin.KELVIN_MIN), ganhos(-300))
        assertEquals(ganhos(ConversorKelvin.KELVIN_MAX), ganhos(50_000))
    }

    @Test
    fun `obturador e formatado como fracao de segundo ou segundos`() {
        assertEquals("1/60s", ExposicaoManualCamera.formatarObturador(16_666_667))
        assertEquals("1/60s", ExposicaoManualCamera.formatarObturador(16_666_666))
        assertEquals("1/8000s", ExposicaoManualCamera.formatarObturador(125_000))
        assertEquals("1/30s", ExposicaoManualCamera.formatarObturador(33_333_333))
        assertEquals("1/2s", ExposicaoManualCamera.formatarObturador(500_000_000))
        assertEquals("1s", ExposicaoManualCamera.formatarObturador(1_000_000_000))
        assertEquals("1.5s", ExposicaoManualCamera.formatarObturador(1_500_000_000))
        assertEquals("—", ExposicaoManualCamera.formatarObturador(0))
        assertEquals("ISO 400", ExposicaoManualCamera.formatarIso(400))
    }

    @Test
    fun `passos de obturador respeitam a faixa do sensor e o indice mais proximo e logaritmico`() {
        // Sensor: 1/8000 s .. 1/4 s
        val passos = ExposicaoManualCamera.passosObturador(125_000, 250_000_000)
        assertEquals(125_000L, passos.first())
        assertEquals(250_000_000L, passos.last())
        assertEquals(passos.sorted(), passos)
        assertEquals(passos.distinct(), passos)
        assertTrue(passos.all { it in 125_000L..250_000_000L })

        val i60 = ExposicaoManualCamera.indiceMaisProximo(passos, 16_666_667)
        assertEquals("1/60s", ExposicaoManualCamera.formatarObturador(passos[i60]))
        // Valor arbitrário (1/45 s) cai no vizinho mais próximo em escala logarítmica.
        val i45 = ExposicaoManualCamera.indiceMaisProximo(passos, 22_222_222)
        assertEquals("1/50s", ExposicaoManualCamera.formatarObturador(passos[i45]))
    }

    @Test
    fun `faixa de obturador sem nenhum passo padrao usa os proprios limites e faixa invalida some`() {
        assertEquals(listOf(30_000_000L, 31_000_000L), ExposicaoManualCamera.passosObturador(30_000_000, 31_000_000))
        assertTrue(ExposicaoManualCamera.passosObturador(100, 50).isEmpty())
        assertTrue(ExposicaoManualCamera.passosObturador(0, 0).isEmpty())
    }

    private val perfilManual = PerfilCamera(
        id = "tras_principal", rotulo = "x", posicao = PosicaoCamera.TRASEIRA, tipoLente = TipoLente.PRINCIPAL,
        zoom = 1f, temFlash = true, nivelMaximoFlash = 5, resolucoes = Resolucao.PADRAO, fps = listOf(24, 30, 60),
        idCamera = "0", suportaExposicaoManual = true, minIso = 50, maxIso = 3200,
        minObturadorNs = 62_500, maxObturadorNs = 1_000_000_000,
    )

    @Test
    fun `o teto do obturador acompanha a duracao do quadro do FPS`() {
        assertEquals(33_333_333L, ExposicaoManualCamera.duracaoQuadroNs(30))
        val a30 = ExposicaoManualCamera.paraCamera(perfilManual, 30, null)
        assertEquals(33_333_333L, a30.maxObturadorNs)
        assertEquals(50, a30.minIso)
        assertEquals(3200, a30.maxIso)
        assertEquals(ExposicaoManualCamera.ISO_PADRAO, a30.iso)
        assertTrue(a30.suportadoManual)

        // Subir o FPS reduz o teto e leva o obturador escolhido (1/30 s) para dentro da nova faixa.
        val a30Lento = a30.copy(obturadorNs = 33_333_333)
        val a60 = ExposicaoManualCamera.paraCamera(perfilManual, 60, a30Lento)
        assertEquals(16_666_666L, a60.maxObturadorNs)
        assertEquals(16_666_666L, a60.obturadorNs)
    }

    @Test
    fun `distancia de foco e formatada como no Desktop`() {
        assertEquals("∞", FocoManualCamera.formatarDistancia(0.0))
        assertEquals("∞", FocoManualCamera.formatarDistancia(0.01))
        assertEquals("1.5 m", FocoManualCamera.formatarDistancia(1.0 / 1.5))
        assertEquals("1.0 m", FocoManualCamera.formatarDistancia(1.0))
        assertEquals("25 cm", FocoManualCamera.formatarDistancia(4.0))
        // Empates vão para o par (1,25 m e 12,5 cm).
        assertEquals("1.2 m", FocoManualCamera.formatarDistancia(0.8))
        assertEquals("12 cm", FocoManualCamera.formatarDistancia(8.0))
    }

    @Test
    fun `processamento da camera preserva so o que ela suporta`() {
        val completa = perfilManual.copy(
            modosEstabilizacao = ModoEstabilizacao.entries,
            modosReducaoRuido = ModoReducaoRuido.entries,
            suportaHdr = true,
        )
        val padrao = EstadoProcessamento.paraCamera(completa)
        assertEquals(ModoEstabilizacao.DESLIGADA, padrao.estabilizacao)
        assertEquals(ModoReducaoRuido.RAPIDA, padrao.reducaoRuido)
        assertFalse(padrao.hdr)
        assertTrue(padrao.hdrSuportado)

        val escolhido = padrao.copy(estabilizacao = ModoEstabilizacao.OIS, reducaoRuido = ModoReducaoRuido.ALTA, hdr = true)
        assertEquals(escolhido, EstadoProcessamento.paraCamera(completa, escolhido))

        // Lente sem nenhum recurso: tudo volta ao desligado.
        assertEquals(EstadoProcessamento(), EstadoProcessamento.paraCamera(perfilManual, escolhido))
    }

    @Test
    fun `sem MANUAL_SENSOR so o AE lock sobrevive e a faixa fica zerada`() {
        val semManual = perfilManual.copy(suportaExposicaoManual = false)
        val e = ExposicaoManualCamera.paraCamera(semManual, 30, EstadoExposicaoManual(aeTravado = true, modo = ModoExposicaoManual.MANUAL))
        assertEquals(EstadoExposicaoManual(aeTravado = true), e)
        assertFalse(e.suportadoManual)
    }
}
