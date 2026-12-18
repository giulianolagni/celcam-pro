package com.celcampro.ui

import android.graphics.Bitmap
import android.graphics.Color
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter

/** QR Code em preto sobre branco (contraste físico exigido pelos leitores, independe do tema). */
object GeradorQrCode {
    fun gerar(texto: String, lado: Int): Bitmap {
        val matriz = QRCodeWriter().encode(texto, BarcodeFormat.QR_CODE, lado, lado, mapOf(EncodeHintType.MARGIN to 4))
        val pixels = IntArray(matriz.width * matriz.height) { i ->
            if (matriz.get(i % matriz.width, i / matriz.width)) Color.BLACK else Color.WHITE
        }
        return Bitmap.createBitmap(pixels, matriz.width, matriz.height, Bitmap.Config.ARGB_8888)
    }
}
