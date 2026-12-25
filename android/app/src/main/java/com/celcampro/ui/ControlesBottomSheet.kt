package com.celcampro.ui

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.fragment.app.activityViewModels
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.celcampro.R
import com.celcampro.atualizacao.EstadoAtualizacao
import com.celcampro.atualizacao.MotivoFalha
import com.celcampro.databinding.ItemCameraBinding
import com.celcampro.databinding.ItemChipBinding
import com.celcampro.databinding.SheetControlesBinding
import com.celcampro.dominio.CodecVideo
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.Enquadramento
import com.celcampro.dominio.EstadoExposicao
import com.celcampro.dominio.ExposicaoManualCamera
import com.celcampro.dominio.FocoManualCamera
import com.celcampro.dominio.ModoBalancoBranco
import com.celcampro.dominio.ModoEstabilizacao
import com.celcampro.dominio.ModoExposicaoManual
import com.celcampro.dominio.ModoReducaoRuido
import com.celcampro.dominio.ZoomCamera
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.ModoFoco
import com.celcampro.dominio.ModoOrientacao
import com.celcampro.dominio.ParametrosVideo
import com.celcampro.dominio.PerfilCamera
import com.celcampro.dominio.PosicaoCamera
import com.celcampro.dominio.Resolucao
import com.celcampro.dominio.TemperaturaCor
import com.celcampro.dominio.UriPareamento
import com.google.android.material.bottomsheet.BottomSheetBehavior
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.bottomsheet.BottomSheetDialogFragment
import com.google.android.material.chip.ChipGroup
import com.google.android.material.slider.Slider
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch

/**
 * Controles completos: câmeras, flash, Ring Light, vídeo, orientação, foco e Dim Screen.
 *
 * Tudo é reflexo do estado do serviço (fonte única de verdade): cada interação só envia um
 * comando e a tela se redesenha com o estado que voltar. Os ouvintes só agem em toques do
 * usuário (cliques e `fromUser`), nunca ao aplicar o estado, para o `estado_sync` não gerar eco.
 */
class ControlesBottomSheet : BottomSheetDialogFragment() {

    private var _binding: SheetControlesBinding? = null
    private val binding get() = checkNotNull(_binding)
    private val viewModel: PrincipalViewModel by activityViewModels()

    /** `true` enquanto o estado é aplicado nos widgets (suprime ouvintes). */
    private var aplicandoEstado = false

    /** EV por passo da câmera ativa (rótulo do slider = passos * passo). */
    private var passoExposicao = 0.0

    /** Obturadores (ns) oferecidos pelo slider da exposição manual: índice do slider -> tempo. */
    private var passosObturador: List<Long> = emptyList()

    /** Permissão do microfone, pedida só ao ativar o áudio (o vídeo nunca depende dela). */
    private val pedidoMicrofone =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { concedida ->
            if (concedida) {
                viewModel.enviar(ComandoWebcam.ConfigAudio(ativo = true))
            } else {
                viewModel.avisar(getString(R.string.microfone_permissao_negada))
            }
            reaplicarEstado()
        }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = SheetControlesBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        configurarOuvintes()
        viewLifecycleOwner.lifecycleScope.launch {
            viewLifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch { viewModel.estado.filterNotNull().collect { aplicarEstado(it) } }
                launch { viewModel.estadoAtualizacao.collect(::aplicarAtualizacao) }
                launch { combine(viewModel.pin, viewModel.enderecoIp, ::Pair).collect { aplicarPareamento(it.first, it.second) } }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        viewModel.controlesAbertos.value = true
        (dialog as? BottomSheetDialog)?.behavior?.apply {
            skipCollapsed = true
            state = BottomSheetBehavior.STATE_EXPANDED
        }
    }

    override fun onStop() {
        viewModel.controlesAbertos.value = false
        super.onStop()
    }

    override fun onDestroyView() {
        _binding = null
        super.onDestroyView()
    }

