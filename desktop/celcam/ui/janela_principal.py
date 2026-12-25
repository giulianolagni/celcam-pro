"""Janela principal do CelCam Pro (Desktop).

Orquestra: conexão (USB/ADB, Wi-Fi mDNS, IP manual), loop de vídeo
(``DecodificadorVideo ->ProcessadorFrame -> WebcamVirtual`` + preview), controles,
atalhos (``C`` inverter, ``M`` espelhar, ``G`` grid, ``D`` dim; globais no Windows com
Ctrl+Alt+``C``/``M``/``P``/``U``), banner da webcam virtual e barra de telemetria.
"""

from __future__ import annotations

import functools
import logging
import math
import sys
import threading
import time

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QBrush, QCloseEvent, QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from .. import i18n
from ..atualizacao import atualizador as upd
from ..i18n import t
from .. import inicializacao
from ..audio.controlador import ControladorAudio
from ..perfil import RepositorioPerfis
from ..rede import protocolo as proto
from ..rede.abr import ControladorABR, alvo_de_estado
from ..rede.api_local import AcaoIndisponivel, ServidorApiLocal
from ..rede.cliente import CONECTADO, DESCONECTADO, ClienteCelCam
from ..rede.descoberta import DispositivoWifi, EnderecoInvalido, interpretar_endereco_manual
from ..rede.metricas import DiagnosticoRede, linhas_hud, rotulo_decoder
from ..rede.ponte_adb import EstadoAdb
from ..video.cor import ConfigCor
from ..video.efeitos import ConfigEfeitosVisuais, EfeitosVisuais
from ..video.gravador import Gravador, salvar_snapshot
from ..video.multicam import ID_PRINCIPAL, MODOS, POSICOES_PIP, GerenciadorMulticam
from ..video.overlays import ConfigOverlays
from ..video.pipeline import PipelineVideo
from ..video.processador import ALTURA_PADRAO, LARGURA_PADRAO, ProcessadorFrame
from ..video.saida_mjpeg import FPS_PADRAO
from ..video import ativacao_webcam
from ..video.webcam_virtual import EstadoWebcam, StatusWebcam, WebcamVirtual
from . import tema
from .atalhos_globais import AtalhosGlobais
from .painel_atualizacao import PainelAtualizacao
from .painel_controles import PainelCaptura, PainelConexao, PainelControles, rotulo_numero
from .painel_multicam import PainelMulticam
from .ponte_qt import AdaptadorCliente, AdaptadorSecundario, PonteServicos
from .preview_widget import PreviewWidget
from .render_overlay import renderizar_lower_third_qt

log = logging.getLogger(__name__)

_LARGURA_PAINEL = 360
_FPS_WEBCAM_PADRAO = 30


def formatar_telemetria(
    fps_real: float | None,
    latencia_ms: float | None,
    bitrate_kbps: float | None,
    estado: dict | None,
) -> dict[str, str]:
    """Textos da barra de telemetria (função pura, testável)."""
    disp = (estado or {}).get("dispositivo") or {}
    conexao = {"usb": "USB", "wifi": "Wi-Fi"}.get(disp.get("conexao", ""), "—")
    bateria = "—"
    if disp.get("bateria_pct") is not None:
        bateria = f"{disp['bateria_pct']}%" + (" (carregando)" if disp.get("carregando") else "")
    temperatura = f"{disp['temperatura_c']:.1f} °C" if disp.get("temperatura_c") is not None else "—"
    video = (estado or {}).get("video") or {}
    resolucao = f"{video['largura']}x{video['altura']}" if video.get("largura") else "—"
    return {
        "fps": t("FPS {valor}", valor=f"{fps_real:5.1f}") if fps_real else "FPS   —",
        "latencia": t("Latência {valor} ms", valor=f"{latencia_ms:4.0f}") if latencia_ms is not None else t("Latência   —"),
        "bitrate": t("Bitrate {valor} Mbps", valor=f"{bitrate_kbps / 1000:4.1f}") if bitrate_kbps else t("Bitrate   —"),
        "conexao": conexao,
        "bateria": t("Bateria {valor}", valor=bateria),
        "temperatura": t("Temp {valor}", valor=temperatura),
        "resolucao": resolucao,
    }


def formatar_alerta_termico(estado: dict | None) -> tuple[str, str]:
    """Texto e nível do banner térmico; ``("", "ok")`` quando o alerta é ``normal`` (função pura)."""
    alerta = proto.ler_alerta_termico(estado)
    if alerta == "normal":
        return "", "ok"
    disp = (estado or {}).get("dispositivo") or {}
    temp = disp.get("temperatura_c")
    graus = f" ({temp:.1f} °C)" if isinstance(temp, (int, float)) else ""
    if alerta == "quente":
        return t("Celular aquecido{graus}. Se possível, reduza a carga ou melhore a ventilação.", graus=graus), "aviso"
    if proto.ler_protecao_termica(estado):
        return t("Superaquecimento{graus}: proteção térmica ativa, FPS e resolução reduzidos até esfriar.", graus=graus), "critico"
    return t("Superaquecimento{graus} com a proteção térmica desligada. Ative-a no card Vídeo.", graus=graus), "critico"


