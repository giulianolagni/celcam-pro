package com.celcampro.atualizacao

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.util.Log
import androidx.core.content.FileProvider
import com.celcampro.BuildConfig
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import kotlin.coroutines.coroutineContext
import kotlinx.coroutines.ensureActive

/** Por que uma verificação/download falhou (usado só em verificação manual). */
enum class MotivoFalha { REDE, INTEGRIDADE, INDISPONIVEL }

sealed interface EstadoAtualizacao {
    data object Ocioso : EstadoAtualizacao
    data object Verificando : EstadoAtualizacao

    /** Verificação manual concluída: já está na versão mais recente. */
    data object SemAtualizacao : EstadoAtualizacao

    /** Baixando [release]; [progresso] de 0 a 100. */
    data class Baixando(val release: ReleaseInfo, val progresso: Int) : EstadoAtualizacao

    /** APK baixado e com SHA-256 validado, pronto para instalar. */
    data class Pronta(val release: ReleaseInfo, val arquivo: File) : EstadoAtualizacao
    data class Falha(val motivo: MotivoFalha) : EstadoAtualizacao
}

/**
 * Consulta a última release de `giulianolagni/celcam-pro-releases`, baixa o APK em
 * `cacheDir/atualizacoes/` e só o libera para instalação com o SHA-256 validado contra o
 * `SHA256SUMS.txt` da release. Rede sempre em `Dispatchers.IO`; offline falha em silêncio
 * (a verificação automática volta a [EstadoAtualizacao.Ocioso]).
 */
