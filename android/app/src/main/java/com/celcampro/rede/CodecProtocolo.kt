package com.celcampro.rede

import com.celcampro.dominio.CodecVideo as CodecVideoDominio
import com.celcampro.dominio.CodigoErro
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.EixoEspelho
import com.celcampro.dominio.Enquadramento
import com.celcampro.dominio.ErroComando
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.ModoBalancoBranco
import com.celcampro.dominio.ModoEstabilizacao
import com.celcampro.dominio.ModoExposicaoManual
import com.celcampro.dominio.ModoGrid
import com.celcampro.dominio.ModoOrientacao
import com.celcampro.dominio.ModoReducaoRuido
import com.celcampro.dominio.OrigemFoco
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.ResultadoFoco
import com.celcampro.dominio.TemperaturaCor
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/*
 * Codec puro (JVM, sem Android e sem I/O) do protocolo CelCam Pro v1.
 * Contrato: `protocolo/PROTOCOLO.md`. Referência do outro lado: `desktop/celcam/rede/protocolo.py`.
 *
 * - Vídeo (porta 5544): frames `[4B tamanho][1B tipo][8B timestamp_us][2B rotacao][payload]`, big-endian.
 * - Controle (porta 5545): NDJSON em UTF-8, uma mensagem por linha terminada em `\n`.
 * - Áudio (porta 5546): ver `CodecAudio.kt`.
 */

object ProtocoloCelCam {
    const val PORTA_VIDEO = 5544
    const val PORTA_CONTROLE = 5545
    const val PORTA_AUDIO = 5546
    const val VERSAO = 1
    const val TIPO_SERVICO_MDNS = "_celcam._tcp."

    const val TAMANHO_CABECALHO = 15
    const val TAMANHO_MAXIMO_PAYLOAD = 16 * 1024 * 1024
    val ROTACOES_VALIDAS = listOf(0, 90, 180, 270)
}

// ====================================================================== vídeo

/** Violação do contrato de vídeo (a conexão de vídeo deve ser fechada). */
class ErroProtocolo(mensagem: String) : Exception(mensagem)

/** Valor do campo `tipo` do cabeçalho de vídeo. */
enum class TipoFrame(val codigo: Int) {
    /** SPS/PPS com start codes. */
    CONFIG(0),

    /** Quadro-chave. */
    IDR(1),

    /** Quadro não-chave. */
    P(2);

    companion object {
        fun deCodigo(codigo: Int): TipoFrame? = entries.firstOrNull { it.codigo == codigo }
    }
}

class FrameVideo(
    val tipo: TipoFrame,
    val timestampUs: Long,
    val rotacaoGraus: Int,
    val payload: ByteArray,
) {
    override fun equals(other: Any?): Boolean =
        other is FrameVideo && tipo == other.tipo && timestampUs == other.timestampUs &&
            rotacaoGraus == other.rotacaoGraus && payload.contentEquals(other.payload)

    override fun hashCode(): Int =
        ((tipo.hashCode() * 31 + timestampUs.hashCode()) * 31 + rotacaoGraus) * 31 + payload.contentHashCode()

    override fun toString(): String = "FrameVideo($tipo, ts=$timestampUs, rot=$rotacaoGraus, ${payload.size}B)"
}

object CodecVideo {
    private const val TAMANHO = ProtocoloCelCam.TAMANHO_CABECALHO

    /**
     * Aloca o frame completo (`15 + tamanhoPayload` bytes) com o cabeçalho já preenchido; o chamador
     * copia o payload a partir do offset [ProtocoloCelCam.TAMANHO_CABECALHO]. Evita uma cópia extra
     * na thread do encoder.
     */
    fun prepararFrame(tipo: TipoFrame, timestampUs: Long, rotacaoGraus: Int, tamanhoPayload: Int): ByteArray {
        if (tamanhoPayload <= 0 || tamanhoPayload > ProtocoloCelCam.TAMANHO_MAXIMO_PAYLOAD) {
            throw ErroProtocolo("tamanho de payload inválido: $tamanhoPayload")
        }
        if (rotacaoGraus !in ProtocoloCelCam.ROTACOES_VALIDAS) {
            throw ErroProtocolo("rotacao_graus inválida: $rotacaoGraus")
        }
        val bytes = ByteArray(TAMANHO + tamanhoPayload)
        ByteBuffer.wrap(bytes).order(ByteOrder.BIG_ENDIAN)
            .putInt(tamanhoPayload)
            .put(tipo.codigo.toByte())
            .putLong(timestampUs)
            .putShort(rotacaoGraus.toShort())
        return bytes
    }

