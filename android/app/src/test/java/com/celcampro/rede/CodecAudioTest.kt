package com.celcampro.rede

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** Canal de áudio (porta 5546): cabeçalho `CCAU` + timestamp + tamanho, PCM s16le de 20 ms. */
class CodecAudioTest {

    private fun hex(bytes: ByteArray) = bytes.joinToString(" ") { "%02X".format(it) }

    @Test
    fun `constantes do formato fixo do protocolo`() {
        assertEquals(5546, ProtocoloAudio.PORTA)
        assertEquals(16, ProtocoloAudio.TAMANHO_CABECALHO)
        assertEquals(960, ProtocoloAudio.AMOSTRAS_POR_PACOTE)
        assertEquals(1920, ProtocoloAudio.TAMANHO_PACOTE_PCM)
        assertEquals(20_000L, ProtocoloAudio.DURACAO_PACOTE_US)
        assertEquals(20_000L, ProtocoloAudio.duracaoUs(1920))
        assertEquals("CCAU", String(ProtocoloAudio.MAGIC, Charsets.US_ASCII))
    }

    @Test
    fun `pacote do exemplo do protocolo tem os bytes exatos`() {
        val pacote = CodecAudio.codificar(1_000_000L, byteArrayOf(0x00, 0x00, 0xFF.toByte(), 0x7F))
        assertEquals(
            "43 43 41 55 00 00 00 00 00 0F 42 40 00 00 00 04 00 00 FF 7F",
            hex(pacote),
        )
    }

    @Test
    fun `pacote padrao de 20 ms ocupa 1936 bytes e faz ida e volta`() {
        val pcm = ByteArray(ProtocoloAudio.TAMANHO_PACOTE_PCM) { (it * 7).toByte() }
        val bytes = CodecAudio.codificar(PacoteAudio(123_456_789L, pcm))
        assertEquals(1936, bytes.size)
        val lidos = DecodificadorPacotesAudio().alimentar(bytes)
        assertEquals(listOf(PacoteAudio(123_456_789L, pcm)), lidos)
    }

    @Test
    fun `decodificador tolera fragmentacao byte a byte e pacotes colados`() {
        val a = PacoteAudio(0L, ByteArray(6) { 1 })
        val b = PacoteAudio(20_000L, ByteArray(4) { 2 })
        val fluxo = CodecAudio.codificar(a) + CodecAudio.codificar(b)

        val decodificador = DecodificadorPacotesAudio()
        val lidos = mutableListOf<PacoteAudio>()
        for (byte in fluxo) lidos += decodificador.alimentar(byteArrayOf(byte))
        assertEquals(listOf(a, b), lidos)
        assertEquals(0, decodificador.bytesPendentes)

        assertEquals(listOf(a, b), DecodificadorPacotesAudio().alimentar(fluxo))
    }

    @Test
    fun `magic invalido e erro de protocolo`() {
        val bytes = CodecAudio.codificar(0L, ByteArray(4))
        bytes[0] = 'X'.code.toByte()
        try {
            DecodificadorPacotesAudio().alimentar(bytes)
            fail("Era esperado ErroProtocolo")
        } catch (e: ErroProtocolo) {
            assertTrue(e.message!!.contains("magic"))
        }
    }

    @Test
    fun `tamanho de payload invalido e rejeitado ao codificar e ao decodificar`() {
        for (n in listOf(0, 3, ProtocoloAudio.TAMANHO_MAXIMO_PAYLOAD + 2)) {
            try {
                CodecAudio.prepararPacote(0L, n)
                fail("Era esperado ErroProtocolo para $n")
            } catch (e: ErroProtocolo) {
                // esperado
            }
        }
        // Cabeçalho com tamanho ímpar vindo da rede.
        val cab = CodecAudio.prepararPacote(0L, 4).copyOf(ProtocoloAudio.TAMANHO_CABECALHO)
        cab[15] = 3
        try {
            DecodificadorPacotesAudio().alimentar(cab)
            fail("Era esperado ErroProtocolo")
        } catch (e: ErroProtocolo) {
            // esperado
        }
        // O máximo par é aceito.
        assertEquals(
            ProtocoloAudio.TAMANHO_MAXIMO_PAYLOAD + ProtocoloAudio.TAMANHO_CABECALHO,
            CodecAudio.prepararPacote(0L, ProtocoloAudio.TAMANHO_MAXIMO_PAYLOAD).size,
        )
    }

    @Test
    fun `relogio de audio avanca 20 ms por pacote e e monotonico`() {
        val relogio = RelogioAudio(5_000_000L)
        val tempos = List(4) { relogio.proximo(ProtocoloAudio.TAMANHO_PACOTE_PCM) }
        assertEquals(listOf(5_000_000L, 5_020_000L, 5_040_000L, 5_060_000L), tempos)
        // Pacote menor (10 ms) avança proporcionalmente.
        assertEquals(5_080_000L, relogio.proximo(960))
        assertEquals(5_090_000L, relogio.proximo(960))
    }

    @Test
    fun `payload mantem as amostras little endian`() {
        // 0x1234 em s16le = 34 12
        val bytes = CodecAudio.codificar(0L, byteArrayOf(0x34, 0x12))
        assertArrayEquals(byteArrayOf(0x34, 0x12), bytes.copyOfRange(16, 18))
    }
}
