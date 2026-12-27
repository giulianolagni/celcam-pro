package com.celcampro.rede

import com.celcampro.dominio.MaquinaEstadoWebcam
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import java.io.BufferedReader
import java.net.Socket

/** Handshake de PIN com sockets reais; `ehIsento` desligado para exigir PIN também em loopback. */
class ServidorStreamPinTest {

    private val servidor = ServidorStream(
        MaquinaEstadoWebcam(), {}, PORTA_VIDEO, PORTA_CONTROLE, portaAudio = PORTA_AUDIO,
        pinAtual = { "042917" }, ehIsento = { false }, prazoAutenticacaoMs = 500,
    )
    private val abertos = mutableListOf<Socket>()

    @Before
    fun preparar() {
        aguardarPortasLivres(PORTA_VIDEO, PORTA_CONTROLE, PORTA_AUDIO)
        servidor.iniciar()
    }

    @After
    fun encerrar() {
        abertos.forEach { runCatching { it.close() } }
        servidor.parar()
    }

    private fun conectar(porta: Int) = Socket("127.0.0.1", porta).also {
        it.soTimeout = 5_000
        abertos += it
    }

    private fun Socket.enviar(texto: String) = getOutputStream().write(texto.toByteArray())

    private fun Socket.linhas() = getInputStream().bufferedReader(Charsets.UTF_8)

    private fun BufferedReader.campos(): Map<*, *> = JsonMini.analisar(readLine() ?: error("conexão fechada")) as Map<*, *>

    private fun autenticado(): Pair<Socket, BufferedReader> {
        val s = conectar(PORTA_CONTROLE)
        val entrada = s.linhas()
        s.enviar("{\"tipo\":\"autenticar\",\"pin\":\"042917\"}\n{\"tipo\":\"ping\",\"t\":1}\n")
        assertEquals("autenticacao_ok", entrada.campos()["tipo"])
        return s to entrada
    }

    private fun recusado(envio: String?, codigo: String) {
        val s = conectar(PORTA_CONTROLE)
        val entrada = s.linhas()
        if (envio != null) s.enviar(envio)
        assertEquals(codigo, entrada.campos()["codigo"])
        assertNull(entrada.readLine())
    }

    @Test
    fun pinCertoLiberaEMensagemJuntoNaoSePerde() {
        val (s, entrada) = autenticado()
        var msg = entrada.campos()
        assertEquals("estado_sync", msg["tipo"])
        assertEquals(1L, msg["seq"])
        while (msg["tipo"] != "pong") msg = entrada.campos()
        s.enviar("{\"tipo\":\"autenticar\",\"pin\":\"042917\"}\n")
        while (msg["tipo"] != "autenticacao_ok") msg = entrada.campos()
    }

    @Test
    fun recusasNaoDerrubamASessaoAutenticada() {
        val (s, entrada) = autenticado()
        recusado("{\"tipo\":\"autenticar\",\"pin\":\"000000\"}\n", "pin_invalido")
        recusado("{\"tipo\":\"autenticar\",\"pin\":42917}\n", "pin_invalido")
        recusado("{\"tipo\":\"ping\"}\n", "autenticacao_obrigatoria")
        recusado(null, "autenticacao_obrigatoria") // prazo esgotado
        s.enviar("{\"tipo\":\"ping\",\"t\":9}\n")
        var msg = entrada.campos()
        while (msg["t"] != 9L) msg = entrada.campos()
    }

    @Test
    fun videoEAudioSemSessaoSaoFechadosSemDados() {
        assertEquals(-1, conectar(PORTA_VIDEO).getInputStream().read())
        assertEquals(-1, conectar(PORTA_AUDIO).getInputStream().read())
    }

    @Test
    fun videoLiberadoParaOIpDaSessaoAutenticada() {
        val (_, entrada) = autenticado()
        entrada.campos() // estado_sync: a sessão já está registrada
        conectar(PORTA_VIDEO)
        val limite = System.currentTimeMillis() + 5_000
        while (!servidor.videoConectado.value) {
            check(System.currentTimeMillis() < limite) { "vídeo não foi liberado" }
            Thread.sleep(10)
        }
    }

    private companion object {
        const val PORTA_VIDEO = 36544
        const val PORTA_CONTROLE = 36545
        const val PORTA_AUDIO = 36546
    }
}
