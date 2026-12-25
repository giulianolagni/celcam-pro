package com.celcampro.rede

import com.celcampro.dominio.CodecVideo as CodecVideoDominio
import com.celcampro.dominio.CodigoErro
import com.celcampro.dominio.ParametrosVideo
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.EixoEspelho
import com.celcampro.dominio.Enquadramento
import com.celcampro.dominio.ErroComando
import com.celcampro.dominio.EstadoDispositivo
import com.celcampro.dominio.EstadoExposicao
import com.celcampro.dominio.EstadoFlash
import com.celcampro.dominio.EstadoFoco
import com.celcampro.dominio.EstadoProcessamento
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.EstadoZoom
import com.celcampro.dominio.IdsCamera
import com.celcampro.dominio.ModoEstabilizacao
import com.celcampro.dominio.ModoFoco
import com.celcampro.dominio.ModoGrid
import com.celcampro.dominio.ModoOrientacao
import com.celcampro.dominio.ModoReducaoRuido
import com.celcampro.dominio.OrigemFoco
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.PosicaoCamera
import com.celcampro.dominio.Resolucao
import com.celcampro.dominio.ResultadoFoco
import com.celcampro.dominio.TemperaturaCor
import com.celcampro.dominio.TipoConexao
import com.celcampro.dominio.TipoLente
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class CodecProtocoloTest {

    // ------------------------------------------------------------ vídeo

    private fun hex(vararg b: Int) = ByteArray(b.size) { b[it].toByte() }

    @Test
    fun frameDoExemploDoProtocoloTemOsBytesExatos() {
        val frame = FrameVideo(TipoFrame.IDR, 1_000_000L, 90, hex(0x65, 0x88, 0x84))
        val esperado = hex(
            0x00, 0x00, 0x00, 0x03, // tamanho_payload
            0x01, // tipo IDR
            0x00, 0x00, 0x00, 0x00, 0x00, 0x0F, 0x42, 0x40, // timestamp_us = 1000000
            0x00, 0x5A, // rotacao_graus = 90
            0x65, 0x88, 0x84,
        )
        assertArrayEquals(esperado, CodecVideo.codificar(frame))
    }

    @Test
    fun prepararFramePreencheSoOCabecalho() {
        val bytes = CodecVideo.prepararFrame(TipoFrame.P, 0x0102030405060708L, 270, 4)
        assertEquals(15 + 4, bytes.size)
        assertArrayEquals(
            hex(0, 0, 0, 4, 2, 1, 2, 3, 4, 5, 6, 7, 8, 0x01, 0x0E),
            bytes.copyOfRange(0, 15),
        )
    }

    @Test
    fun framingIdaEVolta() {
        val frames = listOf(
            FrameVideo(TipoFrame.CONFIG, 0, 0, hex(0, 0, 0, 1, 0x67, 0x42, 0, 0, 0, 1, 0x68, 0xCE)),
            FrameVideo(TipoFrame.IDR, 33_333, 90, ByteArray(70_000) { (it % 251).toByte() }),
            FrameVideo(TipoFrame.P, Long.MAX_VALUE, 270, hex(1, 2, 3)),
        )
        val fluxo = frames.map(CodecVideo::codificar).reduce { a, b -> a + b }
        val decodificador = DecodificadorFrames()
        assertEquals(frames, decodificador.alimentar(fluxo))
        assertEquals(0, decodificador.bytesPendentes)
    }

    @Test
    fun payloadsFragmentadosByteAByteEMuitosFramesEmUmaLeitura() {
        val frames = (0 until 5).map { FrameVideo(TipoFrame.P, it * 1000L, 180, ByteArray(it + 1) { b -> b.toByte() }) }
        val fluxo = frames.map(CodecVideo::codificar).reduce { a, b -> a + b }

        val byteAByte = DecodificadorFrames()
        val recebidos = mutableListOf<FrameVideo>()
        for (b in fluxo) recebidos += byteAByte.alimentar(byteArrayOf(b))
        assertEquals(frames, recebidos)

        // Pedaços de tamanho irregular que cortam cabeçalhos e payloads ao meio.
        val irregular = DecodificadorFrames()
        val recebidos2 = mutableListOf<FrameVideo>()
        var pos = 0
        val tamanhos = listOf(3, 14, 1, 20, 7)
        var k = 0
        while (pos < fluxo.size) {
            val n = minOf(tamanhos[k++ % tamanhos.size], fluxo.size - pos)
            recebidos2 += irregular.alimentar(fluxo, pos, n)
            pos += n
        }
        assertEquals(frames, recebidos2)

        // Tudo de uma vez.
        assertEquals(frames, DecodificadorFrames().alimentar(fluxo))
    }

    @Test
    fun cabecalhoInvalidoEhErroDeProtocolo() {
        fun falha(vararg b: Int) = try {
            DecodificadorFrames().alimentar(hex(*b))
            false
        } catch (e: ErroProtocolo) {
            true
        }
        // tamanho 0
        assertTrue(falha(0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        // tamanho > 16 MiB
        assertTrue(falha(0x01, 0x00, 0x00, 0x01, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        // tipo desconhecido
        assertTrue(falha(0, 0, 0, 1, 7, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        // rotação inválida (45)
        assertTrue(falha(0, 0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 45))
    }

    @Test
    fun codificarRejeitaPayloadVazioERotacaoInvalida() {
        try {
            CodecVideo.codificar(FrameVideo(TipoFrame.P, 0, 0, ByteArray(0)))
            fail("payload vazio deveria falhar")
        } catch (_: ErroProtocolo) {
        }
        try {
            CodecVideo.codificar(FrameVideo(TipoFrame.P, 0, 45, hex(1)))
            fail("rotação inválida deveria falhar")
        } catch (_: ErroProtocolo) {
        }
    }

    // ------------------------------------------------------------ linhas NDJSON

    @Test
    fun linhasCompletasIncompletasCrLfEVazias() {
        val d = DecodificadorLinhas()
        assertEquals(emptyList<String>(), d.alimentar("{\"tipo\":\"foco_a".toByteArray()))
        assertEquals(listOf("{\"tipo\":\"foco_auto\"}"), d.alimentar("uto\"}\r\n".toByteArray()).map { it.trimEnd('\r') })
        assertEquals(listOf("", "{\"tipo\":\"ping\"}"), d.alimentar("\n{\"tipo\":\"ping\"}\n".toByteArray()))
    }

    @Test
    fun caractereUtf8MultibyteCortadoEntreLeiturasNaoQuebra() {
        val bytes = "{\"camera_id\":\"Padrão\"}\n".toByteArray(Charsets.UTF_8)
        val corte = bytes.indexOf(0xC3.toByte()) + 1 // no meio do "ã"
        val d = DecodificadorLinhas()
        assertEquals(emptyList<String>(), d.alimentar(bytes, 0, corte))
        assertEquals(listOf("{\"camera_id\":\"Padrão\"}"), d.alimentar(bytes, corte, bytes.size - corte))
    }

    @Test
    fun linhaGigantesDescartadaSemEstourarMemoria() {
        val d = DecodificadorLinhas(maxLinha = 16)
        val lixo = ByteArray(100) { 'a'.code.toByte() }
        assertEquals(emptyList<String>(), d.alimentar(lixo))
        // A linha gigante inteira é descartada; a seguinte volta ao normal.
        assertEquals(listOf("{\"tipo\":\"ping\"}"), d.alimentar("\n{\"tipo\":\"ping\"}\n".toByteArray()).filter { it.isNotEmpty() })
    }

    // ------------------------------------------------------------ comandos PC -> celular

    private fun comando(linha: String): ComandoWebcam {
        val leitura = CodecControle.interpretar(linha)
        assertTrue("esperava comando em $linha, veio $leitura", leitura is LeituraControle.Comando)
        leitura as LeituraControle.Comando
        assertNull("aviso inesperado em $linha", leitura.aviso)
        return leitura.comando
    }

    @Test
    fun todosOsComandosDoProtocoloSaoInterpretados() {
        assertEquals(ComandoWebcam.TrocarCamera("tras_ultra_wide"), comando("""{"tipo":"trocar_camera","camera_id":"tras_ultra_wide"}"""))
        assertEquals(ComandoWebcam.InverterCamera, comando("""{"tipo":"inverter_camera"}"""))
        assertEquals(ComandoWebcam.ConfigFlash(true, 3), comando("""{"tipo":"config_flash","ligado":true,"nivel":3}"""))
        assertEquals(ComandoWebcam.ConfigFlash(nivel = 2), comando("""{"tipo":"config_flash","nivel":2}"""))
        assertEquals(
            ComandoWebcam.ConfigRingLight(true, 90, 50, TemperaturaCor.QUENTE),
            comando("""{"tipo":"config_ring_light","ligado":true,"brilho":90,"espessura":50,"temperatura":"quente"}"""),
        )
        assertEquals(
            ComandoWebcam.ConfigVideo(1280, 720, 60, 10000),
            comando("""{"tipo":"config_video","largura":1280,"altura":720,"fps":60,"bitrate_kbps":10000}"""),
        )
        assertEquals(
            ComandoWebcam.ConfigOrientacao(ModoOrientacao.PAISAGEM, Enquadramento.FILL),
            comando("""{"tipo":"config_orientacao","modo":"paisagem","enquadramento":"fill"}"""),
        )
        assertEquals(ComandoWebcam.AlternarEspelho(EixoEspelho.HORIZONTAL), comando("""{"tipo":"alternar_espelho","eixo":"horizontal"}"""))
        assertEquals(ComandoWebcam.AlternarGrid(ModoGrid.MIRA_TERCOS), comando("""{"tipo":"alternar_grid","modo":"mira_tercos"}"""))
        assertEquals(ComandoWebcam.AlternarGrid(null), comando("""{"tipo":"alternar_grid"}"""))
        assertEquals(ComandoWebcam.ConfigDim(true, 30), comando("""{"tipo":"config_dim","ligado":true,"timer_s":30}"""))
        assertEquals(ComandoWebcam.FocoPonto(0.5, 0.35, OrigemFoco.PC), comando("""{"tipo":"foco_ponto","x":0.5,"y":0.35}"""))
        assertEquals(ComandoWebcam.FocoAuto, comando("""{"tipo":"foco_auto"}"""))
        assertEquals(ComandoWebcam.FocoTravar(true), comando("""{"tipo":"foco_travar","travar":true}"""))
        assertEquals(ComandoWebcam.FocoTravar(false), comando("""{"tipo":"foco_travar","travar":false}"""))
        assertEquals(ComandoWebcam.FocoTravar(true), comando("""{"tipo":"foco_travar"}"""))
        assertEquals(LeituraControle.Ping(1700000000123L), CodecControle.interpretar("""{"tipo":"ping","t":1700000000123}"""))
        assertEquals(LeituraControle.Ping(null), CodecControle.interpretar("""{"tipo":"ping"}"""))
    }

    @Test
    fun numerosInteirosComFracaoZeroEFocoComInteiros() {
        assertEquals(ComandoWebcam.ConfigFlash(nivel = 3), comando("""{"tipo":"config_flash","nivel":3.0}"""))
        assertEquals(ComandoWebcam.FocoPonto(1.0, 0.0, OrigemFoco.PC), comando("""{"tipo":"foco_ponto","x":1,"y":0}"""))
        assertEquals(ComandoWebcam.FocoPonto(0.25, 0.75, OrigemFoco.PC), comando("""{"tipo":"foco_ponto","x":2.5e-1,"y":7.5E-1}"""))
    }

    @Test
    fun camposDesconhecidosEOrdemDosCamposSaoIgnorados() {
        assertEquals(
            ComandoWebcam.FocoAuto,
            comando("""{"extra":{"a":[1,2,{"b":null}]},"tipo":"foco_auto","futuro":"x"}"""),
        )
    }

    @Test
    fun linhasInvalidasSaoIgnoradasSemExcecao() {
        for (linha in listOf("", "   ", "nao e json", "{", "[1,2]", "42", """{"sem_tipo":1}""", """{"tipo":5}""", """{"tipo":"x"} lixo""", "\"texto\"")) {
            assertEquals("linha: $linha", LeituraControle.Ignorada, CodecControle.interpretar(linha))
        }
        // Aninhamento absurdo não estoura a pilha.
        assertEquals(LeituraControle.Ignorada, CodecControle.interpretar("[".repeat(100_000)))
    }

    @Test
    fun tipoDesconhecidoECamposObrigatoriosViramRejeitado() {
        val desconhecido = CodecControle.interpretar("""{"tipo":"explodir"}""") as LeituraControle.Rejeitado
        assertEquals(CodigoErro.COMANDO_INVALIDO, desconhecido.erro.codigo)

        val semCamera = CodecControle.interpretar("""{"tipo":"trocar_camera"}""") as LeituraControle.Rejeitado
        assertEquals(ErroComando(CodigoErro.COMANDO_INVALIDO, semCamera.erro.mensagem, "trocar_camera"), semCamera.erro)

        val semEixo = CodecControle.interpretar("""{"tipo":"alternar_espelho"}""") as LeituraControle.Rejeitado
        assertEquals(CodigoErro.COMANDO_INVALIDO, semEixo.erro.codigo)
        val eixoRuim = CodecControle.interpretar("""{"tipo":"alternar_espelho","eixo":"diagonal"}""") as LeituraControle.Rejeitado
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, eixoRuim.erro.codigo)

        val focoSemY = CodecControle.interpretar("""{"tipo":"foco_ponto","x":0.5}""") as LeituraControle.Rejeitado
        assertEquals("foco_ponto", focoSemY.erro.comando)
        assertTrue(CodecControle.interpretar("""{"tipo":"foco_ponto","x":"0.5","y":0.5}""") is LeituraControle.Rejeitado)
    }

    @Test
    fun campoOpcionalInvalidoEhDescartadoMasOsDemaisSaoAplicados() {
        val l = CodecControle.interpretar("""{"tipo":"config_ring_light","brilho":70,"temperatura":"verde","ligado":"sim"}""")
        l as LeituraControle.Comando
        assertEquals(ComandoWebcam.ConfigRingLight(brilho = 70), l.comando)
        assertEquals(CodigoErro.COMANDO_INVALIDO, l.aviso?.codigo) // primeiro problema encontrado (ligado)

        val fracionado = CodecControle.interpretar("""{"tipo":"config_flash","nivel":2.5}""") as LeituraControle.Comando
        assertEquals(ComandoWebcam.ConfigFlash(), fracionado.comando)
        assertEquals(CodigoErro.COMANDO_INVALIDO, fracionado.aviso?.codigo)

        val enorme = CodecControle.interpretar("""{"tipo":"config_video","fps":99999999999}""") as LeituraControle.Comando
        assertEquals(ComandoWebcam.ConfigVideo(), enorme.comando)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, enorme.aviso?.codigo)
    }

    @Test
    fun valoresForaDaFaixaPassamParaAMaquinaDeEstadoValidar() {
        // O codec só trata tipos; a faixa (brilho 10..100 etc.) é validada pela MaquinaEstadoWebcam.
        assertEquals(ComandoWebcam.ConfigRingLight(brilho = 500), comando("""{"tipo":"config_ring_light","brilho":500}"""))
        assertEquals(ComandoWebcam.FocoPonto(1.5, -1.0, OrigemFoco.PC), comando("""{"tipo":"foco_ponto","x":1.5,"y":-1}"""))
    }

    @Test
    fun configVideoLeCodecOpcionalEBitrates4k() {
        assertEquals(
            ComandoWebcam.ConfigVideo(bitrateKbps = 45000, codec = CodecVideoDominio.HEVC),
            comando("""{"tipo":"config_video","bitrate_kbps":45000,"codec":"hevc"}"""),
        )
        assertEquals(ComandoWebcam.ConfigVideo(codec = CodecVideoDominio.H264), comando("""{"tipo":"config_video","codec":"h264"}"""))
        for ((valor, codigo) in listOf("5" to CodigoErro.COMANDO_INVALIDO, "\"av1\"" to CodigoErro.VALOR_FORA_DA_FAIXA)) {
            val l = CodecControle.interpretar("""{"tipo":"config_video","fps":30,"codec":$valor}""") as LeituraControle.Comando
            assertEquals(ComandoWebcam.ConfigVideo(fps = 30), l.comando)
            assertEquals(codigo, l.aviso?.codigo)
        }
    }

    @Test
    fun estadoSyncEmiteCodecECodecsSuportados() {
        val hevc = estado.copy(
            video = ParametrosVideo(
                3840, 2160, 60, 30000,
                CodecVideoDominio.HEVC, listOf(CodecVideoDominio.H264, CodecVideoDominio.HEVC),
            ),
        )
        val v = analisar(CodecControle.linhaEstadoSync(1, hevc)).obj("video")
        assertEquals("hevc", v["codec"])
        assertEquals(listOf("h264", "hevc"), v["codecs_suportados"])
    }

    // ------------------------------------------------------------ celular -> PC

    private fun perfil(id: String, zoom: Float, posicao: PosicaoCamera, tipo: TipoLente, flash: Int) = PerfilCamera(
        id = id, rotulo = "Rótulo \"$id\" Padrão", posicao = posicao, tipoLente = tipo, zoom = zoom,
        temFlash = flash > 0, nivelMaximoFlash = flash,
        resolucoes = listOf(Resolucao.P720, Resolucao.P1080), fps = listOf(24, 30),
        idCamera = "interno", idFisico = "oculto", orientacaoSensor = 90,
    )

    private val estado = EstadoWebcam(
        cameras = listOf(
            perfil(IdsCamera.TRAS_ULTRA_WIDE, 0.6f, PosicaoCamera.TRASEIRA, TipoLente.ULTRA_WIDE, 5),
            perfil(IdsCamera.FRONTAL_FECHADA, 1.25f, PosicaoCamera.FRONTAL, TipoLente.FECHADA, 0),
        ),
        cameraAtiva = IdsCamera.TRAS_ULTRA_WIDE,
        flash = EstadoFlash(ligado = true, nivel = 3, maximo = 5),
        dispositivo = EstadoDispositivo(87, true, 33.54, TipoConexao.USB),
    )

    @Suppress("UNCHECKED_CAST")
    private fun analisar(bytes: ByteArray): Map<String, Any?> {
        val texto = String(bytes, Charsets.UTF_8)
        assertTrue("termina em \\n", texto.endsWith("\n"))
        assertEquals("uma única linha", 1, texto.count { it == '\n' })
        return JsonMini.analisar(texto.trimEnd('\n')) as Map<String, Any?>
    }

    @Suppress("UNCHECKED_CAST")
    private fun Map<String, Any?>.obj(chave: String) = this[chave] as Map<String, Any?>

    @Test
    fun estadoSyncTemTodosOsCamposDoContratoEFormatosCorretos() {
        val linha = CodecControle.linhaEstadoSync(7, estado)
        val texto = String(linha, Charsets.UTF_8)
        // Inteiros saem como inteiros (nunca 1.0) e o zoom do Float sai limpo.
        assertTrue(texto.contains("\"seq\":7,"))
        assertTrue(texto.contains("\"zoom\":0.6,"))
        assertTrue(texto.contains("\"zoom\":1.25,"))
        assertTrue(texto.contains("\"temperatura_c\":33.5,"))

        val m = analisar(linha)
        assertEquals("estado_sync", m["tipo"])
        assertEquals(1L, m["versao_protocolo"])
        assertEquals(7L, m["seq"])
        assertEquals(IdsCamera.TRAS_ULTRA_WIDE, m["camera_ativa"])
        for (k in listOf("cameras", "flash", "ring_light", "espelho", "grid", "video", "orientacao", "dim", "foco", "exposicao", "zoom", "dispositivo", "processamento")) {
            assertTrue("falta $k", m.containsKey(k))
        }

        @Suppress("UNCHECKED_CAST")
        val cameras = m["cameras"] as List<Map<String, Any?>>
        assertEquals(2, cameras.size)
        assertEquals("Rótulo \"tras_ultra_wide\" Padrão", cameras[0]["rotulo"])
        assertEquals("ultra_wide", cameras[0]["tipo_lente"])
        assertEquals("frontal", cameras[1]["posicao"])
        assertEquals(setOf("id", "rotulo", "posicao", "tipo_lente", "zoom", "tem_flash", "nivel_maximo_flash", "resolucoes", "fps"), cameras[0].keys)
        assertEquals(listOf(24L, 30L), cameras[0]["fps"])

        assertEquals(mapOf("ligado" to true, "nivel" to 3L, "maximo" to 5L), m.obj("flash"))
        assertEquals(5000L, m.obj("ring_light")["kelvin"])
        assertEquals("neutra", m.obj("ring_light")["temperatura"])
        assertEquals("desligado", m["grid"])
        assertEquals(
            mapOf("modo" to "continuo", "distancia_dioptrias" to 0.0, "max_dioptrias" to 0.0, "suportado_manual" to false),
            m.obj("foco"),
        )
        assertEquals(
            mapOf(
                "largura" to 1920L, "altura" to 1080L, "fps" to 30L, "bitrate_kbps" to 5000L,
                "codec" to "h264", "codecs_suportados" to listOf("h264"),
            ),
            m.obj("video"),
        )
        assertEquals(mapOf("modo" to "automatico", "enquadramento" to "fit", "rotacao_graus" to 0L), m.obj("orientacao"))
        assertEquals(mapOf("ligado" to false, "timer_s" to 0L), m.obj("dim"))
        assertEquals(
            mapOf(
                "bateria_pct" to 87L, "carregando" to true, "temperatura_c" to 33.5, "conexao" to "usb",
                "alerta_termico" to "normal", "protecao_termica" to true,
            ),
            m.obj("dispositivo"),
        )
    }

    @Test
    fun estadoSyncLimitaNivelDoFlashQuandoSemFlash() {
        val semFlash = estado.copy(
            cameraAtiva = IdsCamera.FRONTAL_FECHADA,
            // nível "lembrado" de uma lente anterior e maximo = 0
            flash = EstadoFlash(ligado = false, nivel = 5, maximo = 0),
        )
        assertEquals(mapOf("ligado" to false, "nivel" to 1L, "maximo" to 0L), analisar(CodecControle.linhaEstadoSync(1, semFlash)).obj("flash"))

        val acima = estado.copy(flash = EstadoFlash(true, 9, 5))
        assertEquals(5L, analisar(CodecControle.linhaEstadoSync(1, acima)).obj("flash")["nivel"])
    }

    @Test
    fun estadoSyncTemperaturaInvalidaEBateriaForaDaFaixaSaoSaneadas() {
        val ruim = estado.copy(dispositivo = EstadoDispositivo(250, false, Double.NaN, TipoConexao.DESCONHECIDA))
        val d = analisar(CodecControle.linhaEstadoSync(1, ruim)).obj("dispositivo")
        assertEquals(100L, d["bateria_pct"])
        assertEquals(0.0, d["temperatura_c"])
        assertEquals("desconhecida", d["conexao"])
    }

    @Test
    fun estadoSyncEmiteExposicaoComInteirosEPassoArredondado() {
        val comEv = estado.copy(exposicao = EstadoExposicao(ev = -3, minEv = -12, maxEv = 12, passo = 1.0 / 3.0))
        val texto = String(CodecControle.linhaEstadoSync(1, comEv), Charsets.UTF_8)
        // Inteiros saem como inteiros e o passo de 1/3 sai com 4 casas.
        assertTrue(texto, texto.contains("\"exposicao\":{\"ev\":-3,\"min_ev\":-12,\"max_ev\":12,\"passo\":0.3333}"))
        assertEquals(
            mapOf("ev" to -3L, "min_ev" to -12L, "max_ev" to 12L, "passo" to 0.3333),
            analisar(CodecControle.linhaEstadoSync(1, comEv)).obj("exposicao"),
        )
        // Câmera sem compensação: sempre emitido, com faixa vazia.
        assertEquals(
            mapOf("ev" to 0L, "min_ev" to 0L, "max_ev" to 0L, "passo" to 0.0),
            analisar(CodecControle.linhaEstadoSync(2, estado)).obj("exposicao"),
        )
    }

    @Test
    fun configProtecaoTermicaExigeBooleano() {
        assertEquals(ComandoWebcam.ConfigProtecaoTermica(false), comando("""{"tipo":"config_protecao_termica","ativa":false}"""))
        for (linha in listOf("""{"tipo":"config_protecao_termica"}""", """{"tipo":"config_protecao_termica","ativa":"sim"}""")) {
            val r = CodecControle.interpretar(linha) as LeituraControle.Rejeitado
            assertEquals(CodigoErro.COMANDO_INVALIDO, r.erro.codigo)
        }
    }

    @Test
    fun configExposicaoEInterpretadoEExigeEvInteiro() {
        assertEquals(ComandoWebcam.ConfigExposicao(3), comando("""{"tipo":"config_exposicao","ev":3}"""))
        assertEquals(ComandoWebcam.ConfigExposicao(-6), comando("""{"tipo":"config_exposicao","ev":-6.0}"""))
        assertEquals(ComandoWebcam.ConfigExposicao(0), comando("""{"tipo":"config_exposicao","ev":0,"extra":true}"""))

        for (linha in listOf(
            """{"tipo":"config_exposicao"}""",
            """{"tipo":"config_exposicao","ev":1.5}""",
            """{"tipo":"config_exposicao","ev":"2"}""",
            """{"tipo":"config_exposicao","ev":null}""",
            """{"tipo":"config_exposicao","ev":true}""",
        )) {
            val r = CodecControle.interpretar(linha) as LeituraControle.Rejeitado
            assertEquals(linha, CodigoErro.COMANDO_INVALIDO, r.erro.codigo)
            assertEquals("config_exposicao", r.erro.comando)
        }
        val enorme = CodecControle.interpretar("""{"tipo":"config_exposicao","ev":99999999999}""") as LeituraControle.Rejeitado
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, enorme.erro.codigo)
    }

    @Test
    fun interpretaConfigBitrate() {
        assertEquals(ComandoWebcam.ConfigBitrate(3500), comando("""{"tipo":"config_bitrate","bitrate_kbps":3500}"""))
        for (linha in listOf(
            """{"tipo":"config_bitrate"}""",
            """{"tipo":"config_bitrate","bitrate_kbps":"3500"}""",
            """{"tipo":"config_bitrate","bitrate_kbps":null}""",
            """{"tipo":"config_bitrate","bitrate_kbps":1.5}""",
        )) {
            val r = CodecControle.interpretar(linha) as LeituraControle.Rejeitado
            assertEquals(linha, CodigoErro.COMANDO_INVALIDO, r.erro.codigo)
            assertEquals("config_bitrate", r.erro.comando)
        }
    }

    @Test
    fun estadoSyncEmiteZoomComFaixaPadraoSemSuporte() {
        val comZoom = estado.copy(zoom = EstadoZoom(atual = 2.5, min = 1.0, max = 3.2999999523))
        val texto = String(CodecControle.linhaEstadoSync(1, comZoom), Charsets.UTF_8)
        assertTrue(texto, texto.contains("\"zoom\":{\"atual\":2.5,\"min\":1.0,\"max\":3.3}"))
        assertEquals(
            mapOf("atual" to 1.0, "min" to 1.0, "max" to 1.0),
            analisar(CodecControle.linhaEstadoSync(2, estado)).obj("zoom"),
        )
    }

    @Test
    fun configZoomEInterpretadoEExigeNumero() {
        assertEquals(ComandoWebcam.ConfigZoom(2.5), comando("""{"tipo":"config_zoom","zoom":2.5}"""))
        assertEquals(ComandoWebcam.ConfigZoom(3.0), comando("""{"tipo":"config_zoom","zoom":3}"""))
        assertEquals(ComandoWebcam.ConfigZoom(1.0), comando("""{"tipo":"config_zoom","zoom":1.0,"extra":true}"""))

        for (linha in listOf(
            """{"tipo":"config_zoom"}""",
            """{"tipo":"config_zoom","zoom":"2"}""",
            """{"tipo":"config_zoom","zoom":null}""",
            """{"tipo":"config_zoom","zoom":true}""",
        )) {
            val r = CodecControle.interpretar(linha) as LeituraControle.Rejeitado
            assertEquals(linha, CodigoErro.COMANDO_INVALIDO, r.erro.codigo)
            assertEquals("config_zoom", r.erro.comando)
        }
    }

    @Test
    fun interpretaConfigProcessamentoEConfigFocoManual() {
        assertEquals(
            ComandoWebcam.ConfigProcessamento(ModoEstabilizacao.EIS, ModoReducaoRuido.ALTA, true),
            comando("""{"tipo":"config_processamento","estabilizacao":"eis","reducao_ruido":"alta","hdr":true}"""),
        )
        assertEquals(ComandoWebcam.ConfigProcessamento(), comando("""{"tipo":"config_processamento"}"""))
        assertEquals(ComandoWebcam.ConfigFocoManual(4.0), comando("""{"tipo":"config_foco_manual","distancia_dioptrias":4}"""))

        // O aviso do enum inválido tem precedência sobre o do `hdr` mal tipado.
        val l = CodecControle.interpretar("""{"tipo":"config_processamento","hdr":"sim","reducao_ruido":"x"}""")
        l as LeituraControle.Comando
        assertEquals(ComandoWebcam.ConfigProcessamento(), l.comando)
        assertEquals(CodigoErro.VALOR_FORA_DA_FAIXA, l.aviso?.codigo)

        for (linha in listOf(
            """{"tipo":"config_foco_manual"}""",
            """{"tipo":"config_foco_manual","distancia_dioptrias":"2"}""",
        )) {
            val r = CodecControle.interpretar(linha) as LeituraControle.Rejeitado
            assertEquals(linha, CodigoErro.COMANDO_INVALIDO, r.erro.codigo)
        }
    }

    @Test
    fun estadoSyncEmiteProcessamentoEFocoManualIdaEVolta() {
        val pro = estado.copy(
            foco = EstadoFoco(ModoFoco.MANUAL, null, 1.0 / 3.0, 10.0, true),
            processamento = EstadoProcessamento(
                ModoEstabilizacao.OIS, ModoEstabilizacao.entries,
                ModoReducaoRuido.RAPIDA, ModoReducaoRuido.entries,
                hdr = true, hdrSuportado = true,
            ),
        )
        val m = analisar(CodecControle.linhaEstadoSync(1, pro))
        assertEquals(
            mapOf("modo" to "manual", "distancia_dioptrias" to 0.3333, "max_dioptrias" to 10.0, "suportado_manual" to true),
            m.obj("foco"),
        )
        assertEquals(
            mapOf(
                "estabilizacao" to "ois", "estabilizacao_modos" to listOf("desligada", "ois", "eis"),
                "reducao_ruido" to "rapida", "reducao_ruido_modos" to listOf("desligada", "rapida", "alta"),
                "hdr" to true, "hdr_suportado" to true,
            ),
            m.obj("processamento"),
        )
    }

    @Test
    fun outrasMensagensDoCelular() {
        assertEquals(
            mapOf("tipo" to "evento_foco", "x" to 0.62, "y" to 0.4, "origem" to "celular", "resultado" to "focado"),
            analisar(CodecControle.linhaEventoFoco(0.62, 0.4, OrigemFoco.CELULAR, ResultadoFoco.FOCADO)),
        )
        assertEquals(
            mapOf("tipo" to "erro", "codigo" to "camera_indisponivel", "mensagem" to "Falha:\n\"tras_tele\"", "comando" to "trocar_camera"),
            analisar(CodecControle.linhaErro(ErroComando(CodigoErro.CAMERA_INDISPONIVEL, "Falha:\n\"tras_tele\"", "trocar_camera"))),
        )
        assertEquals(
            mapOf("tipo" to "erro", "codigo" to "interno", "mensagem" to "x"),
            analisar(CodecControle.linhaErro(ErroComando(CodigoErro.INTERNO, "x"))),
        )
        assertEquals(mapOf("tipo" to "pong", "t" to 1700000000123L), analisar(CodecControle.linhaPong(1700000000123L)))
        assertEquals(mapOf("tipo" to "pong"), analisar(CodecControle.linhaPong(null)))
    }

    @Test
    fun jsonEscapaControlesEMantemUtf8() {
        val texto = "a\"b\\c\nd\te\u0001ç漢"
        val json = JsonMini.escrever(mapOf("k" to texto))
        assertFalse(json.contains('\n'))
        assertEquals(mapOf("k" to texto), JsonMini.analisar(json))
        assertEquals("""{"k":"\u0001"}""", JsonMini.escrever(mapOf("k" to "\u0001")))
        assertEquals("é😀", (JsonMini.analisar("\"\\u00e9\\ud83d\\ude00\"")))
    }
}