    // ================================================================ pareamento

    private fun aplicarPareamento(pin: String, ip: String?) = with(binding) {
        textoPin.text = pin
        imagemQr.visibility = if (ip != null) View.VISIBLE else View.GONE
        if (ip != null) {
            val lado = resources.getDimensionPixelSize(R.dimen.tamanho_qr)
            imagemQr.setImageBitmap(GeradorQrCode.gerar(UriPareamento.montar(ip, pin), lado))
            textoPareamentoDica.text = getString(R.string.pareamento_dica, ip)
        } else {
            textoPareamentoDica.setText(R.string.pareamento_sem_ip)
        }
    }

    // ================================================================ ouvintes

    private fun configurarOuvintes() = with(binding) {
        botaoNovoPin.setOnClickListener { viewModel.novoPin() }
        switchFlash.setOnCheckedChangeListener { _, ligado ->
            if (!aplicandoEstado) viewModel.enviar(ComandoWebcam.ConfigFlash(ligado = ligado))
        }
        sliderFlash.addOnChangeListener { slider, valor, doUsuario ->
            textoNivelFlash.text = getString(R.string.flash_nivel, valor.toInt(), slider.valueTo.toInt())
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigFlash(nivel = valor.toInt()))
        }

        switchRing.setOnCheckedChangeListener { _, ligado ->
            if (!aplicandoEstado) viewModel.enviar(ComandoWebcam.ConfigRingLight(ligado = ligado))
        }
        sliderRingBrilho.addOnChangeListener { _, valor, doUsuario ->
            textoRingBrilho.text = getString(R.string.percentual, valor.toInt())
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigRingLight(brilho = valor.toInt()))
        }
        sliderRingEspessura.addOnChangeListener { _, valor, doUsuario ->
            textoRingEspessura.text = getString(R.string.percentual, valor.toInt())
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigRingLight(espessura = valor.toInt()))
        }

        sliderExposicao.addOnChangeListener { _, valor, doUsuario ->
            textoExposicao.text = EstadoExposicao.formatarEv(valor * passoExposicao)
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigExposicao(valor.toInt()))
        }
        sliderExposicao.setLabelFormatter { valor -> EstadoExposicao.formatarEv(valor * passoExposicao) }
        botaoExposicaoReset.setOnClickListener { viewModel.enviar(ComandoWebcam.ConfigExposicao(0)) }

        sliderZoom.addOnChangeListener { _, valor, doUsuario ->
            textoZoom.text = ZoomCamera.formatar(valor.toDouble())
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigZoom(valor.toDouble()))
        }
        sliderZoom.setLabelFormatter { valor -> ZoomCamera.formatar(valor.toDouble()) }
        botaoZoomReset.setOnClickListener { viewModel.enviar(ComandoWebcam.ConfigZoom(1.0)) }

        sliderKelvin.addOnChangeListener { _, valor, doUsuario ->
            textoKelvin.text = getString(R.string.kelvin_valor, valor.toInt())
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigBalancoBranco(ModoBalancoBranco.MANUAL, valor.toInt()))
        }
        sliderKelvin.setLabelFormatter { valor -> getString(R.string.kelvin_valor, valor.toInt()) }

        sliderIso.addOnChangeListener { _, valor, doUsuario ->
            textoIso.text = ExposicaoManualCamera.formatarIso(valor.toInt())
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigExposicaoManual(iso = valor.toInt()))
        }
        sliderIso.setLabelFormatter { valor -> ExposicaoManualCamera.formatarIso(valor.toInt()) }
        sliderObturador.addOnChangeListener { _, valor, doUsuario ->
            val ns = passosObturador.getOrNull(valor.toInt()) ?: return@addOnChangeListener
            textoObturador.text = ExposicaoManualCamera.formatarObturador(ns)
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigExposicaoManual(obturadorNs = ns))
        }
        sliderObturador.setLabelFormatter { valor ->
            ExposicaoManualCamera.formatarObturador(passosObturador.getOrNull(valor.toInt()) ?: 0L)
        }

        sliderFocoManual.addOnChangeListener { _, valor, doUsuario ->
            textoFocoManual.text = FocoManualCamera.formatarDistancia(valor / 10.0)
            if (doUsuario) viewModel.enviar(ComandoWebcam.ConfigFocoManual(valor.toInt() / 10.0))
        }
        sliderFocoManual.setLabelFormatter { valor -> FocoManualCamera.formatarDistancia(valor / 10.0) }
        switchHdr.setOnCheckedChangeListener { _, ligado ->
            if (!aplicandoEstado) viewModel.enviar(ComandoWebcam.ConfigProcessamento(hdr = ligado))
        }

        switchDim.setOnCheckedChangeListener { _, ligado ->
            if (!aplicandoEstado) viewModel.enviar(ComandoWebcam.ConfigDim(ligado = ligado))
        }
        switchMicrofone.setOnCheckedChangeListener { _, ligado ->
            if (aplicandoEstado) return@setOnCheckedChangeListener
            if (ligado && !temPermissaoMicrofone()) {
                pedidoMicrofone.launch(Manifest.permission.RECORD_AUDIO)
                reaplicarEstado() // o interruptor só liga quando o estado confirmar
            } else {
                viewModel.enviar(ComandoWebcam.ConfigAudio(ativo = ligado))
            }
        }
        switchMicrofoneMudo.setOnCheckedChangeListener { _, mudo ->
            if (!aplicandoEstado) viewModel.enviar(ComandoWebcam.ConfigAudio(mudo = mudo))
        }
        textoVersaoAtual.text = getString(R.string.atualizacao_versao_atual, viewModel.versaoAtual)
        botaoVerificarAtualizacoes.setOnClickListener {
            if (viewModel.estadoAtualizacao.value is EstadoAtualizacao.Pronta) {
                viewModel.instalarAtualizacao()
            } else {
                viewModel.verificarAtualizacoes()
            }
        }
        botaoApoiar.setOnClickListener {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(URL_APOIAR)))
            } catch (e: ActivityNotFoundException) {
                viewModel.avisar(getString(R.string.apoiar_sem_navegador))
            }
        }
        botaoEncerrar.setOnClickListener {
            dismiss()
            viewModel.encerrarWebcam()
        }
    }

    // ================================================================ atualização

    private fun aplicarAtualizacao(e: EstadoAtualizacao) = with(binding) {
        val ocupado = e is EstadoAtualizacao.Verificando || e is EstadoAtualizacao.Baixando
        val status = when (e) {
            EstadoAtualizacao.Ocioso -> null
            EstadoAtualizacao.Verificando -> getString(R.string.atualizacao_verificando)
            EstadoAtualizacao.SemAtualizacao -> getString(R.string.atualizacao_em_dia)
            is EstadoAtualizacao.Baixando -> getString(R.string.atualizacao_baixando, e.release.versao, e.progresso)
            is EstadoAtualizacao.Pronta -> getString(R.string.atualizacao_pronta, e.release.versao)
            is EstadoAtualizacao.Falha -> getString(
                when (e.motivo) {
                    MotivoFalha.REDE -> R.string.atualizacao_falha_rede
                    MotivoFalha.INTEGRIDADE -> R.string.atualizacao_falha_integridade
                    MotivoFalha.INDISPONIVEL -> R.string.atualizacao_falha_indisponivel
                },
            )
        }
        textoStatusAtualizacao.visibility = if (status == null) View.GONE else View.VISIBLE
        textoStatusAtualizacao.text = status.orEmpty()
        botaoVerificarAtualizacoes.isEnabled = !ocupado
        botaoVerificarAtualizacoes.setText(
            if (e is EstadoAtualizacao.Pronta) R.string.atualizacao_instalar_agora else R.string.atualizacao_verificar,
        )
    }

    // ================================================================ estado -> widgets

    private fun aplicarEstado(e: EstadoWebcam) {
        aplicandoEstado = true
        try {
            aplicarCameras(e)
            aplicarFlash(e)
            aplicarRingLight(e)
            aplicarVideo(e)
            aplicarOrientacao(e)
            aplicarFoco(e)
            aplicarExposicao(e)
            aplicarZoom(e)
            aplicarBalancoBranco(e)
            aplicarExposicaoManual(e)
            aplicarProcessamento(e)
            aplicarDim(e)
            aplicarMicrofone(e)
        } finally {
            aplicandoEstado = false
        }
    }

    /** Reaplica o estado do serviço nos widgets (desfaz um toque que a máquina/permissão não confirmou). */
    private fun reaplicarEstado() {
        if (_binding == null) return
        viewModel.estado.value?.let(::aplicarEstado)
    }

    private fun temPermissaoMicrofone(): Boolean =
        ContextCompat.checkSelfPermission(requireContext(), Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    private fun aplicarMicrofone(e: EstadoWebcam) = with(binding) {
        switchMicrofone.isChecked = e.audio.ativo
        switchMicrofoneMudo.visibility = if (e.audio.ativo) View.VISIBLE else View.GONE
        switchMicrofoneMudo.isChecked = e.audio.mudo
    }

    private fun aplicarCameras(e: EstadoWebcam) {
        val lista = binding.listaCameras
        val ids = e.cameras.map { it.id }
        if (lista.tag != ids) {
            lista.tag = ids
            lista.removeAllViews()
            e.cameras.forEach { perfil ->
                val item = ItemCameraBinding.inflate(layoutInflater, lista, false)
                item.textoNomeCamera.text = perfil.rotulo
                item.textoDetalheCamera.text = detalheCamera(perfil)
                item.root.tag = perfil.id
                item.root.setOnClickListener { viewModel.enviar(ComandoWebcam.TrocarCamera(perfil.id)) }
                lista.addView(item.root)
            }
        }
        for (i in 0 until lista.childCount) {
            val linha = lista.getChildAt(i)
            val selecionada = linha.tag == e.cameraAtiva
            linha.isSelected = selecionada
            linha.findViewById<View>(R.id.iconeCameraSelecionada).visibility =
                if (selecionada) View.VISIBLE else View.INVISIBLE
        }
    }

    private fun detalheCamera(p: PerfilCamera): String {
        val lado = getString(
            if (p.posicao == PosicaoCamera.TRASEIRA) R.string.camera_posicao_traseira else R.string.camera_posicao_frontal,
        )
        return getString(
            if (p.temFlash) R.string.camera_subtitulo_flash else R.string.camera_subtitulo,
            lado,
            p.zoom,
        )
    }

    private fun aplicarFlash(e: EstadoWebcam) = with(binding) {
        val maximo = e.flash.maximo
        switchFlash.visibility = if (maximo > 0) View.VISIBLE else View.GONE
        textoSemFlash.visibility = if (maximo > 0) View.GONE else View.VISIBLE
        switchFlash.isChecked = e.flash.ligado
        // O Slider do Material lança exceção se valueFrom >= valueTo: só existe com 2+ níveis.
        val comForca = maximo > 1
        filaForcaFlash.visibility = if (comForca) View.VISIBLE else View.GONE
        sliderFlash.visibility = if (comForca) View.VISIBLE else View.GONE
        if (comForca) definirSlider(sliderFlash, 1, maximo, e.flash.nivel)
        sliderFlash.isEnabled = e.flash.ligado
    }

    private fun aplicarRingLight(e: EstadoWebcam) = with(binding) {
        val ring = e.ringLight
        switchRing.isChecked = ring.ligado
        definirSlider(sliderRingBrilho, 10, 100, ring.brilho)
        definirSlider(sliderRingEspessura, 1, 100, ring.espessura)
        preencherChips(
            chipsRingTemperatura,
            listOf(
                getString(R.string.ring_quente) to TemperaturaCor.QUENTE,
                getString(R.string.ring_neutra) to TemperaturaCor.NEUTRA,
                getString(R.string.ring_fria) to TemperaturaCor.FRIA,
            ),
            ring.temperatura,
        ) { viewModel.enviar(ComandoWebcam.ConfigRingLight(temperatura = it)) }
    }

    private fun aplicarVideo(e: EstadoWebcam) = with(binding) {
        val perfil = e.perfilAtivo
        val resolucoes = perfil?.resolucoes?.takeIf { it.isNotEmpty() } ?: Resolucao.PADRAO
        val fps = perfil?.fpsPara(e.video.resolucao)?.takeIf { it.isNotEmpty() } ?: ParametrosVideo.FPS_PERMITIDOS
        preencherChips(
            chipsCodec,
            e.video.codecsSuportados.map { rotuloCodec(it) to it },
            e.video.codec,
        ) { viewModel.enviar(ComandoWebcam.ConfigVideo(codec = it)) }
        preencherChips(chipsResolucao, resolucoes.map { rotuloResolucao(it) to it }, e.video.resolucao) {
            viewModel.enviar(ComandoWebcam.ConfigVideo(largura = it.largura, altura = it.altura))
        }
        preencherChips(chipsFps, fps.map { getString(R.string.valor_fps, it) to it }, e.video.fps) {
            viewModel.enviar(ComandoWebcam.ConfigVideo(fps = it))
        }
        preencherChips(
            chipsBitrate,
            ParametrosVideo.BITRATES_KBPS.map { getString(R.string.valor_bitrate, it / 1000) to it },
            e.video.bitrateKbps,
        ) { viewModel.enviar(ComandoWebcam.ConfigVideo(bitrateKbps = it)) }
    }

    private fun rotuloCodec(c: CodecVideo): String = getString(
        when (c) {
            CodecVideo.H264 -> R.string.codec_h264
            CodecVideo.HEVC -> R.string.codec_hevc
        },
    )

    private fun rotuloResolucao(r: Resolucao): String = when (r) {
        Resolucao.P480 -> getString(R.string.resolucao_480p)
        Resolucao.P720 -> getString(R.string.resolucao_720p)
        Resolucao.P1080 -> getString(R.string.resolucao_1080p)
        Resolucao.UHD_4K -> getString(R.string.resolucao_4k)
        else -> getString(R.string.resolucao_outra, r.largura, r.altura)
    }

    private fun aplicarOrientacao(e: EstadoWebcam) = with(binding) {
        preencherChips(
            chipsOrientacao,
            listOf(
                getString(R.string.orientacao_automatico) to ModoOrientacao.AUTOMATICO,
                getString(R.string.orientacao_paisagem) to ModoOrientacao.PAISAGEM,
                getString(R.string.orientacao_retrato) to ModoOrientacao.RETRATO,
            ),
            e.orientacao.modo,
        ) { viewModel.enviar(ComandoWebcam.ConfigOrientacao(modo = it)) }
        preencherChips(
            chipsEnquadramento,
            listOf(
                getString(R.string.enquadramento_fit) to Enquadramento.FIT,
                getString(R.string.enquadramento_fill) to Enquadramento.FILL,
            ),
            e.orientacao.enquadramento,
        ) { viewModel.enviar(ComandoWebcam.ConfigOrientacao(enquadramento = it)) }
    }

    private fun aplicarFoco(e: EstadoWebcam) = with(binding) {
        val foco = e.foco
        val opcoes = buildList {
            add(getString(R.string.foco_continuo) to ModoFoco.CONTINUO)
            add(getString(R.string.foco_travar) to ModoFoco.TRAVADO)
            if (foco.suportadoManual) add(getString(R.string.foco_manual) to ModoFoco.MANUAL)
        }
        // O foco por ponto não tem chip próprio: aparece como AF Contínuo.
        val atual = if (foco.modo == ModoFoco.PONTO) ModoFoco.CONTINUO else foco.modo
        preencherChips(chipsFoco, opcoes, atual) { modo ->
            viewModel.enviar(
                when (modo) {
                    ModoFoco.TRAVADO -> ComandoWebcam.FocoTravar(true)
                    // Lê a distância no momento do clique: o ouvinte sobrevive a vários estados.
                    ModoFoco.MANUAL -> ComandoWebcam.ConfigFocoManual(viewModel.estado.value?.foco?.distanciaDioptrias ?: 0.0)
                    ModoFoco.CONTINUO, ModoFoco.PONTO -> ComandoWebcam.FocoAuto
                },
            )
        }
        // Passos inteiros de 0.1 dioptria, sem passar do máximo da lente.
        val decimos = (foco.maxDioptrias * 10 + 1e-4).toInt()
        val manual = foco.suportadoManual && foco.modo == ModoFoco.MANUAL && decimos > 0
        blocoFocoManual.visibility = if (manual) View.VISIBLE else View.GONE
        if (manual) {
            definirSlider(sliderFocoManual, 0, decimos, Math.round(foco.distanciaDioptrias * 10).toInt())
            textoFocoManual.text = FocoManualCamera.formatarDistancia(foco.distanciaDioptrias)
        }
    }

    private fun aplicarProcessamento(e: EstadoWebcam) = with(binding) {
        val p = e.processamento
        val comEstabilizacao = p.modosEstabilizacao.any { it != ModoEstabilizacao.DESLIGADA }
        val comRuido = p.modosReducaoRuido.size > 1
        blocoEstabilizacao.visibility = if (comEstabilizacao) View.VISIBLE else View.GONE
        blocoReducaoRuido.visibility = if (comRuido) View.VISIBLE else View.GONE
        blocoHdr.visibility = if (p.hdrSuportado) View.VISIBLE else View.GONE
        val visivel = if (comEstabilizacao || comRuido || p.hdrSuportado) View.VISIBLE else View.GONE
        secaoProcessamento.visibility = visivel
        divisorProcessamento.visibility = visivel
        preencherChips(
            chipsEstabilizacao,
            p.modosEstabilizacao.map { rotuloEstabilizacao(it) to it },
            p.estabilizacao,
        ) { viewModel.enviar(ComandoWebcam.ConfigProcessamento(estabilizacao = it)) }
        preencherChips(
            chipsReducaoRuido,
            p.modosReducaoRuido.map { rotuloRuido(it) to it },
            p.reducaoRuido,
        ) { viewModel.enviar(ComandoWebcam.ConfigProcessamento(reducaoRuido = it)) }
        switchHdr.isChecked = p.hdr
    }

    private fun rotuloEstabilizacao(m: ModoEstabilizacao): String = getString(
        when (m) {
            ModoEstabilizacao.DESLIGADA -> R.string.estabilizacao_desligada
            ModoEstabilizacao.OIS -> R.string.estabilizacao_ois
            ModoEstabilizacao.EIS -> R.string.estabilizacao_eis
        },
    )

    private fun rotuloRuido(m: ModoReducaoRuido): String = getString(
        when (m) {
            ModoReducaoRuido.DESLIGADA -> R.string.ruido_desligada
            ModoReducaoRuido.RAPIDA -> R.string.ruido_rapida
            ModoReducaoRuido.ALTA -> R.string.ruido_alta
        },
    )

    private fun aplicarExposicao(e: EstadoWebcam) = with(binding) {
        val x = e.exposicao
        // O Slider do Material exige valueFrom < valueTo: sem faixa (minEv == maxEv) o bloco some.
        blocoExposicao.visibility = if (x.suportada) View.VISIBLE else View.GONE
        if (!x.suportada) return@with
        passoExposicao = x.passo
        definirSlider(sliderExposicao, x.minEv, x.maxEv, x.ev)
        textoExposicao.text = x.rotulo
        botaoExposicaoReset.isEnabled = x.ev != 0
    }

    private fun aplicarZoom(e: EstadoWebcam) = with(binding) {
        val z = e.zoom
        // Mesmo motivo do EV: o Slider exige valueFrom < valueTo.
        blocoZoom.visibility = if (z.suportado) View.VISIBLE else View.GONE
        if (!z.suportado) return@with
        sliderZoom.valueFrom = z.min.toFloat()
        sliderZoom.valueTo = z.max.toFloat()
        sliderZoom.stepSize = PASSO_SLIDER_ZOOM
        val passos = Math.round((z.atual - z.min) / PASSO_SLIDER_ZOOM)
        sliderZoom.value = (z.min.toFloat() + passos * PASSO_SLIDER_ZOOM).coerceIn(sliderZoom.valueFrom, sliderZoom.valueTo)
        textoZoom.text = z.rotulo
        botaoZoomReset.isEnabled = z.atual != 1.0
    }

    /** AWB: Auto / Travar sempre; Manual (slider de Kelvin) só se a câmera suporta (o Slider exige min < max). */
    private fun aplicarBalancoBranco(e: EstadoWebcam) = with(binding) {
        val wb = e.balancoBranco
        val opcoes = buildList {
            add(getString(R.string.balanco_auto) to ModoBalancoBranco.AUTO)
            add(getString(R.string.balanco_travar) to ModoBalancoBranco.TRAVADO)
            if (wb.suportadoManual) add(getString(R.string.balanco_manual) to ModoBalancoBranco.MANUAL)
        }
        preencherChips(chipsBalancoBranco, opcoes, wb.modo) { viewModel.enviar(ComandoWebcam.ConfigBalancoBranco(it)) }
        val manual = wb.suportadoManual && wb.modo == ModoBalancoBranco.MANUAL && wb.maxKelvin > wb.minKelvin
        sliderKelvin.visibility = if (manual) View.VISIBLE else View.GONE
        textoKelvin.visibility = if (manual) View.VISIBLE else View.GONE
        if (manual) definirSlider(sliderKelvin, wb.minKelvin, wb.maxKelvin, wb.kelvin)
    }

    /** AE: Auto / Travar AE sempre; Manual (ISO e obturador) só se há `MANUAL_SENSOR`. */
    private fun aplicarExposicaoManual(e: EstadoWebcam) = with(binding) {
        val x = e.exposicaoManual
        val opcoes = buildList {
            add(getString(R.string.exposicao_manual_auto) to OpcaoExposicaoManual.AUTO)
            add(getString(R.string.exposicao_manual_travar_ae) to OpcaoExposicaoManual.TRAVAR_AE)
            if (x.suportadoManual) add(getString(R.string.exposicao_manual_manual) to OpcaoExposicaoManual.MANUAL)
        }
        val atual = when {
            x.modo == ModoExposicaoManual.MANUAL -> OpcaoExposicaoManual.MANUAL
            x.aeTravado -> OpcaoExposicaoManual.TRAVAR_AE
            else -> OpcaoExposicaoManual.AUTO
        }
        preencherChips(chipsExposicaoManual, opcoes, atual) {
            viewModel.enviar(
                when (it) {
                    OpcaoExposicaoManual.AUTO -> ComandoWebcam.ConfigExposicaoManual(aeTravado = false, modo = ModoExposicaoManual.AUTO)
                    OpcaoExposicaoManual.TRAVAR_AE -> ComandoWebcam.ConfigExposicaoManual(aeTravado = true, modo = ModoExposicaoManual.AUTO)
                    OpcaoExposicaoManual.MANUAL -> ComandoWebcam.ConfigExposicaoManual(modo = ModoExposicaoManual.MANUAL)
                },
            )
        }
        val manual = x.suportadoManual && x.modo == ModoExposicaoManual.MANUAL
        passosObturador = ExposicaoManualCamera.passosObturador(x.minObturadorNs, x.maxObturadorNs)
        val comIso = manual && x.maxIso > x.minIso
        val comObturador = manual && passosObturador.size > 1
        filaIso.visibility = if (comIso) View.VISIBLE else View.GONE
        sliderIso.visibility = if (comIso) View.VISIBLE else View.GONE
        filaObturador.visibility = if (comObturador) View.VISIBLE else View.GONE
        sliderObturador.visibility = if (comObturador) View.VISIBLE else View.GONE
        if (comIso) definirSlider(sliderIso, x.minIso, x.maxIso, x.iso)
        if (comObturador) {
            definirSlider(
                sliderObturador, 0, passosObturador.size - 1,
                ExposicaoManualCamera.indiceMaisProximo(passosObturador, x.obturadorNs),
            )
        }
    }

    private fun aplicarDim(e: EstadoWebcam) = with(binding) {
        switchDim.isChecked = e.dim.ligado
        preencherChips(
            chipsDimTimer,
            listOf(
                getString(R.string.dim_timer_desligado) to 0,
                getString(R.string.dim_timer_30) to 30,
                getString(R.string.dim_timer_60) to 60,
            ),
            e.dim.timerS,
        ) { viewModel.enviar(ComandoWebcam.ConfigDim(timerS = it)) }
    }

    // ================================================================ helpers

    /** Ajusta faixa e valor do Slider sem nunca deixá-lo inconsistente (valueFrom < valueTo, valor na faixa). */
    private fun definirSlider(slider: Slider, minimo: Int, maximo: Int, valor: Int) {
        require(maximo > minimo) { "Slider precisa de valueFrom < valueTo" }
        slider.valueFrom = minimo.toFloat()
        slider.valueTo = maximo.toFloat()
        slider.stepSize = 1f
        slider.value = valor.coerceIn(minimo, maximo).toFloat()
    }

    /**
     * Seleção única em [grupo]. Refaz os chips só quando as opções mudam; o clique (e não a
     * mudança de estado marcado) dispara [aoEscolher], então aplicar o estado não gera comandos.
     */
    private fun <T> preencherChips(
        grupo: ChipGroup,
        opcoes: List<Pair<String, T>>,
        selecionado: T?,
        aoEscolher: (T) -> Unit,
    ) {
        if (grupo.tag != opcoes) {
            grupo.tag = opcoes
            grupo.removeAllViews()
            opcoes.forEach { (rotulo, valor) ->
                val chip = ItemChipBinding.inflate(layoutInflater, grupo, false).root
                chip.id = View.generateViewId()
                chip.text = rotulo
                chip.setOnClickListener {
                    if (aplicandoEstado) return@setOnClickListener
                    aoEscolher(valor)
                    // Se a máquina recusou o comando não há novo estado: volta a seleção para a verdade.
                    viewModel.estado.value?.let(::aplicarEstado)
                }
                grupo.addView(chip)
            }
        }
        opcoes.forEachIndexed { i, (_, valor) ->
            (grupo.getChildAt(i) as? com.google.android.material.chip.Chip)?.isChecked = valor == selecionado
        }
    }
}

/** Página de apoio ao projeto (troque SEU_USUARIO pelo seu; o desktop tem a mesma constante). */
private const val URL_APOIAR = "https://buymeacoffee.com/SEU_USUARIO"

/** Passo do slider de zoom (a faixa do estado é múltipla de 0.1x). */
private const val PASSO_SLIDER_ZOOM = 0.1f

/** Opções do seletor de exposição: AE automático, AE travado (lock) ou ISO/obturador manuais. */
private enum class OpcaoExposicaoManual { AUTO, TRAVAR_AE, MANUAL }
