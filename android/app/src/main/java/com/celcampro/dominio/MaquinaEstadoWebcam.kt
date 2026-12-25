package com.celcampro.dominio

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Máquina de estado pura (fonte única de verdade) da webcam.
 *
 * - Aplica [ComandoWebcam] (do PC ou da UI) validando faixas do protocolo: campos inválidos são
 *   ignorados e o retorno traz o [ErroComando]; os campos válidos do mesmo comando são aplicados.
 * - Troca rápida traseira ↔ frontal: lembra a última lente usada em cada lado
 *   (padrão `tras_principal` / `frontal_fechada`).
 * - Ao trocar de câmera, ajusta flash (nível limitado ao máximo da nova lente, desliga se não há
 *   flash), resolução/FPS (para os suportados), volta o foco para contínuo e o processamento de
 *   imagem para o padrão.
 * - Prioridade Ring Light × Dim Screen: ligar um desliga o outro.
 *
 * Quem executa os efeitos (`MotorCamera2`, encoder, UI, rede) observa [estado] e reage às
 * diferenças. Thread-safe: cada alteração é atômica.
 */
class MaquinaEstadoWebcam(inicial: EstadoWebcam = EstadoWebcam()) {

    private val trava = Any()
    private val _estado = MutableStateFlow(inicial)
    val estado: StateFlow<EstadoWebcam> = _estado.asStateFlow()

    private var ultimaTraseira: String? = null
    private var ultimaFrontal: String? = null
    private var sequenciaFoco = 0L

    val atual: EstadoWebcam get() = _estado.value

    /**
     * Define a lista de câmeras enumeradas. Mantém a câmera ativa se ela continuar existindo;
     * senão escolhe `tras_principal`, a primeira traseira ou a primeira da lista.
     */
    fun definirCameras(cameras: List<PerfilCamera>) = synchronized(trava) {
        val e = _estado.value
        val ativa = cameras.firstOrNull { it.id == e.cameraAtiva }
            ?: cameras.firstOrNull { it.id == IdsCamera.TRAS_PRINCIPAL }
            ?: cameras.firstOrNull { it.posicao == PosicaoCamera.TRASEIRA }
            ?: cameras.firstOrNull()
        if (cameras.none { it.id == ultimaTraseira }) ultimaTraseira = null
        if (cameras.none { it.id == ultimaFrontal }) ultimaFrontal = null
        val base = e.copy(cameras = cameras)
        _estado.value = if (ativa == null) {
            base.copy(
                cameraAtiva = "",
                flash = base.flash.copy(ligado = false, maximo = 0),
                exposicao = EstadoExposicao(),
                zoom = EstadoZoom(),
                balancoBranco = EstadoBalancoBranco(),
                exposicaoManual = EstadoExposicaoManual(),
                foco = EstadoFoco(),
                processamento = EstadoProcessamento(),
            )
        } else {
            ativar(base, ativa, mesmoPerfil = ativa.id == e.cameraAtiva)
        }
    }

