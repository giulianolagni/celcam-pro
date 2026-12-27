package com.celcampro.rede

import com.celcampro.dominio.IdsCamera
import com.celcampro.dominio.MaquinaEstadoWebcam
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.PosicaoCamera
import com.celcampro.dominio.Resolucao
import com.celcampro.dominio.TipoConexao
import com.celcampro.dominio.TipoLente
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.DataInputStream
import java.net.Socket
import java.util.concurrent.atomic.AtomicInteger

/** Testa o [ServidorStream] com sockets reais em loopback (portas altas para não colidir com o app). */
class ServidorStreamTest {

    private val maquina = MaquinaEstadoWebcam()
    private val pedidosIdr = AtomicInteger()
    private lateinit var servidor: ServidorStream
    private val abertos = mutableListOf<Socket>()

    @Before
    fun preparar() {
        maquina.definirCameras(
            listOf(
                PerfilCamera(
                    IdsCamera.TRAS_PRINCIPAL, "Traseira", PosicaoCamera.TRASEIRA, TipoLente.PRINCIPAL, 1f, true, 5,
                    listOf(Resolucao.P720, Resolucao.P1080), listOf(24, 30), "0",
                ),
            ),
        )
        servidor = ServidorStream(
            maquina, { pedidosIdr.incrementAndGet() }, PORTA_VIDEO, PORTA_CONTROLE, portaAudio = PORTA_AUDIO,
        )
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

    private fun Socket.linhas() = getInputStream().bufferedReader(Charsets.UTF_8)

    @Suppress("UNCHECKED_CAST")
    private fun java.io.BufferedReader.proxima(): Map<String, Any?> =
        JsonMini.analisar(readLine() ?: error("conexão fechada")) as Map<String, Any?>

    private fun Socket.enviar(texto: String) {
        getOutputStream().write(texto.toByteArray())
        getOutputStream().flush()
    }

    @Test
    fun controleEnviaEstadoSyncAoConectarEResponde() {
        val s = conectar(PORTA_CONTROLE)
        val entrada = s.linhas()

        val inicial = entrada.proxima()
        assertEquals("estado_sync", inicial["tipo"])
        assertEquals(1L, inicial["seq"])
        assertEquals(IdsCamera.TRAS_PRINCIPAL, inicial["camera_ativa"])

        s.enviar("{\"tipo\":\"ping\",\"t\":1700000000123}\r\n")
        var msg = entrada.proxima()
        // Um estado_sync pode se intercalar (conexão -> observador); procura o pong.
        while (msg["tipo"] != "pong") msg = entrada.proxima()
        assertEquals(1700000000123L, msg["t"])
    }

    @Test
    fun comandoAlteraEstadoEViraNovoEstadoSync() {
        val s = conectar(PORTA_CONTROLE)
        val entrada = s.linhas()
        entrada.proxima() // estado inicial

        s.enviar("{\"tipo\":\"alternar_grid\",\"modo\":\"tercos\"}\n")
        var msg = entrada.proxima()
        while (msg["grid"] != "tercos") msg = entrada.proxima()
        assertTrue((msg["seq"] as Long) >= 2)
        assertEquals("tercos", maquina.atual.grid.valor)
    }

    @Test
    fun comandoInvalidoGeraErroESyncMesmoSemMudancaDeEstado() {
        val s = conectar(PORTA_CONTROLE)
        val entrada = s.linhas()
        entrada.proxima()

        s.enviar("{\"tipo\":\"trocar_camera\",\"camera_id\":\"nao_existe\"}\n")
        var msg = entrada.proxima()
        while (msg["tipo"] != "erro") msg = entrada.proxima()
        assertEquals("camera_indisponivel", msg["codigo"])
        assertEquals("trocar_camera", msg["comando"])
        // E o estado_sync que confirma o estado real vem depois do erro.
        var sync = entrada.proxima()
        while (sync["tipo"] != "estado_sync") sync = entrada.proxima()
        assertEquals(IdsCamera.TRAS_PRINCIPAL, sync["camera_ativa"])
    }

    @Test
    fun linhaInvalidaNaoFechaAConexao() {
        val s = conectar(PORTA_CONTROLE)
        val entrada = s.linhas()
        entrada.proxima()
        s.enviar("isso nao e json\n\n{\"sem\":\"tipo\"}\n{\"tipo\":\"ping\",\"t\":7}\n")
        var msg = entrada.proxima()
        while (msg["tipo"] != "pong") msg = entrada.proxima()
        assertEquals(7L, msg["t"])
    }

    @Test
    fun conexaoPorLoopbackContaComoUsbENovaConexaoSubstituiAAnterior() {
        val primeira = conectar(PORTA_CONTROLE)
        primeira.linhas().proxima()
        assertEquals(TipoConexao.USB, servidor.conexao.value)
        assertTrue(servidor.controleConectado.value)

        val segunda = conectar(PORTA_CONTROLE)
        assertEquals("estado_sync", segunda.linhas().proxima()["tipo"])
        // A primeira foi fechada pelo servidor: leitura chega ao fim do fluxo.
        val fim = try {
            primeira.getInputStream().readAllBytes()
            true
        } catch (e: java.io.IOException) {
            true
        }
        assertTrue(fim)
    }

    @Test
    fun eventoFocoChegaAoPc() {
        val s = conectar(PORTA_CONTROLE)
        val entrada = s.linhas()
        entrada.proxima()
        esperar { servidor.controleConectado.value }
        servidor.enviarEventoFoco(0.62, 0.4, com.celcampro.dominio.OrigemFoco.CELULAR, com.celcampro.dominio.ResultadoFoco.FOCADO)
        var msg = entrada.proxima()
        while (msg["tipo"] != "evento_foco") msg = entrada.proxima()
        assertEquals(0.62, msg["x"])
        assertEquals("celular", msg["origem"])
        assertEquals("focado", msg["resultado"])
    }

    // ------------------------------------------------------------ vídeo

    private fun lerFrame(entrada: DataInputStream): FrameVideo {
        val cab = ByteArray(15).also { entrada.readFully(it) }
        val n = java.nio.ByteBuffer.wrap(cab).int
        val corpo = ByteArray(n).also { entrada.readFully(it) }
        return DecodificadorFrames().alimentar(cab + corpo).single()
    }

    private fun esperar(condicao: () -> Boolean) {
        val limite = System.currentTimeMillis() + 5_000
        while (!condicao()) {
            check(System.currentTimeMillis() < limite) { "tempo esgotado" }
            Thread.sleep(10)
        }
    }

    @Test
    fun clienteNovoRecebeSpsPpsEmCachePedeIdrEIgnoraPAteOIdr() {
        val config = byteArrayOf(0, 0, 0, 1, 0x67, 0x42, 0, 0, 0, 1, 0x68, 0xCE.toByte())
        servidor.publicarFrame(TipoFrame.CONFIG, 0, config)

        val s = conectar(PORTA_VIDEO)
        val entrada = DataInputStream(s.getInputStream())
        esperar { servidor.videoConectado.value && pedidosIdr.get() >= 1 }

        val primeiro = lerFrame(entrada)
        assertEquals(TipoFrame.CONFIG, primeiro.tipo)
        assertArrayEquals(config, primeiro.payload)

        maquina.atualizarRotacao(90)
        servidor.publicarFrame(TipoFrame.P, 10, byteArrayOf(9, 9)) // antes do IDR: não vai
        servidor.publicarFrame(TipoFrame.IDR, 20, byteArrayOf(0x65, 0x88.toByte(), 0x84.toByte()))
        servidor.publicarFrame(TipoFrame.P, 30, byteArrayOf(0x41, 1))

        val idr = lerFrame(entrada)
        assertEquals(FrameVideo(TipoFrame.IDR, 20, 90, byteArrayOf(0x65, 0x88.toByte(), 0x84.toByte())), idr)
        val p = lerFrame(entrada)
        assertEquals(FrameVideo(TipoFrame.P, 30, 90, byteArrayOf(0x41, 1)), p)
    }

    @Test
    fun clienteLentoPerdePendentesEPedeNovoIdr() {
        val s = conectar(PORTA_VIDEO)
        esperar { servidor.videoConectado.value }
        val antes = pedidosIdr.get()
        servidor.publicarFrame(TipoFrame.IDR, 1, byteArrayOf(1))
        // Sem ninguém lendo, o socket do cliente enche e a fila interna transborda.
        val grande = ByteArray(256 * 1024)
        repeat(400) { servidor.publicarFrame(TipoFrame.P, 2L + it, grande) }
        esperar { pedidosIdr.get() > antes }
        assertTrue(s.isConnected)
    }

    private companion object {
        const val PORTA_VIDEO = 35544
        const val PORTA_CONTROLE = 35545
        const val PORTA_AUDIO = 35546
    }
}
