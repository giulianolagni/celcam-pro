package com.celcampro.camera

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.media.MediaFormat
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.view.Surface
import com.celcampro.dominio.CodecVideo
import com.celcampro.dominio.ParametrosVideo
import com.celcampro.dominio.Resolucao
import com.celcampro.rede.TipoFrame

/**
 * Escolhe os parâmetros de encoder mais próximos do pedido que o hardware realmente suporta
 * (ex.: 4K a 60 fps costuma não existir; cai para 4K a 30 e, se preciso, para 1080p).
 * Puro/JVM: o teste de suporte entra como função.
 */
object NegociadorVideo {

    /**
     * @param candidatas resoluções que a câmera ativa oferece.
     * @param fpsPermitidos FPS que a câmera ativa oferece.
     * @param suporta `(largura, altura, fps) -> o encoder aceita?`
     * @return os parâmetros efetivos (iguais ao [pedido] quando suportados) ou `null` se nada serve.
     */
    fun negociar(
        pedido: ParametrosVideo,
        candidatas: List<Resolucao>,
        fpsPermitidos: List<Int>,
        suporta: (largura: Int, altura: Int, fps: Int) -> Boolean,
    ): ParametrosVideo? {
        val resolucoes = (listOf(pedido.resolucao) + candidatas.filter { it.area < pedido.resolucao.area })
            .distinct()
            .sortedByDescending { it.area }
        val fpsOrdenados = (listOf(pedido.fps) + fpsPermitidos.filter { it < pedido.fps })
            .distinct()
            .sortedDescending()
        for (r in resolucoes) {
            for (fps in fpsOrdenados) {
                if (suporta(r.largura, r.altura, fps)) {
                    return pedido.copy(largura = r.largura, altura = r.altura, fps = fps)
                }
            }
        }
        return null
    }

    /**
     * Como [negociar], considerando o codec: em cada combinação `(resolução, fps)`, da maior para a
     * menor (4K60 -> 4K30 -> 1080p60 -> 1080p30), tenta o codec pedido e depois H.264.
     */
    fun negociarComCodec(
        pedido: ParametrosVideo,
        candidatas: List<Resolucao>,
        fpsPermitidos: List<Int>,
        suporta: (codec: CodecVideo, largura: Int, altura: Int, fps: Int) -> Boolean,
    ): ParametrosVideo? {
        val codecs = listOf(pedido.codec, CodecVideo.H264).distinct()
        var escolhido = pedido.codec
        return negociar(pedido, candidatas, fpsPermitidos) { l, a, f ->
            val codec = codecs.firstOrNull { suporta(it, l, a, f) }
            if (codec != null) escolhido = codec
            codec != null
        }?.copy(codec = escolhido)
    }
}

/** Resultado de [CodificadorVideo.iniciar]: a superfície que a câmera alimenta e o que foi efetivamente configurado. */
class SessaoCodificador(val superficie: Surface, val efetivo: ParametrosVideo)

/**
 * Encoder H.264 ou HEVC (`MediaCodec`) de baixa latência alimentado por `Surface` direto da
 * `CameraCaptureSession`. Uma instância = um encoder; para mudar resolução ou FPS crie outra
 * instância (reconfiguração limpa), e para mudar só o bitrate use [alterarBitrate].
 *
 * A saída (Annex-B) sai por [aoSaida] na thread do encoder:
 * - `BUFFER_FLAG_CODEC_CONFIG` -> [TipoFrame.CONFIG] (SPS/PPS, ou VPS/SPS/PPS, com start codes);
 * - `BUFFER_FLAG_KEY_FRAME` -> [TipoFrame.IDR]; demais -> [TipoFrame.P].
 * `aoSaida` nunca deve bloquear (o servidor só enfileira).
 *
 * Perfil Main com fallback para Baseline e depois "padrão do aparelho"; sem B-frames; CBR quando
 * suportado; IDR a cada 1 s e sob demanda ([solicitarQuadroChave]).
 */
