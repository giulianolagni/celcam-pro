package com.celcampro.servico

import android.content.Context
import com.celcampro.dominio.ArmazenamentoPin
import com.celcampro.dominio.GerenciadorPin

/** Instância única (serviço e UI) do PIN, persistido em `SharedPreferences`. */
object PinDoAparelho {
    private const val ARQUIVO = "pareamento"
    private const val CHAVE = "pin"

    private var instancia: GerenciadorPin? = null

    @Synchronized
    fun obter(contexto: Context): GerenciadorPin = instancia ?: run {
        val preferencias = contexto.applicationContext.getSharedPreferences(ARQUIVO, Context.MODE_PRIVATE)
        GerenciadorPin(object : ArmazenamentoPin {
            override fun ler(): String? = preferencias.getString(CHAVE, null)
            override fun gravar(pin: String) {
                preferencias.edit().putString(CHAVE, pin).apply()
            }
        }).also { instancia = it }
    }
}