    fun codificar(frame: FrameVideo): ByteArray {
        val bytes = prepararFrame(frame.tipo, frame.timestampUs, frame.rotacaoGraus, frame.payload.size)
        System.arraycopy(frame.payload, 0, bytes, TAMANHO, frame.payload.size)
        return bytes
    }
}

/**
 * Acumula bytes e extrai frames completos, robusto a fragmentação TCP (um frame em vários
 * `recv`, vários frames em um `recv`). Usado nos testes e para depuração; o servidor só escreve.
 */
class DecodificadorFrames {
    private val buffer = ByteArrayOutputStream()
    private var pendente = ByteArray(0)

    val bytesPendentes: Int get() = pendente.size

    @Throws(ErroProtocolo::class)
    fun alimentar(dados: ByteArray, inicio: Int = 0, tamanho: Int = dados.size - inicio): List<FrameVideo> {
        buffer.reset()
        buffer.write(pendente)
        buffer.write(dados, inicio, tamanho)
        val todos = buffer.toByteArray()
        val frames = mutableListOf<FrameVideo>()
        var pos = 0
        while (todos.size - pos >= ProtocoloCelCam.TAMANHO_CABECALHO) {
            val cab = ByteBuffer.wrap(todos, pos, ProtocoloCelCam.TAMANHO_CABECALHO).order(ByteOrder.BIG_ENDIAN)
            val n = cab.getInt()
            val codigo = cab.get().toInt() and 0xFF
            val ts = cab.getLong()
            val rot = cab.getShort().toInt() and 0xFFFF
            if (n <= 0 || n > ProtocoloCelCam.TAMANHO_MAXIMO_PAYLOAD) throw ErroProtocolo("tamanho_payload inválido: $n")
            val tipo = TipoFrame.deCodigo(codigo) ?: throw ErroProtocolo("tipo de frame desconhecido: $codigo")
            if (rot !in ProtocoloCelCam.ROTACOES_VALIDAS) throw ErroProtocolo("rotacao_graus inválida: $rot")
            val fim = pos + ProtocoloCelCam.TAMANHO_CABECALHO + n
            if (todos.size < fim) break
            frames += FrameVideo(tipo, ts, rot, todos.copyOfRange(pos + ProtocoloCelCam.TAMANHO_CABECALHO, fim))
            pos = fim
        }
        pendente = todos.copyOfRange(pos, todos.size)
        return frames
    }

    fun reiniciar() {
        pendente = ByteArray(0)
    }
}

// ==================================================================== controle

/** Resultado da leitura de uma linha NDJSON recebida do PC. */
sealed interface LeituraControle {
    /** Comando válido; [aviso] é um campo descartado (tipo errado/fora do domínio), a reportar via `erro`. */
    data class Comando(val comando: ComandoWebcam, val aviso: ErroComando? = null) : LeituraControle

    /** `autenticar`: resolvido na camada de rede. [pin] é `null` se ausente ou não for texto. */
    data class Autenticar(val pin: String?) : LeituraControle

    /** `ping`: resolvido na camada de rede (resposta `pong` com o mesmo [t]). */
    data class Ping(val t: Long?) : LeituraControle

    /** Mensagem reconhecida mas inaproveitável (campo obrigatório ausente, `tipo` desconhecido). */
    data class Rejeitado(val erro: ErroComando) : LeituraControle

    /** Linha vazia, JSON inválido ou sem `tipo`: ignorada em silêncio. */
    data object Ignorada : LeituraControle
}

/**
 * Acumula **bytes** (não texto, para não quebrar caracteres UTF-8 multibyte entre leituras) e
 * devolve cada linha completa decodificada. Tolera `\r\n`. Linhas maiores que [maxLinha] são
 * descartadas inteiras (até o próximo `\n`) para limitar a memória.
 */
class DecodificadorLinhas(private val maxLinha: Int = 256 * 1024) {
    private var linha = ByteArrayOutputStream()
    private var descartando = false

