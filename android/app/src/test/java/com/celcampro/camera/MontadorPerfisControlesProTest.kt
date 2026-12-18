package com.celcampro.camera

import com.celcampro.dominio.PosicaoCamera
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Capacidades de balanço de branco e exposição manual lidas do `CameraCharacteristics`. */
class MontadorPerfisControlesProTest {

    @Test
    fun `balanco manual exige MANUAL_POST_PROCESSING e AWB OFF`() {
        assertTrue(MontadorPerfis.balancoManualSuportado(manualPosProcessamento = true, awbOffDisponivel = true))
        assertFalse(MontadorPerfis.balancoManualSuportado(manualPosProcessamento = false, awbOffDisponivel = true))
        assertFalse(MontadorPerfis.balancoManualSuportado(manualPosProcessamento = true, awbOffDisponivel = false))
    }

    @Test
    fun `exposicao manual exige MANUAL_SENSOR e faixas validas de iso e obturador`() {
        assertTrue(MontadorPerfis.exposicaoManualSuportada(true, 50, 3200, 62_500, 1_000_000_000))
        assertFalse(MontadorPerfis.exposicaoManualSuportada(false, 50, 3200, 62_500, 1_000_000_000))
        assertFalse("faixa de ISO ausente", MontadorPerfis.exposicaoManualSuportada(true, null, null, 62_500, 1_000_000_000))
        assertFalse("ISO degenerado", MontadorPerfis.exposicaoManualSuportada(true, 100, 100, 62_500, 1_000_000_000))
        assertFalse("ISO zero", MontadorPerfis.exposicaoManualSuportada(true, 0, 3200, 62_500, 1_000_000_000))
        assertFalse("obturador degenerado", MontadorPerfis.exposicaoManualSuportada(true, 50, 3200, 1000, 1000))
        assertFalse("obturador ausente", MontadorPerfis.exposicaoManualSuportada(true, 50, 3200, null, null))
    }

    @Test
    fun `os perfis herdam as capacidades manuais da camera aberta`() {
        val lente = DadosLente(
            id = "0", posicao = PosicaoCamera.TRASEIRA, focais = listOf(24f),
            larguraSensorMm = 36f, alturaSensorMm = 24f,
            suportaBalancoManual = true, suportaExposicaoManual = true,
            minIso = 50, maxIso = 3200, minObturadorNs = 62_500, maxObturadorNs = 1_000_000_000,
        )
        val perfil = MontadorPerfis.montar(listOf(lente), emptyMap()).first()
        assertTrue(perfil.suportaBalancoManual)
        assertTrue(perfil.suportaExposicaoManual)
        assertEquals(50, perfil.minIso)
        assertEquals(3200, perfil.maxIso)
        assertEquals(62_500L, perfil.minObturadorNs)
        assertEquals(1_000_000_000L, perfil.maxObturadorNs)

        val semManual = MontadorPerfis.montar(listOf(lente.copy(suportaBalancoManual = false, suportaExposicaoManual = false)), emptyMap()).first()
        assertFalse(semManual.suportaBalancoManual)
        assertFalse(semManual.suportaExposicaoManual)
    }
}
