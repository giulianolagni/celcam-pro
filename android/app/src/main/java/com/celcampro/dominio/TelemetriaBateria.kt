package com.celcampro.dominio

/** Leitura da bateria já interpretada para o bloco `dispositivo` do `estado_sync`. */
data class LeituraBateria(val pct: Int, val carregando: Boolean, val temperaturaC: Double)

/**
 * Interpretação pura (JVM) dos extras do `ACTION_BATTERY_CHANGED`. O `WebcamService` só lê os
 * inteiros do `Intent`; as regras ficam aqui para serem testadas.
 */
object TelemetriaBateria {

    /** Valor usado quando o `Intent` não traz `EXTRA_TEMPERATURE`. */
    const val SEM_TEMPERATURA = Int.MIN_VALUE

    /** Faixa plausível em décimos de °C (-40 °C a 100 °C); fora dela a leitura é descartada. */
    private val FAIXA_DECIMOS = -400..1000

    /**
     * @param nivel `EXTRA_LEVEL`; @param escala `EXTRA_SCALE` (sem eles não há leitura: `null`).
     * @param carregando na tomada/USB ou status de carga/cheia.
     * @param decimosTemperatura `EXTRA_TEMPERATURE` em décimos de °C (312 = 31,2 °C), ou [SEM_TEMPERATURA].
     * @param temperaturaAnterior mantida quando a temperatura vem ausente ou absurda.
     */
    fun interpretar(
        nivel: Int,
        escala: Int,
        carregando: Boolean,
        decimosTemperatura: Int,
        temperaturaAnterior: Double,
    ): LeituraBateria? {
        if (nivel < 0 || escala <= 0) return null
        val pct = (nivel * 100 / escala).coerceIn(0, 100)
        return LeituraBateria(pct, carregando, temperaturaC(decimosTemperatura) ?: temperaturaAnterior)
    }

    /** `EXTRA_TEMPERATURE / 10` em °C, ou `null` se ausente ou fora da faixa plausível. */
    fun temperaturaC(decimos: Int): Double? =
        if (decimos == SEM_TEMPERATURA || decimos !in FAIXA_DECIMOS) null else decimos / 10.0
}