def criar_icone_app() -> QIcon:
    """Ícone do app desenhado em código (lente em fundo escuro), sem depender de arquivos externos."""
    lado = 64
    pixmap = QPixmap(lado, lado)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#1c1f24")))
    p.drawEllipse(2, 2, lado - 4, lado - 4)
    p.setPen(QPen(QColor("#e6e8eb"), 5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(14, 14, lado - 28, lado - 28)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#3b82f6")))
    p.drawEllipse(26, 26, 12, 12)
    p.end()
    return QIcon(pixmap)


class JanelaPrincipal(QMainWindow):
    _webcam_atualizada = Signal(object)  # StatusWebcam (emitido por thread auxiliar)
    _ativacao_concluida = Signal(object)  # ResultadoAtivacao (emitido por thread auxiliar)
    _atualizacao_evento = Signal(object)  # EventoAtualizacao (emitido pela thread do atualizador)
    _foto_concluida = Signal(str, str)  # mensagem de resultado e dica (emitidas pela thread da foto)
    _ia_status_atualizado = Signal(str, bool)  # status e botão de download (thread dos modelos de IA)
    _fallback_h264_solicitado = Signal(str)  # motivo (emitido pela thread do vídeo)
    _api_solicitada = Signal(str, object)  # ação e payload (emitido pela thread da API local)

    def __init__(
        self,
        largura_saida: int = LARGURA_PADRAO,
        altura_saida: int = ALTURA_PADRAO,
        usar_webcam: bool = True,
        iniciar_servicos: bool = True,
        verificar_atualizacao: bool = False,
        atualizador: upd.Atualizador | None = None,
        perfis: RepositorioPerfis | None = None,
        parent: QWidget | None = None,
        porta_api: int | None = None,
        token_api: str = "",
        fps_mjpeg: float = FPS_PADRAO,
    ) -> None:
        """``porta_api``: porta da API local/stream MJPEG; ``None`` (padrão) não abre o servidor."""
        super().__init__(parent)
        self.setWindowTitle("CelCam Pro")
        self.resize(1280, 760)
        self.largura_saida = largura_saida
        self.altura_saida = altura_saida
        self._estado: dict = {}
        self._adaptador: AdaptadorCliente | None = None
        self._adb: EstadoAdb | None = None
        self._usb_pendente = False
        self._conexao_texto = DESCONECTADO
        self._fps_webcam = _FPS_WEBCAM_PADRAO
        self.perfis = perfis or RepositorioPerfis()
        self.abr = ControladorABR()
        self.diagnostico = DiagnosticoRede()
        self.audio = ControladorAudio()
        self.gravador = Gravador()
        self.efeitos = EfeitosVisuais()
        self._geracao_ia = 0  # descarta o status de uma preparação de modelos já superada
        self._abr_ativo = False
        self._porta_audio = proto.PORTA_AUDIO
        self._perfil_reaplicado = False  # só captura/salva depois de reaplicar o perfil da sessão
        self._pausado = False  # modo privacidade "Volto já" (vale para todas as conexões)
        self._acao_pausar: QAction | None = None  # criada na bandeja, se ela existir
        self._focus_peaking = False  # só preview; a preferência é salva por aparelho
        self.multicam = GerenciadorMulticam()
        self.multicam.adicionar(ID_PRINCIPAL)
        self._secundarias: dict[str, AdaptadorSecundario] = {}
        self._cenas: list[str] = []  # cópia para a thread da API não ler o arquivo de perfis
        self._cena_ativa = ""  # última cena aplicada ou salva
        self.api: ServidorApiLocal | None = None

        self.processador = ProcessadorFrame(largura_saida, altura_saida)
        self.webcam: WebcamVirtual | None = WebcamVirtual() if usar_webcam else None
        self._status_webcam = StatusWebcam()
        self._ativando_webcam = False
        self._mensagem_ativacao = ""
        self._pode_ativar_webcam = usar_webcam and ativacao_webcam.ativacao_disponivel()
        self.atualizador = atualizador or upd.Atualizador(__version__, self._atualizacao_evento.emit)

        self._encerrando = False
        self.bandeja: QSystemTrayIcon | None = None
        self.setWindowIcon(criar_icone_app())
        self._montar_ui()
        self._montar_atalhos()
        self._montar_bandeja()
        self._montar_opcoes()

        self._servicos: PonteServicos | None = None
        if iniciar_servicos:
            self._servicos = PonteServicos(self)
            self._servicos.adb_mudou.connect(self._ao_adb)
            self._servicos.wifi_encontrado.connect(self.painel_conexao.adicionar_wifi)
            self._servicos.wifi_removido.connect(self.painel_conexao.remover_wifi)
            self._servicos.iniciar()

        self._webcam_atualizada.connect(self._definir_status_webcam)
        self._ativacao_concluida.connect(self._ao_ativacao_concluida)
        self._atualizacao_evento.connect(self._ao_atualizacao_evento)
        self._fallback_h264_solicitado.connect(self._ao_fallback_h264)
        self._iniciar_webcam(self._fps_webcam)
        if verificar_atualizacao:
            # depois de abrir a janela: não disputa CPU/rede com a inicialização da câmera
            QTimer.singleShot(1500, lambda: self.atualizador.verificar(manual=False))
        self._timer_telemetria = QTimer(self)
        self._timer_telemetria.setInterval(1000)
        self._timer_telemetria.timeout.connect(self._atualizar_telemetria)
        self._timer_telemetria.start()
        self._timer_audio = QTimer(self)
        self._timer_audio.setInterval(33)  # medidor VU a ~30 Hz
        self._timer_audio.timeout.connect(self._atualizar_nivel_audio)
        self._timer_audio.start()
        self._timer_gravacao = QTimer(self)
        self._timer_gravacao.setInterval(500)
        self._timer_gravacao.timeout.connect(self._atualizar_gravacao)
        self._atualizar_telemetria()
        if porta_api is not None:
            self._iniciar_api(porta_api, token_api, fps_mjpeg)

    # ------------------------------------------------------------ construção
    def _montar_ui(self) -> None:
        central = QWidget()
        raiz = QHBoxLayout(central)
        raiz.setContentsMargins(tema.ESPACO_G, tema.ESPACO_G, tema.ESPACO_G, tema.ESPACO_M)
        raiz.setSpacing(tema.ESPACO_G)

        esquerda = QVBoxLayout()
        esquerda.setSpacing(tema.ESPACO_M + tema.ESPACO_P)
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        lay_banner = QHBoxLayout(self.banner)
        lay_banner.setContentsMargins(tema.ESPACO_G, tema.ESPACO_M, tema.ESPACO_G, tema.ESPACO_M)
        self.lbl_banner = QLabel(t("Webcam virtual: iniciando…"))
        self.lbl_banner.setWordWrap(True)
        lay_banner.addWidget(self.lbl_banner, 1)
        self.btn_ativar_webcam = QPushButton(t("Ativar Webcam Virtual"))
        self.btn_ativar_webcam.setToolTip(t("Registra o driver de webcam virtual (pede permissão de administrador uma vez)."))
        self.btn_ativar_webcam.clicked.connect(self.ativar_webcam_virtual)
        self.btn_ativar_webcam.hide()
        lay_banner.addWidget(self.btn_ativar_webcam)
        esquerda.addWidget(self.banner)
        self.banner_termico = QFrame()
        self.banner_termico.setObjectName("banner")
        lay_termico = QHBoxLayout(self.banner_termico)
        lay_termico.setContentsMargins(tema.ESPACO_G, tema.ESPACO_M, tema.ESPACO_G, tema.ESPACO_M)
        self.lbl_banner_termico = QLabel("")
        self.lbl_banner_termico.setWordWrap(True)
        lay_termico.addWidget(self.lbl_banner_termico, 1)
        self.banner_termico.hide()
        esquerda.addWidget(self.banner_termico)
        self.btn_pausar = QPushButton(t("Pausar vídeo"))
        self.btn_pausar.setCheckable(True)
        self.btn_pausar.setToolTip(t("Modo privacidade: mostra \"Câmera pausada\" na webcam virtual e no preview."))
        self.btn_pausar.toggled.connect(self.definir_pausado)
        esquerda.addWidget(self.btn_pausar, 0, Qt.AlignmentFlag.AlignLeft)
        self.preview = PreviewWidget()
        esquerda.addWidget(self.preview, 1)
        raiz.addLayout(esquerda, 1)

        self.painel_conexao = PainelConexao()
        self.painel_controles = PainelControles()
        self.painel_captura = PainelCaptura()
        self.painel_multicam = PainelMulticam()
        lateral = QWidget()
        lay_lat = QVBoxLayout(lateral)
        lay_lat.setContentsMargins(0, 0, tema.ESPACO_M, 0)
        lay_lat.setSpacing(tema.ESPACO_M + tema.ESPACO_P)
        lay_lat.addWidget(self.painel_conexao)
        lay_lat.addWidget(self.painel_captura)
        lay_lat.addWidget(self.painel_multicam)
        lay_lat.addWidget(self.painel_controles)
        self.painel_atualizacao = PainelAtualizacao(__version__)
        self.painel_atualizacao.verificar.connect(lambda: self.atualizador.verificar(manual=True))
        lay_lat.addWidget(self.painel_atualizacao)
        lay_lat.addStretch(1)
        rolagem = QScrollArea()
        rolagem.setWidget(lateral)
        rolagem.setWidgetResizable(True)
        rolagem.setFixedWidth(_LARGURA_PAINEL)
        rolagem.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        raiz.addWidget(rolagem)
        self.setCentralWidget(central)

        barra = self.statusBar()
        barra.setSizeGripEnabled(False)
        self._lbls: dict[str, QLabel] = {}
        for chave in ("fps", "latencia", "bitrate", "resolucao", "conexao", "bateria", "temperatura"):
            lbl = rotulo_numero("—")
            lbl.setContentsMargins(tema.ESPACO_M, 0, tema.ESPACO_M, 0)
            barra.addPermanentWidget(lbl)
            self._lbls[chave] = lbl
        # Indicador discreto do ABR: só aparece quando a qualidade foi reduzida automaticamente.
        self.lbl_abr = rotulo_numero("")
        self.lbl_abr.setContentsMargins(tema.ESPACO_M, 0, tema.ESPACO_M, 0)
        self.lbl_abr.setToolTip(t("Qualidade automática (ABR): reduzida por instabilidade da rede"))
        self.lbl_abr.hide()
        barra.addPermanentWidget(self.lbl_abr)

        self.painel_conexao.conectar_usb.connect(self._conectar_usb)
        self.painel_conexao.conectar_wifi.connect(self._conectar_wifi)
        self.painel_conexao.desconectar.connect(self.desconectar)
        self.painel_captura.gravacao_alterada.connect(self.definir_gravacao)
        self.painel_captura.foto_solicitada.connect(self.tirar_foto)
        self._foto_concluida.connect(self.painel_captura.definir_status)
        self.painel_controles.comando.connect(self._ao_comando_usuario)
        self.painel_controles.abr_alterado.connect(self._ao_abr_alterado)
        self.painel_controles.audio_dispositivo_alterado.connect(self._ao_audio_dispositivo)
        self.painel_controles.audio_ganho_alterado.connect(self._ao_audio_ganho)
        self.painel_controles.audio_noise_gate_alterado.connect(self._ao_audio_noise_gate)
        self.painel_controles.audio_atraso_alterado.connect(self._ao_audio_atraso)
        self.painel_controles.focus_peaking_alterado.connect(self._ao_focus_peaking)
        self.painel_controles.efeitos_ia_alterados.connect(self._ao_efeitos_ia)
        self.painel_controles.baixar_modelos_ia.connect(lambda: self._preparar_modelos_ia(forcar=True))
        self._ia_status_atualizado.connect(self.painel_controles.definir_status_ia)
        self.painel_controles.cor_alterada.connect(self._ao_cor)
        self.painel_controles.overlays_alterados.connect(self._ao_overlays)
        self._atualizar_saidas_audio()
        self.painel_controles.restaurar_padrao.connect(self.restaurar_padrao)
        self.painel_controles.aplicar_cena.connect(self.aplicar_cena)
        self.painel_controles.salvar_cena.connect(self._pedir_nome_cena)
        self.painel_controles.excluir_cena.connect(self.excluir_cena)
        self._atualizar_cenas()
        self.preview.foco_solicitado.connect(self._ao_foco_solicitado)
        self.painel_multicam.adicionar.connect(self.adicionar_camera)
        self.painel_multicam.remover.connect(lambda: self.remover_camera())
        self.painel_multicam.camera_escolhida.connect(self.selecionar_camera)
        self.painel_multicam.modo_escolhido.connect(lambda modo: self.configurar_multicam(modo=modo))
        self.painel_multicam.pip_alterado.connect(
            lambda posicao, pct, borda: self.configurar_multicam(posicao=posicao, escala=pct / 100, borda=borda)
        )
        self._atualizar_painel_multicam()
        self.preview.foco_auto_solicitado.connect(self.painel_controles.voltar_af_continuo)
        self._definir_banner(StatusWebcam())

    def _montar_atalhos(self) -> None:
        p = self.painel_controles
        for tecla, acao in (
            ("C", p.inverter_camera),
            ("M", lambda: p.alternar_espelho("horizontal")),
            ("G", p.alternar_grid),
            ("D", p.alternar_dim),
        ):
            atalho = QShortcut(QKeySequence(tecla), self)
            atalho.setContext(Qt.ShortcutContext.WindowShortcut)
            atalho.activated.connect(acao)
        self.atalhos_globais = AtalhosGlobais(
            {
                "inverter_camera": p.inverter_camera,
                "espelho": lambda: p.alternar_espelho("horizontal"),
                "pausar": lambda: self.definir_pausado(not self._pausado),
                "mudo": self.alternar_mudo,
            }
        )
        QApplication.instance().aboutToQuit.connect(self._liberar_atalhos_globais)

    def alternar_mudo(self) -> None:
        """Mesmo comando do botão de mudo do card Áudio (sem canal de áudio: não faz nada)."""
        audio = proto.ler_audio(self._estado)
        if audio.suportado:
            self._ao_comando_usuario(proto.cmd_config_audio(mudo=not audio.mudo))

    def _ao_atalhos_globais(self, ativo: bool) -> None:
        self.perfis.definir_atalhos_globais(ativo)
        self._aplicar_atalhos_globais(ativo)

    def _aplicar_atalhos_globais(self, ativo: bool) -> None:
        if not ativo:
            self.atalhos_globais.desativar()
            return
        falhas = self.atalhos_globais.ativar()
        if falhas:
            self.statusBar().showMessage(t("Atalhos globais indisponíveis: {lista}", lista=", ".join(falhas)), 8000)

    def _liberar_atalhos_globais(self) -> None:
        self.atalhos_globais.desativar()

    # ---------------------------------------------------------- opções/início
    def _montar_opcoes(self) -> None:
        """Menu "Opções": conexão automática ao abrir e iniciar com o Windows (checkáveis)."""
        menu = self.menuBar().addMenu(t("Opções"))
        self._acao_conectar_auto = QAction(t("Conectar automaticamente ao abrir"), menu, checkable=True)
        self._acao_conectar_auto.setChecked(self.perfis.conectar_automaticamente())
        self._acao_conectar_auto.toggled.connect(self._ao_conectar_automaticamente)
        self._acao_iniciar_windows = QAction(t("Iniciar com o Windows"), menu, checkable=True)
        self._acao_iniciar_windows.setChecked(inicializacao.iniciar_com_windows_ativo())
        self._acao_iniciar_windows.setEnabled(sys.platform.startswith("win"))
        self._acao_iniciar_windows.toggled.connect(self._ao_iniciar_com_windows)
        menu.addAction(self._acao_conectar_auto)
        menu.addAction(self._acao_iniciar_windows)
        self._acao_atalhos = QAction(t("Atalhos globais (Ctrl+Alt+C, M, P, U)"), menu, checkable=True)
        self._acao_atalhos.setChecked(self.perfis.atalhos_globais())
        self._acao_atalhos.setEnabled(self.atalhos_globais.disponivel)
        self._acao_atalhos.toggled.connect(self._ao_atalhos_globais)
        menu.addAction(self._acao_atalhos)
        self._aplicar_atalhos_globais(self._acao_atalhos.isChecked())
        self._acao_hud = QAction(t("Mostrar estatísticas sobre o preview"), menu, checkable=True)
        self._acao_hud.setChecked(self.perfis.mostrar_hud())
        self._acao_hud.toggled.connect(self._ao_mostrar_hud)
        menu.addAction(self._acao_hud)
        self._acao_gpu = QAction(t("Decodificação por GPU"), menu, checkable=True)
        self._acao_gpu.setChecked(self.perfis.decodificacao_gpu())
        self._acao_gpu.toggled.connect(self._ao_decodificacao_gpu)
        menu.addAction(self._acao_gpu)
        menu_idioma = menu.addMenu(t("Idioma"))
        grupo = QActionGroup(menu_idioma)
        grupo.setExclusive(True)
        preferido = self.perfis.idioma()
        for codigo, rotulo in (
            ("auto", t("Automático")),
            ("pt_BR", t("Português (Brasil)")),
            ("en", t("English")),
            ("es", t("Español")),
        ):
            acao = QAction(rotulo, menu_idioma, checkable=True)
            acao.setChecked(codigo == preferido)
            acao.triggered.connect(lambda _marcado=False, c=codigo: self._ao_escolher_idioma(c))
            grupo.addAction(acao)
            menu_idioma.addAction(acao)

    def _ao_escolher_idioma(self, codigo: str) -> None:
        self.perfis.definir_idioma(codigo)
        i18n.aplicar_idioma_inicial(codigo)
        self.statusBar().showMessage(
            t("Idioma alterado. Reinicie o aplicativo para aplicar em toda a interface."), 8000
        )

    def _ao_decodificacao_gpu(self, ativo: bool) -> None:
        self.perfis.definir_decodificacao_gpu(ativo)
        if self._adaptador is not None:
            self._adaptador.pipeline.decodificador.definir_usar_gpu(ativo)
        for extra in self._secundarias.values():
            extra.pipeline.decodificador.definir_usar_gpu(ativo)

    def _ao_mostrar_hud(self, ativo: bool) -> None:
        self.perfis.definir_mostrar_hud(ativo)
        self._atualizar_hud()

    def _atualizar_hud(self) -> None:
        if not (self._acao_hud.isChecked() and self._adaptador and self._conexao_texto == CONECTADO):
            self.preview.definir_hud(None)
            return
        pipe, cliente = self._adaptador.pipeline, self._adaptador.cliente
        self.preview.definir_hud(
            linhas_hud(
                pipe.fps_real,
                pipe.bitrate_real_kbps,
                cliente.latencia_ms,
                pipe.quadros_descartados,
                decoder=rotulo_decoder(pipe.codec_ativo, pipe.aceleracao_hw),
            )
        )

    def _ao_conectar_automaticamente(self, ativo: bool) -> None:
        self.perfis.definir_conectar_automaticamente(ativo)

    def _ao_iniciar_com_windows(self, ativo: bool) -> None:
        efetivo = inicializacao.definir_iniciar_com_windows(ativo)
        if efetivo != ativo:  # falha no registro: volta a opção sem disparar o sinal de novo
            self._acao_iniciar_windows.blockSignals(True)
            self._acao_iniciar_windows.setChecked(efetivo)
            self._acao_iniciar_windows.blockSignals(False)

    def iniciar_minimizado(self) -> None:
        """Abertura com ``--minimizado``: sem janela na frente; com bandeja, fica só no ícone."""
        if self.bandeja is None:  # sem bandeja não há como restaurar escondido: fica na barra de tarefas
            self.showMinimized()
            return
        self.hide()

    def reconectar_automatico(self) -> None:
        """Reconecta ao último IP/host salvo, se a opção "Conectar automaticamente ao abrir" estiver ligada."""
        if not self.perfis.conectar_automaticamente():
            return
        destino = self.perfis.ultimo_destino()
        if destino is None:
            return
        host, porta = destino
        if host == "127.0.0.1":  # última conexão foi por USB (adb forward)
            self._conectar_usb()
            return
        self._conectar(host, porta, proto.PORTA_VIDEO)

    # --------------------------------------------------------------- bandeja
    def _montar_bandeja(self) -> None:
        """Ícone na bandeja do sistema (se disponível): minimizar esconde a janela, o X encerra o app."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        bandeja = QSystemTrayIcon(self.windowIcon(), self)
        bandeja.setToolTip(t("CelCam Pro"))
        menu = QMenu(self)
        self._acao_abrir = QAction(t("Abrir CelCam Pro"), menu)
        self._acao_abrir.triggered.connect(self.restaurar_da_bandeja)
        self._acao_pausar = QAction(t("Pausar vídeo"), menu, checkable=True)
        self._acao_pausar.setChecked(self._pausado)
        self._acao_pausar.toggled.connect(self.definir_pausado)
        self._acao_sair = QAction(t("Sair"), menu)
        self._acao_sair.triggered.connect(self.sair)
        menu.addAction(self._acao_abrir)
        menu.addAction(self._acao_pausar)
        menu.addSeparator()
        menu.addAction(self._acao_sair)
        bandeja.setContextMenu(menu)
        self._menu_bandeja = menu
        bandeja.activated.connect(self._ao_bandeja_ativada)
        bandeja.show()
        self.bandeja = bandeja

    def _ao_bandeja_ativada(self, motivo: QSystemTrayIcon.ActivationReason) -> None:
        if motivo in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restaurar_da_bandeja()

    def definir_pausado(self, ativo: bool) -> None:
        """Modo privacidade: botão do preview e ação da bandeja sempre refletem o mesmo estado."""
        self._pausado = ativo
        for controle in (self.btn_pausar, self._acao_pausar):
            if controle is not None and controle.isChecked() != ativo:
                controle.blockSignals(True)
                controle.setChecked(ativo)
                controle.blockSignals(False)
        if self._adaptador is not None:
            self._adaptador.pipeline.definir_pausado(ativo)

    def restaurar_da_bandeja(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _ocultar_na_bandeja(self) -> None:
        if self.bandeja is not None and self.isMinimized():
            self.hide()

    def changeEvent(self, evento: QEvent) -> None:  # noqa: N802
        super().changeEvent(evento)
        if (
            evento.type() == QEvent.Type.WindowStateChange
            and self.bandeja is not None
            and not self._encerrando
            and self.isMinimized()
        ):
            # adiar o hide() evita problemas de repintura/foco no Windows durante a troca de estado
            QTimer.singleShot(0, self._ocultar_na_bandeja)

    def sair(self) -> None:
        """Encerramento limpo (menu da bandeja): fecha a janela e sai do app."""
        self.close()
        QApplication.quit()

    # --------------------------------------------------------------- captura
    def definir_gravacao(self, ativo: bool) -> None:
        if not ativo:
            self._parar_gravacao()
            return
        try:
            caminho = self.gravador.iniciar()
        except OSError as e:
            log.exception("Falha ao iniciar a gravação")
            self.painel_captura.definir_gravando(False)
            self.painel_captura.definir_status(t("Não foi possível gravar: {erro}", erro=e))
            return
        pipeline = self._adaptador.pipeline if self._adaptador else None
        if pipeline is not None and pipeline.ultimo_quadro is not None:
            self.gravador.adicionar(pipeline.ultimo_quadro)  # começa mesmo com a imagem parada (pausa)
        self.painel_captura.definir_gravando(True)
        self.painel_captura.definir_tempo(0)
        self.painel_captura.definir_status(t("Gravando em {nome}", nome=caminho.name), str(caminho))
        self._timer_gravacao.start()

    def _parar_gravacao(self) -> None:
        if not self.gravador.gravando:
            return
        self._timer_gravacao.stop()
        caminho = self.gravador.parar()
        self.painel_captura.definir_gravando(False)
        self.painel_captura.definir_disponivel(self._adaptador is not None and self._conexao_texto == CONECTADO)
        if self.gravador.erro:
            self.painel_captura.definir_status(t("Falha na gravação: {erro}", erro=self.gravador.erro))
        elif caminho is None:
            self.painel_captura.definir_status(t("Gravação sem nenhum frame; nada foi salvo."))
        else:
            self.painel_captura.definir_status(t("Vídeo salvo em {nome}", nome=caminho.name), str(caminho))

    def _atualizar_gravacao(self) -> None:
        if self.gravador.erro:
            self._parar_gravacao()
            return
        self.painel_captura.definir_tempo(self.gravador.tempo_decorrido)

    def tirar_foto(self) -> None:
        pipeline = self._adaptador.pipeline if self._adaptador else None
        imagem = pipeline.ultimo_quadro if pipeline else None
        if imagem is None:
            self.painel_captura.definir_status(t("Ainda não há imagem para fotografar."))
            return

        def _tarefa() -> None:
            dica = ""
            try:
                caminho = salvar_snapshot(imagem)
                mensagem = t("Foto salva: {nome}", nome=caminho.name)
                dica = str(caminho)
            except Exception as e:  # noqa: BLE001 - foto nunca derruba a UI
                log.exception("Falha ao salvar a foto")
                mensagem = t("Falha ao salvar a foto: {erro}", erro=e)
            self._foto_concluida.emit(mensagem, dica)

        threading.Thread(target=_tarefa, name="celcam-foto").start()

    # ---------------------------------------------------------------- envio
    def enviar_comando(self, comando: dict) -> bool:
        if self._adaptador is None:
            return False
        return self._adaptador.enviar(comando)

    # -------------------------------------------------------------- conexão
    def _ao_adb(self, estado: EstadoAdb) -> None:
        self._adb = estado
        self.painel_conexao.atualizar_adb(estado)
        if self._usb_pendente and estado.encaminhado:
            self._usb_pendente = False
            self._conectar("127.0.0.1", proto.PORTA_CONTROLE, proto.PORTA_VIDEO)

    def _conectar_usb(self) -> None:
        if self._servicos is None or (self._adb is not None and self._adb.encaminhado):
            self._conectar("127.0.0.1", proto.PORTA_CONTROLE, proto.PORTA_VIDEO)
            return
        self._usb_pendente = True  # conecta assim que o ADB encaminhar as portas
        self._servicos.adb.atualizar_agora()
        self.painel_conexao.lbl_usb.setText(t("Procurando o celular por USB…"))

    def _conectar_wifi(self, dispositivo: DispositivoWifi) -> None:
        self._usb_pendente = False
        pin = self.painel_conexao.pin() or self.perfis.pin_host(dispositivo.host)
        self._conectar(dispositivo.host, dispositivo.porta_controle, dispositivo.porta_video, pin=pin)

    def _conectar(
        self, host: str, porta_controle: int, porta_video: int, porta_audio: int = proto.PORTA_AUDIO, pin: str = ""
    ) -> None:
        self._encerrar_adaptador()
        for id_fonte, extra in list(self._secundarias.items()):  # virou a principal: não fica em dobro
            if (extra.cliente.host, extra.cliente.porta_controle) == (host, porta_controle):
                self.remover_camera(id_fonte)
        cliente = ClienteCelCam(host, porta_controle, porta_video, pin=pin or self.perfis.pin_host(host))
        pipeline = PipelineVideo(
            self.processador,
            self.webcam,
            largura_saida=self.largura_saida,
            altura_saida=self.altura_saida,
            usar_gpu=self.perfis.decodificacao_gpu(),
            efeitos=self.efeitos,
            ao_fallback_h264=self._fallback_h264_solicitado.emit,
        )
        self.efeitos.reiniciar()  # máscara e enquadramento não passam de uma conexão para outra
        pipeline.multicam = self.multicam
        pipeline.definir_pausado(self._pausado)  # a pausa persiste entre conexões
        pipeline.gravador = self.gravador
        adaptador = AdaptadorCliente(cliente, pipeline, self)
        adaptador.definir_focus_peaking(self._focus_peaking)
        adaptador.conexao.connect(self._ao_conexao)
        adaptador.estado_sync.connect(self._ao_estado_sync)
        adaptador.evento_foco.connect(self._ao_evento_foco)
        adaptador.erro.connect(self._ao_erro)
        adaptador.autenticacao.connect(self._ao_autenticacao)
        adaptador.video.connect(self._ao_video)
        adaptador.frame_disponivel.connect(self._mostrar_frame)
        self._adaptador = adaptador
        self._porta_audio = porta_audio
        self._perfil_reaplicado = False
        self.abr.reiniciar()
        self.diagnostico.reiniciar()
        self.preview.limpar_imagem(t("Conectando…"), f"{host}:{porta_controle}")
        adaptador.conectar()

    def conectar_host(self, host: str, porta_controle: int = proto.PORTA_CONTROLE) -> None:
        """Conecta direto a ``host`` (usado por ``--conectar``)."""
        self._conectar(host, porta_controle, proto.PORTA_VIDEO)

    def desconectar(self) -> None:
        self._usb_pendente = False
        self.abr.reiniciar()
        self._remover_secundarias()  # as extras só existem junto com a principal
        self._encerrar_adaptador()
        self._cena_ativa = ""
        self._estado = {}
        self.painel_controles.setEnabled(False)
        self.painel_conexao.definir_conexao(DESCONECTADO)
        self.preview.limpar_imagem()
        self._atualizar_telemetria()

    def _encerrar_adaptador(self) -> None:
        self.audio.parar()
        if self._adaptador is not None:
            self._adaptador.blockSignals(True)  # eventos tardios do cliente antigo são ignorados
            self._adaptador.pipeline.multicam = None  # frame atrasado não volta a ocupar a cam1
            self._adaptador.encerrar()
        self._parar_gravacao()  # desconectar, reconectar e fechar o app encerram o MP4
        self._adaptador = None
        self.multicam.limpar_quadro(ID_PRINCIPAL)
        self.painel_captura.definir_disponivel(False)

    # ------------------------------------------------- eventos (thread da UI)
    def _ao_conexao(self, d: dict) -> None:
        estado = d.get("estado", DESCONECTADO)
        self._conexao_texto = estado
        self.painel_conexao.definir_conexao(estado, d.get("detalhe", ""))
        self.painel_captura.definir_disponivel(estado == CONECTADO)
        if estado == DESCONECTADO:
            self._parar_gravacao()
        if estado != CONECTADO:
            self.multicam.limpar_quadro(ID_PRINCIPAL)  # outra câmera com imagem assume
        if estado == CONECTADO and self._adaptador is not None:
            cliente = self._adaptador.cliente  # guarda o destino para a conexão automática da próxima abertura
            self.perfis.definir_ultimo_destino(cliente.host, cliente.porta_controle)
        if estado != CONECTADO:
            self.painel_controles.setEnabled(False)
            self.preview.limpar_imagem(
                t("Conectando…") if estado != DESCONECTADO else t("Sem sinal de vídeo"), d.get("detalhe", "")
            )

    def _ao_autenticacao(self, d: dict) -> None:
        """``ok``: salva o PIN usado; PIN errado/ausente: pede o PIN e reconecta."""
        adaptador = self._adaptador
        if adaptador is None:
            return
        host, pin = adaptador.cliente.host, adaptador.cliente.pin
        if d.get("estado") == "ok":
            if pin:
                self.perfis.definir_pin_host(host, pin)
            return
        if d.get("estado") == "pin_invalido":
            self.perfis.definir_pin_host(host, "")  # PIN salvo deixou de valer
        QTimer.singleShot(0, lambda: self._pedir_pin(adaptador, d.get("estado") == "pin_invalido"))

    def _pedir_pin(self, adaptador: AdaptadorCliente, incorreto: bool) -> None:
        if adaptador is not self._adaptador:
            return
        cliente = adaptador.cliente
        host, pc, pv = cliente.host, cliente.porta_controle, cliente.porta_video
        texto = (t("PIN incorreto. ") if incorreto else t("O celular exige PIN. ")) + t("Digite o PIN exibido no app:")
        pin, ok = QInputDialog.getText(self, t("PIN de pareamento"), texto)
        pin = pin.strip()
        if ok and pin:
            self._conectar(host, pc, pv, pin=pin)
        else:
            self.desconectar()

    def _ao_estado_sync(self, estado: dict) -> None:
        self._estado = estado
        self._tratar_perfil(estado)
        self._definir_banner_termico(estado)
        self.painel_controles.aplicar_estado(estado)
        self._tratar_audio(estado)
        self.abr.definir_alvo(alvo_de_estado(estado))  # ignorado enquanto degradado
        self.preview.definir_grid(estado.get("grid", "desligado"))
        self.preview.definir_enquadramento((estado.get("orientacao") or {}).get("enquadramento", "fit"))
        fps = (estado.get("video") or {}).get("fps")
        if isinstance(fps, int) and fps > 0 and fps != self._fps_webcam:
            self._fps_webcam = fps
            self._iniciar_webcam(fps)
        self._atualizar_telemetria()

    def _tratar_perfil(self, estado: dict) -> None:
        """1º sync da conexão: reaplica o perfil salvo; depois, salva as mudanças automaticamente."""
        try:
            if not self._perfil_reaplicado:
                self._perfil_reaplicado = True
                for cmd in self.perfis.comandos_reaplicacao(estado):
                    self.enviar_comando(cmd)
                self._abr_ativo = self.perfis.abr_ativo(estado)
                self.painel_controles.definir_abr(self._abr_ativo)
                self.audio.selecionar(self.perfis.dispositivo_audio(estado))
                self._aplicar_ganho_audio(self.perfis.ganho_audio(estado))
                self._aplicar_noise_gate(self.perfis.noise_gate_audio(estado))
                self._aplicar_atraso_audio(self.perfis.atraso_audio(estado))
                self._aplicar_focus_peaking(self.perfis.focus_peaking(estado))
                self._aplicar_efeitos_ia(self.perfis.efeitos_ia(estado))
                self._aplicar_cor(self.perfis.cor_video(estado))
                self._aplicar_overlays(self.perfis.overlays(estado))
                self._atualizar_saidas_audio()
            elif not (self._abr_ativo and self.abr.degradado):  # não grava a qualidade degradada pelo ABR
                self.perfis.salvar_estado(estado)
        except Exception:  # noqa: BLE001 - perfil nunca derruba a UI
            log.exception("Falha ao tratar o perfil salvo")

    # ------------------------------------------------------------------ áudio
    def _atualizar_saidas_audio(self) -> None:
        try:
            saidas = self.audio.atualizar_saidas()
            selecionada = self.audio.preferido or self.perfis.dispositivo_audio(self._estado)
            self.painel_controles.definir_saidas_audio([(d.nome, d.virtual) for d in saidas], selecionada, self.audio.dica)
        except Exception:  # noqa: BLE001 - áudio nunca derruba a UI
            log.exception("Falha ao listar saídas de áudio")

    def _ao_audio_dispositivo(self, nome: str) -> None:
        self.audio.selecionar(nome or None)
        self.perfis.definir_dispositivo_audio(self._estado, nome or None)

    def _aplicar_ganho_audio(self, pct: int) -> None:
        self.audio.ganho = pct / 100
        self.painel_controles.definir_ganho_audio(pct)

    def _ao_audio_ganho(self, pct: int) -> None:
        self.audio.ganho = pct / 100
        self.perfis.definir_ganho_audio(self._estado, pct)

    def _aplicar_noise_gate(self, ativo: bool) -> None:
        self.audio.noise_gate = ativo
        self.painel_controles.definir_noise_gate_audio(ativo)

    def _ao_audio_noise_gate(self, ativo: bool) -> None:
        self.audio.noise_gate = ativo
        self.perfis.definir_noise_gate_audio(self._estado, ativo)

    def _aplicar_atraso_audio(self, ms: int) -> None:
        self.audio.atraso_ms = ms
        self.painel_controles.definir_atraso_audio(self.audio.atraso_ms)

    def _ao_audio_atraso(self, ms: int) -> None:
        self.audio.atraso_ms = ms
        self.perfis.definir_atraso_audio(self._estado, self.audio.atraso_ms)

    def _aplicar_focus_peaking(self, ativo: bool) -> None:
        self._focus_peaking = ativo
        if self._adaptador is not None:
            self._adaptador.definir_focus_peaking(ativo)
        self.painel_controles.definir_focus_peaking(ativo)

    def _ao_focus_peaking(self, ativo: bool) -> None:
        self._aplicar_focus_peaking(ativo)
        self.perfis.definir_focus_peaking(self._estado, ativo)

    # ---------------------------------------------------------- efeitos de IA
    def _aplicar_efeitos_ia(self, dados: dict) -> None:
        """Reflete na UI e nos efeitos, sem persistir."""
        self.painel_controles.definir_efeitos_ia(dados)
        self._usar_efeitos_ia(ConfigEfeitosVisuais.de_dict(dados))

    def _ao_efeitos_ia(self, dados: dict) -> None:
        self._usar_efeitos_ia(ConfigEfeitosVisuais.de_dict(dados))
        self.perfis.definir_efeitos_ia(self._estado, dados)

    def _usar_efeitos_ia(self, config: ConfigEfeitosVisuais) -> None:
        anterior = self.efeitos.config
        self.efeitos.definir_config(config)
        # só quando muda o modelo necessário: ajustar um slider não abre outra thread
        if (anterior.precisa_segmentacao, anterior.precisa_rosto) != (config.precisa_segmentacao, config.precisa_rosto):
            self._preparar_modelos_ia()

    def _preparar_modelos_ia(self, forcar: bool = False) -> None:
        """Carrega (ou baixa, com ``forcar``) os modelos fora da thread da UI."""
        self._geracao_ia += 1
        geracao = self._geracao_ia
        self.painel_controles.definir_status_ia("")
        config = self.efeitos.config
        if not (config.precisa_segmentacao or config.precisa_rosto):
            return
        efeitos = self.efeitos

        def _emitir(texto: str, mostrar_baixar: bool = False) -> None:
            if geracao != self._geracao_ia or self._encerrando:
                return
            try:
                self._ia_status_atualizado.emit(texto, mostrar_baixar)
            except RuntimeError:  # janela destruída durante um download
                pass

        def _tarefa() -> None:
            _emitir(*efeitos.preparar_modelos(forcar_download=forcar, ao_status=_emitir))

        threading.Thread(target=_tarefa, name="celcam-modelos-ia", daemon=True).start()

    # ------------------------------------------------------- cor e overlays
    def _aplicar_cor(self, dados: dict) -> None:
        """Reflete na UI e nos efeitos, sem persistir."""
        self.painel_controles.definir_cor(dados)
        self._usar_cor(ConfigCor.de_dict(dados))

    def _ao_cor(self, dados: dict) -> None:
        self._usar_cor(ConfigCor.de_dict(dados))
        self.perfis.definir_cor_video(self._estado, dados)

    def _usar_cor(self, config: ConfigCor) -> None:
        self.efeitos.definir_cor(config)
        self.painel_controles.definir_erro_lut(self.efeitos.erro_lut)

    def _aplicar_overlays(self, dados: dict) -> None:
        self.painel_controles.definir_overlays(dados)
        self._usar_overlays(ConfigOverlays.de_dict(dados))

    def _ao_overlays(self, dados: dict) -> None:
        self._usar_overlays(ConfigOverlays.de_dict(dados))
        self.perfis.definir_overlays(self._estado, dados)

    def _usar_overlays(self, config: ConfigOverlays) -> None:
        """O lower-third é desenhado aqui (thread da UI); a thread de vídeo só compõe."""
        camada = None
        if config.texto_visivel:
            chave = (
                config.texto_titulo,
                config.texto_subtitulo,
                self.largura_saida,
                self.altura_saida,
                config.texto_cor_fundo,
                config.texto_cor_texto,
                config.texto_cor_destaque,
                config.texto_opacidade,
            )
            try:
                camada = (chave, renderizar_lower_third_qt(*chave))
            except Exception:  # noqa: BLE001 - sem a camada Qt, entra o texto bitmap
                log.exception("Falha ao desenhar o lower-third")
        self.efeitos.definir_overlays(config, camada)

    def _tratar_audio(self, estado: dict) -> None:
        """Liga/desliga o receptor de áudio (porta 5546) conforme ``audio.ativo`` do ``estado_sync``."""
        try:
            audio = proto.ler_audio(estado)
            if audio.suportado and audio.ativo:
                if not self.audio.ativo and self._adaptador is not None:
                    self.audio.iniciar(self._adaptador.cliente.host, self._porta_audio)
            else:
                self.audio.parar()
                self.painel_controles.definir_nivel_audio(0.0, t("Desligado") if audio.suportado else self._texto_sem_audio())
        except Exception:  # noqa: BLE001
            log.exception("Falha ao tratar o áudio")

    @staticmethod
    def _texto_sem_audio() -> str:
        return t("Este celular não tem canal de áudio (atualize o app).")

    def _atualizar_nivel_audio(self) -> None:
        if self.audio.ativo and proto.ler_audio(self._estado).suportado:
            mudo = proto.ler_audio(self._estado).mudo
            nivel = 0.0 if mudo else self.audio.nivel
            rms = 0.0 if mudo else self.audio.nivel_rms
            self.painel_controles.definir_nivel_audio(nivel, self.audio.status, rms)

    def _ao_comando_usuario(self, comando: dict) -> None:
        """Comando vindo dos controles: ajuste manual de vídeo vira o novo alvo do ABR."""
        if comando.get("tipo") == "config_video":
            self.abr.reiniciar()
        self.enviar_comando(comando)

    def _ao_fallback_h264(self, motivo: str) -> None:
        """O PC não decodifica o HEVC recebido: pede H.264 ao celular."""
        log.warning("Fallback para H.264: %s", motivo)
        if self.enviar_comando(proto.cmd_config_video(codec="h264")):
            self.statusBar().showMessage(t("HEVC indisponível neste PC: alternando para H.264."), 8000)

    def _ao_abr_alterado(self, ativo: bool) -> None:
        self._abr_ativo = ativo
        if not ativo:
            for cmd in self.abr.comandos_para_alvo():  # devolve a qualidade escolhida
                self.enviar_comando(cmd)
            self.abr.reiniciar()
        else:
            self.abr.definir_alvo(alvo_de_estado(self._estado))
        self.perfis.definir_abr(self._estado, ativo)
        self._atualizar_indicador_abr()

    def _atualizar_indicador_abr(self) -> None:
        texto = self.abr.descricao() if self._abr_ativo else ""
        self.lbl_abr.setText(f"ABR  {texto}" if texto else "")
        self.lbl_abr.setVisible(bool(texto))

    def _passo_abr(self, latencia_ms: float | None, fps_real: float | None, conectado: bool) -> None:
        if not (self._abr_ativo and conectado):
            self._atualizar_indicador_abr()
            return
        try:
            for cmd in self.abr.atualizar(time.monotonic(), latencia_ms, fps_real):
                self.enviar_comando(cmd)
        except Exception:  # noqa: BLE001 - ABR nunca derruba a UI
            log.exception("Falha no controlador ABR")
        self._atualizar_indicador_abr()

    def restaurar_padrao(self) -> None:
        """Apaga o perfil do aparelho e envia os comandos do padrão."""
        self._cena_ativa = ""
        if self._abr_ativo:
            self.painel_controles.definir_abr(False)
            self._ao_abr_alterado(False)
        for cmd in self.perfis.comandos_restaurar_padrao(self._estado):
            self.enviar_comando(cmd)
        self._aplicar_ganho_audio(100)
        self._aplicar_noise_gate(False)
        self._aplicar_atraso_audio(0)
        self._aplicar_focus_peaking(False)
        self._aplicar_efeitos_ia(ConfigEfeitosVisuais().para_dict())
        self._aplicar_cor(ConfigCor().para_dict())
        self._aplicar_overlays(ConfigOverlays().para_dict())

    # ------------------------------------------------------------------ cenas
    def _atualizar_cenas(self, selecionada: str = "") -> None:
        try:
            self._cenas = list(self.perfis.listar_cenas())
            self.painel_controles.definir_cenas(self._cenas, selecionada)
        except Exception:  # noqa: BLE001 - cenas nunca derrubam a UI
            log.exception("Falha ao listar as cenas")

    def _pedir_nome_cena(self, sugestao: str = "") -> None:
        nome, ok = QInputDialog.getText(self, t("Salvar cena"), t("Nome da cena:"), text=sugestao)
        if ok:
            self.salvar_cena(nome)

    def salvar_cena(self, nome: str) -> None:
        """Salva os ajustes atuais do celular como cena nomeada."""
        nome = nome.strip()
        if not nome:
            self.statusBar().showMessage(t("Informe um nome para a cena."), 5000)
            return
        if self._abr_ativo and self.abr.degradado:  # como no perfil automático: não grava a qualidade degradada
            self.statusBar().showMessage(t("Qualidade reduzida pelo ABR: salve a cena quando a rede estabilizar."), 5000)
            return
        if not self.perfis.salvar_cena(nome, self._estado):
            self.statusBar().showMessage(t("Não foi possível salvar a cena."), 5000)
            return
        self._cena_ativa = nome
        self._atualizar_cenas(nome)
        self.statusBar().showMessage(t('Cena "{nome}" salva.', nome=nome), 5000)

    def aplicar_cena(self, nome: str) -> None:
        """Envia ao celular os comandos da cena (mesmo caminho do perfil automático)."""
        if not self._estado:
            return
        try:
            for cmd in self.perfis.comandos_aplicar_cena(nome, self._estado):
                self._ao_comando_usuario(cmd)  # ajuste manual de vídeo vira o novo alvo do ABR
            self._cena_ativa = nome
        except Exception:  # noqa: BLE001 - cena nunca derruba a UI
            log.exception("Falha ao aplicar a cena")

    def excluir_cena(self, nome: str) -> None:
        self.perfis.excluir_cena(nome)
        if nome == self._cena_ativa:
            self._cena_ativa = ""
        self._atualizar_cenas()

    def _ao_foco_solicitado(self, x: float, y: float) -> None:
        if not self.multicam.saida_direta(ID_PRINCIPAL):  # o clique focaria o celular errado
            self.statusBar().showMessage(t("O foco por clique vale só para a câmera principal."), 5000)
            return
        self.enviar_comando(proto.cmd_foco_ponto(x, y))

    def _ao_evento_foco(self, d: dict) -> None:
        if not self.multicam.saida_direta(ID_PRINCIPAL):
            return
        if d.get("origem") == "celular":
            self.preview.mostrar_anel(float(d.get("x", 0.5)), float(d.get("y", 0.5)), d.get("resultado", "iniciado"))
        else:
            self.preview.definir_resultado_anel(d.get("resultado", "iniciado"))

    def _ao_erro(self, d: dict) -> None:
        self.statusBar().showMessage(t("Celular: {mensagem}", mensagem=d.get("mensagem") or d.get("codigo", "erro")), 5000)

    def _ao_video(self, d: dict) -> None:
        if not d.get("ativo"):
            self.multicam.limpar_quadro(ID_PRINCIPAL)
            self.preview.limpar_imagem(t("Sem sinal de vídeo"), d.get("detalhe", ""))

    def _mostrar_frame(self) -> None:
        if self._adaptador is None:
            return
        quadro = self._adaptador.pegar_frame()
        if quadro is not None:
            self.preview.definir_imagem(*quadro)

    # --------------------------------------------------------- webcam virtual
    def _iniciar_webcam(self, fps: int) -> None:
        """Abre/reconfigura a webcam virtual fora da thread da UI (driver pode demorar)."""
        webcam = self.webcam
        if webcam is None:
            self._definir_status_webcam(
                StatusWebcam(EstadoWebcam.INDISPONIVEL, mensagem=t("Webcam virtual desativada (--sem-webcam)."))
            )
            return

        def _tarefa() -> None:
            try:
                status = webcam.reconfigurar(self.largura_saida, self.altura_saida, fps)
            except Exception as e:  # noqa: BLE001 - fallback gracioso: nunca derruba a UI
                log.exception("Falha ao iniciar a webcam virtual")
                status = StatusWebcam(EstadoWebcam.INDISPONIVEL, mensagem=t("Webcam virtual indisponível: {erro}", erro=e))
            self._webcam_atualizada.emit(status)

        threading.Thread(target=_tarefa, name="celcam-webcam", daemon=True).start()

    def _definir_status_webcam(self, status: StatusWebcam) -> None:
        self._status_webcam = status
        self._definir_banner(status)

    def ativar_webcam_virtual(self) -> bool:
        """Registra o UnityCapture (UAC) e reabre a webcam virtual na mesma sessão, fora da thread da UI."""
        webcam = self.webcam
        if webcam is None or self._ativando_webcam:
            return False
        self._ativando_webcam = True
        self._mensagem_ativacao = ""
        self._definir_banner(self._status_webcam)

        def _reabrir() -> StatusWebcam:
            return webcam.iniciar(self.largura_saida, self.altura_saida, self._fps_webcam)

        def _tarefa() -> None:
            resultado = ativacao_webcam.ativar_webcam_virtual(_reabrir)
            self._ativacao_concluida.emit(resultado)

        threading.Thread(target=_tarefa, name="celcam-ativar-webcam", daemon=True).start()
        return True

    def _ao_ativacao_concluida(self, resultado: ativacao_webcam.ResultadoAtivacao) -> None:
        self._ativando_webcam = False
        self._mensagem_ativacao = "" if resultado.sucesso else resultado.mensagem
        if self.webcam is not None:
            self._status_webcam = self.webcam.status
        self._definir_banner(self._status_webcam)

    def _definir_banner_termico(self, estado: dict | None) -> None:
        """Mostra o aviso de temperatura quando ``alerta_termico`` não é ``normal``."""
        texto, nivel = formatar_alerta_termico(estado)
        self.banner_termico.setVisible(bool(texto))
        if not texto:
            return
        self.lbl_banner_termico.setText(texto)
        self.banner_termico.setProperty("nivel", nivel)
        self.banner_termico.style().unpolish(self.banner_termico)
        self.banner_termico.style().polish(self.banner_termico)

    def _definir_banner(self, status: StatusWebcam) -> None:
        mostrar_botao = False
        if self._ativando_webcam:
            texto = t("Ativando a webcam virtual… confirme a permissão de administrador do Windows, se solicitada.")
            nivel = "ok"
        elif status.estado == EstadoWebcam.ATIVA:
            dispositivo = status.dispositivo or t("a câmera virtual")
            texto = t('Webcam virtual ativa ({backend}). Selecione "{dispositivo}" no seu app de vídeo.', backend=status.backend, dispositivo=dispositivo)
            nivel = "ok"
        elif status.estado == EstadoWebcam.INDISPONIVEL and self._pode_ativar_webcam:
            texto = (
                self._mensagem_ativacao
                or t("A webcam virtual ainda não está ativada neste PC. Ative com um clique para usar o celular no Zoom, Teams, OBS e outros apps.")
            ) + " " + t("O preview e os controles continuam funcionando.")
            nivel = "aviso"
            mostrar_botao = True
        elif status.estado == EstadoWebcam.INDISPONIVEL:
            texto = f"{status.mensagem or t('Webcam virtual indisponível.')} {t('O preview e os controles continuam funcionando.')}"
            nivel = "aviso"
        else:
            texto = t("Webcam virtual: iniciando…")
            nivel = "ok"
        self.btn_ativar_webcam.setVisible(mostrar_botao)
        self.btn_ativar_webcam.setEnabled(not self._ativando_webcam)
        self.lbl_banner.setText(texto)
        self.banner.setProperty("nivel", nivel)
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)

    # ----------------------------------------------------------- multicâmera
    def adicionar_camera(self, endereco: str, pin: str = "") -> str:
        """Conecta outro celular pela rede. ``endereco`` vazio usa o selecionado na lista Wi-Fi.

        Devolve o id da nova câmera (``cam2``, …) ou ``""`` se não foi possível.
        """
        if endereco:
            try:
                destino = interpretar_endereco_manual(endereco)
            except EnderecoInvalido as e:
                self.painel_multicam.definir_status(str(e))
                return ""
        else:
            item = self.painel_conexao.lista_wifi.currentItem()
            if item is None:
                self.painel_multicam.definir_status(t("Informe o IP do celular ou selecione um na lista Wi-Fi."))
                return ""
            destino = item.data(Qt.ItemDataRole.UserRole)
        return self.conectar_camera_extra(destino, pin)

    def conectar_camera_extra(self, destino: DispositivoWifi, pin: str = "") -> str:
        if self._adaptador is None:
            self.painel_multicam.definir_status(t("Conecte a câmera principal antes de adicionar outra."))
            return ""
        clientes = [self._adaptador.cliente, *(extra.cliente for extra in self._secundarias.values())]
        if any((c.host, c.porta_controle) == (destino.host, destino.porta_controle) for c in clientes):
            self.painel_multicam.definir_status(t("Esse celular já está conectado."))
            return ""
        numero = 2
        while f"cam{numero}" in self._secundarias:
            numero += 1
        id_fonte = f"cam{numero}"
        cliente = ClienteCelCam(
            destino.host, destino.porta_controle, destino.porta_video, pin=pin or self.perfis.pin_host(destino.host)
        )
        pipeline = PipelineVideo(
            ProcessadorFrame(self.largura_saida, self.altura_saida),
            largura_saida=self.largura_saida,
            altura_saida=self.altura_saida,
            usar_gpu=self.perfis.decodificacao_gpu(),
            ao_fallback_h264=lambda _motivo: cliente.enviar(proto.cmd_config_video(codec="h264")),
        )
        self.multicam.adicionar(id_fonte)
        extra = AdaptadorSecundario(
            id_fonte, cliente, pipeline, self.multicam, functools.partial(self._publicar_extra, id_fonte), self
        )
        extra.conexao.connect(self._ao_conexao_extra)
        extra.autenticacao.connect(self._ao_autenticacao_extra)
        self._secundarias[id_fonte] = extra
        self.painel_multicam.limpar_campos()
        self.painel_multicam.definir_status(t("{id}: conectando a {host}…", id=id_fonte, host=destino.host))
        self._atualizar_painel_multicam()
        extra.conectar()
        return id_fonte

    def _publicar_extra(self, id_fonte: str, imagem, larg_img: int, alt_img: int) -> None:
        """Roda na thread de vídeo da câmera extra: a saída é sempre o pipeline principal atual."""
        adaptador = self._adaptador
        if adaptador is not None:
            adaptador.pipeline.publicar_quadro(id_fonte, imagem, larg_img, alt_img)

    def _ao_conexao_extra(self, id_fonte: str, estado: str, detalhe: str) -> None:
        if id_fonte not in self._secundarias:
            return
        if estado == CONECTADO:
            texto = t("{id}: conectado", id=id_fonte)
        else:
            texto = t("{id}: sem conexão", id=id_fonte) + (f" ({detalhe})" if detalhe else "")
        self.painel_multicam.definir_status(texto)

    def _ao_autenticacao_extra(self, id_fonte: str, estado: str) -> None:
        extra = self._secundarias.get(id_fonte)
        if extra is None:
            return
        host, pin = extra.cliente.host, extra.cliente.pin
        if estado == "ok":
            if pin:
                self.perfis.definir_pin_host(host, pin)
            return
        if estado == "pin_invalido":
            self.perfis.definir_pin_host(host, "")
        self.remover_camera(id_fonte)
        self.painel_multicam.definir_status(
            t("{id}: PIN ausente ou incorreto. Informe o PIN e adicione de novo.", id=id_fonte)
        )

    def remover_camera(self, id_fonte: str = "") -> None:
        """Sem ``id_fonte``: a extra que está no ar ou, se for a principal, a última adicionada."""
        if not id_fonte:
            ativa = self.multicam.ativa
            id_fonte = ativa if ativa in self._secundarias else next(reversed(self._secundarias), "")
        extra = self._secundarias.pop(id_fonte, None)
        if extra is None:
            return
        extra.blockSignals(True)  # eventos tardios são ignorados
        extra.encerrar()
        if self.multicam.ativa == id_fonte:
            self.efeitos.reiniciar()
        self.multicam.remover(id_fonte)
        self.painel_multicam.definir_status("")
        self._atualizar_painel_multicam()

    def _remover_secundarias(self) -> None:
        for id_fonte in list(self._secundarias):
            self.remover_camera(id_fonte)

    def selecionar_camera(self, id_fonte: str) -> bool:
        """Troca o ângulo no ar."""
        anterior = self.multicam.ativa
        if not self.multicam.selecionar(id_fonte):
            return False
        if anterior != id_fonte:
            self.efeitos.reiniciar()  # máscara e enquadramento não passam de um ângulo para outro
        self._atualizar_painel_multicam()
        return True

    def configurar_multicam(
        self,
        modo: str | None = None,
        posicao: str | None = None,
        escala: float | None = None,
        borda: bool | None = None,
    ) -> None:
        if modo is not None:
            self.multicam.definir_modo(modo)
        self.multicam.configurar_pip(posicao, escala, borda)
        self.painel_multicam.definir_config(self.multicam.config)

    def _atualizar_painel_multicam(self) -> None:
        cameras = [(ID_PRINCIPAL, t("{id} (principal)", id=ID_PRINCIPAL))]
        cameras += [(i, f"{i} · {extra.cliente.host}") for i, extra in self._secundarias.items()]
        self.painel_multicam.definir_cameras(cameras, self.multicam.ativa)
        self.painel_multicam.definir_config(self.multicam.config)

    # ------------------------------------------------- API local e stream MJPEG
    def _iniciar_api(self, porta: int, token: str, fps_mjpeg: float) -> None:
        self._api_solicitada.connect(self._executar_acao_api)
        self.api = ServidorApiLocal(
            porta,
            token=token,
            obter_status=self._api_status,
            acoes={
                nome: functools.partial(self._solicitar_acao_api, nome)
                for nome in ("cena", "gravar", "foto", "mudo", "multicam")
            },
            obter_quadro=self._api_quadro,
            obter_cenas=lambda: list(self._cenas),
            obter_cameras=lambda: list(self.multicam.ids),
            fps_mjpeg=fps_mjpeg,
        )
        if not self.api.iniciar():
            self.statusBar().showMessage(t("API local indisponível: a porta {porta} está em uso.", porta=porta), 8000)

    def _conectado(self) -> bool:
        return self._adaptador is not None and self._conexao_texto == CONECTADO

    # Os métodos abaixo, até a validação, rodam na thread da API: só leem atributos e emitem sinal.
    def _api_status(self) -> dict:
        estado = self._estado
        audio = proto.ler_audio(estado)
        return {
            "conectado": self._conectado(),
            "camera_ativa": self.multicam.ativa,
            "cameras": list(self.multicam.ids),
            "lente_ativa": estado.get("camera_ativa"),
            "modo_multicam": self.multicam.config.modo,
            "gravando": self.gravador.gravando,
            "mudo": bool(audio.suportado and audio.mudo),
            "pausado": self._pausado,
            "cena_ativa": self._cena_ativa,
            "cenas": list(self._cenas),
        }

    def _api_quadro(self):
        adaptador = self._adaptador
        if adaptador is None or not (self._conexao_texto == CONECTADO or self.multicam.tem_imagem()):
            return None
        return adaptador.pipeline.ultimo_quadro

    def _solicitar_acao_api(self, acao: str, payload: dict) -> None:
        """Valida o pedido (``ValueError``/``AcaoIndisponivel``) e o agenda na thread da UI."""
        if acao in ("gravar", "mudo") and not isinstance(payload.get("ativo", False), bool):
            raise ValueError('"ativo" deve ser true ou false')
        if acao == "gravar":
            ligar = payload.get("ativo", not self.gravador.gravando)
            if ligar and not self.gravador.gravando and not self._conectado():
                raise AcaoIndisponivel("sem conexão com o celular")
        elif acao == "foto":
            adaptador = self._adaptador
            if adaptador is None or adaptador.pipeline.ultimo_quadro is None:
                raise AcaoIndisponivel("ainda não há imagem para fotografar")
        elif acao == "mudo":
            if not (self._conectado() and proto.ler_audio(self._estado).suportado):
                raise AcaoIndisponivel("sem canal de áudio no celular")
        elif acao == "cena":
            if payload.get("nome") not in self._cenas:
                raise ValueError('"nome" deve ser uma cena salva')
            if not self._conectado():
                raise AcaoIndisponivel("sem conexão com o celular")
        elif acao == "multicam":
            self._validar_multicam(payload)
        self._api_solicitada.emit(acao, dict(payload))

    def _validar_multicam(self, payload: dict) -> None:
        campos = {"modo", "camera", "posicao", "escala", "borda", "alternar"}
        if not payload or set(payload) - campos:
            raise ValueError(f"informe um ou mais campos: {', '.join(sorted(campos))}")
        if "modo" in payload and payload["modo"] not in MODOS:
            raise ValueError(f'"modo" deve ser um de: {", ".join(MODOS)}')
        if "camera" in payload and payload["camera"] not in self.multicam.ids:
            raise ValueError("câmera desconhecida")
        if "posicao" in payload and payload["posicao"] not in POSICOES_PIP:
            raise ValueError(f'"posicao" deve ser uma de: {", ".join(POSICOES_PIP)}')
        escala = payload.get("escala", 0.25)
        if isinstance(escala, bool) or not isinstance(escala, (int, float)) or not math.isfinite(escala):
            raise ValueError('"escala" deve ser um número')
        for campo in ("borda", "alternar"):
            if not isinstance(payload.get(campo, False), bool):
                raise ValueError(f'"{campo}" deve ser true ou false')

    def _executar_acao_api(self, acao: str, payload: dict) -> None:
        """Thread da UI: mesmo caminho dos botões (o estado pode ter mudado desde o pedido)."""
        if self._encerrando:
            return
        if acao == "gravar":
            ligar = payload.get("ativo", not self.gravador.gravando)
            if ligar != self.gravador.gravando and (self._conectado() or not ligar):
                self.definir_gravacao(ligar)
        elif acao == "foto":
            self.tirar_foto()
        elif acao == "mudo":
            audio = proto.ler_audio(self._estado)
            if audio.suportado:
                self._ao_comando_usuario(proto.cmd_config_audio(mudo=payload.get("ativo", not audio.mudo)))
        elif acao == "cena":
            self.aplicar_cena(payload["nome"])
        elif acao == "multicam":
            self.configurar_multicam(
                payload.get("modo"), payload.get("posicao"), payload.get("escala"), payload.get("borda")
            )
            if "camera" in payload:
                self.selecionar_camera(payload["camera"])
            elif payload.get("alternar"):
                self.selecionar_camera(self._proxima_camera())

    def _proxima_camera(self) -> str:
        ids = self.multicam.ids
        return ids[(ids.index(self.multicam.ativa) + 1) % len(ids)]

    # ------------------------------------------------------------ atualização
    def _ao_atualizacao_evento(self, ev: upd.EventoAtualizacao) -> None:
        self.painel_atualizacao.aplicar_evento(ev)
        if ev.estado == upd.REINICIANDO:
            # o script desanexado espera este processo encerrar para trocar os arquivos
            QTimer.singleShot(300, self.close)

    # ------------------------------------------------------------ telemetria
    def _atualizar_telemetria(self) -> None:
        # A webcam pode ter caído durante a execução (driver removido): reflete no banner.
        if self.webcam is not None and self.webcam.status != self._status_webcam:
            self._definir_status_webcam(self.webcam.status)
        pipe = self._adaptador.pipeline if self._adaptador else None
        cliente = self._adaptador.cliente if self._adaptador else None
        conectado = self._conexao_texto == CONECTADO
        textos = formatar_telemetria(
            pipe.fps_real if pipe and conectado else None,
            cliente.latencia_ms if cliente and conectado else None,
            pipe.bitrate_real_kbps if pipe and conectado else None,
            self._estado if conectado else None,
        )
        for chave, texto in textos.items():
            self._lbls[chave].setText(texto)
        self._passo_abr(
            cliente.latencia_ms if cliente and conectado else None,
            pipe.fps_real if pipe and conectado else None,
            conectado,
        )
        self._atualizar_hud()
        if pipe and cliente and conectado:
            texto = self.diagnostico.amostrar(cliente.latencia_ms, pipe.fps_real, self._fps_webcam)
            if texto:
                self.statusBar().showMessage(texto, 8000)

    # ----------------------------------------------------------- encerramento
    def closeEvent(self, evento: QCloseEvent) -> None:  # noqa: N802
        if not self._encerrando:
            self._encerrando = True
            if self.api is not None:
                self.api.parar()  # primeiro: nenhuma requisição chega durante o encerramento
            self._liberar_atalhos_globais()
            self._timer_telemetria.stop()
            self._timer_audio.stop()
            self._remover_secundarias()
            self._encerrar_adaptador()
            if self._servicos is not None:
                self._servicos.parar()
            if self.webcam is not None:
                self.webcam.parar()
            if self.bandeja is not None:
                self.bandeja.hide()
        super().closeEvent(evento)
        # o X nunca vai para a bandeja: sai mesmo que a janela estivesse oculta/sem "último janela fechada"
        QApplication.quit()
