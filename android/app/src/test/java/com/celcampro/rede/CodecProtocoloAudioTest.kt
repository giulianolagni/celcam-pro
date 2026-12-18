package com.celcampro.rede

import com.celcampro.dominio.CodigoErro
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.EstadoAudio
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.MaquinaEstadoWebcam
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** `config_audio` (comando parcial) e o bloco `audio` do `estado_sync`. */
class CodecProtocoloAudioTest {

    private fun leitura(linha: String) = CodecControle.interpretar(linha)

    private fun comando(linha: String): ComandoWebcam = (leitura(linha) as LeituraControle.Comando).comando

    @Suppress("UNCHECKED_CAST")
    private fun analisar(bytes: ByteArray): Map<String, Any?> =
        JsonMini.analisar(String(bytes, Charsets.UTF_8).trimEnd('\n')) as Map<String, Any?>

    @Test
    fun `config_audio le ativo e mudo como comando parcial`() {
        assertEquals(ComandoWebcam.ConfigAudio(ativo = true), comando("""{"tipo":"config_audio","ativo":true}"""))
        assertEquals(ComandoWebcam.ConfigAudio(mudo = true), comando("""{"tipo":"config_audio","mudo":true}"""))
        assertEquals(
            ComandoWebcam.ConfigAudio(ativo = false, mudo = false),
            comando("""{"tipo":"config_audio","ativo":false,"mudo":false,"extra":1}"""),
        )
        assertEquals(ComandoWebcam.ConfigAudio(), comando("""{"tipo":"config_audio"}"""))
    }

    @Test
    fun `config_audio com campo mal tipado descarta o campo e avisa`() {
        val l = leitura("""{"tipo":"config_audio","ativo":"sim","mudo":true}""") as LeituraControle.Comando
        assertEquals(ComandoWebcam.ConfigAudio(ativo = null, mudo = true), l.comando)
        assertEquals(CodigoErro.COMANDO_INVALIDO, l.aviso?.codigo)
        assertEquals("config_audio", l.aviso?.comando)
    }

    @Test
    fun `estado_sync sempre emite o bloco audio`() {
        val padrao = analisar(CodecControle.linhaEstadoSync(1, EstadoWebcam()))
        @Suppress("UNCHECKED_CAST")
        assertEquals(
            mapOf("ativo" to false, "mudo" to false, "taxa_hz" to 48000L, "canais" to 1L),
            padrao["audio"] as Map<String, Any?>,
        )

        val ligado = analisar(CodecControle.linhaEstadoSync(2, EstadoWebcam(audio = EstadoAudio(ativo = true, mudo = true))))
        @Suppress("UNCHECKED_CAST")
        val bloco = ligado["audio"] as Map<String, Any?>
        assertEquals(true, bloco["ativo"])
        assertEquals(true, bloco["mudo"])
    }

    @Test
    fun `maquina aplica config_audio parcialmente e lembra o mudo com o audio desligado`() {
        val maquina = MaquinaEstadoWebcam()
        assertEquals(EstadoAudio(), maquina.atual.audio)

        assertNull(maquina.aplicar(ComandoWebcam.ConfigAudio(ativo = true)))
        assertTrue(maquina.atual.audio.ativo)
        assertFalse(maquina.atual.audio.mudo)
        assertTrue(maquina.atual.audio.capturandoMicrofone)

        assertNull(maquina.aplicar(ComandoWebcam.ConfigAudio(mudo = true)))
        assertTrue(maquina.atual.audio.ativo)
        assertTrue(maquina.atual.audio.mudo)
        assertFalse(maquina.atual.audio.capturandoMicrofone)

        assertNull(maquina.aplicar(ComandoWebcam.ConfigAudio(ativo = false)))
        assertFalse(maquina.atual.audio.ativo)
        assertTrue(maquina.atual.audio.mudo)

        // Comando vazio não altera nada.
        val antes = maquina.atual
        assertNull(maquina.aplicar(ComandoWebcam.ConfigAudio()))
        assertEquals(antes, maquina.atual)
    }

    @Test
    fun `audio nao interfere no resto do estado_sync`() {
        val sem = analisar(CodecControle.linhaEstadoSync(1, EstadoWebcam())).toMutableMap()
        sem.remove("audio")
        val com = analisar(CodecControle.linhaEstadoSync(1, EstadoWebcam(audio = EstadoAudio(ativo = true)))).toMutableMap()
        com.remove("audio")
        assertEquals(sem, com)
    }
}