class CodificadorVideo(
    private val aoSaida: (tipo: TipoFrame, timestampUs: Long, payload: ByteArray) -> Unit,
    private val aoErro: (mensagem: String) -> Unit = {},
    /** Erro não transitório: este encoder não produz mais nada e precisa ser recriado. */
    private val aoFalhaFatal: (CodificadorVideo) -> Unit = {},
) {
    @Volatile
    private var codec: MediaCodec? = null
    private var thread: HandlerThread? = null

    /**
     * Só um encoder por vez publica no stream. Enquanto estiver desligado, o encoder guarda o
     * SPS/PPS e descarta a saída; ligado, emite o SPS/PPS logo antes de cada IDR.
     */
    @Volatile
    private var publicando = false

    @Volatile
    private var configAtual: ByteArray? = null

    @Volatile
    private var configDoFormato: ByteArray? = null

    /**
     * Cria, configura e inicia o encoder. Lança exceção se nenhum perfil/parâmetro funcionar;
     * nesse caso nada fica alocado.
     *
     * @param cameraSuporta a câmera entrega essa resolução nesse FPS?
     * @param fallbackH264 se o HEVC falhar na inicialização, tenta H.264 (`efetivo.codec` informa).
     */
    fun iniciar(
        pedido: ParametrosVideo,
        candidatas: List<Resolucao> = Resolucao.PADRAO,
        fpsPermitidos: List<Int> = ParametrosVideo.FPS_PERMITIDOS,
        cameraSuporta: (resolucao: Resolucao, fps: Int) -> Boolean = { _, _ -> true },
        fallbackH264: Boolean = true,
    ): SessaoCodificador {
        check(codec == null) { "Encoder já iniciado" }
        val capacidades = mutableMapOf<CodecVideo, MediaCodecInfo.VideoCapabilities?>()
        fun negociar(p: ParametrosVideo): ParametrosVideo =
            NegociadorVideo.negociarComCodec(p, candidatas, fpsPermitidos) { c, l, a, f ->
                val video = capacidades.getOrPut(c) { capacidadesDeVideo(c) }
                val encoderAceita = if (video == null) {
                    c == CodecVideo.H264
                } else {
                    video.isSizeSupported(l, a) && video.areSizeAndRateSupported(l, a, f.toDouble())
                }
                encoderAceita && cameraSuporta(Resolucao(l, a), f)
            } ?: p

        val efetivo = negociar(pedido)
        if (efetivo != pedido) Log.w(TAG, "Pedido $pedido não suportado; usando $efetivo")
        return try {
            abrir(efetivo)
        } catch (e: Exception) {
            if (efetivo.codec != CodecVideo.HEVC || !fallbackH264) throw e
            Log.w(TAG, "HEVC falhou; usando H.264", e)
            abrir(negociar(pedido.copy(codec = CodecVideo.H264)))
        }
    }

    /** Uma tentativa completa com o codec de [efetivo]; em falha nada fica alocado. */
    private fun abrir(efetivo: ParametrosVideo): SessaoCodificador {
        val mime = mimeDe(efetivo.codec)
        val novo = MediaCodec.createEncoderByType(mime)
        val t = HandlerThread("CodificadorVideo").apply { start() }
        var superficie: Surface? = null
        try {
            val capacidades = novo.codecInfo.getCapabilitiesForType(mime)
            val cbr = capacidades.encoderCapabilities
                ?.isBitrateModeSupported(MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_CBR) == true
            val lowLatency = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R &&
                capacidades.isFeatureSupported(MediaCodecInfo.CodecCapabilities.FEATURE_LowLatency)
            val handler = Handler(t.looper)

            // Tenta perfis com extras de baixa latência; por fim tenta formato mínimo (compatível com qualquer SoC).
            val tentativas = perfis(efetivo.codec).map { perfil -> formato(efetivo, perfil, cbr, lowLatency, extras = true) } +
                formato(efetivo, perfil = null, cbr = false, lowLatency = false, extras = false)

            var ultimaFalha: Exception? = null
            var configurado = false
            for (fmt in tentativas) {
                try {
                    novo.setCallback(chamadas, handler)
                    novo.configure(fmt, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
                    configurado = true
                    break
                } catch (e: Exception) {
                    if (e !is MediaCodec.CodecException && e !is IllegalArgumentException && e !is IllegalStateException) throw e
                    Log.w(TAG, "configure falhou com formato $fmt", e)
                    ultimaFalha = e
                    novo.reset()
                }
            }
            if (!configurado) {
                throw IllegalStateException("O encoder não aceitou a configuração $efetivo", ultimaFalha)
            }

            val entrada = novo.createInputSurface().also { superficie = it }
            publicando = false
            configAtual = null
            configDoFormato = null
            codec = novo
            thread = t
            novo.start()
            return SessaoCodificador(entrada, efetivo)
        } catch (e: Exception) {
            codec = null
            thread = null
            superficie?.release()
            runCatching { novo.release() }
            t.quitSafely()
            throw e
        }
    }

    /** Pede um quadro-chave (novo cliente conectado, cliente lento). */
    fun solicitarQuadroChave() {
        enviarParametro(Bundle().apply { putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0) })
    }

    /** Muda o bitrate em tempo real, sem reconfigurar nem trocar de superfície. */
    fun alterarBitrate(kbps: Int) {
        enviarParametro(Bundle().apply { putInt(MediaCodec.PARAMETER_KEY_VIDEO_BITRATE, kbps * 1000) })
    }

    /** Para e libera o encoder (a superfície devolvida por [iniciar] fica inválida). Idempotente. */
    fun parar() {
        val c = codec ?: return
        codec = null
        runCatching { c.stop() }
        runCatching { c.release() }
        thread?.quitSafely()
        thread = null
    }

    private fun enviarParametro(parametros: Bundle) {
        try {
            codec?.setParameters(parametros)
        } catch (e: IllegalStateException) {
            Log.w(TAG, "setParameters ignorado (encoder parado)", e)
        }
    }

    private fun formato(
        p: ParametrosVideo,
        perfil: Int?,
        cbr: Boolean,
        lowLatency: Boolean,
        extras: Boolean,
    ): MediaFormat =
        MediaFormat.createVideoFormat(mimeDe(p.codec), p.largura, p.altura).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
            setInteger(MediaFormat.KEY_BIT_RATE, p.bitrateKbps * 1000)
            setInteger(MediaFormat.KEY_FRAME_RATE, p.fps)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, INTERVALO_IDR_S)
            if (cbr) setInteger(MediaFormat.KEY_BITRATE_MODE, MediaCodecInfo.EncoderCapabilities.BITRATE_MODE_CBR)
            if (perfil != null) setInteger(MediaFormat.KEY_PROFILE, perfil)
            if (extras) {
                setInteger(MediaFormat.KEY_PRIORITY, 0) // tempo real
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0)
                if (lowLatency && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
                }
            }
        }

    private val chamadas = object : MediaCodec.Callback() {
        override fun onInputBufferAvailable(codec: MediaCodec, index: Int) = Unit

        override fun onOutputBufferAvailable(codec: MediaCodec, index: Int, info: MediaCodec.BufferInfo) {
            try {
                if (info.size > 0 && info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM == 0) {
                    val buffer = codec.getOutputBuffer(index) ?: return
                    buffer.position(info.offset)
                    buffer.limit(info.offset + info.size)
                    val bytes = ByteArray(info.size)
                    buffer.get(bytes)
                    entregar(bytes, info)
                }
            } catch (e: Exception) {
                Log.e(TAG, "Falha ao entregar saída do encoder", e)
            } finally {
                try {
                    codec.releaseOutputBuffer(index, false)
                } catch (e: IllegalStateException) {
                    // Encoder já parado.
                }
            }
        }

        override fun onOutputFormatChanged(codec: MediaCodec, format: MediaFormat) {
            val partes = listOf("csd-0", "csd-1", "csd-2").mapNotNull { chave ->
                format.getByteBuffer(chave)?.let { b -> ByteArray(b.remaining()).also { b.duplicate().get(it) } }
            }
            // HEVC traz VPS+SPS+PPS no csd-0; H.264 precisa de SPS (csd-0) e PPS (csd-1).
            val hevc = format.getString(MediaFormat.KEY_MIME) == MediaFormat.MIMETYPE_VIDEO_HEVC
            if (format.containsKey("csd-0") && (hevc || format.containsKey("csd-1"))) {
                configDoFormato = partes.reduce { a, b -> a + b }
            }
        }

        override fun onError(codec: MediaCodec, e: MediaCodec.CodecException) {
            Log.e(TAG, "Erro no encoder (transitório=${e.isTransient})", e)
            aoErro("Erro no encoder de vídeo: ${e.diagnosticInfo}")
            if (!e.isTransient) aoFalhaFatal(this@CodificadorVideo)
        }
    }

    private fun entregar(bytes: ByteArray, info: MediaCodec.BufferInfo) {
        if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0) {
            configAtual = bytes // só guarda; sai junto do próximo IDR
            return
        }
        if (!publicando) return
        val chave = info.flags and MediaCodec.BUFFER_FLAG_KEY_FRAME != 0
        if (chave) {
            // SPS/PPS imediatamente antes de cada IDR (alguns aparelhos só os informam no formato).
            (configAtual ?: configDoFormato)?.let { aoSaida(TipoFrame.CONFIG, info.presentationTimeUs, it) }
        }
        aoSaida(if (chave) TipoFrame.IDR else TipoFrame.P, info.presentationTimeUs, bytes)
    }

    /** Passa a publicar no stream e pede um IDR para o cliente começar logo. */
    fun ativarPublicacao() {
        publicando = true
        solicitarQuadroChave()
    }

    /** Para de publicar (o encoder continua rodando até [parar]). */
    fun pausarPublicacao() {
        publicando = false
    }

    companion object {
        private const val TAG = "CodificadorVideo"
        private const val INTERVALO_IDR_S = 1

        /**
         * H.264 sempre; HEVC só se há encoder que alcance ao menos 720p (o encoder HEVC por software
         * do Android fica limitado a resoluções pequenas e não serve para webcam).
         */
        fun codecsDisponiveis(): List<CodecVideo> {
            val hevc = runCatching {
                capacidadesDeVideo(CodecVideo.HEVC)?.isSizeSupported(1280, 720) == true
            }.getOrDefault(false)
            return if (hevc) listOf(CodecVideo.H264, CodecVideo.HEVC) else listOf(CodecVideo.H264)
        }

        private fun mimeDe(codec: CodecVideo): String = when (codec) {
            CodecVideo.H264 -> MediaFormat.MIMETYPE_VIDEO_AVC
            CodecVideo.HEVC -> MediaFormat.MIMETYPE_VIDEO_HEVC
        }

        /** Capacidades do primeiro encoder do aparelho para [codec] (`null` se não houver). */
        private fun capacidadesDeVideo(codec: CodecVideo): MediaCodecInfo.VideoCapabilities? {
            val mime = mimeDe(codec)
            val info = MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos.firstOrNull { info ->
                info.isEncoder && info.supportedTypes.any { it.equals(mime, ignoreCase = true) }
            }
            return info?.getCapabilitiesForType(mime)?.videoCapabilities
        }

        /**
         * HEVC: Main, depois o padrão do aparelho (`null`). H.264: Main, depois Baseline, depois o
         * padrão. Antes da API 29 não dá para proibir B-frames (`KEY_MAX_B_FRAMES`), então Baseline
         * vem primeiro.
         */
        private fun perfis(codec: CodecVideo): List<Int?> {
            if (codec == CodecVideo.HEVC) return listOf(MediaCodecInfo.CodecProfileLevel.HEVCProfileMain, null)
            val main = MediaCodecInfo.CodecProfileLevel.AVCProfileMain
            val baseline = MediaCodecInfo.CodecProfileLevel.AVCProfileBaseline
            return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                listOf(main, baseline, null)
            } else {
                listOf(baseline, main, null)
            }
        }
    }
}
