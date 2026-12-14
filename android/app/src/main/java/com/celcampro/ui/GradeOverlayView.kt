package com.celcampro.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View
import com.celcampro.R
import com.celcampro.dominio.ModoGrid
import com.google.android.material.color.MaterialColors

/**
 * Grade de enquadramento desenhada sobre o preview. **Estritamente visual**: vive só na tela do
 * celular e nunca entra no frame H.264 nem na webcam virtual.
 *
 * Desenha dentro de [area] (o retângulo da imagem exibida), para os terços acompanharem a
 * imagem e não a view inteira.
 */
class GradeOverlayView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    private val traco = resources.getDimension(R.dimen.grade_traco)
    private val meiaMira = resources.getDimension(R.dimen.mira_meia_largura)
    private val corLinha = MaterialColors.getColor(this, com.google.android.material.R.attr.colorOnSurface)
    private val corSombra = MaterialColors.getColor(this, android.R.attr.colorBackground)

    private val pincelLinha = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = traco
        color = corLinha
        alpha = ALFA_LINHA
    }
    private val pincelSombra = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = traco * 2f
        color = corSombra
        alpha = ALFA_SOMBRA
    }

    private val area = RectF()
    private var temArea = false

    var modo: ModoGrid = ModoGrid.DESLIGADO
        set(valor) {
            if (field == valor) return
            field = valor
            invalidate()
        }

    init {
        // Não intercepta toques: o foco por toque fica na view de baixo.
        isClickable = false
        isFocusable = false
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    /** Retângulo da imagem em pixels desta view; `null` usa a view inteira. */
    fun definirArea(esquerda: Float, topo: Float, direita: Float, base: Float) {
        area.set(esquerda, topo, direita, base)
        temArea = true
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        if (modo == ModoGrid.DESLIGADO) return
        if (!temArea) area.set(0f, 0f, width.toFloat(), height.toFloat())
        val r = area
        if (r.width() <= 0f || r.height() <= 0f) return

        val salvo = canvas.save()
        canvas.clipRect(0f, 0f, width.toFloat(), height.toFloat())
        val x1 = r.left + r.width() / 3f
        val x2 = r.left + r.width() * 2f / 3f
        val y1 = r.top + r.height() / 3f
        val y2 = r.top + r.height() * 2f / 3f
        linha(canvas, x1, r.top, x1, r.bottom)
        linha(canvas, x2, r.top, x2, r.bottom)
        linha(canvas, r.left, y1, r.right, y1)
        linha(canvas, r.left, y2, r.right, y2)

        if (modo == ModoGrid.MIRA_TERCOS) {
            val cx = r.centerX()
            val cy = r.centerY()
            linha(canvas, cx - meiaMira, cy, cx + meiaMira, cy)
            linha(canvas, cx, cy - meiaMira, cx, cy + meiaMira)
        }
        canvas.restoreToCount(salvo)
    }

    /** Linha com um contorno escuro por baixo, legível sobre fundos claros e escuros. */
    private fun linha(canvas: Canvas, x1: Float, y1: Float, x2: Float, y2: Float) {
        canvas.drawLine(x1, y1, x2, y2, pincelSombra)
        canvas.drawLine(x1, y1, x2, y2, pincelLinha)
    }

    private companion object {
        const val ALFA_LINHA = 170
        const val ALFA_SOMBRA = 70
    }
}
