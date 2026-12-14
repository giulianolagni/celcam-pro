package com.celcampro.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.graphics.Matrix
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.provider.Settings
import android.view.GestureDetector
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.OrientationEventListener
import android.view.View
import android.view.WindowManager
import android.widget.Toast
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.core.view.updatePadding
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.celcampro.R
import com.celcampro.atualizacao.EstadoAtualizacao
import com.celcampro.atualizacao.GerenciadorAtualizacao
import com.celcampro.camera.GeometriaPreview
import com.celcampro.databinding.ActivityPrincipalBinding
import com.celcampro.dominio.ComandoWebcam
import com.celcampro.dominio.EixoEspelho
import com.celcampro.dominio.Enquadramento
import com.celcampro.dominio.EstadoWebcam
import com.celcampro.dominio.ModoFoco
import com.celcampro.dominio.ModoGrid
import com.celcampro.dominio.OrigemFoco
import com.celcampro.dominio.PosicaoCamera
import com.celcampro.dominio.TipoConexao
import com.celcampro.servico.EstadoServico
import com.celcampro.servico.WebcamService
import kotlinx.coroutines.launch
import java.io.File

/**
 * Tela principal: preview local com foco por toque, barra de status, atalhos rápidos e acesso
 * aos controles completos. A webcam em si roda no [WebcamService]; esta tela só o inicia (com o
 * app visível e a câmera autorizada), vincula-se a ele e reflete/comanda o estado dele.
 *
 * Fica em retrato; o `OrientationEventListener` alimenta o `rotacao_graus` do stream e gira os
 * ícones dos atalhos. A grade é só visual: nunca vai para o frame enviado.
 */
class PrincipalActivity : AppCompatActivity() {

    private lateinit var binding: ActivityPrincipalBinding
    private val viewModel: PrincipalViewModel by viewModels()
    private lateinit var preview: GerenciadorPreview

    private var servico: WebcamService? = null
    private var vinculado = false
    private var viuServicoAtivo = false
    private var pediuPermissoes = false

    private var areaImagem: GeometriaPreview.Area? = null
    private var focoTravadoAnterior = false
    private var brilhoAplicado: Float? = Float.NaN
    private var dimAplicado: Boolean? = null

    private val ouvinteOrientacao by lazy {
        object : OrientationEventListener(this) {
            override fun onOrientationChanged(orientation: Int) {
                viewModel.aoMudarAngulo(orientation)
            }
        }
    }

    private val conexaoServico = object : ServiceConnection {
        override fun onServiceConnected(nome: ComponentName, binder: IBinder) {
            val s = (binder as WebcamService.LocalBinder).servico
            servico = s
            preview.definirServico(s)
            viewModel.definirServico(s)
        }

        override fun onServiceDisconnected(nome: ComponentName) {
            preview.definirServico(null)
            viewModel.definirServico(null)
            servico = null
        }
    }