    /** Aplica um comando. Retorna `null` em caso de sucesso ou o erro a reportar ao PC. */
    fun aplicar(comando: ComandoWebcam): ErroComando? = synchronized(trava) {
        val e = _estado.value
        val (novo, erro) = when (comando) {
            is ComandoWebcam.TrocarCamera -> trocarCamera(e, comando.cameraId)
            ComandoWebcam.InverterCamera -> inverterCamera(e)
            is ComandoWebcam.ConfigFlash -> configFlash(e, comando)
            is ComandoWebcam.ConfigRingLight -> configRingLight(e, comando)
            is ComandoWebcam.ConfigVideo -> configVideo(e, comando)
            is ComandoWebcam.ConfigOrientacao -> e.copy(
                orientacao = e.orientacao.copy(
                    modo = comando.modo ?: e.orientacao.modo,
                    enquadramento = comando.enquadramento ?: e.orientacao.enquadramento,
                ),
            ) to null
            is ComandoWebcam.AlternarEspelho -> e.copy(
                espelho = when (comando.eixo) {
                    EixoEspelho.HORIZONTAL -> e.espelho.copy(horizontal = !e.espelho.horizontal)
                    EixoEspelho.VERTICAL -> e.espelho.copy(vertical = !e.espelho.vertical)
                },
            ) to null
            is ComandoWebcam.AlternarGrid -> e.copy(grid = comando.modo ?: e.grid.proximo()) to null
            is ComandoWebcam.ConfigDim -> configDim(e, comando)
            is ComandoWebcam.FocoPonto -> focoPonto(e, comando)
            ComandoWebcam.FocoAuto -> e.copy(foco = focoContinuo(e.foco)) to null
            is ComandoWebcam.FocoTravar -> e.copy(
                foco = if (comando.travar) e.foco.copy(modo = ModoFoco.TRAVADO) else focoContinuo(e.foco),
            ) to null
            is ComandoWebcam.ConfigFocoManual -> configFocoManual(e, comando)
            is ComandoWebcam.ConfigProcessamento -> configProcessamento(e, comando)
            is ComandoWebcam.ConfigBitrate -> configBitrate(e, comando)
            is ComandoWebcam.ConfigExposicao -> configExposicao(e, comando)
            is ComandoWebcam.ConfigZoom -> configZoom(e, comando)
            is ComandoWebcam.ConfigBalancoBranco -> configBalancoBranco(e, comando)
            is ComandoWebcam.ConfigExposicaoManual -> configExposicaoManual(e, comando)
            is ComandoWebcam.ConfigProtecaoTermica -> e.copy(
                dispositivo = e.dispositivo.copy(protecaoTermicaAtiva = comando.ativa),
            ) to null
            is ComandoWebcam.ConfigAudio -> e.copy(
                audio = e.audio.copy(
                    ativo = comando.ativo ?: e.audio.ativo,
                    mudo = comando.mudo ?: e.audio.mudo,
                ),
            ) to null
        }
        _estado.value = novo
        erro?.copy(comando = comando.tipo)
    }

    /** Atualiza a rotação corrente enviada nos frames (0/90/180/270). */
    fun atualizarRotacao(graus: Int): ErroComando? = synchronized(trava) {
        if (graus !in EstadoOrientacao.ROTACOES_VALIDAS) {
            return erroFaixa("rotacao_graus deve ser 0, 90, 180 ou 270 (recebido $graus)")
        }
        val e = _estado.value
        _estado.value = e.copy(orientacao = e.orientacao.copy(rotacaoGraus = graus))
        null
    }

    /** Atualiza a telemetria do aparelho (bateria, temperatura, tipo de conexão). */
    fun atualizarDispositivo(dispositivo: EstadoDispositivo) = synchronized(trava) {
        _estado.value = _estado.value.copy(
            dispositivo = dispositivo.copy(
                bateriaPct = dispositivo.bateriaPct.coerceIn(0, 100),
                // A proteção só muda por comando; a telemetria não a sobrescreve.
                protecaoTermicaAtiva = _estado.value.dispositivo.protecaoTermicaAtiva,
            ),
        )
    }

    /** Ajusta os parâmetros efetivos do encoder (ex.: após o encoder recusar uma resolução). */
    fun atualizarVideoEfetivo(video: ParametrosVideo) = synchronized(trava) {
        val e = _estado.value
        _estado.value = comVideo(e, video.copy(codecsSuportados = e.video.codecsSuportados))
    }

    /** Codecs que o aparelho codifica. H.264 sempre presente; codec atual ausente volta para H.264. */
    fun definirCodecsSuportados(codecs: List<CodecVideo>) = synchronized(trava) {
        val e = _estado.value
        val lista = (listOf(CodecVideo.H264) + codecs).distinct()
        val codec = e.video.codec.takeIf { it in lista } ?: CodecVideo.H264
        _estado.value = e.copy(video = e.video.copy(codec = codec, codecsSuportados = lista))
    }

    // ---------------------------------------------------------------- câmeras

    private fun trocarCamera(e: EstadoWebcam, id: String): Pair<EstadoWebcam, ErroComando?> {
        val perfil = e.cameras.firstOrNull { it.id == id }
            ?: return e to ErroComando(CodigoErro.CAMERA_INDISPONIVEL, "Câmera inexistente: $id")
        return ativar(e, perfil, mesmoPerfil = perfil.id == e.cameraAtiva) to null
    }

