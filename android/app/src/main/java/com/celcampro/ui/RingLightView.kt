package com.celcampro.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View
import androidx.core.content.ContextCompat
import com.celcampro.R
import com.celcampro.dominio.EstadoRingLight
import com.celcampro.dominio.TemperaturaCor
import kotlin.math.min

/**
 * Moldura luminosa intensa para a câmera frontal (Ring Light). A cor segue a temperatura
 * (Quente 3200K / Neutra 5000K / Fria 6500K), a intensidade segue o brilho (10–100%) e a largura
 * da moldura segue a espessura (1–100). Não consome toques. O brilho de tela 1.0 e o desligamento
 * do Dim Screen são aplicados pela `PrincipalActivity` a partir do estado.
 */
class RingLightView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    private val espessuraMinimaPx = resources.getDimension(R.dimen.ring_espessura_minima)
    private val espessuraMaximaPx = resources.getDimension(R.dimen.ring_espessura_maxima)
    private val raioCanto = resources.getDimension(R.dimen.raio_card)

    private val pincel = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val moldura = Path().apply { fillType = Path.FillType.EVEN_ODD }
    private val externo = RectF()
    private val interno = RectF()

    private var ring = EstadoRingLight()
    private var corBase = ContextCompat.getColor(context, R.color.ring_neutra)

    init {
        isClickable = false
        isFocusable = false
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        visibility = GONE
    }

    /** Aplica o estado do Ring Light; fica invisível (e sem custo de desenho) quando desligado. */
    fun aplicar(estado: EstadoRingLight) {
        if (estado == ring) return
        ring = estado
        corBase = ContextCompat.getColor(context, corDaTemperatura(estado.temperatura))
        visibility = if (estado.ligado) VISIBLE else GONE
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        if (!ring.ligado || width == 0 || height == 0) return
        val fracao = (ring.espessura - 1) / 99f
        val maxima = min(espessuraMaximaPx, min(width, height) / 3f)
        val espessura = espessuraMinimaPx + (maxima - espessuraMinimaPx).coerceAtLeast(0f) * fracao

        externo.set(0f, 0f, width.toFloat(), height.toFloat())
        interno.set(espessura, espessura, width - espessura, height - espessura)
        val raioInterno = raioCanto.coerceAtMost(min(interno.width(), interno.height()) / 2f)
        moldura.reset()
        moldura.addRect(externo, Path.Direction.CW)
        moldura.addRoundRect(interno, raioInterno, raioInterno, Path.Direction.CW)

        // Brilho 10..100% -> intensidade da luz (nunca totalmente apagada enquanto ligada).
        val intensidade = (ring.brilho.coerceIn(10, 100)) / 100f
        pincel.color = comIntensidade(corBase, intensidade)
        canvas.drawPath(moldura, pincel)

        // Halo suave para dentro da moldura, como a luz do anel iluminando o rosto.
        val passos = HALO_PASSOS
        for (i in 1..passos) {
            val recuo = espessura + i * (espessura * 0.12f)
            val alfa = (HALO_ALFA_INICIAL * intensidade * (1f - i / (passos + 1f))).toInt().coerceIn(0, 255)
            if (recuo * 2 >= min(width, height)) break
            pincel.color = Color.argb(alfa, Color.red(corBase), Color.green(corBase), Color.blue(corBase))
            pincel.style = Paint.Style.STROKE
            pincel.strokeWidth = espessura * 0.12f
            canvas.drawRoundRect(
                recuo - pincel.strokeWidth / 2,
                recuo - pincel.strokeWidth / 2,
                width - recuo + pincel.strokeWidth / 2,
                height - recuo + pincel.strokeWidth / 2,
                raioInterno,
                raioInterno,
                pincel,
            )
        }
        pincel.style = Paint.Style.FILL
    }

    private fun comIntensidade(cor: Int, intensidade: Float): Int {
        // Escurece a cor física proporcionalmente ao brilho, preservando a temperatura.
        val fator = 0.25f + 0.75f * intensidade
        return Color.rgb(
            (Color.red(cor) * fator).toInt(),
            (Color.green(cor) * fator).toInt(),
            (Color.blue(cor) * fator).toInt(),
        )
    }

    companion object {
        private const val HALO_PASSOS = 5
        private const val HALO_ALFA_INICIAL = 90

        fun corDaTemperatura(temperatura: TemperaturaCor): Int = when (temperatura) {
            TemperaturaCor.QUENTE -> R.color.ring_quente
            TemperaturaCor.NEUTRA -> R.color.ring_neutra
            TemperaturaCor.FRIA -> R.color.ring_fria
        }
    }
}