    private val pedidoPermissoes =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
            // Notificações negadas não impedem nada: só a câmera é indispensável.
            iniciarSePossivel()
        }

    /** Volta dos ajustes "Instalar apps desconhecidos": se autorizou, retoma a instalação. */
    private val pedidoFontesDesconhecidas =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
            if (GerenciadorAtualizacao.podeInstalar(this)) viewModel.instalarAtualizacao()
        }

    // ================================================================ ciclo de vida

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        binding = ActivityPrincipalBinding.inflate(layoutInflater)
        setContentView(binding.root)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        aplicarInsets()
        preview = GerenciadorPreview(binding.texturaPreview).also { it.aoMudarTextura = ::atualizarPreview }
        binding.containerPreview.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> atualizarPreview() }
        configurarToquePreview()
        configurarAtalhos()
        configurarPermissao()
        binding.botaoInstalarAtualizacao.setOnClickListener { viewModel.instalarAtualizacao() }
        binding.telaEscura.aoAcordar = { viewModel.enviar(ComandoWebcam.ConfigDim(ligado = false)) }
        coletarFluxos()
    }

    override fun onStart() {
        super.onStart()
        iniciarSePossivel()
    }

    override fun onResume() {
        super.onResume()
        if (ouvinteOrientacao.canDetectOrientation()) ouvinteOrientacao.enable()
    }

    override fun onPause() {
        ouvinteOrientacao.disable()
        super.onPause()
    }

    override fun onStop() {
        largarServico()
        super.onStop()
    }

    override fun onUserInteraction() {
        super.onUserInteraction()
        viewModel.registrarInteracao()
    }

    // ================================================================ permissões e serviço

    private fun temCamera() =
        ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    private fun temNotificacoes() =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED

    /**
     * Android 17+: o NSD (mDNS) recusa o registro com "Missing local network permission" sem
     * `ACCESS_LOCAL_NETWORK`, mesmo com targetSdk 35 (visto no Galaxy S24+). Sem ela o USB
     * (`adb forward`, loopback) segue funcionando; só a descoberta automática no Wi-Fi depende dela.
     */
    private fun temRedeLocal() =
        Build.VERSION.SDK_INT < API_REDE_LOCAL ||
            ContextCompat.checkSelfPermission(this, PERMISSAO_REDE_LOCAL) == PackageManager.PERMISSION_GRANTED

    private fun permissoesFaltando(): Array<String> = buildList {
        if (!temCamera()) add(Manifest.permission.CAMERA)
        if (!temNotificacoes()) add(Manifest.permission.POST_NOTIFICATIONS)
        if (!temRedeLocal()) add(PERMISSAO_REDE_LOCAL)
    }.toTypedArray()

    private fun iniciarSePossivel() {
        if (!temCamera()) {
            binding.painelPermissao.visibility = View.VISIBLE
            atualizarBotaoPermissao()
            if (!pediuPermissoes) {
                pediuPermissoes = true
                pedidoPermissoes.launch(permissoesFaltando())
            }
            return
        }
        binding.painelPermissao.visibility = View.GONE
        // Notificações e rede local são pedidas uma vez; a negação não bloqueia o serviço.
        if (!pediuPermissoes && (!temNotificacoes() || !temRedeLocal())) {
            pediuPermissoes = true
            pedidoPermissoes.launch(permissoesFaltando())
            return
        }
        pediuPermissoes = true
        if (vinculado) return
        // Só a Activity visível pode iniciar um serviço de câmera em primeiro plano.
        WebcamService.iniciar(this)
        vinculado = bindService(
            Intent(this, WebcamService::class.java),
            conexaoServico,
            Context.BIND_AUTO_CREATE,
        )
    }

    private fun configurarPermissao() {
        binding.botaoPermissao.setOnClickListener {
            if (!temCamera() && !shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)) {
                // Negada de vez ("não perguntar de novo"): só pelos ajustes do app.
                startActivity(
                    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)),
                )
            } else {
                pedidoPermissoes.launch(permissoesFaltando())
            }
        }
    }

    private fun atualizarBotaoPermissao() {
        val ajustes = !shouldShowRequestPermissionRationale(Manifest.permission.CAMERA) && pediuPermissoes
        binding.botaoPermissao.setText(
            if (ajustes) R.string.permissao_camera_abrir_ajustes else R.string.permissao_camera_pedir,
        )
    }

    /** Tira o preview da sessão e solta o serviço (ele segue vivo em primeiro plano). */
    private fun largarServico() {
        preview.soltarDoServico()
        viewModel.definirServico(null)
        if (vinculado) {
            unbindService(conexaoServico)
            vinculado = false
        }
        servico = null
        viuServicoAtivo = false
    }

    // ================================================================ fluxos

    private fun coletarFluxos() {
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch { viewModel.estado.collect { it?.let(::renderizar) } }
                launch { viewModel.estadoServico.collect(::aoMudarServico) }
                launch { viewModel.enderecoIp.collect { atualizarTextoRede() } }
                launch {
                    viewModel.quadranteFisico.collect {
                        girarControles(it)
                        atualizarPreview() // o eixo do espelho do preview segue o quadrante físico
                    }
                }
                launch { viewModel.mensagens.collect { Toast.makeText(this@PrincipalActivity, it, Toast.LENGTH_SHORT).show() } }
                launch { viewModel.focoDoPc.collect(::mostrarFocoDoPc) }
                launch { viewModel.estadoAtualizacao.collect(::mostrarBannerAtualizacao) }
                launch { viewModel.pedidosInstalacao.collect(::instalarAtualizacao) }
            }
        }
    }

    // ================================================================ atualização automática

    /** Banner discreto: progresso do download ou "pronta para instalar"; some nos demais estados. */
    private fun mostrarBannerAtualizacao(e: EstadoAtualizacao) = with(binding) {
        val baixando = e as? EstadoAtualizacao.Baixando
        val pronta = e as? EstadoAtualizacao.Pronta
        bannerAtualizacao.visibility = if (baixando != null || pronta != null) View.VISIBLE else View.GONE
        progressoAtualizacao.visibility = if (baixando != null) View.VISIBLE else View.GONE
        botaoInstalarAtualizacao.visibility = if (pronta != null) View.VISIBLE else View.GONE
        if (baixando != null) {
            textoAtualizacao.text = getString(R.string.atualizacao_baixando, baixando.release.versao, baixando.progresso)
            progressoAtualizacao.setProgressCompat(baixando.progresso, true)
        } else if (pronta != null) {
            textoAtualizacao.text = getString(R.string.atualizacao_pronta, pronta.release.versao)
        }
    }

    /**
     * Abre o instalador do sistema com o APK validado. Sem a permissão de fontes desconhecidas,
     * abre os ajustes do app e retoma a instalação ao voltar.
     */
    private fun instalarAtualizacao(apk: File) {
        if (!GerenciadorAtualizacao.podeInstalar(this)) {
            Toast.makeText(this, R.string.atualizacao_permitir_fontes, Toast.LENGTH_LONG).show()
            try {
                pedidoFontesDesconhecidas.launch(GerenciadorAtualizacao.intentFontesDesconhecidas(this))
            } catch (e: ActivityNotFoundException) {
                Toast.makeText(this, R.string.atualizacao_sem_instalador, Toast.LENGTH_SHORT).show()
            }
            return
        }
        try {
            startActivity(GerenciadorAtualizacao.intentInstalacao(this, apk))
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(this, R.string.atualizacao_sem_instalador, Toast.LENGTH_SHORT).show()
        }
    }

    private fun aoMudarServico(situacao: EstadoServico?) {
        when (situacao) {
            EstadoServico.Iniciando, EstadoServico.Ativo -> viuServicoAtivo = true
            EstadoServico.Parado -> if (viuServicoAtivo) {
                // Encerrada pela notificação ou pelo botão "Encerrar webcam".
                viuServicoAtivo = false
                largarServico()
                finishAndRemoveTask()
            }
            is EstadoServico.Falha -> binding.textoConexao.text =
                getString(R.string.status_servico_falha, situacao.mensagem)
            null -> Unit
        }
    }

    // ================================================================ renderização

    private fun renderizar(e: EstadoWebcam) = with(binding) {
        val perfil = e.perfilAtivo
        val frontal = perfil?.posicao == PosicaoCamera.FRONTAL

        // Barra superior.
        textoCameraAtiva.text = perfil?.rotulo.orEmpty()
        textoVideo.text = getString(R.string.status_video, e.video.largura, e.video.altura, e.video.fps)
        textoBateria.text = getString(R.string.status_bateria, e.dispositivo.bateriaPct)
        atualizarTextoRede()

        // Atalhos: acento só no estado ativo.
        atalhoEspelhar.isSelected = e.espelho.horizontal
        atalhoGrade.isSelected = e.grid != ModoGrid.DESLIGADO
        atalhoDim.isSelected = e.dim.ligado
        if (frontal) {
            atalhoLuz.setIconResource(R.drawable.ic_ring_light)
            atalhoLuz.contentDescription = getString(R.string.atalho_ring_light)
            atalhoLuz.tooltipText = getString(R.string.atalho_ring_light)
            atalhoLuz.isEnabled = true
            atalhoLuz.isSelected = e.ringLight.ligado
        } else {
            atalhoLuz.setIconResource(R.drawable.ic_flash)
            atalhoLuz.contentDescription = getString(R.string.atalho_flash)
            atalhoLuz.tooltipText = getString(R.string.atalho_flash)
            atalhoLuz.isEnabled = e.flash.maximo > 0
            atalhoLuz.isSelected = e.flash.ligado
        }

        // Overlays visuais.
        gradePreview.modo = e.grid
        ringLight.aplicar(e.ringLight)
        telaEscura.definirAtiva(e.dim.ligado)
        if (e.dim.ligado) {
            // A janela do sheet ficaria acesa por cima do Dim Screen.
            (supportFragmentManager.findFragmentByTag(TAG_CONTROLES) as? ControlesBottomSheet)?.dismissAllowingStateLoss()
        }
        seloFocoTravado.visibility = if (e.foco.modo == ModoFoco.TRAVADO) View.VISIBLE else View.GONE
        if (focoTravadoAnterior && e.foco.modo != ModoFoco.TRAVADO) anelFoco.esconder()
        focoTravadoAnterior = e.foco.modo == ModoFoco.TRAVADO

        aplicarBrilhoEBarras(e)
        atualizarPreview()
    }

    private fun atualizarTextoRede() = with(binding) {
        val e = viewModel.estado.value ?: return@with
        val (icone, texto) = when (e.dispositivo.conexao) {
            TipoConexao.USB -> R.drawable.ic_usb to getString(R.string.status_usb)
            TipoConexao.WIFI -> R.drawable.ic_wifi to getString(R.string.status_wifi)
            TipoConexao.DESCONHECIDA -> R.drawable.ic_wifi to getString(R.string.status_aguardando_pc)
        }
        iconeConexao.setImageResource(icone)
        if (viewModel.estadoServico.value !is EstadoServico.Falha) textoConexao.text = texto
        textoIp.text = viewModel.enderecoIp.value ?: getString(R.string.status_sem_ip)
    }

    /** Ring Light: brilho 1.0 e Dim desligado (regra do estado). Dim: brilho 0.01 e barras escondidas. */
    private fun aplicarBrilhoEBarras(e: EstadoWebcam) {
        val brilho = e.brilhoTelaDesejado
        if (brilho != brilhoAplicado) {
            brilhoAplicado = brilho
            val atributos = window.attributes
            atributos.screenBrightness = brilho ?: WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE
            window.attributes = atributos
        }
        if (dimAplicado != e.dim.ligado) {
            dimAplicado = e.dim.ligado
            val controle = WindowCompat.getInsetsController(window, binding.raiz)
            if (e.dim.ligado) {
                controle.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                controle.hide(WindowInsetsCompat.Type.systemBars())
            } else {
                controle.show(WindowInsetsCompat.Type.systemBars())
            }
        }
    }

    // ================================================================ preview

    /** Ajusta buffer, matriz do `TextureView` (Fit/Fill + espelho) e a área da grade. */
    private fun atualizarPreview() {
        val e = viewModel.estado.value ?: return
        val perfil = e.perfilAtivo ?: return
        preview.definirTamanho(GeometriaPreview.tamanhoBufferPreview(e.video.resolucao))
        val vista = binding.texturaPreview
        val lv = vista.width
        val av = vista.height
        if (lv == 0 || av == 0) return

        val (lc, ac) = GeometriaPreview.dimensoesConteudo(preview.tamanhoAtual, perfil.orientacaoSensor)
        val area = GeometriaPreview.areaImagem(lv, av, lc, ac, e.orientacao.enquadramento == Enquadramento.FILL)
        areaImagem = area

        // O TextureView desenha o conteúdo (já em pé) esticado na view: desfaz o esticamento,
        // aplica o espelho e escala/centraliza conforme Fit ou Fill.
        val escala = (area.largura / lc).toFloat()
        // Cancela o espelho nativo da frontal e espelha nos eixos de quem segura o aparelho
        // (deitado, o X da tela é a vertical do mundo): o preview mostra o mesmo que o PC.
        val espelhoMatriz = GeometriaPreview.espelhoMatriz(
            perfil.posicao == PosicaoCamera.FRONTAL,
            e.espelho,
            viewModel.quadranteFisico.value,
        )
        val matriz = Matrix().apply {
            setScale(lc.toFloat() / lv, ac.toFloat() / av)
            postTranslate(-lc / 2f, -ac / 2f)
            postScale(if (espelhoMatriz.horizontal) -1f else 1f, if (espelhoMatriz.vertical) -1f else 1f)
            postScale(escala, escala)
            postTranslate(lv / 2f, av / 2f)
        }
        vista.setTransform(matriz)
        binding.gradePreview.definirArea(
            area.esquerda.toFloat(),
            area.topo.toFloat(),
            area.direita.toFloat(),
            area.base.toFloat(),
        )
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun configurarToquePreview() {
        val detector = GestureDetector(
            this,
            object : GestureDetector.SimpleOnGestureListener() {
                override fun onDown(e: MotionEvent) = true

                override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                    focarNoToque(e.x, e.y)
                    return true
                }

                override fun onLongPress(e: MotionEvent) {
                    alternarTravaNoToque(e.x, e.y)
                }
            },
        )
        binding.containerPreview.setOnTouchListener { vista, evento ->
            val tratado = detector.onTouchEvent(evento)
            if (evento.actionMasked == MotionEvent.ACTION_UP) vista.performClick()
            tratado
        }
    }

    private fun pontoDoProtocolo(x: Float, y: Float): Pair<Double, Double>? {
        val e = viewModel.estado.value ?: return null
        val perfil = e.perfilAtivo ?: return null
        val area = areaImagem ?: return null
        return GeometriaPreview.viewParaProtocolo(
            x.toDouble(),
            y.toDouble(),
            area,
            perfil.orientacaoSensor,
            e.orientacao.rotacaoGraus,
            e.espelho,
            perfil.posicao == PosicaoCamera.FRONTAL,
            viewModel.quadranteFisico.value,
        )
    }

    private fun focarNoToque(x: Float, y: Float) {
        val (px, py) = pontoDoProtocolo(x, y) ?: return // toque na barra do Fit
        binding.anelFoco.mostrar(x, y, travar = false)
        viewModel.enviar(ComandoWebcam.FocoPonto(px, py, OrigemFoco.CELULAR))
    }

    /** Toque longo: trava AF/AE no estado atual; outro toque longo (ou `AF Contínuo`) destrava. */
    private fun alternarTravaNoToque(x: Float, y: Float) {
        binding.raiz.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
        val travado = viewModel.estado.value?.foco?.modo == ModoFoco.TRAVADO
        if (travado) {
            binding.anelFoco.esconder()
            viewModel.enviar(ComandoWebcam.FocoAuto)
        } else {
            binding.anelFoco.mostrar(x, y, travar = true)
            viewModel.enviar(ComandoWebcam.FocoTravar(true))
        }
    }

    /** Foco pedido pelo PC: anima o anel no ponto correspondente da tela do celular. */
    private fun mostrarFocoDoPc(ponto: com.celcampro.dominio.PontoFoco) {
        val e = viewModel.estado.value ?: return
        val perfil = e.perfilAtivo ?: return
        val area = areaImagem ?: return
        val (vx, vy) = GeometriaPreview.protocoloParaView(
            ponto.x,
            ponto.y,
            area,
            perfil.orientacaoSensor,
            e.orientacao.rotacaoGraus,
            e.espelho,
            perfil.posicao == PosicaoCamera.FRONTAL,
            viewModel.quadranteFisico.value,
        )
        binding.anelFoco.mostrar(vx.toFloat(), vy.toFloat(), travar = false)
    }

    // ================================================================ atalhos e orientação

    private fun configurarAtalhos() = with(binding) {
        atalhoInverter.setOnClickListener { viewModel.enviar(ComandoWebcam.InverterCamera) }
        atalhoEspelhar.setOnClickListener { viewModel.enviar(ComandoWebcam.AlternarEspelho(EixoEspelho.HORIZONTAL)) }
        atalhoGrade.setOnClickListener {
            viewModel.enviar(ComandoWebcam.AlternarGrid())
            val modo = when (viewModel.estado.value?.grid) {
                ModoGrid.TERCOS -> R.string.grade_rotulo_tercos
                ModoGrid.MIRA_TERCOS -> R.string.grade_rotulo_mira_tercos
                else -> R.string.grade_rotulo_desligada
            }
            atalhoGrade.contentDescription = getString(modo)
        }
        atalhoLuz.setOnClickListener {
            val e = viewModel.estado.value ?: return@setOnClickListener
            if (e.perfilAtivo?.posicao == PosicaoCamera.FRONTAL) {
                viewModel.enviar(ComandoWebcam.ConfigRingLight(ligado = !e.ringLight.ligado))
            } else {
                viewModel.enviar(ComandoWebcam.ConfigFlash(ligado = !e.flash.ligado))
            }
        }
        atalhoDim.setOnClickListener {
            val ligado = viewModel.estado.value?.dim?.ligado ?: return@setOnClickListener
            viewModel.enviar(ComandoWebcam.ConfigDim(ligado = !ligado))
        }
        atalhoControles.setOnClickListener {
            if (supportFragmentManager.findFragmentByTag(TAG_CONTROLES) == null) {
                ControlesBottomSheet().show(supportFragmentManager, TAG_CONTROLES)
            }
        }
    }

    /** Gira só os ícones para ficarem em pé com o aparelho deitado (a tela segue em retrato). */
    private fun girarControles(quadrante: Int) {
        val graus = when (quadrante) {
            90 -> -90f
            180 -> 180f
            270 -> 90f
            else -> 0f
        }
        with(binding) {
            listOf(atalhoInverter, atalhoEspelhar, atalhoGrade, atalhoLuz, atalhoDim, atalhoControles)
                .forEach { it.animate().rotation(graus).setDuration(DURACAO_GIRO_MS).start() }
        }
    }

    // ================================================================ janelas

    private fun aplicarInsets() {
        val topo = binding.barraSuperior.paddingTop
        val base = binding.barraAtalhos.paddingBottom
        val esquerdaBarra = binding.barraSuperior.paddingLeft
        val direitaBarra = binding.barraSuperior.paddingRight
        val esquerdaAtalhos = binding.barraAtalhos.paddingLeft
        val direitaAtalhos = binding.barraAtalhos.paddingRight
        ViewCompat.setOnApplyWindowInsetsListener(binding.raiz) { _, insets ->
            val barras = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            binding.barraSuperior.updatePadding(
                left = esquerdaBarra + barras.left,
                top = topo + barras.top,
                right = direitaBarra + barras.right,
            )
            binding.barraAtalhos.updatePadding(
                left = esquerdaAtalhos + barras.left,
                right = direitaAtalhos + barras.right,
                bottom = base + barras.bottom,
            )
            insets
        }
    }

    private companion object {
        const val TAG_CONTROLES = "controles"
        const val DURACAO_GIRO_MS = 200L

        /** Android 17 (API 37): permissão de execução para acessar a rede local. */
        const val API_REDE_LOCAL = 37
        const val PERMISSAO_REDE_LOCAL = "android.permission.ACCESS_LOCAL_NETWORK"
    }
}
