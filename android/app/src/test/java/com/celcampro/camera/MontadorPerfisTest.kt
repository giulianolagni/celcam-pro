package com.celcampro.camera

import com.celcampro.dominio.FaixaFps
import com.celcampro.dominio.IdsCamera
import com.celcampro.dominio.ModoEstabilizacao
import com.celcampro.dominio.ModoReducaoRuido
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.PosicaoCamera
import com.celcampro.dominio.Resolucao
import com.celcampro.dominio.TipoLente
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Regras de montagem de perfis do `EnumeradorCameras` (lógica pura em [MontadorPerfis]). */
class MontadorPerfisTest {

    private val resolucoesTraseira = listOf(
        Resolucao(4000, 3000), Resolucao(3840, 2160), Resolucao(1920, 1080),
        Resolucao(1440, 1080), Resolucao(1280, 720), Resolucao(640, 480), Resolucao(320, 240),
    )
    private val resolucoesFrontal = listOf(Resolucao(1920, 1080), Resolucao(1280, 720))
    private val fpsTraseira = listOf(FaixaFps(15, 30), FaixaFps(30, 30), FaixaFps(24, 24), FaixaFps(60, 60))
    private val fpsFrontal = listOf(FaixaFps(15, 30), FaixaFps(30, 30), FaixaFps(24, 24))

    /** Sensor 36x24 mm: a focal informada já é a equivalente em 35 mm. */
    private fun lente(
        id: String,
        posicao: PosicaoCamera?,
        focal35: Float,
        zoom: Pair<Float, Float>? = null,
        zoomDigital: Float = 8f,
        fisicos: List<String> = emptyList(),
        flash: Int = if (posicao == PosicaoCamera.TRASEIRA) 5 else 0,
        resolucoes: List<Resolucao> = if (posicao == PosicaoCamera.FRONTAL) resolucoesFrontal else resolucoesTraseira,
        faixas: List<FaixaFps> = if (posicao == PosicaoCamera.FRONTAL) fpsFrontal else fpsTraseira,
    ) = DadosLente(
        id = id,
        posicao = posicao,
        focais = listOf(focal35),
        larguraSensorMm = 36f,
        alturaSensorMm = 24f,
        zoomMinimo = zoom?.first,
        zoomMaximo = zoom?.second,
        zoomDigitalMaximo = zoomDigital,
        idsFisicos = fisicos,
        temFlash = flash > 0,
        nivelMaximoFlash = flash,
        resolucoes = resolucoes,
        faixasFps = faixas,
        orientacaoSensor = if (posicao == PosicaoCamera.FRONTAL) 270 else 90,
    )

    // Galaxy S24: câmera lógica traseira "0" (0.6x..10x) com lentes físicas ocultas 2/3/4.
    private val s24Traseira = lente("0", PosicaoCamera.TRASEIRA, 24f, zoom = 0.6f to 10f, fisicos = listOf("2", "3", "4"))
    private val s24Frontal = lente("1", PosicaoCamera.FRONTAL, 26f, zoom = 1f to 8f)
    private val s24Fisicas = mapOf(
        "2" to lente("2", PosicaoCamera.TRASEIRA, 13.7f), // ultra-wide 0.57x
        "3" to lente("3", PosicaoCamera.TRASEIRA, 24f), // principal (mesma da lógica)
        "4" to lente("4", PosicaoCamera.TRASEIRA, 72f), // tele 3x
    )

    private fun List<PerfilCamera>.porId(id: String) = first { it.id == id }

