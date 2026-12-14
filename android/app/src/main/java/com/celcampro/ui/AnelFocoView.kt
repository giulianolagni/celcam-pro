package com.celcampro.ui

import android.animation.Animator
import android.animation.AnimatorListenerAdapter
import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.util.AttributeSet
import android.view.View
import android.view.animation.DecelerateInterpolator
import com.celcampro.R
import com.google.android.material.color.MaterialColors

/**
 * Anel animado de confirmação de foco: encolhe até o ponto, assenta e some. Serve ao toque no
 * celular e ao foco pedido pelo PC (`evento_foco`). Com o foco travado (AF/AE), o anel fica
 * visível, com um pequeno cadeado desenhado, até [esconder].
 */
class AnelFocoView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    private val raioBase = resources.getDimension(R.dimen.anel_foco_raio)
    private val corNormal = MaterialColors.getColor(this, com.google.android.material.R.attr.colorOnSurface)
    private val corTravado = MaterialColors.getColor(this, androidx.appcompat.R.attr.colorPrimary)

    private val pincel = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = resources.getDimension(R.dimen.anel_foco_traco)
    }
    private val pincelPreenchido = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }

    private var centroX = 0f
    private var centroY = 0f
    private var travado = false
    private var visivel = false

    /** 0 = anel grande e transparente; 1 = anel assentado. */
    private var progresso = 0f
    private var opacidade = 0f
    private var animador: ValueAnimator? = null

    init {
        isClickable = false
        isFocusable = false
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    /** Anima o anel no ponto ([x], [y]) em pixels desta view. */
    fun mostrar(x: Float, y: Float, travar: Boolean = false) {
        centroX = x
        centroY = y
        travado = travar
        visivel = true
        animador?.cancel()
        animador = ValueAnimator.ofFloat(0f, 1f).apply {
            duration = DURACAO_ENTRADA_MS
            interpolator = DecelerateInterpolator()
            addUpdateListener {
                progresso = it.animatedValue as Float
                opacidade = progresso
                invalidate()
            }
            addListener(object : AnimatorListenerAdapter() {
                private var cancelado = false
                override fun onAnimationCancel(animation: Animator) {
                    cancelado = true
                }

                override fun onAnimationEnd(animation: Animator) {
                    if (!cancelado && !travado) desvanecer()
                }
            })
            start()
        }
    }

    /** Some com o anel (ex.: ao destravar o foco). */
    fun esconder() {
        animador?.cancel()
        visivel = false
        travado = false
        invalidate()
    }

    private fun desvanecer() {
        animador = ValueAnimator.ofFloat(1f, 0f).apply {
            startDelay = PERMANENCIA_MS
            duration = DURACAO_SAIDA_MS
            addUpdateListener {
                opacidade = it.animatedValue as Float
                invalidate()
            }
            addListener(object : AnimatorListenerAdapter() {
                private var cancelado = false
                override fun onAnimationCancel(animation: Animator) {
                    cancelado = true
                }

                override fun onAnimationEnd(animation: Animator) {
                    if (!cancelado) {
                        visivel = false
                        invalidate()
                    }
                }
            })
            start()
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (!visivel || opacidade <= 0f) return
        val cor = if (travado) corTravado else corNormal
        // O anel começa 1,6x maior e assenta no raio base.
        val raio = raioBase * (1.6f - 0.6f * progresso)
        pincel.color = cor
        pincel.alpha = (255 * opacidade).toInt().coerceIn(0, 255)
        canvas.drawCircle(centroX, centroY, raio, pincel)

        // Ponto central discreto.
        pincelPreenchido.color = cor
        pincelPreenchido.alpha = pincel.alpha
        canvas.drawCircle(centroX, centroY, pincel.strokeWidth * 1.5f, pincelPreenchido)

        if (travado) {
            // Marcas nos quatro lados indicam AF/AE travado.
            val marca = raioBase * 0.28f
            val r = raio
            canvas.drawLine(centroX - r, centroY, centroX - r + marca, centroY, pincel)
            canvas.drawLine(centroX + r, centroY, centroX + r - marca, centroY, pincel)
            canvas.drawLine(centroX, centroY - r, centroX, centroY - r + marca, pincel)
            canvas.drawLine(centroX, centroY + r, centroX, centroY + r - marca, pincel)
        }
    }

    override fun onDetachedFromWindow() {
        animador?.cancel()
        super.onDetachedFromWindow()
    }

    private companion object {
        const val DURACAO_ENTRADA_MS = 220L
        const val PERMANENCIA_MS = 900L
        const val DURACAO_SAIDA_MS = 300L
    }
}
