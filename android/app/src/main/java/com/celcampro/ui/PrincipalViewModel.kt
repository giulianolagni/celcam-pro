package com.celcampro.ui

import android.app.Application
import android.os.SystemClock
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.celcampro.BuildConfig
import com.celcampro.atualizacao.EstadoAtualizacao
import com.celcampro.atualizacao.GerenciadorAtualizacao
import com.celcampro.dominio.CalculadoraRotacao
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.ModoOrientacao
import com.celcampro.dominio.OrigemFoco
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.PontoFoco
import com.celcampro.servico.EstadoServico
import com.celcampro.servico.PinDoAparelho
import com.celcampro.servico.WebcamService
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.net.Inet4Address
import java.net.NetworkInterface

/**
 * Ponte entre a UI e o [WebcamService]. O estado vem da `MaquinaEstadoWebcam` do serviço (fonte
 * única de verdade) e os comandos da UI entram pela mesma máquina que os do PC. Também cuida de:
 *
 * - rotação do stream (`rotacao_graus`) a partir do ângulo do aparelho e do modo de orientação;
 * - temporizador de inatividade do Dim Screen (`dim.timer_s`);
 * - eventos de foco vindos do PC (para o anel de foco).
 *
 * Compartilhado entre `PrincipalActivity` e `ControlesBottomSheet` (via `activityViewModels`).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class PrincipalViewModel(aplicacao: Application) : AndroidViewModel(aplicacao) {

    private val servico = MutableStateFlow<WebcamService?>(null)

    val estado: StateFlow<EstadoWebcam?> = servico
        .flatMapLatest { it?.maquina?.estado ?: flowOf(null) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, null)

    val estadoServico: StateFlow<EstadoServico?> = servico
        .flatMapLatest { it?.estadoServico ?: flowOf(null) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, null)

    private val _mensagens = MutableSharedFlow<String>(extraBufferCapacity = 8)

    /** Erros de comandos aplicados pela UI (ex.: valor fora da faixa). */
    val mensagens: SharedFlow<String> = _mensagens.asSharedFlow()

    private val _focoDoPc = MutableSharedFlow<PontoFoco>(extraBufferCapacity = 4)

    /** Pontos de foco pedidos pelo PC (`foco_ponto`), para o anel de confirmação. */
    val focoDoPc: SharedFlow<PontoFoco> = _focoDoPc.asSharedFlow()

    private val _enderecoIp = MutableStateFlow<String?>(null)
    val enderecoIp: StateFlow<String?> = _enderecoIp.asStateFlow()

    private val gerenciadorPin = PinDoAparelho.obter(aplicacao)

    /** PIN de pareamento exigido dos clientes Wi-Fi. */
    val pin: StateFlow<String> = gerenciadorPin.pin

    fun novoPin() = gerenciadorPin.novoPin()

    private val angulo = MutableStateFlow(CalculadoraRotacao.ANGULO_DESCONHECIDO)
    private val _quadranteFisico = MutableStateFlow(0)

    /** Quadrante físico do aparelho (0/90/180/270), para girar os ícones dos controles. */
    val quadranteFisico: StateFlow<Int> = _quadranteFisico.asStateFlow()
    private var quadranteEfetivo = 0

    private val ultimaInteracao = MutableStateFlow(SystemClock.elapsedRealtime())

    /** Enquanto o sheet de controles está aberto o Dim Screen automático fica em espera. */
    val controlesAbertos = MutableStateFlow(false)

    // ---- atualização automática (GitHub Releases) ----
    private val gerenciadorAtualizacao = GerenciadorAtualizacao(aplicacao)

    /** Versão instalada (`BuildConfig.VERSION_NAME`), exibida nos controles. */
    val versaoAtual: String = BuildConfig.VERSION_NAME
    val estadoAtualizacao: StateFlow<EstadoAtualizacao> = gerenciadorAtualizacao.estado

    private val _pedidosInstalacao = MutableSharedFlow<File>(extraBufferCapacity = 1)

    /** APK validado a ser entregue ao instalador do sistema (a Activity abre o instalador). */
    val pedidosInstalacao: SharedFlow<File> = _pedidosInstalacao.asSharedFlow()

    init {
        viewModelScope.launch { acompanharRotacao() }
        viewModelScope.launch { acompanharDimAutomatico() }
        viewModelScope.launch { acompanharFocoDoPc() }
        viewModelScope.launch { atualizarEnderecoPeriodicamente() }
        viewModelScope.launch {
            // Depois que a câmera já subiu: rede em IO, sem competir com a abertura da sessão.
            delay(ESPERA_VERIFICACAO_AUTOMATICA_MS)
            verificarAtualizacao(manual = false)
        }
    }

    // ================================================================ atualização

    /** Ação "Verificar atualizações" dos controles. */
    fun verificarAtualizacoes() {
        viewModelScope.launch { verificarAtualizacao(manual = true) }
    }

    /** Reabre o instalador com o APK já baixado e validado (se houver). */
    fun instalarAtualizacao() {
        (estadoAtualizacao.value as? EstadoAtualizacao.Pronta)?.let { _pedidosInstalacao.tryEmit(it.arquivo) }
    }

    private suspend fun verificarAtualizacao(manual: Boolean) {
        gerenciadorAtualizacao.verificarEBaixar(manual)?.let { _pedidosInstalacao.tryEmit(it) }
    }

    // ================================================================ serviço e comandos

    fun definirServico(s: WebcamService?) {
        servico.value = s
    }

    /** Aplica um comando na máquina de estado, como se viesse do PC. */
    fun enviar(comando: ComandoWebcam) {
        val maquina = servico.value?.maquina ?: return
        maquina.aplicar(comando)?.let { _mensagens.tryEmit(it.mensagem) }
    }

    /** Mostra um aviso curto na tela principal (ex.: permissão negada). */
    fun avisar(texto: String) {
        _mensagens.tryEmit(texto)
    }

    fun encerrarWebcam() {
        WebcamService.parar(getApplication())
    }

    /** Qualquer toque do usuário: reinicia a contagem do Dim Screen automático. */
    fun registrarInteracao() {
        ultimaInteracao.value = SystemClock.elapsedRealtime()
    }

    /** Ângulo do `OrientationEventListener` (0..359, ou -1 com o aparelho deitado). */
    fun aoMudarAngulo(graus: Int) {
        angulo.value = graus
    }

    // ================================================================ rotação do stream

    private suspend fun acompanharRotacao() {
        // A cada giro do aparelho, troca de câmera (sensor frontal != traseiro) ou mudança de modo.
        val configuracao = estado.filterNotNull()
            .map { ConfigRotacao(it.orientacao.modo, it.perfilAtivo) }
            .distinctUntilChanged()
        combine(configuracao, angulo) { c, a -> c to a }.collect { (c, a) ->
            val maquina = servico.value?.maquina ?: return@collect
            val perfil = c.perfil ?: return@collect
            val r = CalculadoraRotacao.calcular(c.modo, a, _quadranteFisico.value, quadranteEfetivo)
            _quadranteFisico.value = r.quadranteFisico
            quadranteEfetivo = r.quadranteEfetivo
            val graus = CalculadoraRotacao.rotacaoStream(perfil, r.quadranteEfetivo)
            if (graus != maquina.atual.orientacao.rotacaoGraus) maquina.atualizarRotacao(graus)
        }
    }

    private data class ConfigRotacao(val modo: ModoOrientacao, val perfil: PerfilCamera?)

    // ================================================================ Dim Screen automático

    private suspend fun acompanharDimAutomatico() {
        val chave = estado.filterNotNull()
            .map { Triple(it.dim.ligado, it.dim.timerS, it.ringLight.ligado) }
            .distinctUntilChanged()
        combine(chave, ultimaInteracao, controlesAbertos) { c, _, abertos -> c to abertos }
            .collectLatest { (config, abertos) ->
            val (dimLigado, timerS, ringLigado) = config
            // Só arma o timer com Dim e Ring Light desligados, timer escolhido e sem mexer nos controles.
            if (dimLigado || ringLigado || timerS <= 0 || abertos) return@collectLatest
            delay(timerS * 1000L)
            enviar(ComandoWebcam.ConfigDim(ligado = true))
        }
    }

    // ================================================================ foco vindo do PC

    private suspend fun acompanharFocoDoPc() {
        servico.collectLatest { s ->
            val maquina = s?.maquina ?: return@collectLatest
            var visto = maquina.atual.foco.ponto?.sequencia ?: 0L
            maquina.estado.collect { e ->
                val ponto = e.foco.ponto ?: return@collect
                if (ponto.sequencia > visto) {
                    visto = ponto.sequencia
                    if (ponto.origem == OrigemFoco.PC) _focoDoPc.tryEmit(ponto)
                }
            }
        }
    }

    // ================================================================ rede

    private suspend fun atualizarEnderecoPeriodicamente() {
        while (true) {
            _enderecoIp.value = withContext(Dispatchers.IO) { lerEnderecoIpv4() }
            delay(INTERVALO_IP_MS)
        }
    }

    private companion object {
        const val INTERVALO_IP_MS = 10_000L
        const val ESPERA_VERIFICACAO_AUTOMATICA_MS = 3_000L

        /** Primeiro IPv4 de rede local (prefere Wi-Fi/Ethernet/ponto de acesso). */
        fun lerEnderecoIpv4(): String? = try {
            val candidatos = NetworkInterface.getNetworkInterfaces().toList()
                .filter { it.isUp && !it.isLoopback }
                .flatMap { ni -> ni.inetAddresses.toList().filterIsInstance<Inet4Address>().map { ni.name to it } }
                .filter { (_, a) -> !a.isLoopbackAddress && !a.isLinkLocalAddress }
            val preferido = candidatos.firstOrNull { (nome, _) ->
                nome.startsWith("wlan") || nome.startsWith("eth") || nome.startsWith("ap")
            }
            (preferido ?: candidatos.firstOrNull())?.second?.hostAddress
        } catch (e: Exception) {
            null
        }
    }
}