    private fun inverterCamera(e: EstadoWebcam): Pair<EstadoWebcam, ErroComando?> {
        val ladoAtual = e.perfilAtivo?.posicao ?: PosicaoCamera.FRONTAL
        val destino = if (ladoAtual == PosicaoCamera.TRASEIRA) {
            escolherNoLado(e, PosicaoCamera.FRONTAL, ultimaFrontal, IdsCamera.FRONTAL_FECHADA)
        } else {
            escolherNoLado(e, PosicaoCamera.TRASEIRA, ultimaTraseira, IdsCamera.TRAS_PRINCIPAL)
        } ?: return e to ErroComando(
            CodigoErro.CAMERA_INDISPONIVEL,
            "Não há câmera do outro lado para inverter",
        )
        return ativar(e, destino, mesmoPerfil = false) to null
    }

    private fun escolherNoLado(
        e: EstadoWebcam,
        lado: PosicaoCamera,
        ultima: String?,
        padrao: String,
    ): PerfilCamera? {
        val doLado = e.cameras.filter { it.posicao == lado }
        return doLado.firstOrNull { it.id == ultima }
            ?: doLado.firstOrNull { it.id == padrao }
            ?: doLado.firstOrNull()
    }

    /** Torna [perfil] a câmera ativa, normalizando flash, vídeo e foco para a nova lente. */
    private fun ativar(e: EstadoWebcam, perfil: PerfilCamera, mesmoPerfil: Boolean): EstadoWebcam {
        when (perfil.posicao) {
            PosicaoCamera.TRASEIRA -> ultimaTraseira = perfil.id
            PosicaoCamera.FRONTAL -> ultimaFrontal = perfil.id
        }
        val maximo = if (perfil.temFlash) perfil.nivelMaximoFlash.coerceAtLeast(1) else 0
        val flash = EstadoFlash(
            ligado = e.flash.ligado && maximo > 0,
            // Sem flash, o nível escolhido é preservado para quando voltar a uma lente com flash.
            nivel = if (maximo > 0) e.flash.nivel.coerceIn(1, maximo) else e.flash.nivel,
            maximo = maximo,
        )
        val video = ajustarVideo(e.video, perfil)
        // Ao trocar de lente, balanço de branco e exposição manual voltam ao auto (valores guardados).
        val balanco = if (mesmoPerfil) e.balancoBranco else e.balancoBranco.copy(modo = ModoBalancoBranco.AUTO)
        val manual = if (mesmoPerfil) {
            e.exposicaoManual
        } else {
            e.exposicaoManual.copy(aeTravado = false, modo = ModoExposicaoManual.AUTO)
        }
        return e.copy(
            cameraAtiva = perfil.id,
            flash = flash,
            video = video,
            foco = FocoManualCamera.paraCamera(perfil, e.foco, manterModo = mesmoPerfil),
            processamento = EstadoProcessamento.paraCamera(perfil, e.processamento.takeIf { mesmoPerfil }),
            exposicao = exposicaoDo(perfil, if (mesmoPerfil) e.exposicao.ev else 0),
            zoom = zoomDo(perfil, if (mesmoPerfil) e.zoom.atual else 1.0),
            balancoBranco = balancoDo(perfil, balanco),
            exposicaoManual = ExposicaoManualCamera.paraCamera(perfil, video.fps, manual),
        )
    }

    /** Faixa Kelvin do [perfil] com os valores de [base] preservados (manual indisponível volta ao auto). */
    private fun balancoDo(perfil: PerfilCamera, base: EstadoBalancoBranco): EstadoBalancoBranco {
        val novo = EstadoBalancoBranco.paraCamera(
            perfil.suportaBalancoManual,
            base.kelvin.takeIf { it > 0 } ?: ConversorKelvin.KELVIN_PADRAO,
        )
        val modo = if (base.modo == ModoBalancoBranco.MANUAL && !novo.suportadoManual) ModoBalancoBranco.AUTO else base.modo
        return novo.copy(modo = modo)
    }

