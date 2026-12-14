package com.celcampro.atualizacao

import com.celcampro.rede.JsonInvalido
import com.celcampro.rede.JsonMini
import java.io.File
import java.io.InputStream
import java.security.MessageDigest

/** Versão semântica `major.minor.patch[-prerelease]` (prefixo `v` e `+build` são ignorados). */
data class VersaoSemantica(
    val maior: Int,
    val menor: Int,
    val correcao: Int,
    val preLancamento: String? = null,
) : Comparable<VersaoSemantica> {

    override fun compareTo(other: VersaoSemantica): Int {
        maior.compareTo(other.maior).let { if (it != 0) return it }
        menor.compareTo(other.menor).let { if (it != 0) return it }
        correcao.compareTo(other.correcao).let { if (it != 0) return it }
        // Pré-lançamento (1.1.0-beta) vem antes da versão final (1.1.0).
        return when {
            preLancamento == other.preLancamento -> 0
            preLancamento == null -> 1
            other.preLancamento == null -> -1
            else -> preLancamento.compareTo(other.preLancamento)
        }
    }
}

/** Comparação de versões (lógica pura, sem Android). */
object ComparadorVersao {

    /** Lê `v1.2.3`, `1.2`, `1.2.3-beta+5`; devolve `null` se não for uma versão válida. */
    fun analisar(texto: String?): VersaoSemantica? {
        if (texto == null) return null
        var t = texto.trim()
        if (t.startsWith("v") || t.startsWith("V")) t = t.substring(1)
        t = t.substringBefore('+')
        val pre = if ('-' in t) t.substringAfter('-').ifEmpty { return null } else null
        val nucleo = t.substringBefore('-')
        val partes = nucleo.split('.')
        if (partes.size !in 1..3) return null
        val numeros = partes.map { p ->
            if (p.isEmpty() || !p.all { it in '0'..'9' }) return null
            p.toIntOrNull() ?: return null
        }
        return VersaoSemantica(numeros[0], numeros.getOrElse(1) { 0 }, numeros.getOrElse(2) { 0 }, pre)
    }

    /** `true` somente se [remota] e [atual] são válidas e [remota] é estritamente maior. */
    fun ehMaisNova(remota: String?, atual: String?): Boolean {
        val r = analisar(remota) ?: return false
        val a = analisar(atual) ?: return false
        return r > a
    }
}

/** Dados da release do GitHub necessários para atualizar. */
data class ReleaseInfo(
    val tag: String,
    val versao: String,
    val notas: String,
    val nomeApk: String,
    val urlApk: String,
    val tamanhoApk: Long,
    val urlSha256Sums: String?,
)

/** Parser da resposta de `GET /repos/{dono}/{repo}/releases/latest`. */
object ParserRelease {

    /** `null` se o JSON for inválido, sem `tag_name` ou sem asset `.apk`. */
    fun analisar(json: String): ReleaseInfo? {
        val raiz = try {
            JsonMini.analisar(json) as? Map<*, *>
        } catch (e: JsonInvalido) {
            null
        } ?: return null

        val tag = (raiz["tag_name"] as? String)?.trim().orEmpty()
        if (tag.isEmpty()) return null
        val notas = raiz["body"] as? String ?: ""
        val assets = (raiz["assets"] as? List<*>).orEmpty().mapNotNull { it as? Map<*, *> }

        fun url(a: Map<*, *>) = (a["browser_download_url"] as? String)?.takeIf { it.isNotBlank() }
        fun nome(a: Map<*, *>) = (a["name"] as? String).orEmpty()

        val apk = assets.firstOrNull { nome(it).endsWith(".apk", ignoreCase = true) && url(it) != null }
            ?: return null
        val sums = assets.firstOrNull { nome(it).equals(NOME_SHA256SUMS, ignoreCase = true) && url(it) != null }
        return ReleaseInfo(
            tag = tag,
            versao = tag.removePrefix("v").removePrefix("V"),
            notas = notas,
            nomeApk = nome(apk),
            urlApk = url(apk)!!,
            tamanhoApk = (apk["size"] as? Long) ?: 0L,
            urlSha256Sums = sums?.let(::url),
        )
    }

    const val NOME_SHA256SUMS = "SHA256SUMS.txt"
}

/** SHA-256: cálculo, leitura do `SHA256SUMS.txt` (formato do `sha256sum`) e validação. */
object ValidadorSha256 {

    fun calcular(bytes: ByteArray): String = paraHex(MessageDigest.getInstance("SHA-256").digest(bytes))

    fun calcular(entrada: InputStream): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val n = entrada.read(buffer)
            if (n < 0) break
            digest.update(buffer, 0, n)
        }
        return paraHex(digest.digest())
    }

    fun calcular(arquivo: File): String = arquivo.inputStream().use(::calcular)

    /** Hash (minúsculo) de [nomeArquivo] em linhas `<hash>  <arquivo>` / `<hash> *<arquivo>`; `null` se ausente. */
    fun extrairHash(sums: String, nomeArquivo: String): String? =
        sums.lineSequence().firstNotNullOfOrNull { linha ->
            val m = LINHA.matchEntire(linha.trim()) ?: return@firstNotNullOfOrNull null
            val nome = m.groupValues[2].trim().removePrefix("./")
            if (nome == nomeArquivo) m.groupValues[1].lowercase() else null
        }

    fun confere(esperado: String, calculado: String): Boolean {
        val a = esperado.trim().lowercase()
        val b = calculado.trim().lowercase()
        return a.length == 64 && MessageDigest.isEqual(a.toByteArray(), b.toByteArray())
    }

    /** `true` somente se o SHA-256 de [arquivo] bate com o hash de [nomeArquivo] em [sums]. */
    fun validarArquivo(arquivo: File, sums: String, nomeArquivo: String): Boolean {
        val esperado = extrairHash(sums, nomeArquivo) ?: return false
        return confere(esperado, calcular(arquivo))
    }

    private fun paraHex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it) }

    private val LINHA = Regex("""([0-9a-fA-F]{64})\s+\*?(.+)""")
}
