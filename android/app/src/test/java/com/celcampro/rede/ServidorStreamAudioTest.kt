package com.celcampro.rede

import com.celcampro.dominio.MaquinaEstadoWebcam
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.DataInputStream
import java.net.ServerSocket
import java.net.Socket

/** Canal de áudio do [ServidorStream] com sockets reais em loopback. */
class ServidorStreamAudioTest {

    private val abertos = mutableListOf<Socket>()
    private var servidor: ServidorStream? = null

    @After
    fun encerrar() {
        abertos.forEach { runCatching { it.close() } }
        servidor?.parar()
    }

    private fun iniciar(portaAudio: Int = PORTA_AUDIO) = ServidorStream(
        MaquinaEstadoWebcam(), {}, PORTA_VIDEO, PORTA_CONTROLE, portaAudio = portaAudio,
    ).also {
        aguardarPortasLivres(PORTA_VIDEO, PORTA_CONTROLE, PORTA_AUDIO)
        it.iniciar()
        servidor = it
    }

    private fun esperar(condicao: () -> Boolean) {
        val limite = System.currentTimeMillis() + 5_000
        while (!condicao()) {
            check(System.currentTimeMillis() < limite) { "tempo esgotado" }
            Thread.sleep(10)
        }
    }

    private fun lerPacote(entrada: DataInputStream): PacoteAudio {
        val cab = ByteArray(ProtocoloAudio.TAMANHO_CABECALHO).also { entrada.readFully(it) }
        val n = java.nio.ByteBuffer.wrap(cab, 12, 4).int
        val corpo = ByteArray(n).also { entrada.readFully(it) }
        return DecodificadorPacotesAudio().alimentar(cab + corpo).single()
    }

    @Test
    fun `cliente de audio recebe os pacotes publicados na ordem`() {
        val s = iniciar()
        val socket = Socket("127.0.0.1", PORTA_AUDIO).also { it.soTimeout = 5_000; abertos += it }
        esperar { s.audioConectado.value }
        val entrada = DataInputStream(socket.getInputStream())

        val a = ByteArray(ProtocoloAudio.TAMANHO_PACOTE_PCM) { 1 }
        val b = ByteArray(ProtocoloAudio.TAMANHO_PACOTE_PCM) { 2 }
        s.publicarAudio(1_000L, a)
        s.publicarAudio(21_000L, b)

        val p1 = lerPacote(entrada)
        val p2 = lerPacote(entrada)
        assertEquals(1_000L, p1.timestampUs)
        assertArrayEquals(a, p1.pcm)
        assertEquals(21_000L, p2.timestampUs)
        assertArrayEquals(b, p2.pcm)
    }

    @Test
    fun `publicar audio sem cliente nao falha`() {
        val s = iniciar()
        s.publicarAudio(0L, ByteArray(ProtocoloAudio.TAMANHO_PACOTE_PCM))
        assertFalse(s.audioConectado.value)
        assertTrue(s.audioDisponivel)
    }

    @Test
    fun `nova conexao de audio substitui a anterior`() {
        val s = iniciar()
        val primeira = Socket("127.0.0.1", PORTA_AUDIO).also { it.soTimeout = 5_000; abertos += it }
        esperar { s.audioConectado.value }
        val segunda = Socket("127.0.0.1", PORTA_AUDIO).also { it.soTimeout = 5_000; abertos += it }
        // A primeira é fechada pelo servidor (EOF); a segunda passa a receber.
        assertEquals(-1, primeira.getInputStream().read())
        Thread.sleep(100)
        s.publicarAudio(7L, ByteArray(4) { 9 })
        val pacote = lerPacote(DataInputStream(segunda.getInputStream()))
        assertEquals(7L, pacote.timestampUs)
    }

    @Test
    fun `porta de audio ocupada desliga so o audio e o resto do servidor sobe`() {
        ServerSocket(PORTA_AUDIO_OCUPADA).use {
            val s = iniciar(PORTA_AUDIO_OCUPADA)
            assertFalse(s.audioDisponivel)
            // Controle segue funcionando.
            val controle = Socket("127.0.0.1", PORTA_CONTROLE).also { c -> c.soTimeout = 5_000; abertos += c }
            val linha = controle.getInputStream().bufferedReader(Charsets.UTF_8).readLine()
            assertTrue(linha.contains("\"estado_sync\""))
            s.publicarAudio(0L, ByteArray(ProtocoloAudio.TAMANHO_PACOTE_PCM)) // sem efeito, sem exceção
        }
    }

    private companion object {
        const val PORTA_VIDEO = 36544
        const val PORTA_CONTROLE = 36545
        const val PORTA_AUDIO = 36546
        const val PORTA_AUDIO_OCUPADA = 36547
    }
}
