package com.celcampro.dominio

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class MaquinaEstadoWebcamTest {

    private val todasResolucoes = Resolucao.PADRAO
    private val ate1080 = listOf(Resolucao.P480, Resolucao.P720, Resolucao.P1080)

    private fun perfil(
        id: String,
        posicao: PosicaoCamera,
        tipo: TipoLente,
        temFlash: Boolean = posicao == PosicaoCamera.TRASEIRA,
        maximo: Int = if (temFlash) 5 else 0,
        resolucoes: List<Resolucao> = todasResolucoes,
        fps: List<Int> = listOf(24, 30, 60),
        minEv: Int = -12,
        maxEv: Int = 12,
        passoEv: Double = 0.3333,
    ) = PerfilCamera(
        id = id, rotulo = id, posicao = posicao, tipoLente = tipo, zoom = 1f, temFlash = temFlash,
        nivelMaximoFlash = maximo, resolucoes = resolucoes, fps = fps, idCamera = "0",
        minEv = minEv, maxEv = maxEv, passoEv = passoEv,
    )

    /** Galaxy S24: 3 traseiras + 2 frontais. */
    private val camerasS24 = listOf(
        perfil(IdsCamera.TRAS_ULTRA_WIDE, PosicaoCamera.TRASEIRA, TipoLente.ULTRA_WIDE),
        perfil(IdsCamera.TRAS_PRINCIPAL, PosicaoCamera.TRASEIRA, TipoLente.PRINCIPAL),
        perfil(IdsCamera.TRAS_TELE, PosicaoCamera.TRASEIRA, TipoLente.TELE, resolucoes = ate1080),
        perfil(IdsCamera.FRONTAL_ABERTA, PosicaoCamera.FRONTAL, TipoLente.ABERTA, resolucoes = ate1080, fps = listOf(24, 30)),
        perfil(IdsCamera.FRONTAL_FECHADA, PosicaoCamera.FRONTAL, TipoLente.FECHADA, resolucoes = ate1080, fps = listOf(24, 30)),
    )

    private lateinit var maquina: MaquinaEstadoWebcam
    private val estado get() = maquina.atual

    @Before
    fun preparar() {
        maquina = MaquinaEstadoWebcam()
        maquina.definirCameras(camerasS24)
    }

    // ---------------------------------------------------------------- câmeras

    @Test
    fun `definir cameras ativa a principal traseira por padrao com flash de 5 niveis`() {
        assertEquals(IdsCamera.TRAS_PRINCIPAL, estado.cameraAtiva)
        assertEquals(EstadoFlash(ligado = false, nivel = 1, maximo = 5), estado.flash)
        assertEquals(5, estado.cameras.size)
    }

    @Test
    fun `redefinir cameras mantem a ativa se ainda existir e cai para a principal se sumir`() {
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        maquina.definirCameras(camerasS24)
        assertEquals(IdsCamera.TRAS_TELE, estado.cameraAtiva)
        maquina.definirCameras(camerasS24.filterNot { it.id == IdsCamera.TRAS_TELE })
        assertEquals(IdsCamera.TRAS_PRINCIPAL, estado.cameraAtiva)
    }

    @Test
    fun `aparelho so com frontal ativa a frontal`() {
        val m = MaquinaEstadoWebcam()
        m.definirCameras(camerasS24.filter { it.posicao == PosicaoCamera.FRONTAL })
        assertEquals(IdsCamera.FRONTAL_ABERTA, m.atual.cameraAtiva)
        assertEquals(0, m.atual.flash.maximo)
        val erro = m.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(CodigoErro.CAMERA_INDISPONIVEL, erro?.codigo)
    }

    @Test
    fun `inverter usa frontal fechada por padrao e lembra a ultima lente de cada lado`() {
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertNull(maquina.aplicar(ComandoWebcam.InverterCamera))
        assertEquals(IdsCamera.FRONTAL_FECHADA, estado.cameraAtiva)

        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.FRONTAL_ABERTA))
        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(IdsCamera.TRAS_TELE, estado.cameraAtiva)

        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(IdsCamera.FRONTAL_ABERTA, estado.cameraAtiva)
    }

    @Test
    fun `trocar para camera inexistente gera camera_indisponivel e nao muda o estado`() {
        val antes = estado
        val erro = maquina.aplicar(ComandoWebcam.TrocarCamera("tras_macro"))
        assertNotNull(erro)
        assertEquals(CodigoErro.CAMERA_INDISPONIVEL, erro!!.codigo)
        assertEquals("trocar_camera", erro.comando)
        assertEquals(antes, estado)
    }

    @Test
    fun `trocar para frontal desliga o flash e zera o maximo e a volta restaura o maximo`() {
        maquina.aplicar(ComandoWebcam.ConfigFlash(ligado = true, nivel = 4))
        assertEquals(EstadoFlash(true, 4, 5), estado.flash)

        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertFalse(estado.flash.ligado)
        assertEquals(0, estado.flash.maximo)

        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(EstadoFlash(ligado = false, nivel = 4, maximo = 5), estado.flash)
    }

    @Test
    fun `trocar entre traseiras com flash mantem o torch ligado e limita o nivel ao maximo da lente`() {
        val cameras = camerasS24.map { if (it.id == IdsCamera.TRAS_TELE) it.copy(nivelMaximoFlash = 3) else it }
        maquina.definirCameras(cameras)
        maquina.aplicar(ComandoWebcam.ConfigFlash(ligado = true, nivel = 5))
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(EstadoFlash(ligado = true, nivel = 3, maximo = 3), estado.flash)
    }

    @Test
    fun `trocar de camera volta o foco para continuo`() {
        maquina.aplicar(ComandoWebcam.FocoPonto(0.3, 0.3))
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_ULTRA_WIDE))
        assertEquals(EstadoFoco(ModoFoco.CONTINUO), estado.foco)
    }

    // ---------------------------------------------------------------- flash

    @Test
    fun `config_flash em camera sem flash gera nao_suportado`() {
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.FRONTAL_ABERTA))
        val erro = maquina.aplicar(ComandoWebcam.ConfigFlash(ligado = true))
        assertEquals(CodigoErro.NAO_SUPORTADO, erro?.codigo)
        assertFalse(estado.flash.ligado)
    }

    @Test
    fun `config_flash com nivel fora da faixa aplica o ligado e mantem o nivel`() {
        maquina.aplicar(ComandoWebcam.ConfigFlash(nivel = 2))
        val erro = maquina.aplicar(ComandoWebcam.ConfigFlash(ligado = true, nivel = 9))
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
        assertEquals(EstadoFlash(ligado = true, nivel = 2, maximo = 5), estado.flash)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, maquina.aplicar(ComandoWebcam.ConfigFlash(nivel = 0))?.codigo)
    }

    // ---------------------------------------------------------------- Ring Light × Dim

    @Test
    fun `ligar ring light desliga o dim e eleva o brilho da tela`() {
        maquina.aplicar(ComandoWebcam.ConfigDim(ligado = true, timerS = 30))
        assertEquals(EstadoWebcam.BRILHO_DIM, estado.brilhoTelaDesejado)

        maquina.aplicar(ComandoWebcam.ConfigRingLight(ligado = true))
        assertTrue(estado.ringLight.ligado)
        assertFalse(estado.dim.ligado)
        assertEquals(30, estado.dim.timerS)
        assertEquals(EstadoWebcam.BRILHO_RING_LIGHT, estado.brilhoTelaDesejado)
    }

    @Test
    fun `ligar dim desliga o ring light e baixa o brilho`() {
        maquina.aplicar(ComandoWebcam.ConfigRingLight(ligado = true))
        maquina.aplicar(ComandoWebcam.ConfigDim(ligado = true))
        assertFalse(estado.ringLight.ligado)
        assertTrue(estado.dim.ligado)
        assertEquals(EstadoWebcam.BRILHO_DIM, estado.brilhoTelaDesejado)

        maquina.aplicar(ComandoWebcam.ConfigDim(ligado = false))
        assertNull(estado.brilhoTelaDesejado)
    }

    @Test
    fun `ring light valida faixas e aplica os campos validos`() {
        val erro = maquina.aplicar(
            ComandoWebcam.ConfigRingLight(brilho = 5, espessura = 60, temperatura = TemperaturaCor.QUENTE),
        )
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
        assertEquals(80, estado.ringLight.brilho)
        assertEquals(60, estado.ringLight.espessura)
        assertEquals(3200, estado.ringLight.kelvin)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, maquina.aplicar(ComandoWebcam.ConfigRingLight(espessura = 0))?.codigo)
        assertNull(maquina.aplicar(ComandoWebcam.ConfigRingLight(brilho = 100, temperatura = TemperaturaCor.FRIA)))
        assertEquals(6500, estado.ringLight.kelvin)
    }

    @Test
    fun `config_dim rejeita timer invalido`() {
        val erro = maquina.aplicar(ComandoWebcam.ConfigDim(ligado = true, timerS = 45))
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
        assertEquals(EstadoDim(ligado = true, timerS = 0), estado.dim)
    }

    // ---------------------------------------------------------------- vídeo

    @Test
    fun `config_video aplica resolucao fps e bitrate suportados`() {
        assertNull(maquina.aplicar(ComandoWebcam.ConfigVideo(1280, 720, 60, 10000)))
        assertEquals(ParametrosVideo(1280, 720, 60, 10000), estado.video)
    }

    @Test
    fun `config_video rejeita resolucao fora da camera e largura sem altura`() {
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        val erro = maquina.aplicar(ComandoWebcam.ConfigVideo(largura = 3840, altura = 2160, bitrateKbps = 18000))
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
        assertEquals(Resolucao.P1080, estado.video.resolucao)
        assertEquals(18000, estado.video.bitrateKbps)

        assertEquals(CodigoErro.COMANDO_INVALIDO, maquina.aplicar(ComandoWebcam.ConfigVideo(largura = 1280))?.codigo)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, maquina.aplicar(ComandoWebcam.ConfigVideo(bitrateKbps = 7000))?.codigo)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, maquina.aplicar(ComandoWebcam.ConfigVideo(fps = 25))?.codigo)
    }

    @Test
    fun `config_bitrate aplica valor livre da faixa ABR preservando resolucao e fps`() {
        val antes = estado.video
        assertNull(maquina.aplicar(ComandoWebcam.ConfigBitrate(3250)))
        assertEquals(antes.copy(bitrateKbps = 3250), estado.video)
        assertNull(maquina.aplicar(ComandoWebcam.ConfigBitrate(500)))
        assertNull(maquina.aplicar(ComandoWebcam.ConfigBitrate(50000)))
    }

    @Test
    fun `config_bitrate fora da faixa gera valor_fora_da_faixa e mantem o bitrate`() {
        maquina.aplicar(ComandoWebcam.ConfigBitrate(4000))
        for (invalido in listOf(0, 499, 50001, -1)) {
            val erro = maquina.aplicar(ComandoWebcam.ConfigBitrate(invalido))
            assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
            assertEquals("config_bitrate", erro?.comando)
        }
        assertEquals(4000, estado.video.bitrateKbps)
    }

    @Test
    fun `trocar de camera ajusta resolucao e fps para os suportados pela nova lente`() {
        maquina.aplicar(ComandoWebcam.ConfigVideo(3840, 2160, 60))
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(ParametrosVideo(1920, 1080, 60, 5000), estado.video)

        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(ParametrosVideo(1920, 1080, 30, 5000), estado.video)
    }

    @Test
    fun `config_video aceita os bitrates de 4K60`() {
        for (kbps in listOf(30000, 45000)) {
            assertNull(maquina.aplicar(ComandoWebcam.ConfigVideo(bitrateKbps = kbps)))
            assertEquals(kbps, estado.video.bitrateKbps)
        }
    }

    @Test
    fun `codec hevc sem suporte gera nao_suportado e aplica os demais campos`() {
        val erro = maquina.aplicar(ComandoWebcam.ConfigVideo(bitrateKbps = 10000, codec = CodecVideo.HEVC))
        assertEquals(CodigoErro.NAO_SUPORTADO, erro?.codigo)
        assertEquals("config_video", erro?.comando)
        assertEquals(CodecVideo.H264, estado.video.codec)
        assertEquals(10000, estado.video.bitrateKbps)
    }

    @Test
    fun `codecs suportados sobrevivem a troca de camera e ao video efetivo`() {
        maquina.definirCodecsSuportados(listOf(CodecVideo.HEVC))
        val ambos = listOf(CodecVideo.H264, CodecVideo.HEVC)
        assertEquals(ambos, estado.video.codecsSuportados)

        assertNull(maquina.aplicar(ComandoWebcam.ConfigVideo(codec = CodecVideo.HEVC)))
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(CodecVideo.HEVC, estado.video.codec)
        assertEquals(ambos, estado.video.codecsSuportados)

        maquina.atualizarVideoEfetivo(ParametrosVideo())
        assertEquals(CodecVideo.H264, estado.video.codec)
        assertEquals(ambos, estado.video.codecsSuportados)

        maquina.aplicar(ComandoWebcam.ConfigVideo(codec = CodecVideo.HEVC))
        maquina.definirCodecsSuportados(emptyList())
        assertEquals(CodecVideo.H264, estado.video.codec)
    }

    @Test
    fun `4K sem 60 fps no sensor reduz o fps herdado e recusa o pedido explicito`() {
        maquina.definirCameras(camerasS24.map { it.copy(fpsMaximoPorResolucao = mapOf(Resolucao.UHD_4K to 30)) })
        maquina.aplicar(ComandoWebcam.ConfigVideo(fps = 60))
        assertNull(maquina.aplicar(ComandoWebcam.ConfigVideo(3840, 2160)))
        assertEquals(30, estado.video.fps)

        val erro = maquina.aplicar(ComandoWebcam.ConfigVideo(fps = 60))
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
        assertEquals(30, estado.video.fps)
    }

    @Test
    fun `trocar para lente sem 4K60 reduz o fps`() {
        maquina.definirCameras(
            camerasS24.map {
                if (it.id == IdsCamera.TRAS_ULTRA_WIDE) it.copy(fpsMaximoPorResolucao = mapOf(Resolucao.UHD_4K to 30)) else it
            },
        )
        assertNull(maquina.aplicar(ComandoWebcam.ConfigVideo(3840, 2160, 60)))
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_ULTRA_WIDE))
        assertEquals(Resolucao.UHD_4K, estado.video.resolucao)
        assertEquals(30, estado.video.fps)
    }

    // ---------------------------------------------------------------- visuais

    @Test
    fun `alternar grid cicla na ordem do protocolo e aceita modo explicito`() {
        maquina.aplicar(ComandoWebcam.AlternarGrid())
        assertEquals(ModoGrid.TERCOS, estado.grid)
        maquina.aplicar(ComandoWebcam.AlternarGrid())
        assertEquals(ModoGrid.MIRA_TERCOS, estado.grid)
        maquina.aplicar(ComandoWebcam.AlternarGrid())
        assertEquals(ModoGrid.DESLIGADO, estado.grid)
        maquina.aplicar(ComandoWebcam.AlternarGrid(ModoGrid.MIRA_TERCOS))
        assertEquals(ModoGrid.MIRA_TERCOS, estado.grid)
    }

    @Test
    fun `alternar espelho inverte so o eixo pedido`() {
        maquina.aplicar(ComandoWebcam.AlternarEspelho(EixoEspelho.HORIZONTAL))
        assertEquals(EstadoEspelho(horizontal = true, vertical = false), estado.espelho)
        maquina.aplicar(ComandoWebcam.AlternarEspelho(EixoEspelho.VERTICAL))
        maquina.aplicar(ComandoWebcam.AlternarEspelho(EixoEspelho.HORIZONTAL))
        assertEquals(EstadoEspelho(horizontal = false, vertical = true), estado.espelho)
    }

    @Test
    fun `orientacao parcial e rotacao validada`() {
        maquina.aplicar(ComandoWebcam.ConfigOrientacao(enquadramento = Enquadramento.FILL))
        assertEquals(EstadoOrientacao(ModoOrientacao.AUTOMATICO, Enquadramento.FILL, 0), estado.orientacao)
        assertNull(maquina.atualizarRotacao(270))
        assertEquals(270, estado.orientacao.rotacaoGraus)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, maquina.atualizarRotacao(45)?.codigo)
        assertEquals(270, estado.orientacao.rotacaoGraus)
    }

    // ---------------------------------------------------------------- foco

    @Test
    fun `foco por ponto gera estados distintos mesmo no mesmo lugar`() {
        maquina.aplicar(ComandoWebcam.FocoPonto(0.62, 0.40, OrigemFoco.CELULAR))
        val primeiro = estado.foco
        assertEquals(ModoFoco.PONTO, primeiro.modo)
        assertEquals(OrigemFoco.CELULAR, primeiro.ponto?.origem)

        maquina.aplicar(ComandoWebcam.FocoPonto(0.62, 0.40, OrigemFoco.CELULAR))
        assertNotEquals(primeiro, estado.foco)
        assertTrue(estado.foco.ponto!!.sequencia > primeiro.ponto!!.sequencia)
    }

    @Test
    fun `foco fora da faixa gera erro e nao altera o modo`() {
        val erro = maquina.aplicar(ComandoWebcam.FocoPonto(1.2, 0.5))
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
        assertEquals(ModoFoco.CONTINUO, estado.foco.modo)
        assertNotNull(maquina.aplicar(ComandoWebcam.FocoPonto(Double.NaN, 0.5)))
    }

    @Test
    fun `travar destravar e voltar ao foco automatico`() {
        maquina.aplicar(ComandoWebcam.FocoPonto(0.5, 0.5))
        maquina.aplicar(ComandoWebcam.FocoTravar())
        assertEquals(ModoFoco.TRAVADO, estado.foco.modo)
        maquina.aplicar(ComandoWebcam.FocoTravar(travar = false))
        assertEquals(EstadoFoco(ModoFoco.CONTINUO), estado.foco)

        maquina.aplicar(ComandoWebcam.FocoPonto(0.1, 0.9))
        maquina.aplicar(ComandoWebcam.FocoAuto)
        assertEquals(EstadoFoco(ModoFoco.CONTINUO), estado.foco)
    }

    // ---------------------------------------------------------------- foco manual e processamento

    /** Todas as lentes completas, exceto a frontal aberta (sem OIS, ALTA, HDR nem foco manual). */
    private val camerasPro = camerasS24.map {
        if (it.id == IdsCamera.FRONTAL_ABERTA) {
            it.copy(
                modosEstabilizacao = listOf(ModoEstabilizacao.DESLIGADA, ModoEstabilizacao.EIS),
                modosReducaoRuido = listOf(ModoReducaoRuido.DESLIGADA, ModoReducaoRuido.RAPIDA),
            )
        } else {
            it.copy(
                modosEstabilizacao = ModoEstabilizacao.entries,
                modosReducaoRuido = ModoReducaoRuido.entries,
                suportaHdr = true,
                suportaFocoManual = true,
                maxDioptriasFoco = 10.0,
            )
        }
    }

    @Test
    fun `foco manual aplica a distancia e a faixa sobrevive a auto trava e ponto`() {
        maquina.definirCameras(camerasPro)
        assertNull(maquina.aplicar(ComandoWebcam.FocoPonto(0.5, 0.5)))
        assertNull(maquina.aplicar(ComandoWebcam.ConfigFocoManual(4.0)))
        val manual = EstadoFoco(ModoFoco.MANUAL, null, 4.0, 10.0, true)
        assertEquals(manual, estado.foco)

        maquina.aplicar(ComandoWebcam.FocoTravar())
        assertEquals(manual.copy(modo = ModoFoco.TRAVADO), estado.foco)
        maquina.aplicar(ComandoWebcam.FocoTravar(travar = false))
        assertEquals(manual.copy(modo = ModoFoco.CONTINUO), estado.foco)
        maquina.aplicar(ComandoWebcam.FocoPonto(0.1, 0.1))
        assertEquals(10.0, estado.foco.maxDioptrias, 0.0)
        assertEquals(4.0, estado.foco.distanciaDioptrias, 0.0)
        maquina.aplicar(ComandoWebcam.FocoAuto)
        assertEquals(manual.copy(modo = ModoFoco.CONTINUO), estado.foco)
    }

    @Test
    fun `config_foco_manual segue a precedencia de erros e mantem o foco`() {
        maquina.definirCameras(camerasPro)
        for (invalida in listOf(-0.1, 10.1)) {
            val erro = maquina.aplicar(ComandoWebcam.ConfigFocoManual(invalida))
            assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
            assertEquals("config_foco_manual", erro?.comando)
        }
        assertEquals(ModoFoco.CONTINUO, estado.foco.modo)

        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.FRONTAL_ABERTA))
        assertEquals(CodigoErro.NAO_SUPORTADO, maquina.aplicar(ComandoWebcam.ConfigFocoManual(99.0))?.codigo)
        assertEquals(
            CodigoErro.COMANDO_INVALIDO,
            maquina.aplicar(ComandoWebcam.ConfigFocoManual(Double.POSITIVE_INFINITY))?.codigo,
        )
        assertEquals(EstadoFoco(), estado.foco)
    }

    @Test
    fun `config_processamento parcial aplica os campos suportados e recusa os demais`() {
        maquina.definirCameras(camerasPro)
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.FRONTAL_ABERTA))
        val erro = maquina.aplicar(
            ComandoWebcam.ConfigProcessamento(ModoEstabilizacao.OIS, ModoReducaoRuido.DESLIGADA, hdr = true),
        )
        assertEquals(CodigoErro.NAO_SUPORTADO, erro?.codigo)
        assertEquals("config_processamento", erro?.comando)
        assertEquals(ModoEstabilizacao.DESLIGADA, estado.processamento.estabilizacao)
        assertEquals(ModoReducaoRuido.DESLIGADA, estado.processamento.reducaoRuido)
        assertFalse(estado.processamento.hdr)

        assertNull(maquina.aplicar(ComandoWebcam.ConfigProcessamento(estabilizacao = ModoEstabilizacao.EIS, hdr = false)))
        assertEquals(ModoEstabilizacao.EIS, estado.processamento.estabilizacao)
        assertEquals(ModoReducaoRuido.DESLIGADA, estado.processamento.reducaoRuido)
    }

    @Test
    fun `trocar de camera reseta foco manual e processamento e redefinir a mesma preserva`() {
        maquina.definirCameras(camerasPro)
        maquina.aplicar(ComandoWebcam.ConfigFocoManual(2.0))
        maquina.aplicar(ComandoWebcam.ConfigProcessamento(ModoEstabilizacao.OIS, ModoReducaoRuido.ALTA, true))
        val foco = estado.foco
        val processamento = estado.processamento
        maquina.definirCameras(camerasPro)
        assertEquals(foco, estado.foco)
        assertEquals(processamento, estado.processamento)

        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(EstadoFoco(ModoFoco.CONTINUO, null, 0.0, 10.0, true), estado.foco)
        assertEquals(ModoEstabilizacao.DESLIGADA, estado.processamento.estabilizacao)
        assertEquals(ModoReducaoRuido.RAPIDA, estado.processamento.reducaoRuido)
        assertFalse(estado.processamento.hdr)

        maquina.definirCameras(emptyList())
        assertEquals(EstadoFoco(), estado.foco)
        assertEquals(EstadoProcessamento(), estado.processamento)
    }

    // ---------------------------------------------------------------- exposição (EV)

    @Test
    fun `exposicao inicial reflete a faixa e o passo da camera ativa com ev zero`() {
        assertEquals(EstadoExposicao(ev = 0, minEv = -12, maxEv = 12, passo = 0.3333), estado.exposicao)
        assertTrue(estado.exposicao.suportada)
    }

    @Test
    fun `config_exposicao aplica ev dentro da faixa incluindo os limites`() {
        assertNull(maquina.aplicar(ComandoWebcam.ConfigExposicao(3)))
        assertEquals(3, estado.exposicao.ev)
        assertNull(maquina.aplicar(ComandoWebcam.ConfigExposicao(-12)))
        assertEquals(-12, estado.exposicao.ev)
        assertNull(maquina.aplicar(ComandoWebcam.ConfigExposicao(12)))
        assertEquals(12, estado.exposicao.ev)
        assertNull(maquina.aplicar(ComandoWebcam.ConfigExposicao(0)))
        assertEquals(0, estado.exposicao.ev)
    }

    @Test
    fun `config_exposicao fora da faixa gera valor_fora_da_faixa e mantem o ev`() {
        maquina.aplicar(ComandoWebcam.ConfigExposicao(4))
        for (invalido in listOf(13, -13, Int.MAX_VALUE, Int.MIN_VALUE)) {
            val erro = maquina.aplicar(ComandoWebcam.ConfigExposicao(invalido))
            assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
            assertEquals("config_exposicao", erro?.comando)
            assertEquals(4, estado.exposicao.ev)
        }
    }

    @Test
    fun `config_exposicao em camera sem compensacao gera nao_suportado`() {
        val semEv = camerasS24.map { if (it.id == IdsCamera.FRONTAL_ABERTA) it.copy(minEv = 0, maxEv = 0, passoEv = 0.0) else it }
        maquina.definirCameras(semEv)
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.FRONTAL_ABERTA))
        assertEquals(EstadoExposicao(0, 0, 0, 0.0), estado.exposicao)
        assertFalse(estado.exposicao.suportada)

        val erro = maquina.aplicar(ComandoWebcam.ConfigExposicao(1))
        assertEquals(CodigoErro.NAO_SUPORTADO, erro?.codigo)
        assertEquals(0, estado.exposicao.ev)
        // Sem suporte, até o ev 0 é recusado (a checagem de suporte vem antes da faixa).
        assertEquals(CodigoErro.NAO_SUPORTADO, maquina.aplicar(ComandoWebcam.ConfigExposicao(0))?.codigo)
    }

    @Test
    fun `trocar de camera reseta o ev para zero e adota a faixa da nova lente`() {
        maquina.aplicar(ComandoWebcam.ConfigExposicao(6))
        val cameras = camerasS24.map {
            if (it.id == IdsCamera.TRAS_TELE) it.copy(minEv = -4, maxEv = 4, passoEv = 0.5) else it
        }
        maquina.definirCameras(cameras)
        assertEquals("redefinir a mesma câmera ativa mantém o ev", 6, estado.exposicao.ev)

        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(EstadoExposicao(ev = 0, minEv = -4, maxEv = 4, passo = 0.5), estado.exposicao)

        maquina.aplicar(ComandoWebcam.ConfigExposicao(2))
        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(0, estado.exposicao.ev)
    }

    private fun comZoom(maximo: Float, vararg semZoom: String) = camerasS24.map {
        it.copy(zoomMaximoUsuario = if (it.id in semZoom) 1f else maximo)
    }

    @Test
    fun `zoom inicial reflete a faixa da camera ativa e config_zoom aplica incluindo os limites`() {
        assertEquals("sem zoomMaximoUsuario a câmera não suporta", EstadoZoom(), estado.zoom)
        maquina.definirCameras(comZoom(4f))
        assertEquals(EstadoZoom(atual = 1.0, min = 1.0, max = 4.0), estado.zoom)
        for (v in listOf(2.5, 4.0, 1.0)) {
            assertNull(maquina.aplicar(ComandoWebcam.ConfigZoom(v)))
            assertEquals(v, estado.zoom.atual, 0.0)
        }
    }

    @Test
    fun `config_zoom fora da faixa ou nao finito gera valor_fora_da_faixa e mantem o zoom`() {
        maquina.definirCameras(comZoom(4f))
        maquina.aplicar(ComandoWebcam.ConfigZoom(2.0))
        for (invalido in listOf(0.99, 4.01, -1.0, Double.NaN, Double.POSITIVE_INFINITY)) {
            val erro = maquina.aplicar(ComandoWebcam.ConfigZoom(invalido))
            assertEquals("$invalido", CodigoErro.VALOR_FORA_DA_FAIXA, erro?.codigo)
            assertEquals("config_zoom", erro?.comando)
            assertEquals(2.0, estado.zoom.atual, 0.0)
        }
    }

    @Test
    fun `config_zoom em camera sem zoom gera nao_suportado antes de checar a faixa`() {
        maquina.definirCameras(comZoom(4f, IdsCamera.FRONTAL_ABERTA))
        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.FRONTAL_ABERTA))
        assertFalse(estado.zoom.suportado)
        assertEquals(CodigoErro.NAO_SUPORTADO, maquina.aplicar(ComandoWebcam.ConfigZoom(1.0))?.codigo)
        assertEquals(CodigoErro.NAO_SUPORTADO, maquina.aplicar(ComandoWebcam.ConfigZoom(99.0))?.codigo)
        assertEquals(EstadoZoom(), estado.zoom)
    }

    @Test
    fun `trocar ou inverter camera reseta o zoom para 1 e adota a faixa da nova lente`() {
        val cameras = camerasS24.map {
            it.copy(zoomMaximoUsuario = if (it.id == IdsCamera.TRAS_TELE) 3.3f else 8f)
        }
        maquina.definirCameras(cameras)
        maquina.aplicar(ComandoWebcam.ConfigZoom(5.0))
        maquina.definirCameras(cameras)
        assertEquals("redefinir a mesma câmera ativa mantém o zoom", 5.0, estado.zoom.atual, 0.0)

        maquina.aplicar(ComandoWebcam.TrocarCamera(IdsCamera.TRAS_TELE))
        assertEquals(EstadoZoom(atual = 1.0, min = 1.0, max = 3.299999952316284), estado.zoom)

        maquina.aplicar(ComandoWebcam.ConfigZoom(3.0))
        maquina.aplicar(ComandoWebcam.InverterCamera)
        assertEquals(1.0, estado.zoom.atual, 0.0)
    }

    @Test
    fun `ev e mantido em foco_auto foco por ponto e travar foco`() {
        maquina.aplicar(ComandoWebcam.ConfigExposicao(-5))
        maquina.aplicar(ComandoWebcam.FocoPonto(0.2, 0.8))
        assertEquals(-5, estado.exposicao.ev)
        maquina.aplicar(ComandoWebcam.FocoTravar())
        assertEquals(-5, estado.exposicao.ev)
        maquina.aplicar(ComandoWebcam.FocoAuto)
        assertEquals(-5, estado.exposicao.ev)
    }

    @Test
    fun `rotulo de ev usa sinal explicito uma casa e zero sem sinal`() {
        fun rotulo(ev: Int, passo: Double) = EstadoExposicao(ev, -12, 12, passo).rotulo
        assertEquals("0.0 EV", rotulo(0, 0.3333))
        assertEquals("+0.5 EV", rotulo(1, 0.5))
        assertEquals("-1.5 EV", rotulo(-3, 0.5))
        assertEquals("+1.0 EV", rotulo(3, 0.3333))
        assertEquals("-0.3 EV", rotulo(-1, 0.3333))
        assertEquals("+2.0 EV", rotulo(2, 1.0))
        // Valores que arredondam para zero não mostram "-0.0".
        assertEquals("0.0 EV", EstadoExposicao.formatarEv(-0.04))
    }

    // ---------------------------------------------------------------- telemetria e fluxo

    @Test
    fun `protecao termica so muda por comando e a telemetria a preserva`() {
        assertEquals(true, estado.dispositivo.protecaoTermicaAtiva)
        assertNull(maquina.aplicar(ComandoWebcam.ConfigProtecaoTermica(false)))
        maquina.atualizarDispositivo(EstadoDispositivo(temperaturaC = 44.0, alertaTermico = AlertaTermico.QUENTE))
        assertEquals(false, estado.dispositivo.protecaoTermicaAtiva)
        assertEquals(AlertaTermico.QUENTE, estado.dispositivo.alertaTermico)
    }

    @Test
    fun `telemetria limita a bateria a 0 a 100`() {
        maquina.atualizarDispositivo(EstadoDispositivo(bateriaPct = 130, carregando = true, temperaturaC = 33.5, conexao = TipoConexao.USB))
        assertEquals(EstadoDispositivo(100, true, 33.5, TipoConexao.USB), estado.dispositivo)
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun `estado emite cada alteracao para os observadores`() = runTest {
        val vistos = mutableListOf<EstadoWebcam>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { maquina.estado.collect { vistos += it } }

        maquina.aplicar(ComandoWebcam.ConfigRingLight(ligado = true))
        maquina.aplicar(ComandoWebcam.ConfigDim(ligado = true))

        assertEquals(3, vistos.size)
        assertTrue(vistos[1].ringLight.ligado)
        assertTrue(vistos[2].dim.ligado && !vistos[2].ringLight.ligado)
    }
}