    @Test
    fun `galaxy S24 gera 3 traseiras via zoom logico e as 2 frontais obrigatorias`() {
        val perfis = MontadorPerfis.montar(listOf(s24Traseira, s24Frontal), s24Fisicas)

        assertEquals(
            listOf(
                IdsCamera.TRAS_ULTRA_WIDE, IdsCamera.TRAS_PRINCIPAL, IdsCamera.TRAS_TELE,
                IdsCamera.FRONTAL_ABERTA, IdsCamera.FRONTAL_FECHADA,
            ),
            perfis.map { it.id },
        )
        assertEquals(
            listOf(
                "Traseira Ultra-Wide 0.6x", "Traseira Principal 1x", "Traseira Telefoto 3x",
                "Frontal Aberta (Wide)", "Frontal Fechada (Padrão)",
            ),
            perfis.map { it.rotulo },
        )
        assertEquals(listOf(0.6f, 1f, 3f, 1f, 1.25f), perfis.map { it.zoom })
        assertEquals(
            listOf(TipoLente.ULTRA_WIDE, TipoLente.PRINCIPAL, TipoLente.TELE, TipoLente.ABERTA, TipoLente.FECHADA),
            perfis.map { it.tipoLente },
        )

        // As 3 traseiras usam a mesma câmera lógica: troca fluida só por CONTROL_ZOOM_RATIO.
        val traseiras = perfis.filter { it.posicao == PosicaoCamera.TRASEIRA }
        assertTrue(traseiras.all { it.idCamera == "0" && it.idFisico == null })
        assertTrue(traseiras[0].mesmaSessaoQue(traseiras[2]))
        assertTrue(traseiras.all { it.temFlash && it.nivelMaximoFlash == 5 })
        assertTrue(traseiras.all { it.resolucoes == Resolucao.PADRAO && it.fps == listOf(24, 30, 60) })

        val frontais = perfis.filter { it.posicao == PosicaoCamera.FRONTAL }
        assertTrue(frontais.all { it.idCamera == "1" && !it.temFlash && it.nivelMaximoFlash == 0 })
        assertTrue(frontais.all { it.fps == listOf(24, 30) && it.orientacaoSensor == 270 })
        assertEquals(listOf(Resolucao.P720, Resolucao.P1080), frontais[0].resolucoes)
    }

    @Test
    fun `faixa e passo de compensacao de exposicao vem da camera aberta em todos os perfis`() {
        val traseira = s24Traseira.copy(minEv = -12, maxEv = 12, passoEv = 0.3333)
        val frontal = s24Frontal.copy(minEv = -8, maxEv = 8, passoEv = 0.5)
        val perfis = MontadorPerfis.montar(listOf(traseira, frontal), s24Fisicas)

        val traseiras = perfis.filter { it.posicao == PosicaoCamera.TRASEIRA }
        assertEquals(3, traseiras.size)
        assertTrue(traseiras.all { it.minEv == -12 && it.maxEv == 12 && it.passoEv == 0.3333 })
        val frontais = perfis.filter { it.posicao == PosicaoCamera.FRONTAL }
        assertTrue(frontais.all { it.minEv == -8 && it.maxEv == 8 && it.passoEv == 0.5 })

        // Sem dados de compensação (padrão do DadosLente): faixa vazia = não suportado.
        val semEv = MontadorPerfis.montar(listOf(s24Traseira, s24Frontal), s24Fisicas)
        assertTrue(semEv.all { it.minEv == it.maxEv && it.passoEv == 0.0 })
    }

    @Test
    fun `faixa de zoom do usuario depende do alcance da camera e da razao da lente`() {
        val perfis = MontadorPerfis.montar(listOf(s24Traseira, s24Frontal), s24Fisicas)
        // Alcance 10x: tele 3x sobra 3.3x; ultra-wide e principal batem no teto de 8x.
        assertEquals(3.3f, perfis.porId(IdsCamera.TRAS_TELE).zoomMaximoUsuario, 1e-4f)
        assertEquals(8f, perfis.porId(IdsCamera.TRAS_PRINCIPAL).zoomMaximoUsuario, 1e-4f)
        assertEquals(8f, perfis.porId(IdsCamera.TRAS_ULTRA_WIDE).zoomMaximoUsuario, 1e-4f)
        // Frontal fechada (1.25x) em câmera que alcança 8x: 6.4x.
        assertEquals(6.4f, perfis.porId(IdsCamera.FRONTAL_FECHADA).zoomMaximoUsuario, 1e-4f)
        // Sem faixa de zoom nem recorte digital (API < 30 sem zoom): sem suporte.
        val semZoom = MontadorPerfis.montar(listOf(lente("0", PosicaoCamera.TRASEIRA, 24f, zoomDigital = 1f), s24Frontal))
        assertEquals(1f, semZoom.porId(IdsCamera.TRAS_PRINCIPAL).zoomMaximoUsuario, 0f)
    }

