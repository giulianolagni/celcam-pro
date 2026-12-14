package com.celcampro.dominio

import com.celcampro.rede.CodecControle
import com.celcampro.rede.JsonMini
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TelemetriaBateriaTest {

    @Test
    fun temperaturaRealVemDeExtraTemperaturaEmDecimos() {
        val l = TelemetriaBateria.interpretar(nivel = 87, escala = 100, carregando = true, decimosTemperatura = 312, temperaturaAnterior = 0.0)
        assertEquals(LeituraBateria(87, true, 31.2), l)
    }

    @Test
    fun temperaturaAusenteOuAbsurdaMantemALeituraAnterior() {
        val ausente = TelemetriaBateria.interpretar(50, 100, false, TelemetriaBateria.SEM_TEMPERATURA, 33.5)
        assertEquals(33.5, ausente!!.temperaturaC, 0.0)
        val absurda = TelemetriaBateria.interpretar(50, 100, false, 2_000, 33.5)
        assertEquals(33.5, absurda!!.temperaturaC, 0.0)
        assertEquals(-5.0, TelemetriaBateria.temperaturaC(-50)!!, 0.0)
        assertNull(TelemetriaBateria.temperaturaC(-401))
    }

    @Test
    fun nivelOuEscalaInvalidosNaoGeramLeitura() {
        assertNull(TelemetriaBateria.interpretar(-1, 100, false, 300, 0.0))
        assertNull(TelemetriaBateria.interpretar(50, 0, false, 300, 0.0))
    }

    @Test
    fun percentualUsaAEscalaELimitaA100() {
        assertEquals(50, TelemetriaBateria.interpretar(128, 256, false, 300, 0.0)!!.pct)
        assertEquals(100, TelemetriaBateria.interpretar(120, 100, false, 300, 0.0)!!.pct)
    }

    @Test
    fun temperaturaLidaChegaAoEstadoSync() {
        val maquina = MaquinaEstadoWebcam()
        val l = TelemetriaBateria.interpretar(64, 100, false, 347, maquina.atual.dispositivo.temperaturaC)!!
        maquina.atualizarDispositivo(
            maquina.atual.dispositivo.copy(bateriaPct = l.pct, carregando = l.carregando, temperaturaC = l.temperaturaC),
        )

        @Suppress("UNCHECKED_CAST")
        val sync = JsonMini.analisar(String(CodecControle.linhaEstadoSync(1, maquina.atual), Charsets.UTF_8).trim()) as Map<String, Any?>

        @Suppress("UNCHECKED_CAST")
        val dispositivo = sync["dispositivo"] as Map<String, Any?>
        assertEquals(34.7, dispositivo["temperatura_c"])
        assertEquals(64L, dispositivo["bateria_pct"])
    }
}
