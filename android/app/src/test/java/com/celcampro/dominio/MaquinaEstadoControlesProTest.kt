package com.celcampro.dominio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** Balanço de branco (AWB lock + Kelvin) e exposição manual (AE lock + ISO/obturador) na máquina de estado. */
class MaquinaEstadoControlesProTest {

    private fun perfil(
        id: String,
        posicao: PosicaoCamera,
        tipo: TipoLente,
        manual: Boolean = true,
        fps: List<Int> = listOf(24, 30, 60),
    ) = PerfilCamera(
        id = id, rotulo = id, posicao = posicao, tipoLente = tipo, zoom = 1f, temFlash = false,
        nivelMaximoFlash = 0, resolucoes = Resolucao.PADRAO, fps = fps, idCamera = "0",
        minEv = -12, maxEv = 12, passoEv = 0.3333,
        suportaBalancoManual = manual, suportaExposicaoManual = manual,
        minIso = if (manual) 50 else 0, maxIso = if (manual) 3200 else 0,
        minObturadorNs = if (manual) 62_500 else 0, maxObturadorNs = if (manual) 1_000_000_000 else 0,
    )

    private val cameras = listOf(
        perfil(IdsCamera.TRAS_PRINCIPAL, PosicaoCamera.TRASEIRA, TipoLente.PRINCIPAL),
        perfil(IdsCamera.TRAS_TELE, PosicaoCamera.TRASEIRA, TipoLente.TELE),
        perfil(IdsCamera.FRONTAL_ABERTA, PosicaoCamera.FRONTAL, TipoLente.ABERTA, manual = false, fps = listOf(24, 30)),
        perfil(IdsCamera.FRONTAL_FECHADA, PosicaoCamera.FRONTAL, TipoLente.FECHADA, manual = false, fps = listOf(24, 30)),
    )

    private lateinit var maquina: MaquinaEstadoWebcam
    private val estado get() = maquina.atual

    @Before
    fun preparar() {
        maquina = MaquinaEstadoWebcam()
        maquina.definirCameras(cameras)
    }

    private fun wb(modo: ModoBalancoBranco, kelvin: Int? = null) =
        maquina.aplicar(ComandoWebcam.ConfigBalancoBranco(modo, kelvin))

    private fun exp(
        aeTravado: Boolean? = null,
        modo: ModoExposicaoManual? = null,
        iso: Int? = null,
        obturadorNs: Long? = null,
    ) = maquina.aplicar(ComandoWebcam.ConfigExposicaoManual(aeTravado, modo, iso, obturadorNs))

