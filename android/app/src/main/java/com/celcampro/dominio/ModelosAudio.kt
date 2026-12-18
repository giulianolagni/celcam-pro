package com.celcampro.dominio

/**
 * Áudio do microfone do celular (`estado_sync.audio`). O formato do PCM é fixo no protocolo
 * (48 kHz, mono, 16-bit); só [ativo] e [mudo] mudam, via `config_audio`.
 *
 * - [ativo]: captura e envio pela porta 5546 ligados (exige a permissão `RECORD_AUDIO`).
 * - [mudo]: envia silêncio (PCM zerado) e libera o microfone; é lembrado com [ativo] = `false`.
 */
data class EstadoAudio(
    val ativo: Boolean = false,
    val mudo: Boolean = false,
    val taxaHz: Int = TAXA_HZ,
    val canais: Int = CANAIS,
) {
    /** O microfone físico só é usado com o áudio ligado e sem mudo. */
    val capturandoMicrofone: Boolean get() = ativo && !mudo

    companion object {
        const val TAXA_HZ = 48_000
        const val CANAIS = 1
    }
}
