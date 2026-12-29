package com.celcampro.dominio

import java.security.SecureRandom
import java.util.Locale
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** PIN de pareamento (protocolo, seção 2.0): 6 dígitos ASCII, zeros à esquerda preservados. */
object Pin {
    const val TAMANHO = 6

    fun valido(pin: String?): Boolean = pin != null && pin.length == TAMANHO && pin.all { it in '0'..'9' }

    fun gerar(aleatorio: SecureRandom = SecureRandom()): String =
        String.format(Locale.ROOT, "%06d", aleatorio.nextInt(1_000_000))
}

/** Onde o PIN sobrevive entre execuções do app. */
interface ArmazenamentoPin {
    fun ler(): String?
    fun gravar(pin: String)
}

/** Dono do PIN vigente: cria na primeira execução e troca no "Novo PIN". */
class GerenciadorPin(
    private val armazenamento: ArmazenamentoPin,
    private val gerar: () -> String = { Pin.gerar() },
) {
    private val _pin = MutableStateFlow(armazenamento.ler()?.takeIf(Pin::valido) ?: gerar().also(armazenamento::gravar))
    val pin: StateFlow<String> = _pin.asStateFlow()

    @Synchronized
    fun novoPin() {
        var novo = gerar()
        while (novo == _pin.value) novo = gerar()
        armazenamento.gravar(novo)
        _pin.value = novo
    }
}

/**
 * Limite de PINs errados por IP: ao atingir [maximo] erros o IP fica bloqueado por [bloqueioMs]
 * (nem o PIN certo é aceito nesse intervalo). Um acerto zera a contagem.
 */
class LimitadorTentativas(
    private val maximo: Int = 5,
    private val bloqueioMs: Long = 60_000,
    private val relogio: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    private class Registro(var erros: Int, var ultimoErro: Long)

    private val registros = HashMap<String, Registro>()

    @Synchronized
    fun bloqueado(ip: String): Boolean {
        val r = registros[ip] ?: return false
        if (relogio() - r.ultimoErro >= bloqueioMs) {
            registros.remove(ip)
            return false
        }
        return r.erros >= maximo
    }

    @Synchronized
    fun registrarErro(ip: String) {
        val agora = relogio()
        registros.values.removeAll { agora - it.ultimoErro >= bloqueioMs }
        val r = registros.getOrPut(ip) { Registro(0, agora) }
        r.erros++
        r.ultimoErro = agora
    }

    @Synchronized
    fun registrarAcerto(ip: String) {
        registros.remove(ip)
    }
}

enum class ResultadoPin { ACEITO, INVALIDO, BLOQUEADO }

/** Regras puras de autenticação e liberação das portas. */
object PoliticaAcesso {
    /** Confere o PIN recebido de [ip], aplicando o limite de tentativas. Sem [pinAtual] nada passa. */
    fun avaliarPin(ip: String, recebido: String?, pinAtual: String?, limitador: LimitadorTentativas): ResultadoPin {
        if (limitador.bloqueado(ip)) return ResultadoPin.BLOQUEADO
        if (!Pin.valido(recebido) || recebido != pinAtual) {
            limitador.registrarErro(ip)
            return ResultadoPin.INVALIDO
        }
        limitador.registrarAcerto(ip)
        return ResultadoPin.ACEITO
    }

    /** Vídeo e áudio: só isentos (nenhum por padrão) ou o IP da sessão de controle autenticada. */
    fun podeAbrirStream(isento: Boolean, ipOrigem: String?, ipSessaoControle: String?): Boolean =
        isento || (ipOrigem != null && ipOrigem == ipSessaoControle)
}

/** URI do QR Code de pareamento. */
object UriPareamento {
    fun montar(ip: String, pin: String, porta: Int = 5545): String = "celcam://conectar?ip=$ip&porta=$porta&pin=$pin"
}
