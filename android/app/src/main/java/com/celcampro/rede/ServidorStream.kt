package com.celcampro.rede

import android.util.Log
import com.celcampro.dominio.CodigoErro
import com.celcampro.dominio.ErroComando
import com.celcampro.dominio.LimitadorTentativas
import com.celcampro.dominio.MaquinaEstadoWebcam
import com.celcampro.dominio.OrigemFoco
import com.celcampro.dominio.PoliticaAcesso
import com.celcampro.dominio.ResultadoPin
import com.celcampro.dominio.ResultadoFoco
import com.celcampro.dominio.TipoConexao
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.withContext
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.atomic.AtomicLong

/**
 * Servidor TCP do CelCam Pro (o celular é o servidor): vídeo H.264 na porta 5544 e controle
 * NDJSON na 5545, ambos com `TCP_NODELAY`, um cliente por canal (uma nova conexão substitui a
 * anterior). Todo o I/O roda em `Dispatchers.IO`.
 *
 * **Controle:** ao conectar envia `estado_sync` (seq = 1, crescente por conexão); depois, a cada
 * mudança do [MaquinaEstadoWebcam.estado] (venha do PC, do celular ou da telemetria) e a cada 5 s.
 * Comandos do PC são aplicados direto na máquina de estado; erros viram `erro` + `estado_sync`.
 *
 * **Vídeo:** [publicarFrame] é chamado pela thread do encoder e nunca bloqueia: cada cliente tem
 * uma fila limitada. Cliente novo recebe o SPS/PPS em cache e só vê frames a partir de um IDR
 * ([aoPrecisarQuadroChave] pede um ao encoder). Cliente lento perde os P pendentes e espera o
 * próximo IDR, em vez de acumular latência.
 *
 * **Áudio (5546, opcional):** [publicarAudio] é chamado pela thread de captura e também nunca
 * bloqueia: a fila do cliente é curta e descarta os pacotes mais antigos. A porta de áudio que
 * não abre apenas desliga o áudio; nunca derruba o vídeo nem o controle.
 *
 * **Autenticação (protocolo 2.0):** clientes não-loopback precisam enviar `autenticar` como primeira
 * mensagem na 5545 em até [prazoAutenticacaoMs]; 5544/5546 só aceitam o IP dessa sessão. Quem não
 * autentica é recusado sem tocar na sessão ativa.
 */
