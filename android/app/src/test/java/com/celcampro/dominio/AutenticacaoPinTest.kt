package com.celcampro.dominio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.SecureRandom

class AutenticacaoPinTest {

    private class Memoria(var valor: String? = null) : ArmazenamentoPin {
        override fun ler() = valor
        override fun gravar(pin: String) {
            valor = pin
        }
    }

    @Test
    fun pinTemSeisDigitosComZerosAEsquerda() {
        val pequeno = object : SecureRandom() {
            override fun nextInt(bound: Int) = 42
        }
        assertEquals("000042", Pin.gerar(pequeno))
        repeat(100) { assertTrue(Pin.valido(Pin.gerar())) }
        listOf(null, "", "12345", "1234567", "12345a", "١٢٣٤٥٦").forEach { assertFalse(Pin.valido(it)) }
    }

    @Test
    fun gerenciadorPersisteRestauraETrocaOPin() {
        val memoria = Memoria()
        val primeiro = GerenciadorPin(memoria).pin.value
        assertEquals(primeiro, memoria.valor)
        val outro = GerenciadorPin(memoria)
        assertEquals(primeiro, outro.pin.value)
        outro.novoPin()
        assertNotEquals(primeiro, outro.pin.value)
        assertEquals(outro.pin.value, memoria.valor)
    }

    @Test
    fun limiteBloqueiaPorIpAteOPrazoEZeraNoAcerto() {
        var agora = 0L
        val limitador = LimitadorTentativas(maximo = 3, bloqueioMs = 1_000) { agora }
        fun avaliar(ip: String, pin: String?) = PoliticaAcesso.avaliarPin(ip, pin, "042917", limitador)

        repeat(2) { assertEquals(ResultadoPin.INVALIDO, avaliar("a", "000000")) }
        assertEquals(ResultadoPin.ACEITO, avaliar("a", "042917"))
        repeat(3) { assertEquals(ResultadoPin.INVALIDO, avaliar("a", null)) }
        assertEquals(ResultadoPin.BLOQUEADO, avaliar("a", "042917"))
        assertEquals(ResultadoPin.ACEITO, avaliar("b", "042917"))
        agora = 1_000
        assertEquals(ResultadoPin.ACEITO, avaliar("a", "042917"))
    }

    @Test
    fun semPinVigenteNadaEAceito() {
        assertEquals(ResultadoPin.INVALIDO, PoliticaAcesso.avaliarPin("a", null, null, LimitadorTentativas()))
    }

    @Test
    fun streamSoParaIsentoOuIpDaSessaoDeControle() {
        assertTrue(PoliticaAcesso.podeAbrirStream(true, "127.0.0.1", null))
        assertTrue(PoliticaAcesso.podeAbrirStream(false, "192.168.0.5", "192.168.0.5"))
        assertFalse(PoliticaAcesso.podeAbrirStream(false, "192.168.0.6", "192.168.0.5"))
        assertFalse(PoliticaAcesso.podeAbrirStream(false, "192.168.0.5", null))
        assertFalse(PoliticaAcesso.podeAbrirStream(false, null, null))
    }

    @Test
    fun uriDePareamento() {
        assertEquals(
            "celcam://conectar?ip=192.168.0.23&porta=5545&pin=042917",
            UriPareamento.montar("192.168.0.23", "042917"),
        )
    }
}
