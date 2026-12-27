package com.celcampro.rede

import java.net.BindException
import java.net.InetSocketAddress
import java.net.ServerSocket

/**
 * Espera as portas fixas dos testes ficarem livres. No Linux, o `close()` de um `ServerSocket` com
 * `accept()` pendente libera a porta de forma assíncrona, e o teste seguinte pode chegar antes.
 */
internal fun aguardarPortasLivres(vararg portas: Int, prazoMs: Long = 5_000) {
    val limite = System.nanoTime() + prazoMs * 1_000_000
    for (porta in portas) {
        while (true) {
            try {
                ServerSocket().use {
                    it.reuseAddress = true
                    it.bind(InetSocketAddress(porta))
                }
                break
            } catch (e: BindException) {
                if (System.nanoTime() > limite) throw e
                Thread.sleep(20)
            }
        }
    }
}