    @Test
    fun `sem caracteristicas fisicas a ultra-wide vem do zoom minimo da camera logica`() {
        val semFisicos = s24Traseira.copy(idsFisicos = emptyList())
        val perfis = MontadorPerfis.montar(listOf(semFisicos, s24Frontal))

        val ultra = perfis.porId(IdsCamera.TRAS_ULTRA_WIDE)
        assertEquals(0.6f, ultra.zoom)
        assertEquals("0", ultra.idCamera)
        assertEquals("Traseira Ultra-Wide 0.6x", ultra.rotulo)
        assertEquals(listOf(IdsCamera.TRAS_ULTRA_WIDE, IdsCamera.TRAS_PRINCIPAL), perfis.filter { it.posicao == PosicaoCamera.TRASEIRA }.map { it.id })
    }

    @Test
    fun `lentes abertas no cameraIdList e tambem fisicas aparecem uma unica vez`() {
        val abertas = listOf(
            s24Traseira,
            s24Frontal,
            lente("2", PosicaoCamera.TRASEIRA, 13.7f), // ultra-wide exposta também como ID aberto
            lente("5", PosicaoCamera.TRASEIRA, 24.5f), // outra "principal" (mesmo campo de visão)
            lente("6", PosicaoCamera.FRONTAL, 26.5f), // frontal duplicada
        )
        val perfis = MontadorPerfis.montar(abertas, s24Fisicas)

        assertEquals(
            listOf(
                IdsCamera.TRAS_ULTRA_WIDE, IdsCamera.TRAS_PRINCIPAL, IdsCamera.TRAS_TELE,
                IdsCamera.FRONTAL_ABERTA, IdsCamera.FRONTAL_FECHADA,
            ),
            perfis.map { it.id },
        )
        assertEquals(perfis.size, perfis.map { it.id }.toSet().size)
        // A ultra-wide prefere o zoom da câmera lógica (troca fluida) ao ID aberto "2".
        assertEquals("0", perfis.porId(IdsCamera.TRAS_ULTRA_WIDE).idCamera)
        assertTrue(perfis.none { it.idCamera == "5" || it.idCamera == "6" })
    }

    @Test
    fun `aparelho antigo sem camera logica abre cada lente pelo proprio ID`() {
        val abertas = listOf(
            lente("0", PosicaoCamera.TRASEIRA, 24f), // API < 30: sem faixa de zoom
            lente("1", PosicaoCamera.FRONTAL, 26f, zoomDigital = 4f),
            lente("2", PosicaoCamera.TRASEIRA, 13f, flash = 0),
            lente("3", PosicaoCamera.TRASEIRA, 52f),
        )
        val perfis = MontadorPerfis.montar(abertas)

        val ultra = perfis.porId(IdsCamera.TRAS_ULTRA_WIDE)
        assertEquals("2", ultra.idCamera)
        assertEquals(1f, ultra.zoom)
        assertEquals("Traseira Ultra-Wide 0.5x", ultra.rotulo)
        assertEquals(false, ultra.temFlash)
        assertEquals(0, ultra.nivelMaximoFlash)

        val tele = perfis.porId(IdsCamera.TRAS_TELE)
        assertEquals("3", tele.idCamera)
        assertEquals("Traseira Telefoto 2x", tele.rotulo)

        // Frontal sem faixa de zoom: Aberta = sensor completo (1x), Fechada = recorte de 1.25x.
        assertEquals(1f, perfis.porId(IdsCamera.FRONTAL_ABERTA).zoom)
        assertEquals(1.25f, perfis.porId(IdsCamera.FRONTAL_FECHADA).zoom)
    }

    @Test
    fun `lente fisica fora da faixa de zoom usa stream fisico da camera logica`() {
        val logica = lente("0", PosicaoCamera.TRASEIRA, 24f, zoom = 1f to 8f, fisicos = listOf("2", "3"))
        val fisicas = mapOf(
            "2" to lente("2", PosicaoCamera.TRASEIRA, 12f),
            "3" to lente("3", PosicaoCamera.TRASEIRA, 24f),
        )
        val perfis = MontadorPerfis.montar(listOf(logica), fisicas)

        assertEquals(listOf(IdsCamera.TRAS_ULTRA_WIDE, IdsCamera.TRAS_PRINCIPAL), perfis.map { it.id })
        val ultra = perfis.porId(IdsCamera.TRAS_ULTRA_WIDE)
        assertEquals("0", ultra.idCamera)
        assertEquals("2", ultra.idFisico)
        assertEquals(1f, ultra.zoom)
        assertNull(perfis.porId(IdsCamera.TRAS_PRINCIPAL).idFisico)
        assertTrue(!ultra.mesmaSessaoQue(perfis.porId(IdsCamera.TRAS_PRINCIPAL)))
    }

