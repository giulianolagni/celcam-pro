package com.celcampro.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.util.AttributeSet
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.View
import androidx.core.content.ContextCompat
import com.celcampro.R
import com.google.android.material.color.MaterialColors
import kotlin.random.Random

/**
 * Dim Screen: cobre tudo com preto `#000000` (pixels OLED desligados), consome todos os toques e
 * mostra um aviso discreto "Toque 2x para acordar" que muda de posição de tempos em tempos
 * (anti burn-in). A câmera e o stream continuam vivos por baixo; o brilho de tela 0.01 e o
 * `WakeLock` ficam com a `PrincipalActivity`/serviço.
 */
class TelaEscuraOverlayView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    /** Chamado no toque duplo, para o dono desligar o Dim Screen. */
    var aoAcordar: (() -> Unit)? = null

    private val corFundo = ContextCompat.getColor(context, R.color.preto_dim)
    private val aviso = context.getString(R.string.dim_toque_duplo_para_acordar)
    private val pincelTexto = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = MaterialColors.getColor(this@TelaEscuraOverlayView, com.google.android.material.R.attr.colorOnSurfaceVariant)
        textSize = resources.getDimension(R.dimen.dim_aviso_texto)
        textAlign = Paint.Align.CENTER
        // Texto fraco: o suficiente para achar o aviso sem iluminar o ambiente.
        alpha = ALFA_AVISO
    }

    private var posX = 0.5f
    private var posY = 0.5f
    private var rodando = false

    private val deslocarAviso = object : Runnable {
        override fun run() {
            if (!rodando) return
            // Mantém o texto longe das bordas (margem proporcional).
            posX = Random.nextFloat() * 0.5f + 0.25f
            posY = Random.nextFloat() * 0.6f + 0.2f
            invalidate()
            postDelayed(this, INTERVALO_MOVER_MS)
        }
    }

    private val detector = GestureDetector(
        context,
        object : GestureDetector.SimpleOnGestureListener() {
            override fun onDown(e: MotionEvent) = true

            override fun onDoubleTap(e: MotionEvent): Boolean {
                aoAcordar?.invoke()
                return true
            }
        },
    )

    init {
        visibility = GONE
        isClickable = true
        isFocusable = true
        contentDescription = aviso
    }

    /** Mostra/esconde o overlay e liga/desliga o deslocamento do aviso. */
    fun definirAtiva(ativa: Boolean) {
        if ((visibility == VISIBLE) == ativa) return
        visibility = if (ativa) VISIBLE else GONE
        rodando = ativa
        removeCallbacks(deslocarAviso)
        if (ativa) {
            posX = 0.5f
            posY = 0.5f
            postDelayed(deslocarAviso, INTERVALO_MOVER_MS)
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        detector.onTouchEvent(event)
        if (event.actionMasked == MotionEvent.ACTION_UP) performClick()
        return true // consome tudo: nenhum toque chega ao preview por baixo
    }

    override fun performClick(): Boolean = super.performClick()

    override fun onDraw(canvas: Canvas) {
        canvas.drawColor(corFundo)
        canvas.drawText(aviso, width * posX, height * posY, pincelTexto)
    }

    override fun onDetachedFromWindow() {
        rodando = false
        removeCallbacks(deslocarAviso)
        super.onDetachedFromWindow()
    }

    private companion object {
        const val INTERVALO_MOVER_MS = 20_000L
        const val ALFA_AVISO = 90
    }
}