    fun alimentar(dados: ByteArray, inicio: Int = 0, tamanho: Int = dados.size - inicio): List<String> {
        val linhas = mutableListOf<String>()
        for (i in inicio until inicio + tamanho) {
            val b = dados[i]
            if (b == NOVA_LINHA) {
                if (!descartando) linhas += String(linha.toByteArray(), Charsets.UTF_8)
                linha.reset()
                descartando = false
            } else if (!descartando) {
                if (linha.size() >= maxLinha) {
                    linha.reset()
                    descartando = true
                } else {
                    linha.write(b.toInt())
                }
            }
        }
        return linhas
    }

    fun reiniciar() {
        linha.reset()
        descartando = false
    }

    private companion object {
        const val NOVA_LINHA = '\n'.code.toByte()
    }
}

object CodecControle {

    // ------------------------------------------------------------ PC -> celular

    /** Interpreta uma linha NDJSON recebida. Nunca lança exceção. */
    fun interpretar(linha: String): LeituraControle {
        val texto = linha.trim()
        if (texto.isEmpty()) return LeituraControle.Ignorada
        val obj = try {
            JsonMini.analisar(texto)
        } catch (e: JsonInvalido) {
            return LeituraControle.Ignorada
        }
        @Suppress("UNCHECKED_CAST")
        val campos = obj as? Map<String, Any?> ?: return LeituraControle.Ignorada
        val tipo = campos["tipo"] as? String ?: return LeituraControle.Ignorada
        if (tipo == "autenticar") return LeituraControle.Autenticar(campos["pin"] as? String)
        val leitor = Leitor(campos, tipo)
        return try {
            lerComando(tipo, leitor)
        } catch (e: CampoInvalido) {
            LeituraControle.Rejeitado(ErroComando(e.codigo, e.message ?: "comando inválido", tipo))
        }
    }

