package com.celcampro.atualizacao

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ComparadorVersaoTest {

    @Test
    fun comparaPorNumeroEmVezDeTexto() {
        assertTrue(ComparadorVersao.ehMaisNova("1.1.0", "1.0.1"))
        assertTrue(ComparadorVersao.ehMaisNova("1.10.0", "1.9.9"))
        assertTrue(ComparadorVersao.ehMaisNova("2.0.0", "1.99.99"))
        assertTrue(ComparadorVersao.ehMaisNova("1.0.2", "1.0.1"))
    }

    @Test
    fun versaoIgualOuMenorNaoEhAtualizacao() {
        assertFalse(ComparadorVersao.ehMaisNova("1.0.1", "1.0.1"))
        assertFalse(ComparadorVersao.ehMaisNova("1.0.0", "1.0.1"))
        assertFalse(ComparadorVersao.ehMaisNova("0.9.9", "1.0.0"))
    }

    @Test
    fun aceitaPrefixoVEPartesAusentes() {
        assertTrue(ComparadorVersao.ehMaisNova("v1.1.0", "1.0.1"))
        assertFalse(ComparadorVersao.ehMaisNova("v1.1", "1.1.0"))
        assertEquals(VersaoSemantica(2, 0, 0), ComparadorVersao.analisar("V2"))
    }

    @Test
    fun preLancamentoVemAntesDaVersaoFinal() {
        assertTrue(ComparadorVersao.ehMaisNova("1.1.0", "1.1.0-beta"))
        assertFalse(ComparadorVersao.ehMaisNova("1.1.0-beta", "1.1.0"))
        assertFalse(ComparadorVersao.ehMaisNova("1.1.0+5", "1.1.0"))
    }

    @Test
    fun versaoInvalidaNuncaDisparaAtualizacao() {
        assertNull(ComparadorVersao.analisar("abc"))
        assertNull(ComparadorVersao.analisar("1.x.0"))
        assertNull(ComparadorVersao.analisar("1.2.3.4"))
        assertNull(ComparadorVersao.analisar(""))
        assertNull(ComparadorVersao.analisar(null))
        assertFalse(ComparadorVersao.ehMaisNova("lixo", "1.0.0"))
        assertFalse(ComparadorVersao.ehMaisNova("2.0.0", "lixo"))
    }
}

class ParserReleaseTest {

    private val jsonCompleto = """
        {
          "url": "https://api.github.com/repos/giulianolagni/celcam-pro-releases/releases/1",
          "tag_name": "v1.1.0",
          "name": "CelCam Pro v1.1.0",
          "draft": false,
          "body": "## Novidades\n- Atualização automática\n- \"Webcam\" em 1 clique",
          "assets": [
            {"name": "CelCamPro-v1.1.0-windows-x64.zip", "size": 100,
             "browser_download_url": "https://github.com/x/releases/download/v1.1.0/CelCamPro-v1.1.0-windows-x64.zip"},
            {"name": "CelCamPro-v1.1.0-android.apk", "size": 12345678,
             "browser_download_url": "https://github.com/x/releases/download/v1.1.0/CelCamPro-v1.1.0-android.apk"},
            {"name": "SHA256SUMS.txt", "size": 300,
             "browser_download_url": "https://github.com/x/releases/download/v1.1.0/SHA256SUMS.txt"}
          ]
        }
    """.trimIndent()

    @Test
    fun extraTagNotasApkESha256Sums() {
        val r = ParserRelease.analisar(jsonCompleto)
        assertNotNull(r)
        r!!
        assertEquals("v1.1.0", r.tag)
        assertEquals("1.1.0", r.versao)
        assertEquals("CelCamPro-v1.1.0-android.apk", r.nomeApk)
        assertEquals("https://github.com/x/releases/download/v1.1.0/CelCamPro-v1.1.0-android.apk", r.urlApk)
        assertEquals(12345678L, r.tamanhoApk)
        assertEquals("https://github.com/x/releases/download/v1.1.0/SHA256SUMS.txt", r.urlSha256Sums)
        assertTrue(r.notas.contains("Atualização automática"))
        assertTrue(r.notas.contains("\"Webcam\""))
    }

    @Test
    fun semSha256SumsMantemApkMasSemUrlDeHash() {
        val json = """{"tag_name":"v1.2.0","body":null,"assets":[
            {"name":"app.APK","browser_download_url":"https://h/app.APK"}]}"""
        val r = ParserRelease.analisar(json)!!
        assertEquals("app.APK", r.nomeApk)
        assertNull(r.urlSha256Sums)
        assertEquals("", r.notas)
    }

    @Test
    fun jsonInvalidoSemTagOuSemApkDevolveNulo() {
        assertNull(ParserRelease.analisar("isto não é json"))
        assertNull(ParserRelease.analisar("[]"))
        assertNull(ParserRelease.analisar("""{"assets":[]}"""))
        assertNull(ParserRelease.analisar("""{"tag_name":"v1.0.0","assets":[{"name":"x.zip","browser_download_url":"https://h/x.zip"}]}"""))
        assertNull(ParserRelease.analisar("""{"message":"Not Found","status":"404"}"""))
    }
}

class ValidadorSha256Test {

    @get:Rule
    val pasta = TemporaryFolder()

    private val conteudo = "conteudo do apk".toByteArray()

    @Test
    fun calculaSha256ConhecidoDeTextoVazioEDeAbc() {
        assertEquals(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            ValidadorSha256.calcular(ByteArray(0)),
        )
        assertEquals(
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            ValidadorSha256.calcular("abc".toByteArray()),
        )
    }

    @Test
    fun leHashDoSha256SumsEmFormatoSha256sum() {
        val h1 = "a".repeat(64)
        val h2 = "B".repeat(64)
        val sums = "$h1  CelCamPro-v1.1.0-windows-x64.zip\r\n$h2 *CelCamPro-v1.1.0-android.apk\n"
        assertEquals(h1, ValidadorSha256.extrairHash(sums, "CelCamPro-v1.1.0-windows-x64.zip"))
        assertEquals("b".repeat(64), ValidadorSha256.extrairHash(sums, "CelCamPro-v1.1.0-android.apk"))
        assertNull(ValidadorSha256.extrairHash(sums, "outro.apk"))
    }

    @Test
    fun arquivoIntegroEhValidado() {
        val apk = pasta.newFile("app.apk").apply { writeBytes(conteudo) }
        val sums = "${ValidadorSha256.calcular(conteudo)}  app.apk\n"
        assertTrue(ValidadorSha256.validarArquivo(apk, sums, "app.apk"))
    }

    @Test
    fun arquivoCorrompidoEhRecusado() {
        val apk = pasta.newFile("app.apk").apply { writeBytes(conteudo) }
        val sums = "${ValidadorSha256.calcular(conteudo)}  app.apk\n"
        apk.writeBytes(conteudo + byteArrayOf(0))
        assertFalse(ValidadorSha256.validarArquivo(apk, sums, "app.apk"))
    }

    @Test
    fun semHashParaOArquivoOuHashMalFormadoEhRecusado() {
        val apk = pasta.newFile("app.apk").apply { writeBytes(conteudo) }
        assertFalse(ValidadorSha256.validarArquivo(apk, "${ValidadorSha256.calcular(conteudo)}  outro.apk", "app.apk"))
        assertFalse(ValidadorSha256.validarArquivo(apk, "123  app.apk", "app.apk"))
        assertFalse(ValidadorSha256.confere("", ValidadorSha256.calcular(conteudo)))
    }
}