    /** Reaplica o teto do obturador (duração do quadro) quando o FPS efetivo muda. */
    private fun comVideo(e: EstadoWebcam, video: ParametrosVideo): EstadoWebcam {
        val perfil = e.perfilAtivo ?: return e.copy(video = video)
        return e.copy(video = video, exposicaoManual = ExposicaoManualCamera.paraCamera(perfil, video.fps, e.exposicaoManual))
    }

    /** Faixa `1.0..zoomMaximoUsuario` do [perfil]; [atual] limitado à faixa (sem suporte: `1.0..1.0`). */
    private fun zoomDo(perfil: PerfilCamera, atual: Double): EstadoZoom {
        val maximo = perfil.zoomMaximoUsuario.toDouble()
        if (!(maximo > 1.0)) return EstadoZoom()
        return EstadoZoom(atual = atual.coerceIn(1.0, maximo), min = 1.0, max = maximo)
    }

    /** Faixa e passo do [perfil]; [ev] limitado à faixa (sem suporte: faixa vazia e `ev = 0`). */
    private fun exposicaoDo(perfil: PerfilCamera, ev: Int): EstadoExposicao {
        val suportada = perfil.maxEv > perfil.minEv
        return EstadoExposicao(
            ev = if (suportada) ev.coerceIn(perfil.minEv, perfil.maxEv) else 0,
            minEv = if (suportada) perfil.minEv else 0,
            maxEv = if (suportada) perfil.maxEv else 0,
            passo = if (suportada) perfil.passoEv else 0.0,
        )
    }

    /** Mantém resolução/FPS se suportados; senão escolhe o mais próximo abaixo (ou o menor). */
    private fun ajustarVideo(video: ParametrosVideo, perfil: PerfilCamera): ParametrosVideo {
        val resolucao = when {
            perfil.resolucoes.isEmpty() || video.resolucao in perfil.resolucoes -> video.resolucao
            else -> perfil.resolucoes.filter { it.area <= video.resolucao.area }.maxByOrNull { it.area }
                ?: perfil.resolucoes.minBy { it.area }
        }
        val fps = ajustarFps(video.fps, perfil.fpsPara(resolucao))
        return video.copy(largura = resolucao.largura, altura = resolucao.altura, fps = fps)
    }

    private fun ajustarFps(fps: Int, suportados: List<Int>): Int = when {
        suportados.isEmpty() || fps in suportados -> fps
        else -> suportados.filter { it <= fps }.maxOrNull() ?: suportados.min()
    }

    // ---------------------------------------------------------------- flash e luzes

    private fun configFlash(e: EstadoWebcam, c: ComandoWebcam.ConfigFlash): Pair<EstadoWebcam, ErroComando?> {
        if (e.flash.maximo <= 0) {
            return e to ErroComando(CodigoErro.NAO_SUPORTADO, "A câmera ativa não tem flash")
        }
        var erro: ErroComando? = null
        var nivel = e.flash.nivel
        if (c.nivel != null) {
            if (c.nivel in 1..e.flash.maximo) {
                nivel = c.nivel
            } else {
                erro = erroFaixa("nivel do flash deve estar em 1..${e.flash.maximo} (recebido ${c.nivel})")
            }
        }
        return e.copy(flash = e.flash.copy(ligado = c.ligado ?: e.flash.ligado, nivel = nivel)) to erro
    }

    private fun configRingLight(
        e: EstadoWebcam,
        c: ComandoWebcam.ConfigRingLight,
    ): Pair<EstadoWebcam, ErroComando?> {
        var erro: ErroComando? = null
        var ring = e.ringLight.copy(temperatura = c.temperatura ?: e.ringLight.temperatura)
        if (c.brilho != null) {
            if (c.brilho in EstadoRingLight.FAIXA_BRILHO) {
                ring = ring.copy(brilho = c.brilho)
            } else {
                erro = erroFaixa("brilho do ring light deve estar em 10..100 (recebido ${c.brilho})")
            }
        }
        if (c.espessura != null) {
            if (c.espessura in EstadoRingLight.FAIXA_ESPESSURA) {
                ring = ring.copy(espessura = c.espessura)
            } else {
                erro = erro ?: erroFaixa("espessura do ring light deve estar em 1..100 (recebido ${c.espessura})")
            }
        }
        if (c.ligado != null) ring = ring.copy(ligado = c.ligado)
        // Regra de prioridade: Ring Light ligado desliga o Dim Screen.
        val dim = if (ring.ligado) e.dim.copy(ligado = false) else e.dim
        return e.copy(ringLight = ring, dim = dim) to erro
    }