    @Test
    fun `segunda tele recebe id e rotulo proprios`() {
        val logica = s24Traseira.copy(zoomMaximo = 100f, idsFisicos = listOf("2", "3", "4", "5"))
        val fisicas = s24Fisicas + ("5" to lente("5", PosicaoCamera.TRASEIRA, 120f))
        val perfis = MontadorPerfis.montar(listOf(logica, s24Frontal), fisicas)

        val teles = perfis.filter { it.tipoLente == TipoLente.TELE }
        assertEquals(listOf(IdsCamera.TRAS_TELE, "${IdsCamera.TRAS_TELE}_2"), teles.map { it.id })
        assertEquals(listOf("Traseira Telefoto 3x", "Traseira Telefoto 5x"), teles.map { it.rotulo })
        assertEquals(listOf(3f, 5f), teles.map { it.zoom })
    }

    @Test
    fun `frontal com zoom minimo abaixo de 0_9 tem Aberta no minimo e Fechada em 1x`() {
        val frontal = lente("1", PosicaoCamera.FRONTAL, 26f, zoom = 0.8f to 8f)
        val perfis = MontadorPerfis.montar(listOf(s24Traseira, frontal), s24Fisicas)
        assertEquals(0.8f, perfis.porId(IdsCamera.FRONTAL_ABERTA).zoom)
        assertEquals(1f, perfis.porId(IdsCamera.FRONTAL_FECHADA).zoom)
    }

    @Test
    fun `frontal sem zoom digital ainda oferece as duas opcoes obrigatorias`() {
        val frontal = lente("1", PosicaoCamera.FRONTAL, 26f, zoomDigital = 1f)
        val perfis = MontadorPerfis.montar(listOf(frontal))
        assertEquals(listOf(IdsCamera.FRONTAL_ABERTA, IdsCamera.FRONTAL_FECHADA), perfis.map { it.id })
        assertEquals(listOf(1f, 1f), perfis.map { it.zoom })
    }

    @Test
    fun `lente frontal extra com outro campo de visao vira perfil adicional`() {
        val abertas = listOf(
            s24Traseira,
            s24Frontal,
            lente("3", PosicaoCamera.FRONTAL, 18f), // frontal grande-angular separada (0.7x)
        )
        val perfis = MontadorPerfis.montar(abertas, s24Fisicas)
        val extra = perfis.porId("frontal_extra")
        assertEquals("Frontal Extra 0.7x", extra.rotulo)
        assertEquals("3", extra.idCamera)
        assertEquals(TipoLente.OUTRA, extra.tipoLente)
        assertEquals(PosicaoCamera.FRONTAL, extra.posicao)
    }

    @Test
    fun `cameras externas sao ignoradas e lista vazia nao quebra`() {
        assertTrue(MontadorPerfis.montar(emptyList()).isEmpty())
        val perfis = MontadorPerfis.montar(listOf(lente("9", null, 30f), s24Frontal))
        assertEquals(listOf(IdsCamera.FRONTAL_ABERTA, IdsCamera.FRONTAL_FECHADA), perfis.map { it.id })
    }

    // ---------------------------------------------------------------- processamento e foco manual