    private fun trocarParaSemManual() = maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.FRONTAL_ABERTA))

    // ---------------------------------------------------------------- balanço de branco

    @Test
    fun `estado inicial do balanco de branco e auto com a faixa de kelvin da camera`() {
        assertEquals(
            EstadoBalancoBranco(ModoBalancoBranco.AUTO, 5000, ConversorKelvin.KELVIN_MIN, ConversorKelvin.KELVIN_MAX, true),
            estado.balancoBranco,
        )
    }

    @Test
    fun `config_balanco_branco aplica travado e manual com kelvin nos limites`() {
        assertNull(wb(ModoBalancoBranco.TRAVADO))
        assertEquals(ModoBalancoBranco.TRAVADO, estado.balancoBranco.modo)
        assertNull(wb(ModoBalancoBranco.MANUAL, ConversorKelvin.KELVIN_MIN))
        assertEquals(ModoBalancoBranco.MANUAL, estado.balancoBranco.modo)
        assertEquals(ConversorKelvin.KELVIN_MIN, estado.balancoBranco.kelvin)
        assertNull(wb(ModoBalancoBranco.MANUAL, ConversorKelvin.KELVIN_MAX))
        assertEquals(ConversorKelvin.KELVIN_MAX, estado.balancoBranco.kelvin)
        assertNull(wb(ModoBalancoBranco.AUTO))
        assertEquals(ModoBalancoBranco.AUTO, estado.balancoBranco.modo)
        assertEquals("o kelvin escolhido é lembrado", ConversorKelvin.KELVIN_MAX, estado.balancoBranco.kelvin)
    }

    @Test
    fun `kelvin fora da faixa gera valor_fora_da_faixa, mantem o kelvin e aplica o modo`() {
        wb(ModoBalancoBranco.MANUAL, 4000)
        for (invalido in listOf(2499, 10001, -1, Int.MAX_VALUE)) {
            val erro = wb(ModoBalancoBranco.MANUAL, invalido)
            assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
            assertEquals("config_balanco_branco", erro?.comando)
            assertEquals(4000, estado.balancoBranco.kelvin)
        }
    }

    @Test
    fun `awb lock vale em camera sem manual mas o modo manual e o kelvin dao nao_suportado antes da faixa`() {
        trocarParaSemManual()
        assertEquals(EstadoBalancoBranco(), estado.balancoBranco)
        assertFalse(estado.balancoBranco.suportadoManual)

        assertNull(wb(ModoBalancoBranco.TRAVADO))
        assertEquals(ModoBalancoBranco.TRAVADO, estado.balancoBranco.modo)

        assertEquals(CodigoErro.NAO_SUPORTADO, wb(ModoBalancoBranco.MANUAL)?.codigo)
        // Kelvin fora da faixa também é nao_suportado: o suporte é checado primeiro.
        assertEquals(CodigoErro.NAO_SUPORTADO, wb(ModoBalancoBranco.AUTO, 99999)?.codigo)
        assertEquals(ModoBalancoBranco.TRAVADO, estado.balancoBranco.modo)
    }

    @Test
    fun `trocar ou inverter camera volta o balanco de branco para auto e guarda o kelvin`() {
        wb(ModoBalancoBranco.MANUAL, 3200)
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(ModoBalancoBranco.AUTO, estado.balancoBranco.modo)
        assertEquals(3200, estado.balancoBranco.kelvin)

        wb(ModoBalancoBranco.TRAVADO)
        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(ModoBalancoBranco.AUTO, estado.balancoBranco.modo)
        assertFalse("frontal sem manual: faixa zerada", estado.balancoBranco.suportadoManual)

        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(ModoBalancoBranco.AUTO, estado.balancoBranco.modo)
        assertTrue(estado.balancoBranco.suportadoManual)
    }

    @Test
    fun `redefinir as cameras mantem o balanco de branco da camera ativa`() {
        wb(ModoBalancoBranco.MANUAL, 6000)
        maquina.definirCameras(cameras)
        assertEquals(ModoBalancoBranco.MANUAL, estado.balancoBranco.modo)
        assertEquals(6000, estado.balancoBranco.kelvin)
    }

    // ---------------------------------------------------------------- exposição manual

    @Test
    fun `estado inicial da exposicao manual limita o obturador a duracao do quadro de 30fps`() {
        val x = estado.exposicaoManual
        assertEquals(ModoExposicaoManual.AUTO, x.modo)
        assertFalse(x.aeTravado)
        assertTrue(x.suportadoManual)
        assertEquals(50, x.minIso)
        assertEquals(3200, x.maxIso)
        assertEquals(400, x.iso)
        assertEquals(62_500L, x.minObturadorNs)
        assertEquals(33_333_333L, x.maxObturadorNs)
        assertEquals(16_666_667L, x.obturadorNs)
    }

    @Test
    fun `config_exposicao_manual aplica modo manual com iso e obturador nos limites`() {
        assertNull(exp(modo = ModoExposicaoManual.MANUAL, iso = 50, obturadorNs = 62_500))
        assertEquals(ModoExposicaoManual.MANUAL, estado.exposicaoManual.modo)
        assertEquals(50, estado.exposicaoManual.iso)
        assertEquals(62_500L, estado.exposicaoManual.obturadorNs)
        assertNull(exp(iso = 3200, obturadorNs = 33_333_333))
        assertEquals(3200, estado.exposicaoManual.iso)
        assertEquals(33_333_333L, estado.exposicaoManual.obturadorNs)
    }

    @Test
    fun `iso e obturador fora da faixa dao valor_fora_da_faixa e aplicam os outros campos`() {
        exp(iso = 800)
        for (invalido in listOf(49, 3201, 0, -5)) {
            val erro = exp(iso = invalido)
            assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
            assertEquals("config_exposicao_manual", erro?.comando)
            assertEquals(800, estado.exposicaoManual.iso)
        }
        // obturador acima do teto do quadro (1/30 s) é recusado, mas o iso válido do mesmo comando entra
        val erro = exp(iso = 1600, obturadorNs = 100_000_000)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
        assertEquals(1600, estado.exposicaoManual.iso)
        assertEquals(16_666_667L, estado.exposicaoManual.obturadorNs)
    }

    @Test
    fun `sem MANUAL_SENSOR modo manual iso e obturador dao nao_suportado e o AE lock continua valendo`() {
        trocarParaSemManual()
        assertFalse(estado.exposicaoManual.suportadoManual)
        assertEquals(0, estado.exposicaoManual.maxIso)

        assertEquals(CodigoErro.NAO_SUPORTADO, exp(modo = ModoExposicaoManual.MANUAL)?.codigo)
        assertEquals(CodigoErro.NAO_SUPORTADO, exp(iso = 100)?.codigo)
        // O suporte é checado antes da faixa: ISO absurdo continua sendo nao_suportado.
        assertEquals(CodigoErro.NAO_SUPORTADO, exp(obturadorNs = Long.MAX_VALUE)?.codigo)
        assertEquals(ModoExposicaoManual.AUTO, estado.exposicaoManual.modo)

        assertNull(exp(aeTravado = true))
        assertTrue(estado.exposicaoManual.aeTravado)
        assertNull(exp(aeTravado = false))
        assertFalse(estado.exposicaoManual.aeTravado)
    }

    @Test
    fun `AE lock e modo manual sao excludentes`() {
        assertNull(exp(aeTravado = true))
        assertTrue(estado.exposicaoManual.aeTravado)

        // Entrar no manual solta o lock.
        assertNull(exp(modo = ModoExposicaoManual.MANUAL))
        assertFalse(estado.exposicaoManual.aeTravado)

        // Travar com o manual ligado é comando inválido e não muda nada.
        val erro = exp(aeTravado = true)
        assertEquals(CodigoErro.COMANDO_INVALIDO, erro?.codigo)
        assertFalse(estado.exposicaoManual.aeTravado)
        assertEquals(ModoExposicaoManual.MANUAL, estado.exposicaoManual.modo)

        // Voltar ao auto e travar no mesmo comando funciona.
        assertNull(exp(aeTravado = true, modo = ModoExposicaoManual.AUTO))
        assertTrue(estado.exposicaoManual.aeTravado)
        assertEquals(ModoExposicaoManual.AUTO, estado.exposicaoManual.modo)
    }

    @Test
    fun `trocar ou inverter camera destrava o AE e volta o modo para auto guardando iso e obturador`() {
        exp(modo = ModoExposicaoManual.MANUAL, iso = 1200, obturadorNs = 8_000_000)
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(ModoExposicaoManual.AUTO, estado.exposicaoManual.modo)
        assertEquals(1200, estado.exposicaoManual.iso)
        assertEquals(8_000_000L, estado.exposicaoManual.obturadorNs)

        exp(aeTravado = true)
        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertFalse(estado.exposicaoManual.aeTravado)
        assertEquals(EstadoExposicaoManual(), estado.exposicaoManual)
    }

    @Test
    fun `mudar o fps reaplica o teto do obturador pela duracao do quadro`() {
        exp(modo = ModoExposicaoManual.MANUAL, obturadorNs = 33_000_000)
        assertEquals(33_000_000L, estado.exposicaoManual.obturadorNs)

        maquina.aplicar(ComandoWebcam.ConfigVideo(fps = 60))
        assertEquals(16_666_666L, estado.exposicaoManual.maxObturadorNs)
        assertEquals(16_666_666L, estado.exposicaoManual.obturadorNs)

        // O encoder recusando o FPS (vídeo efetivo) também reajusta.
        maquina.atualizarVideoEfetivo(estado.video.copy(fps = 24))
        assertEquals(41_666_666L, estado.exposicaoManual.maxObturadorNs)
    }

    @Test
    fun `controles pro nao interferem no foco nem na compensacao de exposicao`() {
        maquina.aplicar(ComandoWebcam.ConfigExposicao(3))
        maquina.aplicar(ComandoWebcam.FocoTravar(true))
        wb(ModoBalancoBranco.MANUAL, 4500)
        exp(modo = ModoExposicaoManual.MANUAL)
        assertEquals(3, estado.exposicao.ev)
        assertEquals(ModoFoco.TRAVADO, estado.foco.modo)
    }
}