    private fun configDim(e: EstadoWebcam, c: ComandoWebcam.ConfigDim): Pair<EstadoWebcam, ErroComando?> {
        var erro: ErroComando? = null
        var dim = e.dim
        if (c.timerS != null) {
            if (c.timerS in EstadoDim.TIMERS_VALIDOS) {
                dim = dim.copy(timerS = c.timerS)
            } else {
                erro = erroFaixa("timer_s deve ser 0, 30 ou 60 (recebido ${c.timerS})")
            }
        }
        if (c.ligado != null) dim = dim.copy(ligado = c.ligado)
        // Regra de prioridade: Dim Screen ligado desliga o Ring Light.
        val ring = if (dim.ligado) e.ringLight.copy(ligado = false) else e.ringLight
        return e.copy(dim = dim, ringLight = ring) to erro
    }

    // ---------------------------------------------------------------- vídeo

    private fun configVideo(e: EstadoWebcam, c: ComandoWebcam.ConfigVideo): Pair<EstadoWebcam, ErroComando?> {
        val perfil = e.perfilAtivo
        var erro: ErroComando? = null
        var video = e.video
        if ((c.largura == null) != (c.altura == null)) {
            erro = ErroComando(CodigoErro.COMANDO_INVALIDO, "largura e altura devem vir juntas")
        } else if (c.largura != null && c.altura != null) {
            val pedida = Resolucao(c.largura, c.altura)
            val suportadas = perfil?.resolucoes.orEmpty()
            if (pedida in suportadas) {
                video = video.copy(largura = pedida.largura, altura = pedida.altura)
            } else {
                erro = erroFaixa("Resolução $pedida não suportada pela câmera ativa")
            }
        }
        if (c.fps != null) {
            val suportados = perfil?.fpsPara(video.resolucao)?.takeIf { it.isNotEmpty() }
                ?: ParametrosVideo.FPS_PERMITIDOS
            if (c.fps in ParametrosVideo.FPS_PERMITIDOS && c.fps in suportados) {
                video = video.copy(fps = c.fps)
            } else {
                erro = erro ?: erroFaixa("FPS ${c.fps} não suportado pela câmera ativa")
            }
        }
        if (c.bitrateKbps != null) {
            if (c.bitrateKbps in ParametrosVideo.BITRATES_KBPS) {
                video = video.copy(bitrateKbps = c.bitrateKbps)
            } else {
                erro = erro ?: erroFaixa(
                    "bitrate_kbps deve ser um de ${ParametrosVideo.BITRATES_KBPS.joinToString()}",
                )
            }
        }
        if (c.codec != null) {
            if (c.codec in video.codecsSuportados) {
                video = video.copy(codec = c.codec)
            } else {
                erro = erro ?: ErroComando(
                    CodigoErro.NAO_SUPORTADO,
                    "O aparelho não codifica ${c.codec.valor}",
                )
            }
        }
        // FPS herdado que a nova resolução não alcança (ex.: 4K sem 60 fps) é reduzido.
        if (perfil != null) video = video.copy(fps = ajustarFps(video.fps, perfil.fpsPara(video.resolucao)))
        return comVideo(e, video) to erro
    }

    private fun configBitrate(e: EstadoWebcam, c: ComandoWebcam.ConfigBitrate): Pair<EstadoWebcam, ErroComando?> {
        val faixa = ParametrosVideo.FAIXA_BITRATE_ABR_KBPS
        if (c.bitrateKbps !in faixa) {
            return e to erroFaixa("bitrate_kbps deve estar em ${faixa.first}..${faixa.last} (recebido ${c.bitrateKbps})")
        }
        return e.copy(video = e.video.copy(bitrateKbps = c.bitrateKbps)) to null
    }

