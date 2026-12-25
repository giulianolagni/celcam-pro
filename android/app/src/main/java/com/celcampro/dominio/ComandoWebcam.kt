package com.celcampro.dominio

/**
 * Comandos que alteram o estado da webcam, vindos do PC (canal 5545) ou da UI do celular.
 * Espelham a tabela 2.2 de `protocolo/PROTOCOLO.md`; campos `null` = ausentes (comando parcial).
 * `ping` não está aqui: é resolvido na camada de rede.
 */
sealed interface ComandoWebcam {
    /** Valor do campo `tipo` no NDJSON. */
    val tipo: String

    data class TrocarCamera(val cameraId: String) : ComandoWebcam {
        override val tipo get() = "trocar_camera"
    }

    data object InverterCamera : ComandoWebcam {
        override val tipo get() = "inverter_camera"
    }

    data class ConfigFlash(val ligado: Boolean? = null, val nivel: Int? = null) : ComandoWebcam {
        override val tipo get() = "config_flash"
    }

    data class ConfigRingLight(
        val ligado: Boolean? = null,
        val brilho: Int? = null,
        val espessura: Int? = null,
        val temperatura: TemperaturaCor? = null,
    ) : ComandoWebcam {
        override val tipo get() = "config_ring_light"
    }

    data class ConfigVideo(
        val largura: Int? = null,
        val altura: Int? = null,
        val fps: Int? = null,
        val bitrateKbps: Int? = null,
        val codec: CodecVideo? = null,
    ) : ComandoWebcam {
        override val tipo get() = "config_video"
    }

    data class ConfigOrientacao(
        val modo: ModoOrientacao? = null,
        val enquadramento: Enquadramento? = null,
    ) : ComandoWebcam {
        override val tipo get() = "config_orientacao"
    }

    data class AlternarEspelho(val eixo: EixoEspelho) : ComandoWebcam {
        override val tipo get() = "alternar_espelho"
    }

    /** Com [modo]: define; sem [modo]: cicla. */
    data class AlternarGrid(val modo: ModoGrid? = null) : ComandoWebcam {
        override val tipo get() = "alternar_grid"
    }

    data class ConfigDim(val ligado: Boolean? = null, val timerS: Int? = null) : ComandoWebcam {
        override val tipo get() = "config_dim"
    }

    data class FocoPonto(
        val x: Double,
        val y: Double,
        val origem: OrigemFoco = OrigemFoco.PC,
    ) : ComandoWebcam {
        override val tipo get() = "foco_ponto"
    }

    data object FocoAuto : ComandoWebcam {
        override val tipo get() = "foco_auto"
    }

    data class FocoTravar(val travar: Boolean = true) : ComandoWebcam {
        override val tipo get() = "foco_travar"
    }

    /** Processamento de imagem: comando parcial; `null` = campo ausente. */
    data class ConfigProcessamento(
        val estabilizacao: ModoEstabilizacao? = null,
        val reducaoRuido: ModoReducaoRuido? = null,
        val hdr: Boolean? = null,
    ) : ComandoWebcam {
        override val tipo get() = "config_processamento"
    }

    /** Foco manual na distância dada (`0.0..foco.max_dioptrias`; `0.0` = infinito). */
    data class ConfigFocoManual(val distanciaDioptrias: Double) : ComandoWebcam {
        override val tipo get() = "config_foco_manual"
    }

    /** Compensação de exposição em passos (`exposicao.min_ev..max_ev`); `0` = sem compensação. */
    data class ConfigExposicao(val ev: Int) : ComandoWebcam {
        override val tipo get() = "config_exposicao"
    }

    /** Zoom contínuo em razão sobre a lente ativa (`zoom.min..zoom.max`); `1.0` = reset. */
    data class ConfigZoom(val zoom: Double) : ComandoWebcam {
        override val tipo get() = "config_zoom"
    }

    /** Ajuste fino de bitrate (ABR) em kbps, aplicado ao vivo no encoder sem reiniciar a sessão. */
    data class ConfigBitrate(val bitrateKbps: Int) : ComandoWebcam {
        override val tipo get() = "config_bitrate"
    }

    /** Balanço de branco: [modo] obrigatório; [kelvin] (opcional) só vale no modo manual. */
    data class ConfigBalancoBranco(val modo: ModoBalancoBranco, val kelvin: Int? = null) : ComandoWebcam {
        override val tipo get() = "config_balanco_branco"
    }

    /** Exposição manual: comando parcial (AE lock, modo auto/manual, ISO e obturador em ns). */
    data class ConfigExposicaoManual(
        val aeTravado: Boolean? = null,
        val modo: ModoExposicaoManual? = null,
        val iso: Int? = null,
        val obturadorNs: Long? = null,
    ) : ComandoWebcam {
        override val tipo get() = "config_exposicao_manual"
    }

    /** Liga/desliga a proteção térmica automática (reduz FPS/resolução em alerta crítico). */
    data class ConfigProtecaoTermica(val ativa: Boolean) : ComandoWebcam {
        override val tipo get() = "config_protecao_termica"
    }

    /** Áudio do microfone (porta 5546): comando parcial; `null` = campo ausente. */
    data class ConfigAudio(val ativo: Boolean? = null, val mudo: Boolean? = null) : ComandoWebcam {
        override val tipo get() = "config_audio"
    }
}

/** Códigos de `erro.codigo` do protocolo. */
enum class CodigoErro(val valor: String) {
    COMANDO_INVALIDO("comando_invalido"),
    VALOR_FORA_DA_FAIXA("valor_fora_da_faixa"),
    CAMERA_INDISPONIVEL("camera_indisponivel"),
    NAO_SUPORTADO("nao_suportado"),
    INTERNO("interno"),
    PIN_INVALIDO("pin_invalido"),
    AUTENTICACAO_OBRIGATORIA("autenticacao_obrigatoria"),
}

/** Erro de aplicação de um comando (vira a mensagem `erro`, seguida de um `estado_sync`). */
data class ErroComando(val codigo: CodigoErro, val mensagem: String, val comando: String? = null)
