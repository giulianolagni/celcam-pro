package com.celcampro.rede

import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import com.celcampro.dominio.MaquinaEstadoWebcam
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.IOException
import java.net.ServerSocket
import java.net.SocketAddress

/**
 * Android 17 (API 37) recusa NSD/sockets na LAN com `SecurityException` ("Missing local network
 * permission") quando falta `ACCESS_LOCAL_NETWORK`. No Galaxy S24+ isso abortava a montagem do
 * `WebcamService` antes de abrir a câmera. Estes testes garantem que a recusa nunca escapa.
 */
class RedeLocalRecusadaTest {

    private class RegistradorFalso(var erro: RuntimeException? = null, var erroRemover: RuntimeException? = null) : RegistradorNsd {
        var registros = 0
        var remocoes = 0

        override fun registrar(info: NsdServiceInfo, ouvinte: NsdManager.RegistrationListener) {
            erro?.let { throw it }
            registros++
        }

        override fun remover(ouvinte: NsdManager.RegistrationListener) {
            remocoes++
            erroRemover?.let { throw it }
        }
    }

    @Test
    fun mdnsSemPermissaoDeRedeLocalNaoLancaENaoFicaRegistrado() {
        val registrador = RegistradorFalso(erro = SecurityException("Missing local network permission"))
        val anunciador = AnunciadorMdns(registrador, nomeAparelho = "SM-S926B")

        assertFalse(anunciador.iniciar())
        assertNull(anunciador.nomeRegistrado.value)
        anunciador.parar() // sem registro: não chama o sistema
        assertEquals(0, registrador.remocoes)

        // A permissão passou a valer: uma nova tentativa registra normalmente.
        registrador.erro = null
        assertTrue(anunciador.iniciar())
        assertEquals(1, registrador.registros)
    }

    @Test
    fun mdnsComFalhaGenericaOuNaRemocaoNuncaLanca() {
        val registrador = RegistradorFalso(erro = IllegalArgumentException("sem Wi-Fi"))
        val anunciador = AnunciadorMdns(registrador, nomeAparelho = "SM-S926B")
        assertFalse(anunciador.iniciar())

        registrador.erro = null
        registrador.erroRemover = SecurityException("Missing local network permission")
        assertTrue(anunciador.iniciar())
        assertTrue(anunciador.iniciar()) // idempotente
        assertEquals(1, registrador.registros)
        anunciador.parar()
        assertEquals(1, registrador.remocoes)
    }

    /** `ServerSocket` cujo `bind` é recusado pelo sistema. */
    private class SocketRecusado(val fechados: MutableList<SocketRecusado>) : ServerSocket() {
        override fun bind(endpoint: SocketAddress?) {
            throw SecurityException("Missing local network permission")
        }

        override fun close() {
            fechados += this
            super.close()
        }
    }

    @Test
    fun servidorRecusadoPeloSistemaViraIOExceptionSemVazarSocket() {
        val fechados = mutableListOf<SocketRecusado>()
        val servidor = ServidorStream(
            MaquinaEstadoWebcam(),
            aoPrecisarQuadroChave = {},
            portaVideo = 15_644,
            portaControle = 15_645,
            fabricaSocket = { SocketRecusado(fechados) },
        )
        try {
            servidor.iniciar()
            fail("Era esperada IOException")
        } catch (e: IOException) {
            assertTrue(e.cause is SecurityException)
        } finally {
            servidor.parar()
        }
        assertEquals(1, fechados.size)
        assertTrue(fechados.single().isClosed)
    }
}