    // ---------------------------------------------------------------- exposição

    private fun configExposicao(e: EstadoWebcam, c: ComandoWebcam.ConfigExposicao): Pair<EstadoWebcam, ErroComando?> {
        val x = e.exposicao
        if (!x.suportada) {
            return e to ErroComando(CodigoErro.NAO_SUPORTADO, "A câmera ativa não suporta compensação de exposição")
        }
        if (c.ev !in x.minEv..x.maxEv) {
            return e to erroFaixa("ev deve estar em ${x.minEv}..${x.maxEv} (recebido ${c.ev})")
        }
        return e.copy(exposicao = x.copy(ev = c.ev)) to null
    }

    // ---------------------------------------------------------------- zoom

    private fun configZoom(e: EstadoWebcam, c: ComandoWebcam.ConfigZoom): Pair<EstadoWebcam, ErroComando?> {
        val z = e.zoom
        if (!z.suportado) {
            return e to ErroComando(CodigoErro.NAO_SUPORTADO, "A câmera ativa não suporta zoom contínuo")
        }
        if (c.zoom.isNaN() || c.zoom !in z.min..z.max) {
            return e to erroFaixa("zoom deve estar em ${z.min}..${z.max} (recebido ${c.zoom})")
        }
        return e.copy(zoom = z.copy(atual = c.zoom)) to null
    }

    // ---------------------------------------------------------------- balanço de branco e exposição manual

    /**
     * `nao_suportado` (modo manual ou `kelvin` sem suporte) vem antes de `valor_fora_da_faixa`
     * (`kelvin` fora de `min..max`, mantendo o anterior). O travamento (AWB lock) vale em qualquer câmera.
     */
    private fun configBalancoBranco(
        e: EstadoWebcam,
        c: ComandoWebcam.ConfigBalancoBranco,
    ): Pair<EstadoWebcam, ErroComando?> {
        val wb = e.balancoBranco
        if ((c.modo == ModoBalancoBranco.MANUAL || c.kelvin != null) && !wb.suportadoManual) {
            return e to ErroComando(CodigoErro.NAO_SUPORTADO, "A câmera ativa não suporta balanço de branco manual")
        }
        var erro: ErroComando? = null
        var kelvin = wb.kelvin
        if (c.kelvin != null) {
            if (c.kelvin in wb.minKelvin..wb.maxKelvin) {
                kelvin = c.kelvin
            } else {
                erro = erroFaixa("kelvin deve estar em ${wb.minKelvin}..${wb.maxKelvin} (recebido ${c.kelvin})")
            }
        }
        return e.copy(balancoBranco = wb.copy(modo = c.modo, kelvin = kelvin)) to erro
    }

    /**
     * `nao_suportado` (modo manual, `iso` ou `obturador_ns` sem `MANUAL_SENSOR`) rejeita o comando todo,
     * antes de `valor_fora_da_faixa` (campo ignorado, os demais são aplicados). O AE lock e o modo manual
     * são excludentes: entrar no manual solta o lock e `ae_travado:true` no manual é `comando_invalido`.
     */
    private fun configExposicaoManual(
        e: EstadoWebcam,
        c: ComandoWebcam.ConfigExposicaoManual,
    ): Pair<EstadoWebcam, ErroComando?> {
        val x = e.exposicaoManual
        val pedeManual = c.modo == ModoExposicaoManual.MANUAL || c.iso != null || c.obturadorNs != null
        if (pedeManual && !x.suportadoManual) {
            return e to ErroComando(CodigoErro.NAO_SUPORTADO, "A câmera ativa não suporta exposição manual (ISO/obturador)")
        }
        var erro: ErroComando? = null
        var novo = x
        if (c.iso != null) {
            if (c.iso in x.minIso..x.maxIso) {
                novo = novo.copy(iso = c.iso)
            } else {
                erro = erroFaixa("iso deve estar em ${x.minIso}..${x.maxIso} (recebido ${c.iso})")
            }
        }
        if (c.obturadorNs != null) {
            if (c.obturadorNs in x.minObturadorNs..x.maxObturadorNs) {
                novo = novo.copy(obturadorNs = c.obturadorNs)
            } else {
                erro = erro ?: erroFaixa(
                    "obturador_ns deve estar em ${x.minObturadorNs}..${x.maxObturadorNs} (recebido ${c.obturadorNs})",
                )
            }
        }
        if (c.modo != null) {
            novo = novo.copy(modo = c.modo)
            if (c.modo == ModoExposicaoManual.MANUAL) novo = novo.copy(aeTravado = false)
        }
        if (c.aeTravado != null) {
            if (c.aeTravado && novo.modo == ModoExposicaoManual.MANUAL) {
                erro = erro ?: ErroComando(CodigoErro.COMANDO_INVALIDO, "ae_travado só vale no modo auto")
            } else {
                novo = novo.copy(aeTravado = c.aeTravado)
            }
        }
        return e.copy(exposicaoManual = novo) to erro
    }