    private fun lerComando(tipo: String, l: Leitor): LeituraControle {
        val comando: ComandoWebcam = when (tipo) {
            "ping" -> return LeituraControle.Ping(l.longOpc("t"))
            "trocar_camera" -> ComandoWebcam.TrocarCamera(l.textoObrigatorio("camera_id"))
            "inverter_camera" -> ComandoWebcam.InverterCamera
            "config_flash" -> ComandoWebcam.ConfigFlash(l.boolOpc("ligado"), l.intOpc("nivel"))
            "config_ring_light" -> ComandoWebcam.ConfigRingLight(
                ligado = l.boolOpc("ligado"),
                brilho = l.intOpc("brilho"),
                espessura = l.intOpc("espessura"),
                temperatura = l.enumOpc("temperatura", { TemperaturaCor.deValor(it) }),
            )
            "config_video" -> ComandoWebcam.ConfigVideo(
                largura = l.intOpc("largura"),
                altura = l.intOpc("altura"),
                fps = l.intOpc("fps"),
                bitrateKbps = l.intOpc("bitrate_kbps"),
                codec = l.codecOpc("codec"),
            )
            "config_orientacao" -> ComandoWebcam.ConfigOrientacao(
                modo = l.enumOpc("modo", { ModoOrientacao.deValor(it) }),
                enquadramento = l.enumOpc("enquadramento", { Enquadramento.deValor(it) }),
            )
            "alternar_espelho" -> ComandoWebcam.AlternarEspelho(
                l.enumObrigatorio("eixo", { EixoEspelho.deValor(it) }),
            )
            "alternar_grid" -> ComandoWebcam.AlternarGrid(l.enumOpc("modo", { ModoGrid.deValor(it) }))
            "config_dim" -> ComandoWebcam.ConfigDim(l.boolOpc("ligado"), l.intOpc("timer_s"))
            "foco_ponto" -> ComandoWebcam.FocoPonto(
                x = l.numeroObrigatorio("x"),
                y = l.numeroObrigatorio("y"),
                origem = OrigemFoco.PC,
            )
            "foco_auto" -> ComandoWebcam.FocoAuto
            "config_foco_manual" -> ComandoWebcam.ConfigFocoManual(l.numeroObrigatorio("distancia_dioptrias"))
            // A ordem importa: só o primeiro aviso é guardado (enum inválido antes de `hdr` mal tipado).
            "config_processamento" -> ComandoWebcam.ConfigProcessamento(
                estabilizacao = l.enumOpc("estabilizacao", { ModoEstabilizacao.deValor(it) }),
                reducaoRuido = l.enumOpc("reducao_ruido", { ModoReducaoRuido.deValor(it) }),
                hdr = l.boolOpc("hdr"),
            )
            "config_protecao_termica" -> ComandoWebcam.ConfigProtecaoTermica(l.boolObrigatorio("ativa"))
            "config_audio" -> ComandoWebcam.ConfigAudio(l.boolOpc("ativo"), l.boolOpc("mudo"))
            "foco_travar" -> ComandoWebcam.FocoTravar(l.boolOpc("travar") ?: true)
            "config_bitrate" -> ComandoWebcam.ConfigBitrate(l.intObrigatorio("bitrate_kbps"))
            "config_exposicao" -> ComandoWebcam.ConfigExposicao(l.intObrigatorio("ev"))
            "config_zoom" -> ComandoWebcam.ConfigZoom(l.numeroObrigatorio("zoom"))
            "config_balanco_branco" -> ComandoWebcam.ConfigBalancoBranco(
                modo = l.enumObrigatorio("modo", { ModoBalancoBranco.deValor(it) }),
                kelvin = l.intOpc("kelvin"),
            )
            "config_exposicao_manual" -> ComandoWebcam.ConfigExposicaoManual(
                aeTravado = l.boolOpc("ae_travado"),
                modo = l.enumOpc("modo", { ModoExposicaoManual.deValor(it) }),
                iso = l.intOpc("iso"),
                obturadorNs = l.longOpc("obturador_ns"),
            )
            else -> throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "tipo de comando desconhecido: $tipo")
        }
        return LeituraControle.Comando(comando, l.aviso)
    }

    private class CampoInvalido(val codigo: CodigoErro, mensagem: String) : Exception(mensagem)

    /** Lê campos tipados; campos opcionais inválidos viram [aviso] e são descartados. */
    private class Leitor(private val campos: Map<String, Any?>, private val tipo: String) {
        var aviso: ErroComando? = null
            private set

        private fun avisar(codigo: CodigoErro, mensagem: String) {
            if (aviso == null) aviso = ErroComando(codigo, mensagem, tipo)
        }

        fun boolObrigatorio(nome: String): Boolean {
            val v = campos[nome] ?: throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "campo obrigatório ausente: $nome")
            return v as? Boolean ?: throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "$nome deve ser booleano")
        }

        fun boolOpc(nome: String): Boolean? {
            val v = campos[nome] ?: return null
            if (v is Boolean) return v
            avisar(CodigoErro.COMANDO_INVALIDO, "$nome deve ser booleano")
            return null
        }

        fun intOpc(nome: String): Int? {
            val v = campos[nome] ?: return null
            val n = comoLong(v)
            if (n == null) {
                avisar(CodigoErro.COMANDO_INVALIDO, "$nome deve ser um inteiro")
                return null
            }
            if (n < Int.MIN_VALUE || n > Int.MAX_VALUE) {
                avisar(CodigoErro.VALOR_FORA_DA_FAIXA, "$nome fora da faixa")
                return null
            }
            return n.toInt()
        }

        /** Inteiro obrigatório: ausente ou não inteiro = `comando_invalido`; fora do Int = `valor_fora_da_faixa`. */
        fun intObrigatorio(nome: String): Int {
            val v = campos[nome] ?: throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "campo obrigatório ausente: $nome")
            val n = comoLong(v) ?: throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "$nome deve ser um inteiro")
            if (n < Int.MIN_VALUE || n > Int.MAX_VALUE) {
                throw CampoInvalido(CodigoErro.VALOR_FORA_DA_FAIXA, "$nome fora da faixa")
            }
            return n.toInt()
        }

        fun longOpc(nome: String): Long? {
            val v = campos[nome] ?: return null
            return comoLong(v) ?: run {
                avisar(CodigoErro.COMANDO_INVALIDO, "$nome deve ser um inteiro")
                null
            }
        }

        fun textoObrigatorio(nome: String): String {
            val v = campos[nome] as? String
            if (v.isNullOrEmpty()) throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "campo obrigatório ausente: $nome")
            return v
        }

        fun numeroObrigatorio(nome: String): Double {
            val v = campos[nome]
            return when (v) {
                is Long -> v.toDouble()
                is Double -> v
                else -> throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "campo numérico obrigatório ausente: $nome")
            }
        }

        /** Não texto = `comando_invalido`; texto desconhecido = `valor_fora_da_faixa`. */
        fun codecOpc(nome: String): CodecVideoDominio? {
            val v = campos[nome] ?: return null
            if (v !is String) {
                avisar(CodigoErro.COMANDO_INVALIDO, "$nome deve ser texto")
                return null
            }
            return enumOpc(nome, { CodecVideoDominio.deValor(it) })
        }

        fun <T> enumOpc(nome: String, converter: (String) -> T?): T? {
            val v = campos[nome] ?: return null
            val convertido = (v as? String)?.let(converter)
            if (convertido == null) avisar(CodigoErro.VALOR_FORA_DA_FAIXA, "valor inválido em $nome")
            return convertido
        }

        fun <T> enumObrigatorio(nome: String, converter: (String) -> T?): T {
            val v = campos[nome] ?: throw CampoInvalido(CodigoErro.COMANDO_INVALIDO, "campo obrigatório ausente: $nome")
            return (v as? String)?.let(converter)
                ?: throw CampoInvalido(CodigoErro.VALOR_FORA_DA_FAIXA, "valor inválido em $nome")
        }

        /** Aceita `3` e `3.0`; rejeita `3.5`, textos e booleanos. */
        private fun comoLong(v: Any): Long? = when (v) {
            is Long -> v
            is Double -> if (v == Math.rint(v) && Math.abs(v) < 9.0e15) v.toLong() else null
            else -> null
        }
    }

    // ------------------------------------------------------------ celular -> PC

    /** Cada função devolve uma linha NDJSON completa (UTF-8, com `\n` final). */
    fun linhaEstadoSync(seq: Long, estado: EstadoWebcam): ByteArray = linha(estadoSync(seq, estado))

    fun linhaEventoFoco(x: Double, y: Double, origem: OrigemFoco, resultado: ResultadoFoco): ByteArray =
        linha(
            mapOf(
                "tipo" to "evento_foco",
                "x" to x.coerceIn(0.0, 1.0),
                "y" to y.coerceIn(0.0, 1.0),
                "origem" to origem.valor,
                "resultado" to resultado.valor,
            ),
        )

    fun linhaErro(erro: ErroComando): ByteArray {
        val m = linkedMapOf<String, Any?>(
            "tipo" to "erro",
            "codigo" to erro.codigo.valor,
            "mensagem" to erro.mensagem,
        )
        if (erro.comando != null) m["comando"] = erro.comando
        return linha(m)
    }

    fun linhaAutenticacaoOk(): ByteArray = linha(mapOf("tipo" to "autenticacao_ok"))

    /** `tipo` de uma linha NDJSON, ou `null` se ela não for uma mensagem. */
    fun tipoDe(linha: String): String? = try {
        (JsonMini.analisar(linha.trim()) as? Map<*, *>)?.get("tipo") as? String
    } catch (e: JsonInvalido) {
        null
    }

    fun linhaPong(t: Long?): ByteArray {
        val m = linkedMapOf<String, Any?>("tipo" to "pong")
        if (t != null) m["t"] = t
        return linha(m)
    }

    private fun linha(mensagem: Map<String, Any?>): ByteArray =
        (JsonMini.escrever(mensagem) + "\n").toByteArray(Charsets.UTF_8)

    /** Monta o objeto `estado_sync` (tabela 2.1 do protocolo). Campos técnicos do perfil não saem. */
    fun estadoSync(seq: Long, e: EstadoWebcam): Map<String, Any?> = linkedMapOf(
        "tipo" to "estado_sync",
        "versao_protocolo" to ProtocoloCelCam.VERSAO,
        "seq" to seq,
        "cameras" to e.cameras.map(::camera),
        "camera_ativa" to e.cameraAtiva,
        "flash" to linkedMapOf(
            "ligado" to e.flash.ligado,
            // `nivel` fora de 1..maximo (ex.: maximo=0 sem flash) é limitado aqui.
            "nivel" to e.flash.nivel.coerceIn(1, maxOf(1, e.flash.maximo)),
            "maximo" to e.flash.maximo,
        ),
        "ring_light" to linkedMapOf(
            "ligado" to e.ringLight.ligado,
            "brilho" to e.ringLight.brilho,
            "espessura" to e.ringLight.espessura,
            "temperatura" to e.ringLight.temperatura.valor,
            "kelvin" to e.ringLight.kelvin,
        ),
        "espelho" to linkedMapOf(
            "horizontal" to e.espelho.horizontal,
            "vertical" to e.espelho.vertical,
        ),
        "grid" to e.grid.valor,
        "video" to linkedMapOf(
            "largura" to e.video.largura,
            "altura" to e.video.altura,
            "fps" to e.video.fps,
            "bitrate_kbps" to e.video.bitrateKbps,
            "codec" to e.video.codec.valor,
            "codecs_suportados" to e.video.codecsSuportados.map { it.valor },
        ),
        "orientacao" to linkedMapOf(
            "modo" to e.orientacao.modo.valor,
            "enquadramento" to e.orientacao.enquadramento.valor,
            "rotacao_graus" to e.orientacao.rotacaoGraus,
        ),
        "dim" to linkedMapOf(
            "ligado" to e.dim.ligado,
            "timer_s" to e.dim.timerS,
        ),
        "foco" to linkedMapOf(
            "modo" to e.foco.modo.valor,
            "distancia_dioptrias" to arredondar4Casas(e.foco.distanciaDioptrias),
            "max_dioptrias" to arredondar4Casas(e.foco.maxDioptrias),
            "suportado_manual" to e.foco.suportadoManual,
        ),
        "processamento" to linkedMapOf(
            "estabilizacao" to e.processamento.estabilizacao.valor,
            "estabilizacao_modos" to e.processamento.modosEstabilizacao.map { it.valor },
            "reducao_ruido" to e.processamento.reducaoRuido.valor,
            "reducao_ruido_modos" to e.processamento.modosReducaoRuido.map { it.valor },
            "hdr" to e.processamento.hdr,
            "hdr_suportado" to e.processamento.hdrSuportado,
        ),
        "exposicao" to linkedMapOf(
            "ev" to e.exposicao.ev,
            "min_ev" to e.exposicao.minEv,
            "max_ev" to e.exposicao.maxEv,
            "passo" to arredondar4Casas(e.exposicao.passo),
        ),
        "zoom" to linkedMapOf(
            "atual" to arredondar4Casas(e.zoom.atual),
            "min" to arredondar4Casas(e.zoom.min),
            "max" to arredondar4Casas(e.zoom.max),
        ),
        "balanco_branco" to linkedMapOf(
            "modo" to e.balancoBranco.modo.valor,
            "kelvin" to e.balancoBranco.kelvin,
            "min_kelvin" to e.balancoBranco.minKelvin,
            "max_kelvin" to e.balancoBranco.maxKelvin,
            "suportado_manual" to e.balancoBranco.suportadoManual,
        ),
        "exposicao_manual" to linkedMapOf(
            "ae_travado" to e.exposicaoManual.aeTravado,
            "modo" to e.exposicaoManual.modo.valor,
            "iso" to e.exposicaoManual.iso,
            "min_iso" to e.exposicaoManual.minIso,
            "max_iso" to e.exposicaoManual.maxIso,
            "obturador_ns" to e.exposicaoManual.obturadorNs,
            "min_obturador_ns" to e.exposicaoManual.minObturadorNs,
            "max_obturador_ns" to e.exposicaoManual.maxObturadorNs,
            "suportado_manual" to e.exposicaoManual.suportadoManual,
        ),
        "audio" to linkedMapOf(
            "ativo" to e.audio.ativo,
            "mudo" to e.audio.mudo,
            "taxa_hz" to e.audio.taxaHz,
            "canais" to e.audio.canais,
        ),
        "dispositivo" to linkedMapOf(
            "bateria_pct" to e.dispositivo.bateriaPct.coerceIn(0, 100),
            "carregando" to e.dispositivo.carregando,
            "temperatura_c" to arredondar1Casa(e.dispositivo.temperaturaC),
            "conexao" to e.dispositivo.conexao.valor,
            "alerta_termico" to e.dispositivo.alertaTermico.valor,
            "protecao_termica" to e.dispositivo.protecaoTermicaAtiva,
        ),
    )

    private fun camera(p: PerfilCamera): Map<String, Any?> = linkedMapOf(
        "id" to p.id,
        "rotulo" to p.rotulo,
        "posicao" to p.posicao.valor,
        "tipo_lente" to p.tipoLente.valor,
        // Float -> shortest repr -> Double: 0.6f vira 0.6 (e não 0.6000000238418579).
        "zoom" to p.zoom.toString().toDouble(),
        "tem_flash" to p.temFlash,
        "nivel_maximo_flash" to p.nivelMaximoFlash,
        "resolucoes" to p.resolucoes.map { linkedMapOf("largura" to it.largura, "altura" to it.altura) },
        "fps" to p.fps,
    )

    private fun arredondar4Casas(v: Double): Double =
        if (v.isNaN() || v.isInfinite()) 0.0 else Math.round(v * 10000.0) / 10000.0

    private fun arredondar1Casa(v: Double): Double =
        if (v.isNaN() || v.isInfinite()) 0.0 else Math.round(v * 10.0) / 10.0
}

