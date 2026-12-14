"""Janela principal do CelCam Pro (Desktop).

Orquestra: conexão (USB/ADB, Wi-Fi mDNS, IP manual), loop de vídeo
(``DecodificadorH264 -> ProcessadorFrame -> WebcamVirtual`` + preview), controles,
atalhos (``C`` inverter, ``M`` espelhar, ``G`` grid, ``D`` dim), banner da webcam
virtual e barra de telemetria.
"""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..atualizacao import atualizador as upd
from ..rede import protocolo as proto
from ..rede.cliente import CONECTADO, DESCONECTADO, ClienteCelCam
from ..rede.descoberta import DispositivoWifi
from ..rede.ponte_adb import EstadoAdb
from ..video.pipeline import PipelineVideo
from ..video.processador import ALTURA_PADRAO, LARGURA_PADRAO, ProcessadorFrame
from ..video import ativacao_webcam
from ..video.webcam_virtual import EstadoWebcam, StatusWebcam, WebcamVirtual
from . import tema
from .painel_atualizacao import PainelAtualizacao
from .painel_controles import PainelConexao, PainelControles, rotulo_numero
from .ponte_qt import AdaptadorCliente, PonteServicos
from .preview_widget import PreviewWidget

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
        "fps": f"FPS {fps_real:5.1f}" if fps_real else "FPS   —",
        "latencia": f"Latência {latencia_ms:4.0f} ms" if latencia_ms is not None else "Latência   —",
        "bitrate": f"Bitrate {bitrate_kbps / 1000:4.1f} Mbps" if bitrate_kbps else "Bitrate   —",
        "conexao": conexao,
        "bateria": f"Bateria {bateria}",
        "temperatura": f"Temp {temperatura}",
        "resolucao": resolucao,
    }