    @Test
    fun `processamento e foco manual vem da camera aberta em todos os perfis`() {
        val traseira = s24Traseira.copy(
            modosEstabilizacao = listOf(ModoEstabilizacao.DESLIGADA, ModoEstabilizacao.OIS, ModoEstabilizacao.EIS),
            modosReducaoRuido = listOf(ModoReducaoRuido.RAPIDA, ModoReducaoRuido.ALTA),
            suportaHdr = true,
            suportaFocoManual = true,
            maxDioptriasFoco = 10.0,
        )
        val perfis = MontadorPerfis.montar(listOf(traseira, s24Frontal), s24Fisicas)

        val traseiras = perfis.filter { it.posicao == PosicaoCamera.TRASEIRA }
        assertEquals(3, traseiras.size)
        assertTrue(
            traseiras.all {
                it.modosEstabilizacao == traseira.modosEstabilizacao &&
                    it.modosReducaoRuido == traseira.modosReducaoRuido &&
                    it.suportaHdr && it.suportaFocoManual && it.maxDioptriasFoco == 10.0
            },
        )
        val frontais = perfis.filter { it.posicao == PosicaoCamera.FRONTAL }
        assertTrue(
            frontais.all {
                it.modosEstabilizacao == listOf(ModoEstabilizacao.DESLIGADA) &&
                    it.modosReducaoRuido == listOf(ModoReducaoRuido.DESLIGADA) &&
                    !it.suportaHdr && !it.suportaFocoManual && it.maxDioptriasFoco == 0.0
            },
        )
    }

    @Test
    fun `estabilizacao sempre inclui desligada e so os modos disponiveis`() {
        assertEquals(listOf(ModoEstabilizacao.DESLIGADA), MontadorPerfis.modosEstabilizacao(false, false))
        assertEquals(
            listOf(ModoEstabilizacao.DESLIGADA, ModoEstabilizacao.EIS),
            MontadorPerfis.modosEstabilizacao(oisDisponivel = false, eisDisponivel = true),
        )
        assertEquals(
            listOf(ModoEstabilizacao.DESLIGADA, ModoEstabilizacao.OIS, ModoEstabilizacao.EIS),
            MontadorPerfis.modosEstabilizacao(oisDisponivel = true, eisDisponivel = true),
        )
    }

    @Test
    fun `reducao de ruido lista so o que o hardware tem`() {
        assertEquals(listOf(ModoReducaoRuido.DESLIGADA), MontadorPerfis.modosReducaoRuido(false, false, false))
        assertEquals(listOf(ModoReducaoRuido.RAPIDA), MontadorPerfis.modosReducaoRuido(false, true, false))
        assertEquals(ModoReducaoRuido.entries.toList(), MontadorPerfis.modosReducaoRuido(true, true, true))
    }

    @Test
    fun `foco manual exige AF desligavel e lente de foco variavel`() {
        assertEquals(10.0, MontadorPerfis.maxDioptriasFocoManual(10f, afOffDisponivel = true), 0.0)
        assertEquals(0.0, MontadorPerfis.maxDioptriasFocoManual(0f, afOffDisponivel = true), 0.0) // foco fixo
        assertEquals(0.0, MontadorPerfis.maxDioptriasFocoManual(null, afOffDisponivel = true), 0.0)
        assertEquals(0.0, MontadorPerfis.maxDioptriasFocoManual(10f, afOffDisponivel = false), 0.0)
    }

    // ---------------------------------------------------------------- 4K60

    @Test
    fun `fps maximo vem da duracao minima do quadro e zero nao restringe`() {
        assertNull(MontadorPerfis.fpsMaximo(0L))
        assertEquals(60, MontadorPerfis.fpsMaximo(16_666_667L))
        assertEquals(30, MontadorPerfis.fpsMaximo(33_333_333L))
    }

    @Test
    fun `4K60 so e oferecido se o sensor declarar suporte`() {
        val limitada = s24Traseira.copy(fpsMaximoPorResolucao = mapOf(Resolucao.UHD_4K to 30, Resolucao.P1080 to 60))
        val perfil = MontadorPerfis.montar(listOf(limitada, s24Frontal), s24Fisicas).porId(IdsCamera.TRAS_PRINCIPAL)
        assertEquals(listOf(24, 30), perfil.fpsPara(Resolucao.UHD_4K))
        assertEquals(listOf(24, 30, 60), perfil.fpsPara(Resolucao.P1080))
        assertEquals("sem duração informada não restringe", listOf(24, 30, 60), perfil.fpsPara(Resolucao.P720))
    }

    // ---------------------------------------------------------------- regras auxiliares