// ======================================================================= JSON

class JsonInvalido(mensagem: String) : Exception(mensagem)

/**
 * JSON mínimo (RFC 8259) sem dependências: `org.json` é só um stub nos testes JVM do Android.
 * Valores: `Map<String, Any?>`, `List<Any?>`, `String`, `Long`, `Double`, `Boolean`, `null`.
 * Inteiros sem fração/expoente viram `Long`; o resto numérico vira `Double`.
 */
object JsonMini {
    private const val PROFUNDIDADE_MAXIMA = 32

    @Throws(JsonInvalido::class)
    fun analisar(texto: String): Any? {
        val p = Analisador(texto)
        val v = p.valor(0)
        p.pularEspacos()
        if (!p.fim) throw JsonInvalido("texto extra após o valor JSON")
        return v
    }

    /** Serializa em uma única linha (sem espaços; `\n` e controles sempre escapados). */
    fun escrever(valor: Any?): String = StringBuilder().also { escrever(it, valor) }.toString()

    private fun escrever(sb: StringBuilder, valor: Any?) {
        when (valor) {
            null -> sb.append("null")
            is String -> escreverTexto(sb, valor)
            is Boolean -> sb.append(valor)
            is Int, is Long, is Short, is Byte -> sb.append(valor.toString())
            is Double -> sb.append(if (valor.isNaN() || valor.isInfinite()) "0" else valor.toString())
            is Float -> sb.append(if (valor.isNaN() || valor.isInfinite()) "0" else valor.toString())
            is Map<*, *> -> {
                sb.append('{')
                var primeiro = true
                for ((k, v) in valor) {
                    if (!primeiro) sb.append(',')
                    primeiro = false
                    escreverTexto(sb, k.toString())
                    sb.append(':')
                    escrever(sb, v)
                }
                sb.append('}')
            }
            is Iterable<*> -> {
                sb.append('[')
                var primeiro = true
                for (v in valor) {
                    if (!primeiro) sb.append(',')
                    primeiro = false
                    escrever(sb, v)
                }
                sb.append(']')
            }
            else -> throw IllegalArgumentException("tipo não serializável em JSON: ${valor::class.java.name}")
        }
    }

