package com.celcampro.rede

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/*
 * Codec puro (JVM, sem Android e sem I/O) do canal de áudio (porta 5546) do protocolo CelCam Pro v1.
 * Contrato: `protocolo/PROTOCOLO.md`, seção 1.1.
 *
 * Pacote: `[4B magic "CCAU"][8B timestamp_us][4B tamanho_payload][payload PCM s16le]`. Cabeçalho em
 * big-endian (como o resto do protocolo); as amostras do payload são little-endian.
 */

object ProtocoloAudio {
    const val PORTA = 5546

    /** `"CCAU"` em ASCII. */
    val MAGIC = byteArrayOf(0x43, 0x43, 0x41, 0x55)

    /** `magic` (4) + `timestamp_us` (8) + `tamanho_payload` (4). */
    const val TAMANHO_CABECALHO = 16

    const val TAMANHO_MAXIMO_PAYLOAD = 65_536

    const val TAXA_HZ = 48_000
    const val CANAIS = 1
    const val BYTES_POR_AMOSTRA = 2

    /** Duração de cada pacote enviado pelo celular. */
    const val DURACAO_PACOTE_MS = 20
    const val AMOSTRAS_POR_PACOTE = TAXA_HZ * DURACAO_PACOTE_MS / 1000 // 960
    const val TAMANHO_PACOTE_PCM = AMOSTRAS_POR_PACOTE * BYTES_POR_AMOSTRA * CANAIS // 1920
    const val DURACAO_PACOTE_US = DURACAO_PACOTE_MS * 1000L

    /** Duração (us) de [bytesPcm] bytes de PCM no formato fixo do protocolo. */
    fun duracaoUs(bytesPcm: Int): Long =
        bytesPcm.toLong() * 1_000_000L / (TAXA_HZ * BYTES_POR_AMOSTRA * CANAIS)
}

class PacoteAudio(val timestampUs: Long, val pcm: ByteArray) {
    override fun equals(other: Any?): Boolean =
        other is PacoteAudio && timestampUs == other.timestampUs && pcm.contentEquals(other.pcm)

    override fun hashCode(): Int = timestampUs.hashCode() * 31 + pcm.contentHashCode()

    override fun toString(): String = "PacoteAudio(ts=$timestampUs, ${pcm.size}B)"
}

object CodecAudio {
    private const val TAMANHO = ProtocoloAudio.TAMANHO_CABECALHO

    private fun validarTamanho(tamanhoPcm: Int) {
        if (tamanhoPcm <= 0 || tamanhoPcm > ProtocoloAudio.TAMANHO_MAXIMO_PAYLOAD || tamanhoPcm % 2 != 0) {
            throw ErroProtocolo("tamanho_payload de áudio inválido: $tamanhoPcm")
        }
    }

    /**
     * Aloca o pacote completo (`16 + tamanhoPcm` bytes) com o cabeçalho preenchido; o chamador copia
     * o PCM a partir de [ProtocoloAudio.TAMANHO_CABECALHO].
     */
    fun prepararPacote(timestampUs: Long, tamanhoPcm: Int): ByteArray {
        validarTamanho(tamanhoPcm)
        val bytes = ByteArray(TAMANHO + tamanhoPcm)
        ByteBuffer.wrap(bytes).order(ByteOrder.BIG_ENDIAN)
            .put(ProtocoloAudio.MAGIC)
            .putLong(timestampUs)
            .putInt(tamanhoPcm)
        return bytes
    }

    fun codificar(pacote: PacoteAudio): ByteArray =
        codificar(pacote.timestampUs, pacote.pcm, pacote.pcm.size)

    /** Serializa os primeiros [tamanho] bytes de [pcm]. */
    fun codificar(timestampUs: Long, pcm: ByteArray, tamanho: Int = pcm.size): ByteArray {
        require(tamanho <= pcm.size) { "tamanho maior que o PCM fornecido" }
        val bytes = prepararPacote(timestampUs, tamanho)
        System.arraycopy(pcm, 0, bytes, TAMANHO, tamanho)
        return bytes
    }
}

/**
 * Acumula bytes e extrai pacotes completos, robusto a fragmentação TCP (um pacote em vários
 * `recv`, vários pacotes em um `recv`). Usado nos testes; o servidor só escreve.
 */
class DecodificadorPacotesAudio {
    private val buffer = ByteArrayOutputStream()
    private var pendente = ByteArray(0)

    val bytesPendentes: Int get() = pendente.size

    @Throws(ErroProtocolo::class)
    fun alimentar(dados: ByteArray, inicio: Int = 0, tamanho: Int = dados.size - inicio): List<PacoteAudio> {
        buffer.reset()
        buffer.write(pendente)
        buffer.write(dados, inicio, tamanho)
        val todos = buffer.toByteArray()
        val pacotes = mutableListOf<PacoteAudio>()
        var pos = 0
        while (todos.size - pos >= ProtocoloAudio.TAMANHO_CABECALHO) {
            val cab = ByteBuffer.wrap(todos, pos, ProtocoloAudio.TAMANHO_CABECALHO).order(ByteOrder.BIG_ENDIAN)
            val magic = ByteArray(ProtocoloAudio.MAGIC.size).also { cab.get(it) }
            if (!magic.contentEquals(ProtocoloAudio.MAGIC)) throw ErroProtocolo("magic de áudio inválido")
            val ts = cab.getLong()
            val n = cab.getInt()
            if (n <= 0 || n > ProtocoloAudio.TAMANHO_MAXIMO_PAYLOAD || n % 2 != 0) {
                throw ErroProtocolo("tamanho_payload de áudio inválido: $n")
            }
            val fim = pos + ProtocoloAudio.TAMANHO_CABECALHO + n
            if (todos.size < fim) break
            pacotes += PacoteAudio(ts, todos.copyOfRange(pos + ProtocoloAudio.TAMANHO_CABECALHO, fim))
            pos = fim
        }
        pendente = todos.copyOfRange(pos, todos.size)
        return pacotes
    }

    fun reiniciar() {
        pendente = ByteArray(0)
    }
}

/**
 * Relógio de amostras do áudio: o timestamp de cada pacote é a base (relógio monotônico do celular
 * no início da captura) mais a duração das amostras já emitidas. Monotônico e sem jitter, também
 * entre trechos de silêncio (mudo) e de captura.
 */
class RelogioAudio(private val baseUs: Long) {
    private var amostrasEmitidas = 0L

    /** Timestamp do próximo pacote com [bytesPcm] bytes de PCM; avança o relógio. */
    fun proximo(bytesPcm: Int): Long {
        val ts = baseUs + amostrasEmitidas * 1_000_000L / ProtocoloAudio.TAXA_HZ
        amostrasEmitidas += bytesPcm / (ProtocoloAudio.BYTES_POR_AMOSTRA * ProtocoloAudio.CANAIS)
        return ts
    }
}
