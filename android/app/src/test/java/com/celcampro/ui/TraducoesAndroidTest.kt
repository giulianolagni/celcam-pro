package com.celcampro.ui

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Garante paridade entre `values/`, `values-en/` e `values-es/` (chaves, textos e especificadores). */
class TraducoesAndroidTest {

    private val regexEspecificador = Regex("%\\d+\\$[a-z0-9.]+")

    private fun lerStrings(pasta: String): Map<String, String> {
        val arquivo = File("src/main/res/$pasta/strings.xml")
        assertTrue("Arquivo ausente: ${arquivo.absolutePath}", arquivo.isFile)
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(arquivo)
        val nos = doc.getElementsByTagName("string")
        return (0 until nos.length).associate { i ->
            val no = nos.item(i)
            no.attributes.getNamedItem("name").nodeValue to no.textContent
        }
    }

    private val base = lerStrings("values")

    @Test
    fun `ingles tem exatamente as mesmas chaves da base`() {
        assertEquals(base.keys, lerStrings("values-en").keys)
    }

    @Test
    fun `espanhol tem exatamente as mesmas chaves da base`() {
        assertEquals(base.keys, lerStrings("values-es").keys)
    }

    @Test
    fun `nenhum texto traduzido esta vazio`() {
        for (pasta in listOf("values-en", "values-es")) {
            val vazias = lerStrings(pasta).filterValues { it.isBlank() }.keys
            assertTrue("Textos vazios em $pasta: $vazias", vazias.isEmpty())
        }
    }

    @Test
    fun `especificadores de formato sao identicos em cada chave`() {
        for (pasta in listOf("values-en", "values-es")) {
            val traducao = lerStrings(pasta)
            for ((chave, textoBase) in base) {
                val esperado = regexEspecificador.findAll(textoBase).map { it.value }.toList()
                val obtido = regexEspecificador.findAll(traducao.getValue(chave)).map { it.value }.toList()
                assertEquals("Especificadores diferentes em $pasta/$chave", esperado, obtido)
            }
        }
    }

    @Test
    fun `locales_config declara pt-BR, en e es`() {
        val arquivo = File("src/main/res/xml/locales_config.xml")
        val conteudo = arquivo.readText()
        for (codigo in listOf("pt-BR", "en", "es")) {
            assertTrue("Idioma $codigo ausente em locales_config.xml", conteudo.contains("android:name=\"$codigo\""))
        }
    }
}