    @Test
    fun `filtra resolucoes padrao e usa reserva quando nenhuma existe`() {
        assertEquals(Resolucao.PADRAO, MontadorPerfis.filtrarResolucoes(resolucoesTraseira))
        assertEquals(
            listOf(Resolucao(1600, 1200)),
            MontadorPerfis.filtrarResolucoes(listOf(Resolucao(4000, 3000), Resolucao(1600, 1200), Resolucao(800, 600))),
        )
        assertEquals(
            listOf(Resolucao(2560, 1440)),
            MontadorPerfis.filtrarResolucoes(listOf(Resolucao(4000, 3000), Resolucao(2560, 1440))),
        )
        assertTrue(MontadorPerfis.filtrarResolucoes(emptyList()).isEmpty())
    }

    @Test
    fun `fps suportados derivam das faixas do AE`() {
        assertEquals(listOf(24, 30, 60), MontadorPerfis.fpsSuportados(fpsTraseira))
        assertEquals(listOf(24, 30), MontadorPerfis.fpsSuportados(listOf(FaixaFps(15, 30))))
        assertEquals(listOf(30), MontadorPerfis.fpsSuportados(emptyList()))
        assertEquals(listOf(30), MontadorPerfis.fpsSuportados(listOf(FaixaFps(7, 15))))
    }

    @Test
    fun `escolhe faixa de fps fixa e depois a de maior minimo`() {
        assertEquals(FaixaFps(30, 30), MontadorPerfis.escolherFaixaFps(fpsTraseira, 30))
        assertEquals(FaixaFps(24, 30), MontadorPerfis.escolherFaixaFps(listOf(FaixaFps(15, 30), FaixaFps(24, 30)), 30))
        assertEquals(FaixaFps(15, 30), MontadorPerfis.escolherFaixaFps(listOf(FaixaFps(15, 30), FaixaFps(7, 60)), 24))
        assertNull(MontadorPerfis.escolherFaixaFps(listOf(FaixaFps(15, 30)), 60))
    }

    @Test
    fun `nivel maximo do flash respeita API 35 e ausencia de flash`() {
        assertEquals(0, MontadorPerfis.nivelMaximoFlashEfetivo(35, temFlash = false, maximoTorchApi35 = 5, maximoInfoApi33 = 5))
        assertEquals(1, MontadorPerfis.nivelMaximoFlashEfetivo(34, temFlash = true, maximoTorchApi35 = null, maximoInfoApi33 = 5))
        assertEquals(1, MontadorPerfis.nivelMaximoFlashEfetivo(26, temFlash = true, maximoTorchApi35 = null, maximoInfoApi33 = null))
        assertEquals(5, MontadorPerfis.nivelMaximoFlashEfetivo(35, temFlash = true, maximoTorchApi35 = 5, maximoInfoApi33 = 1))
        assertEquals(4, MontadorPerfis.nivelMaximoFlashEfetivo(36, temFlash = true, maximoTorchApi35 = null, maximoInfoApi33 = 4))
        assertEquals(1, MontadorPerfis.nivelMaximoFlashEfetivo(35, temFlash = true, maximoTorchApi35 = 0, maximoInfoApi33 = null))
    }

    @Test
    fun `Galaxy S24 com torch de sessao nivel 1 so liga e desliga mesmo com nivel 5 do CameraManager`() {
        // dumpsys media.camera no S24+ (Android 17): torchStrengthMaxLevel = 1 e
        // info.strengthMaximumLevel = 5 (este vale só para CameraManager.turnOnTorchWithStrengthLevel,
        // não para FLASH_STRENGTH_LEVEL no RepeatingRequest).
        assertEquals(1, MontadorPerfis.nivelMaximoFlashEfetivo(37, temFlash = true, maximoTorchApi35 = 1, maximoInfoApi33 = 5))
    }

    @Test
    fun `fator de rotulo arredonda e formata sem zeros sobrando`() {
        assertEquals("0.6x", MontadorPerfis.formatarFator(MontadorPerfis.arredondarFator(0.571)))
        assertEquals("1x", MontadorPerfis.formatarFator(MontadorPerfis.arredondarFator(1.02)))
        assertEquals("1.3x", MontadorPerfis.formatarFator(MontadorPerfis.arredondarFator(1.27)))
        assertEquals("3x", MontadorPerfis.formatarFator(MontadorPerfis.arredondarFator(2.9)))
        assertEquals("5x", MontadorPerfis.formatarFator(MontadorPerfis.arredondarFator(4.8)))
        assertEquals("2.5x", MontadorPerfis.formatarFator(MontadorPerfis.arredondarFator(2.6)))
    }
}