class GerenciadorAtualizacao(
    private val contexto: Context,
    private val versaoAtual: String = BuildConfig.VERSION_NAME,
) {
    private val _estado = MutableStateFlow<EstadoAtualizacao>(EstadoAtualizacao.Ocioso)
    val estado: StateFlow<EstadoAtualizacao> = _estado.asStateFlow()

    private val pasta get() = File(contexto.cacheDir, PASTA_ATUALIZACOES)

    /**
     * Verifica e, havendo versão mais nova, baixa e valida o APK. Devolve o arquivo pronto ou
     * `null`. [manual] só muda o que a UI mostra: sem atualização/falhas ficam visíveis.
     */
    suspend fun verificarEBaixar(manual: Boolean): File? {
        when (val atual = _estado.value) {
            is EstadoAtualizacao.Verificando, is EstadoAtualizacao.Baixando -> return null
            is EstadoAtualizacao.Pronta -> if (atual.arquivo.isFile) return atual.arquivo
            else -> Unit
        }
        _estado.value = EstadoAtualizacao.Verificando
        return try {
            val release = withContext(Dispatchers.IO) { consultarUltimaRelease() }
            if (release == null) {
                _estado.value = if (manual) EstadoAtualizacao.Falha(MotivoFalha.INDISPONIVEL) else EstadoAtualizacao.Ocioso
                return null
            }
            if (!ComparadorVersao.ehMaisNova(release.versao, versaoAtual)) {
                _estado.value = if (manual) EstadoAtualizacao.SemAtualizacao else EstadoAtualizacao.Ocioso
                return null
            }
            if (release.urlSha256Sums == null) throw FalhaAtualizacao(MotivoFalha.INTEGRIDADE, "release sem SHA256SUMS.txt")
            _estado.value = EstadoAtualizacao.Baixando(release, 0)
            val arquivo = withContext(Dispatchers.IO) { baixarEValidar(release) }
            _estado.value = EstadoAtualizacao.Pronta(release, arquivo)
            arquivo
        } catch (e: CancellationException) {
            _estado.value = EstadoAtualizacao.Ocioso
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "Atualização falhou: ${e.message}")
            val motivo = (e as? FalhaAtualizacao)?.motivo ?: MotivoFalha.REDE
            _estado.value = if (manual) EstadoAtualizacao.Falha(motivo) else EstadoAtualizacao.Ocioso
            null
        }
    }

    // ================================================================ rede

    private fun consultarUltimaRelease(): ReleaseInfo? {
        val conexao = abrir(URL_ULTIMA_RELEASE, "application/vnd.github+json", TIMEOUT_CONSULTA_MS)
        return try {
            ParserRelease.analisar(conexao.inputStream.bufferedReader().use { it.readText() })
        } finally {
            conexao.disconnect()
        }
    }

    private suspend fun baixarEValidar(release: ReleaseInfo): File {
        val sums = abrir(release.urlSha256Sums!!, "application/octet-stream", TIMEOUT_CONSULTA_MS).let { c ->
            try {
                c.inputStream.bufferedReader().use { it.readText() }
            } finally {
                c.disconnect()
            }
        }
        val nome = File(release.nomeApk).name
        val esperado = ValidadorSha256.extrairHash(sums, nome)
            ?: throw FalhaAtualizacao(MotivoFalha.INTEGRIDADE, "hash de $nome ausente no SHA256SUMS.txt")

        val pasta = pasta.apply { mkdirs() }
        val destino = File(pasta, nome)
        // Limpa APKs antigos/parciais; reaproveita o arquivo se já estiver íntegro.
        pasta.listFiles()?.filter { it != destino }?.forEach { it.delete() }
        if (destino.isFile && ValidadorSha256.confere(esperado, ValidadorSha256.calcular(destino))) return destino
        destino.delete()

        val parcial = File(pasta, "$nome.parcial")
        val conexao = abrir(release.urlApk, "application/octet-stream", TIMEOUT_DOWNLOAD_MS)
        try {
            val total = conexao.contentLengthLong.takeIf { it > 0 } ?: release.tamanhoApk
            var lidos = 0L
            var ultimoPct = -1
            conexao.inputStream.use { entrada ->
                parcial.outputStream().buffered().use { saida ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        coroutineContext.ensureActive()
                        val n = entrada.read(buffer)
                        if (n < 0) break
                        saida.write(buffer, 0, n)
                        lidos += n
                        if (total > 0) {
                            val pct = (lidos * 100 / total).toInt().coerceIn(0, 100)
                            if (pct != ultimoPct) {
                                ultimoPct = pct
                                _estado.value = EstadoAtualizacao.Baixando(release, pct)
                            }
                        }
                    }
                }
            }
        } catch (e: Exception) {
            parcial.delete()
            throw e
        } finally {
            conexao.disconnect()
        }

        if (!ValidadorSha256.confere(esperado, ValidadorSha256.calcular(parcial))) {
            parcial.delete()
            throw FalhaAtualizacao(MotivoFalha.INTEGRIDADE, "SHA-256 do APK não confere")
        }
        if (!parcial.renameTo(destino)) {
            parcial.delete()
            throw IOException("não foi possível finalizar o APK baixado")
        }
        _estado.value = EstadoAtualizacao.Baixando(release, 100)
        return destino
    }

    private fun abrir(url: String, aceita: String, timeoutMs: Int): HttpURLConnection {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = TIMEOUT_CONSULTA_MS
        c.readTimeout = timeoutMs
        c.instanceFollowRedirects = true
        c.setRequestProperty("User-Agent", "CelCamPro-Android/$versaoAtual")
        c.setRequestProperty("Accept", aceita)
        val codigo = c.responseCode
        if (codigo !in 200..299) {
            c.disconnect()
            throw IOException("HTTP $codigo")
        }
        return c
    }

    private class FalhaAtualizacao(val motivo: MotivoFalha, mensagem: String) : Exception(mensagem)

    // ================================================================ instalação

    companion object {
        const val URL_ULTIMA_RELEASE =
            "https://api.github.com/repos/giulianolagni/celcam-pro-releases/releases/latest"
        const val PASTA_ATUALIZACOES = "atualizacoes"
        private const val TIMEOUT_CONSULTA_MS = 8_000
        private const val TIMEOUT_DOWNLOAD_MS = 15_000
        private const val MIME_APK = "application/vnd.android.package-archive"
        private const val TAG = "Atualizacao"

        /** `true` se o usuário já autorizou este app a instalar pacotes (fontes desconhecidas). */
        fun podeInstalar(contexto: Context): Boolean = contexto.packageManager.canRequestPackageInstalls()

        /** Tela de ajustes "Instalar apps desconhecidos" deste app. */
        fun intentFontesDesconhecidas(contexto: Context): Intent =
            Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${contexto.packageName}"))

        /** Abre o instalador do sistema para [apk] via `FileProvider`. */
        fun intentInstalacao(contexto: Context, apk: File): Intent {
            val uri = FileProvider.getUriForFile(contexto, "${contexto.packageName}.fileprovider", apk)
            return Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, MIME_APK)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
    }
}
