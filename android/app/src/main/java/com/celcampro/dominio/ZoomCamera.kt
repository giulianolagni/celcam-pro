package com.celcampro.dominio

import kotlin.math.floor

/**
 * Regras puras do zoom contínuo. O zoom do usuário (`estado_sync.zoom`) é relativo à lente
 * ativa: `1.0` = lente pura (`PerfilCamera.zoom`). A razão enviada à câmera é
 * `PerfilCamera.zoom * zoomUsuario` (`CONTROL_ZOOM_RATIO` na API 30+ ou recorte na API 26–29).
 */
object ZoomCamera {
    /** Teto do slider de zoom, independente do que o hardware permite. */
    const val LIMITE_MAXIMO = 8f

    /**
     * Zoom máximo do usuário para uma lente de razão [zoomLente] numa câmera que alcança até
     * [zoomMaximoAlcancavel]; arredondado para baixo em 0.1x, entre 1.0 e [LIMITE_MAXIMO].
     */
    fun maximoUsuario(zoomMaximoAlcancavel: Float, zoomLente: Float): Float {
        if (!zoomMaximoAlcancavel.isFinite() || !zoomLente.isFinite() || zoomLente <= 0f) return 1f
        val bruto = zoomMaximoAlcancavel / zoomLente
        val arredondado = floor(bruto * 10f + 1e-3f) / 10f
        return arredondado.coerceIn(1f, LIMITE_MAXIMO)
    }

    /** Razão final aplicada à câmera: zoom da lente vezes o zoom do usuário. */
    fun razaoEfetiva(zoomLente: Float, zoomUsuario: Float): Float = zoomLente * zoomUsuario

    /** Rótulo "2.5x" (ponto decimal, uma casa). */
    fun formatar(zoom: Double): String = String.format(java.util.Locale.ROOT, "%.1fx", zoom)
}