    private fun escreverTexto(sb: StringBuilder, s: String) {
        sb.append('"')
        for (c in s) {
            when {
                c == '"' -> sb.append("\\\"")
                c == '\\' -> sb.append("\\\\")
                c == '\n' -> sb.append("\\n")
                c == '\r' -> sb.append("\\r")
                c == '\t' -> sb.append("\\t")
                c.code < 0x20 || c == ' ' || c == ' ' -> sb.append("\\u").append(c.code.toString(16).padStart(4, '0'))
                else -> sb.append(c)
            }
        }
        sb.append('"')
    }

    private class Analisador(private val t: String) {
        private var i = 0
        val fim: Boolean get() = i >= t.length

        fun pularEspacos() {
            while (i < t.length && (t[i] == ' ' || t[i] == '\t' || t[i] == '\n' || t[i] == '\r')) i++
        }

        fun valor(profundidade: Int): Any? {
            if (profundidade > PROFUNDIDADE_MAXIMA) throw JsonInvalido("aninhamento excessivo")
            pularEspacos()
            if (fim) throw JsonInvalido("fim inesperado")
            return when (val c = t[i]) {
                '{' -> objeto(profundidade)
                '[' -> lista(profundidade)
                '"' -> texto()
                't' -> literal("true", true)
                'f' -> literal("false", false)
                'n' -> literal("null", null)
                else -> if (c == '-' || c in '0'..'9') numero() else throw JsonInvalido("caractere inesperado '$c'")
            }
        }

