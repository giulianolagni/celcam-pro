package com.celcampro.ui

import android.graphics.SurfaceTexture
import android.util.Log
import android.view.Surface
import android.view.TextureView
import com.celcampro.dominio.Resolucao
import com.celcampro.servico.WebcamService
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * Ciclo de vida da superfície do preview local entre o `TextureView` e o [WebcamService].
 *
 * A superfície faz parte da sessão Camera2 compartilhada com o encoder: se ela for destruída
 * antes de sair da sessão, a captura (e portanto o stream para o PC) pode cair. Por isso:
 * - a remoção usa um escopo que sobrevive à `Activity`;
 * - `Surface`/`SurfaceTexture` só são liberados depois que o serviço confirmou a remoção;
 * - o tamanho do buffer é definido **antes** de entregar a superfície ao serviço.
 */
class GerenciadorPreview(private val textura: TextureView) {

    /** Chamado (na thread principal) quando o tamanho da view ou a superfície mudam. */
    var aoMudarTextura: (() -> Unit)? = null

    private var superficieTextura: SurfaceTexture? = null
    private var superficie: Surface? = null
    private var servico: WebcamService? = null
    private var tamanhoBuffer: Resolucao = Resolucao.P720
    private var entregue = false
    private var remocaoPendente: Job? = null

    val tamanhoAtual: Resolucao get() = tamanhoBuffer

    init {
        textura.surfaceTextureListener = object : TextureView.SurfaceTextureListener {
            override fun onSurfaceTextureAvailable(st: SurfaceTexture, largura: Int, altura: Int) {
                superficieTextura = st
                st.setDefaultBufferSize(tamanhoBuffer.largura, tamanhoBuffer.altura)
                superficie = Surface(st)
                entregarAoServico()
                aoMudarTextura?.invoke()
            }

            override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, largura: Int, altura: Int) {
                aoMudarTextura?.invoke()
            }

            override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
                val s = superficie
                val texturaDestruida = superficieTextura
                superficie = null
                superficieTextura = null
                entregue = false
                val anterior = remocaoPendente
                // Devolve `false`: quem libera a textura somos nós, depois de sair da sessão.
                remocaoPendente = ESCOPO.launch {
                    anterior?.join()
                    try {
                        servico?.definirSuperficiePreview(null)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        Log.w(TAG, "Falha ao remover o preview da sessão", e)
                    } finally {
                        s?.release()
                        texturaDestruida?.release()
                    }
                }
                return false
            }

            override fun onSurfaceTextureUpdated(st: SurfaceTexture) = Unit
        }
        // O TextureView pode já ter uma textura disponível (ex.: Activity reiniciada).
        if (textura.isAvailable) {
            textura.surfaceTexture?.let {
                superficieTextura = it
                it.setDefaultBufferSize(tamanhoBuffer.largura, tamanhoBuffer.altura)
                superficie = Surface(it)
            }
        }
    }

    /** Liga (ou troca) o serviço; entrega a superfície se já existir. */
    fun definirServico(s: WebcamService?) {
        if (servico === s) return
        servico = s
        entregue = false
        if (s != null) entregarAoServico()
    }

    /** Muda o tamanho do buffer e refaz a sessão se a superfície já estava em uso. */
    fun definirTamanho(novo: Resolucao) {
        if (novo == tamanhoBuffer) return
        tamanhoBuffer = novo
        superficieTextura?.setDefaultBufferSize(novo.largura, novo.altura)
        if (entregue) {
            entregue = false
            entregarAoServico()
        }
    }

    /**
     * Tira o preview da sessão antes de a `Activity` largar o serviço (`onStop`). Mantém a
     * superfície viva; ela só é liberada em `onSurfaceTextureDestroyed`.
     */
    fun soltarDoServico() {
        val s = servico ?: return
        servico = null
        if (!entregue) return
        entregue = false
        val anterior = remocaoPendente
        remocaoPendente = ESCOPO.launch {
            anterior?.join()
            try {
                s.definirSuperficiePreview(null)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "Falha ao soltar o preview", e)
            }
        }
    }

    private fun entregarAoServico() {
        val s = servico ?: return
        val alvo = superficie?.takeIf { it.isValid } ?: return
        if (entregue) return
        entregue = true
        val anterior = remocaoPendente
        // Entrega e remoções formam uma fila única: nunca se cruzam.
        remocaoPendente = ESCOPO.launch {
            anterior?.join()
            try {
                s.definirSuperficiePreview(alvo)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "Falha ao entregar o preview ao serviço", e)
                entregue = false
            }
        }
    }

    private companion object {
        const val TAG = "GerenciadorPreview"

        /** Sobrevive à Activity: a remoção da superfície precisa terminar mesmo após `onDestroy`. */
        val ESCOPO = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    }
}