class JanelaPrincipal(QMainWindow):
    _webcam_atualizada = Signal(object)  # StatusWebcam (emitido por thread auxiliar)
    _ativacao_concluida = Signal(object)  # ResultadoAtivacao (emitido por thread auxiliar)
    _atualizacao_evento = Signal(object)  # EventoAtualizacao (emitido pela thread do atualizador)

    def __init__(
        self,
        largura_saida: int = LARGURA_PADRAO,
        altura_saida: int = ALTURA_PADRAO,
        usar_webcam: bool = True,
        iniciar_servicos: bool = True,
        verificar_atualizacao: bool = False,
        atualizador: upd.Atualizador | None = None,
        parent: QWidget | None = None,
    ) -> None:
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

        self.processador = ProcessadorFrame(largura_saida, altura_saida)
        self.webcam: WebcamVirtual | None = WebcamVirtual() if usar_webcam else None
        self._status_webcam = StatusWebcam()
        self._ativando_webcam = False
        self._mensagem_ativacao = ""
        self._pode_ativar_webcam = usar_webcam and ativacao_webcam.ativacao_disponivel()
        self.atualizador = atualizador or upd.Atualizador(__version__, self._atualizacao_evento.emit)

        self._montar_ui()
        self._montar_atalhos()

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
        self._iniciar_webcam(self._fps_webcam)
        if verificar_atualizacao:
            # depois de abrir a janela: não disputa CPU/rede com a inicialização da câmera
            QTimer.singleShot(1500, lambda: self.atualizador.verificar(manual=False))
        self._timer_telemetria = QTimer(self)
        self._timer_telemetria.setInterval(1000)
        self._timer_telemetria.timeout.connect(self._atualizar_telemetria)
        self._timer_telemetria.start()
        self._atualizar_telemetria()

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
        self.lbl_banner = QLabel("Webcam virtual: iniciando…")
        self.lbl_banner.setWordWrap(True)
        lay_banner.addWidget(self.lbl_banner, 1)
        self.btn_ativar_webcam = QPushButton("Ativar Webcam Virtual")
        self.btn_ativar_webcam.setToolTip("Registra o driver de webcam virtual (pede permissão de administrador uma vez).")
        self.btn_ativar_webcam.clicked.connect(self.ativar_webcam_virtual)
        self.btn_ativar_webcam.hide()
        lay_banner.addWidget(self.btn_ativar_webcam)
        esquerda.addWidget(self.banner)
        self.preview = PreviewWidget()
        esquerda.addWidget(self.preview, 1)
        raiz.addLayout(esquerda, 1)

        self.painel_conexao = PainelConexao()
        self.painel_controles = PainelControles()
        lateral = QWidget()
        lay_lat = QVBoxLayout(lateral)
        lay_lat.setContentsMargins(0, 0, tema.ESPACO_M, 0)
        lay_lat.setSpacing(tema.ESPACO_M + tema.ESPACO_P)
        lay_lat.addWidget(self.painel_conexao)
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

        self.painel_conexao.conectar_usb.connect(self._conectar_usb)
        self.painel_conexao.conectar_wifi.connect(self._conectar_wifi)
        self.painel_conexao.desconectar.connect(self.desconectar)
        self.painel_controles.comando.connect(self.enviar_comando)
        self.preview.foco_solicitado.connect(lambda x, y: self.enviar_comando(proto.cmd_foco_ponto(x, y)))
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
        self.painel_conexao.lbl_usb.setText("Procurando o celular por USB…")

    def _conectar_wifi(self, dispositivo: DispositivoWifi) -> None:
        self._usb_pendente = False
        self._conectar(dispositivo.host, dispositivo.porta_controle, dispositivo.porta_video)

    def _conectar(self, host: str, porta_controle: int, porta_video: int) -> None:
        self._encerrar_adaptador()
        cliente = ClienteCelCam(host, porta_controle, porta_video)
        pipeline = PipelineVideo(self.processador, self.webcam)
        adaptador = AdaptadorCliente(cliente, pipeline, self)
        adaptador.conexao.connect(self._ao_conexao)
        adaptador.estado_sync.connect(self._ao_estado_sync)
        adaptador.evento_foco.connect(self._ao_evento_foco)
        adaptador.erro.connect(self._ao_erro)
        adaptador.video.connect(self._ao_video)
        adaptador.frame_disponivel.connect(self._mostrar_frame)
        self._adaptador = adaptador
        self.preview.limpar_imagem("Conectando…", f"{host}:{porta_controle}")
        adaptador.conectar()

    def conectar_host(self, host: str, porta_controle: int = proto.PORTA_CONTROLE) -> None:
        """Conecta direto a ``host`` (usado por ``--conectar``)."""
        self._conectar(host, porta_controle, proto.PORTA_VIDEO)

    def desconectar(self) -> None:
        self._usb_pendente = False
        self._encerrar_adaptador()
        self._estado = {}
        self.painel_controles.setEnabled(False)
        self.painel_conexao.definir_conexao(DESCONECTADO)
        self.preview.limpar_imagem()
        self._atualizar_telemetria()

    def _encerrar_adaptador(self) -> None:
        if self._adaptador is not None:
            self._adaptador.blockSignals(True)  # eventos tardios do cliente antigo são ignorados
            self._adaptador.encerrar()
            self._adaptador = None

    # ------------------------------------------------- eventos (thread da UI)
    def _ao_conexao(self, d: dict) -> None:
        estado = d.get("estado", DESCONECTADO)
        self._conexao_texto = estado
        self.painel_conexao.definir_conexao(estado, d.get("detalhe", ""))
        if estado != CONECTADO:
            self.painel_controles.setEnabled(False)
            self.preview.limpar_imagem(
                "Conectando…" if estado != DESCONECTADO else "Sem sinal de vídeo", d.get("detalhe", "")
            )

    def _ao_estado_sync(self, estado: dict) -> None:
        self._estado = estado
        self.painel_controles.aplicar_estado(estado)
        self.preview.definir_grid(estado.get("grid", "desligado"))
        self.preview.definir_enquadramento((estado.get("orientacao") or {}).get("enquadramento", "fit"))
        fps = (estado.get("video") or {}).get("fps")
        if isinstance(fps, int) and fps > 0 and fps != self._fps_webcam:
            self._fps_webcam = fps
            self._iniciar_webcam(fps)
        self._atualizar_telemetria()

    def _ao_evento_foco(self, d: dict) -> None:
        if d.get("origem") == "celular":
            self.preview.mostrar_anel(float(d.get("x", 0.5)), float(d.get("y", 0.5)), d.get("resultado", "iniciado"))
        else:
            self.preview.definir_resultado_anel(d.get("resultado", "iniciado"))

    def _ao_erro(self, d: dict) -> None:
        self.statusBar().showMessage(f"Celular: {d.get('mensagem') or d.get('codigo', 'erro')}", 5000)

    def _ao_video(self, d: dict) -> None:
        if not d.get("ativo"):
            self.preview.limpar_imagem("Sem sinal de vídeo", d.get("detalhe", ""))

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
                StatusWebcam(EstadoWebcam.INDISPONIVEL, mensagem="Webcam virtual desativada (--sem-webcam).")
            )
            return

        def _tarefa() -> None:
            try:
                status = webcam.reconfigurar(self.largura_saida, self.altura_saida, fps)
            except Exception as e:  # noqa: BLE001 - fallback gracioso: nunca derruba a UI
                log.exception("Falha ao iniciar a webcam virtual")
                status = StatusWebcam(EstadoWebcam.INDISPONIVEL, mensagem=f"Webcam virtual indisponível: {e}")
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

    def _definir_banner(self, status: StatusWebcam) -> None:
        mostrar_botao = False
        if self._ativando_webcam:
            texto = "Ativando a webcam virtual… confirme a permissão de administrador do Windows, se solicitada."
            nivel = "ok"
        elif status.estado == EstadoWebcam.ATIVA:
            texto = f"Webcam virtual ativa ({status.backend}). Selecione \"{status.dispositivo or 'a câmera virtual'}\" no seu app de vídeo."
            nivel = "ok"
        elif status.estado == EstadoWebcam.INDISPONIVEL and self._pode_ativar_webcam:
            texto = (
                self._mensagem_ativacao
                or "A webcam virtual ainda não está ativada neste PC. Ative com um clique para usar o celular no Zoom, Teams, OBS e outros apps."
            ) + " O preview e os controles continuam funcionando."
            nivel = "aviso"
            mostrar_botao = True
        elif status.estado == EstadoWebcam.INDISPONIVEL:
            texto = f"{status.mensagem or 'Webcam virtual indisponível.'} O preview e os controles continuam funcionando."
            nivel = "aviso"
        else:
            texto = "Webcam virtual: iniciando…"
            nivel = "ok"
        self.btn_ativar_webcam.setVisible(mostrar_botao)
        self.btn_ativar_webcam.setEnabled(not self._ativando_webcam)
        self.lbl_banner.setText(texto)
        self.banner.setProperty("nivel", nivel)
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)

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

    # ----------------------------------------------------------- encerramento
    def closeEvent(self, evento: QCloseEvent) -> None:  # noqa: N802
        self._timer_telemetria.stop()
        self._encerrar_adaptador()
        if self._servicos is not None:
            self._servicos.parar()
        if self.webcam is not None:
            self.webcam.parar()
        super().closeEvent(evento)
