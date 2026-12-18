package com.celcampro.rede

import com.celcampro.dominio.CodigoErro
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.EstadoBalancoBranco
import com.celcampro.dominio.EstadoExposicaoManual
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.ModoBalancoBranco
import com.celcampro.dominio.ModoExposicaoManual
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Mensagens `config_balanco_branco`/`config_exposicao_manual` e os campos novos do `estado_sync`. */
class CodecProtocoloControlesProTest {

    private fun comando(linha: String): ComandoWebcam =
        (CodecControle.interpretar(linha) as LeituraControle.Comando).comando

    @Suppress("UNCHECKED_CAST")
    private fun analisar(bytes: ByteArray): Map<String, Any?> =
        JsonMini.analisar(String(bytes, Charsets.UTF_8).trimEnd('\n')) as Map<String, Any?>

    @Suppress("UNCHECKED_CAST")
    private fun Map<String, Any?>.obj(chave: String) = this[chave] as Map<String, Any?>

    @Test
    fun `config_balanco_branco le modo e kelvin opcional`() {
        assertEquals(
            ComandoWebcam.ConfigBalancoBranco(ModoBalancoBranco.MANUAL, 4500),
            comando("""{"tipo":"config_balanco_branco","modo":"manual","kelvin":4500}"""),
        )
        assertEquals(
            ComandoWebcam.ConfigBalancoBranco(ModoBalancoBranco.TRAVADO),
            comando("""{"tipo":"config_balanco_branco","modo":"travado","extra":1}"""),
        )
        assertEquals(
            ComandoWebcam.ConfigBalancoBranco(ModoBalancoBranco.MANUAL, 5000),
            comando("""{"tipo":"config_balanco_branco","modo":"manual","kelvin":5000.0}"""),
        )
    }

    @Test
    fun `config_balanco_branco sem modo e comando_invalido e modo desconhecido e fora da faixa`() {
        val ausente = CodecControle.interpretar("""{"tipo":"config_balanco_branco","kelvin":5000}""") as LeituraControle.Rejeitado
        assertEquals(CodigoErro.COMANDO_INVALIDO, ausente.erro.codigo)
        assertEquals("config_balanco_branco", ausente.erro.comando)
        for (linha in listOf(
            """{"tipo":"config_balanco_branco","modo":"quente"}""",
            """{"tipo":"config_balanco_branco","modo":3}""",
        )) {
            val r = CodecControle.interpretar(linha) as LeituraControle.Rejeitado
            assertEquals(linha, CodigoErro.VALOR_FORA_DA_FAIXA, r.erro.codigo)
        }
    }

    @Test
    fun `kelvin mal tipado vira aviso e o comando segue sem o campo`() {
        val r = CodecControle.interpretar("""{"tipo":"config_balanco_branco","modo":"manual","kelvin":"5000"}""") as LeituraControle.Comando
        assertEquals(ComandoWebcam.ConfigBalancoBranco(ModoBalancoBranco.MANUAL, null), r.comando)
        assertEquals(CodigoErro.COMANDO_INVALIDO, r.aviso?.codigo)
    }

    @Test
    fun `config_exposicao_manual e parcial e le obturador como Long`() {
        assertEquals(
            ComandoWebcam.ConfigExposicaoManual(aeTravado = true),
            comando("""{"tipo":"config_exposicao_manual","ae_travado":true}"""),
        )
        assertEquals(
            ComandoWebcam.ConfigExposicaoManual(modo = ModoExposicaoManual.MANUAL, iso = 800, obturadorNs = 16_666_667L),
            comando("""{"tipo":"config_exposicao_manual","modo":"manual","iso":800,"obturador_ns":16666667}"""),
        )
        // Acima de Int.MAX_VALUE (2,1 s): continua um Long válido.
        assertEquals(
            ComandoWebcam.ConfigExposicaoManual(obturadorNs = 5_000_000_000L),
            comando("""{"tipo":"config_exposicao_manual","obturador_ns":5000000000}"""),
        )
        assertEquals(ComandoWebcam.ConfigExposicaoManual(), comando("""{"tipo":"config_exposicao_manual"}"""))
    }

    @Test
    fun `config_exposicao_manual descarta campos invalidos com aviso`() {
        for ((linha, esperado) in listOf(
            """{"tipo":"config_exposicao_manual","iso":1.5}""" to CodigoErro.COMANDO_INVALIDO,
            """{"tipo":"config_exposicao_manual","obturador_ns":"rapido"}""" to CodigoErro.COMANDO_INVALIDO,
            """{"tipo":"config_exposicao_manual","ae_travado":"sim"}""" to CodigoErro.COMANDO_INVALIDO,
            """{"tipo":"config_exposicao_manual","modo":"turbo"}""" to CodigoErro.VALOR_FORA_DA_FAIXA,
        )) {
            val r = CodecControle.interpretar(linha) as LeituraControle.Comando
            assertEquals(ComandoWebcam.ConfigExposicaoManual(), r.comando)
            assertEquals(linha, esperado, r.aviso?.codigo)
        }
    }

    @Test
    fun `estado_sync sempre emite balanco_branco e exposicao_manual com inteiros`() {
        val padrao = analisar(CodecControle.linhaEstadoSync(1, EstadoWebcam()))
        assertEquals(
            mapOf(
                "modo" to "auto", "kelvin" to 0L, "min_kelvin" to 0L, "max_kelvin" to 0L, "suportado_manual" to false,
            ),
            padrao.obj("balanco_branco"),
        )
        assertEquals(false, padrao.obj("exposicao_manual")["suportado_manual"])

        val e = EstadoWebcam(
            balancoBranco = EstadoBalancoBranco(ModoBalancoBranco.MANUAL, 4500, 2500, 10000, true),
            exposicaoManual = EstadoExposicaoManual(
                aeTravado = false, modo = ModoExposicaoManual.MANUAL, iso = 400, minIso = 50, maxIso = 3200,
                obturadorNs = 16_666_667, minObturadorNs = 62_500, maxObturadorNs = 33_333_333, suportadoManual = true,
            ),
        )
        val texto = String(CodecControle.linhaEstadoSync(2, e), Charsets.UTF_8)
        assertTrue(texto, texto.contains("\"obturador_ns\":16666667,"))
        val m = analisar(CodecControle.linhaEstadoSync(2, e))
        assertEquals(
            mapOf("modo" to "manual", "kelvin" to 4500L, "min_kelvin" to 2500L, "max_kelvin" to 10000L, "suportado_manual" to true),
            m.obj("balanco_branco"),
        )
        assertEquals(
            mapOf(
                "ae_travado" to false, "modo" to "manual", "iso" to 400L, "min_iso" to 50L, "max_iso" to 3200L,
                "obturador_ns" to 16_666_667L, "min_obturador_ns" to 62_500L, "max_obturador_ns" to 33_333_333L,
                "suportado_manual" to true,
            ),
            m.obj("exposicao_manual"),
        )
        assertNull(m["erro"])
    }
}
