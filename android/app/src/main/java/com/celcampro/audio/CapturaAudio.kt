package com.celcampro.audio

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.SystemClock
import android.util.Log
import com.celcampro.rede.ProtocoloAudio
import com.celcampro.rede.RelogioAudio

/**
 * Captura do microfone do celular em pacotes PCM de 20 ms (`AudioRecord`, fonte
 * `VOICE_COMMUNICATION`, 48 kHz, mono, `PCM_16BIT`), entregues em [aoPacote] com o timestamp do
 * protocolo (microssegundos, relógio monotônico do celular).
 *
 * - Com [mudo] ligado o microfone é **liberado** e a captura emite pacotes de silêncio na mesma
 *   cadência de 20 ms, para o PC manter o relógio de reprodução (ver `PROTOCOLO.md`, seção 1.1).
 * - [aoPacote] roda na thread de captura e recebe um buffer reaproveitado: quem precisar guardar os
 *   bytes deve copiá-los na hora (o `ServidorStream.publicarAudio` já copia ao montar o pacote).
 * - Falha ao abrir/ler o microfone chama [aoErro] uma vez e encerra a captura; nada aqui mexe em
 *   câmera, encoder ou rede, então o vídeo nunca depende do áudio.
 *
 * A permissão `RECORD_AUDIO` deve ser verificada por quem chama [iniciar].
 */
class CapturaAudio(
    private val aoPacote: (timestampUs: Long, pcm: ByteArray) -> Unit,
    private val aoErro: (mensagem: String) -> Unit,
) {
    @Volatile
    var mudo: Boolean = false

    @Volatile
    private var executando = false

    @Volatile
    private var gravadorAtual: AudioRecord? = null

    private var thread: Thread? = null

    val ativa: Boolean get() = thread != null

    @Synchronized
    fun iniciar(mudoInicial: Boolean) {
        if (thread != null) return
        mudo = mudoInicial
        executando = true
        thread = Thread(::laco, "CapturaAudio").apply {
            priority = Thread.MAX_PRIORITY
            isDaemon = true
            start()
        }
    }

    @Synchronized
    fun parar() {
        val t = thread ?: return
        executando = false
        // Destrava um `read` bloqueado; o próprio laço libera o gravador ao sair.
        runCatching { gravadorAtual?.stop() }
        if (t !== Thread.currentThread()) t.join(ESPERA_PARADA_MS)
        thread = null
    }

    private fun laco() {
        val relogio = RelogioAudio(SystemClock.elapsedRealtimeNanos() / 1000L)
        val buffer = ByteArray(ProtocoloAudio.TAMANHO_PACOTE_PCM)
        val silencio = ByteArray(ProtocoloAudio.TAMANHO_PACOTE_PCM)
        var gravador: AudioRecord? = null
        var proximoNs = System.nanoTime()
        try {
            while (executando) {
                if (mudo) {
                    gravador = liberarGravador(gravador)
                    proximoNs = aguardar(proximoNs)
                    aoPacote(relogio.proximo(silencio.size), silencio)
                } else {
                    if (gravador == null) {
                        gravador = abrirGravador()
                        if (gravador == null) {
                            falhar("Não foi possível abrir o microfone")
                            return
                        }
                        gravadorAtual = gravador
                    }
                    if (!lerPacote(gravador, buffer)) {
                        if (executando) falhar("Falha ao ler o microfone")
                        return
                    }
                    if (!executando) return
                    aoPacote(relogio.proximo(buffer.size), buffer)
                    proximoNs = System.nanoTime() + ProtocoloAudio.DURACAO_PACOTE_US * 1000L
                }
            }
        } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
        } catch (e: Exception) {
            Log.e(TAG, "Falha na captura de áudio", e)
            falhar(e.message ?: e.javaClass.simpleName)
        } finally {
            liberarGravador(gravador)
        }
    }

    /** Lê um pacote completo (bloqueante). `false` em erro do `AudioRecord` ou ao parar. */
    private fun lerPacote(gravador: AudioRecord, buffer: ByteArray): Boolean {
        var lidos = 0
        while (lidos < buffer.size && executando) {
            val n = gravador.read(buffer, lidos, buffer.size - lidos)
            if (n < 0) return false
            lidos += n
        }
        return lidos == buffer.size
    }

    /** Dorme até [alvoNs] (relógio de `System.nanoTime`) e devolve o alvo do pacote seguinte. */
    private fun aguardar(alvoNs: Long): Long {
        val passoNs = ProtocoloAudio.DURACAO_PACOTE_US * 1000L
        val espera = alvoNs - System.nanoTime()
        return when {
            espera > 0 -> {
                Thread.sleep(espera / 1_000_000L, (espera % 1_000_000L).toInt())
                alvoNs + passoNs
            }
            // Muito atrasado (ex.: saiu do mudo, app suspenso): ressincroniza em vez de rajada.
            espera < -MAXIMO_ATRASO_NS -> System.nanoTime() + passoNs
            else -> alvoNs + passoNs
        }
    }

    @SuppressLint("MissingPermission") // verificada por quem chama `iniciar` (WebcamService)
    private fun abrirGravador(): AudioRecord? {
        return try {
            val formato = AudioFormat.Builder()
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setSampleRate(ProtocoloAudio.TAXA_HZ)
                .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                .build()
            val minimo = AudioRecord.getMinBufferSize(
                ProtocoloAudio.TAXA_HZ,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
            )
            val tamanho = maxOf(minimo, ProtocoloAudio.TAMANHO_PACOTE_PCM * PACOTES_NO_BUFFER)
            val gravador = AudioRecord.Builder()
                .setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
                .setAudioFormat(formato)
                .setBufferSizeInBytes(tamanho)
                .build()
            if (gravador.state != AudioRecord.STATE_INITIALIZED) {
                gravador.release()
                return null
            }
            gravador.startRecording()
            if (gravador.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                gravador.release()
                return null
            }
            gravador
        } catch (e: Exception) { // SecurityException, IllegalArgumentException, UnsupportedOperationException
            Log.w(TAG, "Microfone indisponível", e)
            null
        }
    }

    private fun liberarGravador(gravador: AudioRecord?): AudioRecord? {
        if (gravador == null) return null
        gravadorAtual = null
        runCatching { gravador.stop() }
        runCatching { gravador.release() }
        return null
    }

    private fun falhar(mensagem: String) {
        executando = false
        aoErro(mensagem)
    }

    private companion object {
        const val TAG = "CapturaAudio"
        const val PACOTES_NO_BUFFER = 8
        const val ESPERA_PARADA_MS = 1_000L
        const val MAXIMO_ATRASO_NS = 200_000_000L
    }
}