class ServidorStream(
    private val maquina: MaquinaEstadoWebcam,
    private val aoPrecisarQuadroChave: () -> Unit,
    private val portaVideo: Int = ProtocoloCelCam.PORTA_VIDEO,
    private val portaControle: Int = ProtocoloCelCam.PORTA_CONTROLE,
    /** Cria os `ServerSocket`s (injetável nos testes para simular recusa do sistema). */
    private val fabricaSocket: () -> ServerSocket = { ServerSocket() },
    /** Porta do canal de áudio (opcional: se não abrir, vídeo e controle seguem normais). */
    private val portaAudio: Int = ProtocoloAudio.PORTA,
    /** PIN vigente; `null` = nenhum cliente fora do loopback consegue autenticar. */
    private val pinAtual: () -> String? = { null },
    /** Quem dispensa o PIN (injetável: os testes só têm loopback). */
    private val ehIsento: (InetAddress) -> Boolean = { it.isLoopbackAddress },
    private val limitador: LimitadorTentativas = LimitadorTentativas(),
    private val prazoAutenticacaoMs: Long = 5_000,
    /** Endereço de bind opcional (`null` = todas as interfaces; testes usam loopback). */
    private val enderecoBind: InetAddress? = null,
) {
    /** Conexões de controle ainda em handshake (limitadas e fechadas no [parar]). */
    private val pendentes = mutableSetOf<Socket>()
    private val escopo = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val trava = Any()

    private var servidorVideo: ServerSocket? = null
    private var servidorControle: ServerSocket? = null
    private var servidorAudio: ServerSocket? = null

    @Volatile
    private var clienteVideo: ClienteVideo? = null

    @Volatile
    private var clienteAudio: ClienteAudio? = null

    @Volatile
    private var conexaoControle: ConexaoControle? = null

    /** Último SPS/PPS (frame tipo 0 já montado), reenviado a cada cliente de vídeo novo. */
    @Volatile
    private var configEmCache: ByteArray? = null

    private val _controleConectado = MutableStateFlow(false)
    private val _videoConectado = MutableStateFlow(false)
    private val _conexao = MutableStateFlow(TipoConexao.DESCONHECIDA)
    private val _audioConectado = MutableStateFlow(false)

    val controleConectado: StateFlow<Boolean> = _controleConectado.asStateFlow()
    val videoConectado: StateFlow<Boolean> = _videoConectado.asStateFlow()

    /** Há um cliente PC conectado ao canal de áudio (5546). */
    val audioConectado: StateFlow<Boolean> = _audioConectado.asStateFlow()

    /** `usb` quando o controle chega por loopback (`adb forward`), `wifi` por outro endereço. */
    val conexao: StateFlow<TipoConexao> = _conexao.asStateFlow()

    /**
     * Abre as portas e começa a aceitar clientes. Lança [IOException] se uma porta estiver ocupada
     * ou se o sistema recusar o socket (`SecurityException` é convertida); nada fica aberto.
     */
    fun iniciar() {
        synchronized(trava) {
            check(servidorVideo == null) { "Servidor já iniciado" }
            val video = abrir(portaVideo)
            val controle = try {
                abrir(portaControle)
            } catch (e: IOException) {
                runCatching { video.close() }
                throw e
            }
            servidorVideo = video
            servidorControle = controle
            // Áudio é opcional: porta ocupada ou recusada só desliga o canal de áudio.
            servidorAudio = try {
                abrir(portaAudio)
            } catch (e: IOException) {
                Log.w(TAG, "Porta de áudio $portaAudio indisponível; áudio desativado", e)
                null
            }
        }
        escopo.launch { aceitar(servidorVideo!!, "vídeo") { atenderVideo(it) } }
        escopo.launch { aceitar(servidorControle!!, "controle") { atenderControle(it) } }
        servidorAudio?.let { audio -> escopo.launch { aceitar(audio, "áudio") { atenderAudio(it) } } }
    }

    /** O canal de áudio abriu (`false` = a porta 5546 estava ocupada ou foi recusada). */
    val audioDisponivel: Boolean get() = servidorAudio != null

    /** Porta efetiva do canal de vídeo (útil quando iniciado com porta `0`). */
    val portaVideoLocal: Int get() = synchronized(trava) { servidorVideo?.localPort ?: portaVideo }

    /** Porta efetiva do canal de controle (útil quando iniciado com porta `0`). */
    val portaControleLocal: Int get() = synchronized(trava) { servidorControle?.localPort ?: portaControle }

    /** Porta efetiva do canal de áudio (útil quando iniciado com porta `0`). */
    val portaAudioLocal: Int get() = synchronized(trava) { servidorAudio?.localPort ?: portaAudio }

    /** Fecha tudo (portas e clientes). O servidor não pode ser reiniciado depois. */
    fun parar() {
        synchronized(trava) {
            runCatching { servidorVideo?.close() }
            runCatching { servidorControle?.close() }
            runCatching { servidorAudio?.close() }
            servidorVideo = null
            servidorControle = null
            servidorAudio = null
        }
        clienteVideo?.fechar()
        clienteAudio?.fechar()
        conexaoControle?.fechar()
        synchronized(trava) { pendentes.forEach { runCatching { it.close() } } }
        escopo.cancel()
    }

    private fun abrir(porta: Int): ServerSocket = fabricaSocket().apply {
        try {
            reuseAddress = true
            bind(if (enderecoBind != null) InetSocketAddress(enderecoBind, porta) else InetSocketAddress(porta))
        } catch (e: IOException) {
            runCatching { close() }
            throw e
        } catch (e: SecurityException) {
            // Ex.: Android 17+ sem permissão de rede local. Vira IOException: o chamador já trata.
            runCatching { close() }
            throw IOException("Sem permissão para abrir a porta $porta: ${e.message}", e)
        }
    }

    private suspend fun aceitar(servidor: ServerSocket, nome: String, atender: (Socket) -> Unit) =
        withContext(Dispatchers.IO) {
            while (isActive && !servidor.isClosed) {
                val socket = try {
                    servidor.accept()
                } catch (e: IOException) {
                    if (servidor.isClosed) break
                    Log.w(TAG, "Falha ao aceitar cliente de $nome", e)
                    delay(200)
                    continue
                } catch (e: SecurityException) {
                    // Conexão recusada pela política de rede local: segue aceitando as demais (USB).
                    Log.w(TAG, "Cliente de $nome recusado pelo sistema", e)
                    delay(200)
                    continue
                }
                try {
                    socket.tcpNoDelay = true
                    socket.keepAlive = true
                    atender(socket)
                } catch (e: IOException) {
                    Log.w(TAG, "Falha ao preparar cliente de $nome", e)
                    runCatching { socket.close() }
                }
            }
        }

    // ============================================================== vídeo

    /**
     * Recebe um frame do encoder (SPS/PPS, IDR ou P) e o distribui. Chamado na thread do encoder:
     * não bloqueia nem lança exceção. A rotação vigente é gravada no cabeçalho.
     */
    fun publicarFrame(tipo: TipoFrame, timestampUs: Long, payload: ByteArray) {
        if (payload.isEmpty() || payload.size > ProtocoloCelCam.TAMANHO_MAXIMO_PAYLOAD) return
        val rotacao = maquina.atual.orientacao.rotacaoGraus
        val frame = try {
            CodecVideo.prepararFrame(tipo, timestampUs, rotacao, payload.size).also {
                System.arraycopy(payload, 0, it, ProtocoloCelCam.TAMANHO_CABECALHO, payload.size)
            }
        } catch (e: ErroProtocolo) {
            Log.w(TAG, "Frame descartado: ${e.message}")
            return
        }
        if (tipo == TipoFrame.CONFIG) configEmCache = frame
        clienteVideo?.oferecer(tipo, frame)
    }

    /** Vídeo/áudio: sem sessão autenticada do mesmo IP, fecha sem enviar nada. */
    private fun recusarStream(socket: Socket): Boolean {
        val origem = socket.inetAddress
        val liberado = PoliticaAcesso.podeAbrirStream(
            isento = origem != null && ehIsento(origem),
            ipOrigem = origem?.hostAddress,
            ipSessaoControle = conexaoControle?.ip,
        )
        if (!liberado) runCatching { socket.close() }
        return !liberado
    }

    private fun atenderVideo(socket: Socket) {
        if (recusarStream(socket)) return
        val cliente = ClienteVideo(socket)
        // Fila preparada (SPS/PPS na frente, esperando IDR) antes de aparecer para o encoder.
        configEmCache?.let { cliente.fila.trySend(it) }
        val anterior = synchronized(trava) {
            clienteVideo.also { clienteVideo = cliente }
        }
        anterior?.fechar()
        _videoConectado.value = true
        aoPrecisarQuadroChave()
        escopo.launch {
            try {
                cliente.escrever()
            } finally {
                cliente.fechar()
                synchronized(trava) {
                    if (clienteVideo === cliente) {
                        clienteVideo = null
                        _videoConectado.value = false
                    }
                }
            }
        }
    }

    private inner class ClienteVideo(private val socket: Socket) {
        val fila = Channel<ByteArray>(CAPACIDADE_FILA_VIDEO)

        @Volatile
        private var fechado = false

        /** Só frames a partir de um IDR vão para este cliente. */
        @Volatile
        private var aguardandoIdr = true

        /** Depois de descartar a fila, o SPS/PPS vai de novo na frente do próximo IDR. */
        @Volatile
        private var reenviarConfig = false

        fun oferecer(tipo: TipoFrame, frame: ByteArray) {
            if (fechado) return
            when (tipo) {
                TipoFrame.CONFIG -> if (!fila.trySend(frame).isSuccess) atrasou()
                TipoFrame.IDR -> {
                    if (aguardandoIdr && reenviarConfig) {
                        limparFila()
                        configEmCache?.let { fila.trySend(it) }
                    }
                    aguardandoIdr = false
                    reenviarConfig = false
                    if (!fila.trySend(frame).isSuccess) {
                        // Fila cheia de frames antigos: o IDR vale mais que eles.
                        limparFila()
                        configEmCache?.let { fila.trySend(it) }
                        fila.trySend(frame)
                    }
                }
                TipoFrame.P -> {
                    if (aguardandoIdr) return
                    if (!fila.trySend(frame).isSuccess) atrasou()
                }
            }
        }

        /** Cliente lento: descarta o que está pendente e espera um novo IDR. */
        private fun atrasou() {
            limparFila()
            aguardandoIdr = true
            reenviarConfig = true
            aoPrecisarQuadroChave()
        }

        private fun limparFila() {
            while (fila.tryReceive().isSuccess) { /* descarta */ }
        }

        suspend fun escrever() = withContext(Dispatchers.IO) {
            try {
                val saida = socket.getOutputStream()
                for (frame in fila) {
                    saida.write(frame)
                    saida.flush()
                }
            } catch (e: IOException) {
                // Cliente saiu (ou foi substituído): encerra em silêncio.
            }
        }

        fun fechar() {
            fechado = true
            fila.close()
            runCatching { socket.close() }
        }
    }

    // ============================================================== áudio

    /**
     * Recebe [tamanho] bytes de PCM (s16le, 48 kHz, mono) capturados em [timestampUs] e os envia ao
     * cliente de áudio. Chamado na thread de captura: não bloqueia nem lança exceção. Sem cliente,
     * o pacote é descartado (a captura não depende de haver PC conectado).
     */
    fun publicarAudio(timestampUs: Long, pcm: ByteArray, tamanho: Int = pcm.size) {
        val cliente = clienteAudio ?: return
        val pacote = try {
            CodecAudio.codificar(timestampUs, pcm, tamanho)
        } catch (e: ErroProtocolo) {
            Log.w(TAG, "Pacote de áudio descartado: ${e.message}")
            return
        }
        cliente.fila.trySend(pacote)
    }

    private fun atenderAudio(socket: Socket) {
        if (recusarStream(socket)) return
        val cliente = ClienteAudio(socket)
        val anterior = synchronized(trava) {
            clienteAudio.also { clienteAudio = cliente }
        }
        anterior?.fechar()
        _audioConectado.value = true
        escopo.launch {
            try {
                cliente.escrever()
            } finally {
                cliente.fechar()
                synchronized(trava) {
                    if (clienteAudio === cliente) {
                        clienteAudio = null
                        _audioConectado.value = false
                    }
                }
            }
        }
    }

    private inner class ClienteAudio(private val socket: Socket) {
        /** Fila curta (~0,5 s): se o cliente atrasa, os pacotes mais antigos são descartados. */
        val fila = Channel<ByteArray>(CAPACIDADE_FILA_AUDIO, BufferOverflow.DROP_OLDEST)

        suspend fun escrever() = withContext(Dispatchers.IO) {
            try {
                val saida = socket.getOutputStream()
                for (pacote in fila) {
                    saida.write(pacote)
                    saida.flush()
                }
            } catch (e: IOException) {
                // Cliente saiu (ou foi substituído): encerra em silêncio.
            }
        }

        fun fechar() {
            fila.close()
            runCatching { socket.close() }
        }
    }

    // ============================================================ controle

    /** Emite `evento_foco` para o PC (foco por toque no celular ou por `foco_ponto`). */
    fun enviarEventoFoco(x: Double, y: Double, origem: OrigemFoco, resultado: ResultadoFoco) {
        conexaoControle?.mensagens?.trySend(CodecControle.linhaEventoFoco(x, y, origem, resultado))
    }

    /** Emite um `erro` (seguido de `estado_sync`) para o PC. */
    fun enviarErro(erro: ErroComando) {
        conexaoControle?.let {
            it.mensagens.trySend(CodecControle.linhaErro(erro))
            it.sinal.trySend(Unit)
        }
    }

    private fun atenderControle(socket: Socket) {
        val origem = socket.inetAddress
        if (origem != null && ehIsento(origem)) {
            registrarControle(ConexaoControle(socket))
            return
        }
        // O handshake roda fora do laço de accept: um intruso lento não trava as demais conexões.
        synchronized(trava) {
            if (pendentes.size >= MAXIMO_PENDENTES) {
                runCatching { socket.close() }
                return
            }
            pendentes += socket
        }
        escopo.launch {
            try {
                val conexao = autenticar(socket)
                if (conexao != null) registrarControle(conexao) else runCatching { socket.close() }
            } catch (e: IOException) {
                runCatching { socket.close() }
            } finally {
                synchronized(trava) { pendentes -= socket }
            }
        }
    }

    /**
     * A primeira mensagem decide. Devolve a sessão pronta (com o que veio junto do `autenticar`) ou
     * `null` depois de responder com o `erro` adequado.
     */
    private fun autenticar(socket: Socket): ConexaoControle? {
        val ip = socket.inetAddress?.hostAddress ?: return null
        val entrada = socket.getInputStream()
        val decodificador = DecodificadorLinhas()
        val buffer = ByteArray(4096)
        val fim = System.nanoTime() + prazoAutenticacaoMs * 1_000_000
        while (true) {
            val restanteMs = (fim - System.nanoTime()) / 1_000_000
            if (restanteMs <= 0) break
            socket.soTimeout = restanteMs.toInt()
            val n = try {
                entrada.read(buffer)
            } catch (e: SocketTimeoutException) {
                break
            }
            if (n < 0) return null
            val linhas = decodificador.alimentar(buffer, 0, n)
            val indice = linhas.indexOfFirst { CodecControle.tipoDe(it) != null }
            if (indice < 0) continue
            val tipo = CodecControle.tipoDe(linhas[indice])
            val leitura = CodecControle.interpretar(linhas[indice])
            if (leitura !is LeituraControle.Autenticar) {
                recusar(socket, CodigoErro.AUTENTICACAO_OBRIGATORIA, MENSAGEM_OBRIGATORIA, tipo)
                return null
            }
            return when (PoliticaAcesso.avaliarPin(ip, leitura.pin, pinAtual(), limitador)) {
                ResultadoPin.ACEITO -> {
                    socket.soTimeout = 0
                    ConexaoControle(socket, decodificador, linhas.drop(indice + 1), confirmar = true)
                }
                ResultadoPin.INVALIDO -> {
                    recusar(socket, CodigoErro.PIN_INVALIDO, "PIN inválido", "autenticar")
                    null
                }
                ResultadoPin.BLOQUEADO -> {
                    recusar(socket, CodigoErro.PIN_INVALIDO, "Muitas tentativas; aguarde 1 minuto", "autenticar")
                    null
                }
            }
        }
        recusar(socket, CodigoErro.AUTENTICACAO_OBRIGATORIA, "tempo de autenticação esgotado", null)
        return null
    }

    /** Envia o `erro` e fecha, esvaziando a entrada para o fechamento não virar RST e perder o erro. */
    private fun recusar(socket: Socket, codigo: CodigoErro, mensagem: String, comando: String?) {
        try {
            socket.getOutputStream().write(CodecControle.linhaErro(ErroComando(codigo, mensagem, comando)))
            socket.getOutputStream().flush()
            socket.shutdownOutput()
            socket.soTimeout = ESPERA_FECHAMENTO_MS
            val lixo = ByteArray(1024)
            val entrada = socket.getInputStream()
            var leituras = 0
            while (leituras++ < 16 && entrada.read(lixo) >= 0) { /* descarta */ }
        } catch (e: IOException) {
            // O cliente já foi embora.
        } finally {
            runCatching { socket.close() }
        }
    }

    private fun registrarControle(conexao: ConexaoControle) {
        val socket = conexao.socket
        val anterior = synchronized(trava) {
            if (servidorControle == null) { // o servidor parou durante o handshake
                conexao.fechar()
                return
            }
            conexaoControle.also { conexaoControle = conexao }
        }
        anterior?.fechar()
        _conexao.value = if (socket.inetAddress?.isLoopbackAddress == true) TipoConexao.USB else TipoConexao.WIFI
        _controleConectado.value = true
        escopo.launch {
            try {
                conexao.executar()
            } finally {
                conexao.fechar()
                synchronized(trava) {
                    if (conexaoControle === conexao) {
                        conexaoControle = null
                        _controleConectado.value = false
                        _conexao.value = TipoConexao.DESCONHECIDA
                    }
                }
            }
        }
    }

    private inner class ConexaoControle(
        val socket: Socket,
        private val decodificador: DecodificadorLinhas = DecodificadorLinhas(),
        /** Linhas que chegaram no mesmo pacote do `autenticar`. */
        private val restantes: List<String> = emptyList(),
        /** Responder `autenticacao_ok` antes do primeiro `estado_sync`. */
        private val confirmar: Boolean = false,
    ) {
        val ip: String? = socket.inetAddress?.hostAddress

        /** Mensagens avulsas (erro, pong, evento_foco); em excesso, descarta as mais antigas. */
        val mensagens = Channel<ByteArray>(LIMITE_MENSAGENS, BufferOverflow.DROP_OLDEST)

        /** Pedido de `estado_sync`; vários pedidos seguidos viram um só. */
        val sinal = Channel<Unit>(Channel.CONFLATED)
        private val seq = AtomicLong(0)

        suspend fun executar() = coroutineScope {
            val escritor = launch(Dispatchers.IO) { escrever() }
            val observador = launch { maquina.estado.collect { sinal.trySend(Unit) } }
            val relogio = launch {
                while (true) {
                    delay(INTERVALO_SYNC_MS)
                    sinal.trySend(Unit)
                }
            }
            try {
                withContext(Dispatchers.IO) { ler() }
            } finally {
                fechar() // destrava o escritor se ele estiver preso numa escrita
                escritor.cancel()
                observador.cancel()
                relogio.cancel()
            }
        }

        private suspend fun escrever() {
            try {
                val saida = socket.getOutputStream()
                if (confirmar) {
                    // Ordem do protocolo: ok, estado_sync (seq = 1) e só então as demais respostas.
                    saida.write(CodecControle.linhaAutenticacaoOk())
                    saida.write(CodecControle.linhaEstadoSync(seq.incrementAndGet(), maquina.atual))
                }
                while (true) {
                    val linha: ByteArray = select {
                        mensagens.onReceive { it }
                        sinal.onReceive { CodecControle.linhaEstadoSync(seq.incrementAndGet(), maquina.atual) }
                    }
                    saida.write(linha)
                    saida.flush()
                }
            } catch (e: IOException) {
                fechar() // destrava a leitura
            }
        }

        private fun ler() {
            val entrada = socket.getInputStream()
            val buffer = ByteArray(4096)
            try {
                restantes.forEach(::tratar)
                while (true) {
                    val n = entrada.read(buffer)
                    if (n < 0) break
                    for (linha in decodificador.alimentar(buffer, 0, n)) tratar(linha)
                }
            } catch (e: IOException) {
                // Conexão encerrada.
            }
        }

        private fun tratar(linha: String) {
            when (val leitura = CodecControle.interpretar(linha)) {
                LeituraControle.Ignorada -> Unit
                // Já autenticada (ou loopback): repetir é inofensivo.
                is LeituraControle.Autenticar -> mensagens.trySend(CodecControle.linhaAutenticacaoOk())
                is LeituraControle.Ping -> mensagens.trySend(CodecControle.linhaPong(leitura.t))
                is LeituraControle.Rejeitado -> enviarErroESync(leitura.erro)
                is LeituraControle.Comando -> {
                    val erro = maquina.aplicar(leitura.comando) ?: leitura.aviso
                    if (erro != null) enviarErroESync(erro)
                }
            }
        }

        private fun enviarErroESync(erro: ErroComando) {
            mensagens.trySend(CodecControle.linhaErro(erro))
            sinal.trySend(Unit) // o estado pode não ter mudado: força o sync mesmo assim
        }

        fun fechar() {
            runCatching { socket.close() }
        }
    }

    private companion object {
        const val TAG = "ServidorStream"

        /** ~0,5 s a 60 fps; acima disso o cliente é considerado lento. */
        const val CAPACIDADE_FILA_VIDEO = 30

        /** 25 pacotes de 20 ms = 0,5 s de áudio. */
        const val CAPACIDADE_FILA_AUDIO = 25
        const val LIMITE_MENSAGENS = 128
        const val INTERVALO_SYNC_MS = 5_000L
        const val MAXIMO_PENDENTES = 8
        const val ESPERA_FECHAMENTO_MS = 200
        const val MENSAGEM_OBRIGATORIA = "envie autenticar antes de qualquer comando"
    }
}