        private fun literal(nome: String, valor: Any?): Any? {
            if (!t.startsWith(nome, i)) throw JsonInvalido("literal inválido")
            i += nome.length
            return valor
        }

        private fun objeto(profundidade: Int): Map<String, Any?> {
            i++ // {
            val m = LinkedHashMap<String, Any?>()
            pularEspacos()
            if (i < t.length && t[i] == '}') {
                i++
                return m
            }
            while (true) {
                pularEspacos()
                if (fim || t[i] != '"') throw JsonInvalido("chave esperada")
                val k = texto()
                pularEspacos()
                if (fim || t[i] != ':') throw JsonInvalido("':' esperado")
                i++
                m[k] = valor(profundidade + 1)
                pularEspacos()
                if (fim) throw JsonInvalido("fim inesperado")
                when (t[i++]) {
                    ',' -> continue
                    '}' -> return m
                    else -> throw JsonInvalido("',' ou '}' esperado")
                }
            }
        }

        private fun lista(profundidade: Int): List<Any?> {
            i++ // [
            val l = ArrayList<Any?>()
            pularEspacos()
            if (i < t.length && t[i] == ']') {
                i++
                return l
            }
            while (true) {
                l += valor(profundidade + 1)
                pularEspacos()
                if (fim) throw JsonInvalido("fim inesperado")
                when (t[i++]) {
                    ',' -> continue
                    ']' -> return l
                    else -> throw JsonInvalido("',' ou ']' esperado")
                }
            }
        }