    // ---------------------------------------------------------------- foco

    private fun focoPonto(e: EstadoWebcam, c: ComandoWebcam.FocoPonto): Pair<EstadoWebcam, ErroComando?> {
        if (c.x.isNaN() || c.y.isNaN() || c.x !in 0.0..1.0 || c.y !in 0.0..1.0) {
            return e to erroFaixa("x e y do foco devem estar em 0.0..1.0")
        }
        sequenciaFoco++
        return e.copy(
            foco = e.foco.copy(modo = ModoFoco.PONTO, ponto = PontoFoco(c.x, c.y, c.origem, sequenciaFoco)),
        ) to null
    }

    /** AF contínuo, preservando a última distância manual e a faixa da lente. */
    private fun focoContinuo(foco: EstadoFoco) = foco.copy(modo = ModoFoco.CONTINUO, ponto = null)

    /** Ordem do protocolo: não finito (`comando_invalido`), sem suporte e só então a faixa. */
    private fun configFocoManual(
        e: EstadoWebcam,
        c: ComandoWebcam.ConfigFocoManual,
    ): Pair<EstadoWebcam, ErroComando?> {
        val d = c.distanciaDioptrias
        if (!d.isFinite()) {
            return e to ErroComando(CodigoErro.COMANDO_INVALIDO, "distancia_dioptrias deve ser um número finito")
        }
        val foco = e.foco
        if (!foco.suportadoManual) {
            return e to ErroComando(CodigoErro.NAO_SUPORTADO, "A câmera ativa não suporta foco manual")
        }
        if (d !in 0.0..foco.maxDioptrias) {
            return e to erroFaixa("distancia_dioptrias deve estar em 0.0..${foco.maxDioptrias} (recebido $d)")
        }
        return e.copy(foco = foco.copy(modo = ModoFoco.MANUAL, ponto = null, distanciaDioptrias = d)) to null
    }

    // ---------------------------------------------------------------- processamento de imagem

    /**
     * Cada campo vale por si: o não suportado mantém o valor anterior e os demais são aplicados.
     * Um único erro `nao_suportado` é reportado (o primeiro).
     */
    private fun configProcessamento(
        e: EstadoWebcam,
        c: ComandoWebcam.ConfigProcessamento,
    ): Pair<EstadoWebcam, ErroComando?> {
        var erro: ErroComando? = null
        fun recusar(recurso: String) {
            if (erro == null) erro = ErroComando(CodigoErro.NAO_SUPORTADO, "A câmera ativa não suporta $recurso")
        }
        var p = e.processamento
        c.estabilizacao?.let {
            if (it in p.modosEstabilizacao) p = p.copy(estabilizacao = it) else recusar("estabilização ${it.valor}")
        }
        c.reducaoRuido?.let {
            if (it in p.modosReducaoRuido) p = p.copy(reducaoRuido = it) else recusar("redução de ruído ${it.valor}")
        }
        c.hdr?.let {
            if (!it || p.hdrSuportado) p = p.copy(hdr = it) else recusar("HDR")
        }
        return e.copy(processamento = p) to erro
    }

    private fun erroFaixa(mensagem: String) = ErroComando(CodigoErro.VALOR_FORA_DA_FAIXA, mensagem)
}