        private fun texto(): String {
            i++ // "
            val sb = StringBuilder()
            while (true) {
                if (fim) throw JsonInvalido("texto não terminado")
                val c = t[i++]
                when {
                    c == '"' -> return sb.toString()
                    c == '\\' -> {
                        if (fim) throw JsonInvalido("escape incompleto")
                        when (val e = t[i++]) {
                            '"', '\\', '/' -> sb.append(e)
                            'b' -> sb.append('\b')
                            'f' -> sb.append('\u000C')
                            'n' -> sb.append('\n')
                            'r' -> sb.append('\r')
                            't' -> sb.append('\t')
                            'u' -> {
                                if (i + 4 > t.length) throw JsonInvalido("escape \\u incompleto")
                                val cod = t.substring(i, i + 4).toIntOrNull(16) ?: throw JsonInvalido("escape \\u inválido")
                                sb.append(cod.toChar())
                                i += 4
                            }
                            else -> throw JsonInvalido("escape inválido: \\$e")
                        }
                    }
                    c.code < 0x20 -> throw JsonInvalido("caractere de controle em texto")
                    else -> sb.append(c)
                }
            }
        }

        private fun numero(): Any {
            val inicio = i
            if (t[i] == '-') i++
            val digitosInicio = i
            while (i < t.length && t[i] in '0'..'9') i++
            if (i == digitosInicio) throw JsonInvalido("número inválido")
            var inteiro = true
            if (i < t.length && t[i] == '.') {
                inteiro = false
                i++
                val d = i
                while (i < t.length && t[i] in '0'..'9') i++
                if (i == d) throw JsonInvalido("número inválido")
            }
            if (i < t.length && (t[i] == 'e' || t[i] == 'E')) {
                inteiro = false
                i++
                if (i < t.length && (t[i] == '+' || t[i] == '-')) i++
                val d = i
                while (i < t.length && t[i] in '0'..'9') i++
                if (i == d) throw JsonInvalido("número inválido")
            }
            val s = t.substring(inicio, i)
            if (inteiro) s.toLongOrNull()?.let { return it }
            return s.toDouble()
        }
    }
}
