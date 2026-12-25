"""Pontes entre as threads de rede e o laço de eventos do Qt.

Os callbacks de ``ClienteCelCam``, ``PonteAdb`` e ``DescobertaMdns`` rodam em threads
próprias. Aqui eles viram **sinais Qt**: como o receptor vive na thread da UI, o Qt
entrega a chamada de forma enfileirada (thread-safe).
"""

from __future__ import annotations

import threading
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from ..rede.cliente import CONECTADO, ClienteCelCam, Evento
from ..rede.descoberta import DescobertaMdns, DispositivoWifi
from ..rede.ponte_adb import EstadoAdb, PonteAdb
from ..rede.protocolo import FrameVideo
from ..video.focus_peaking import aplicar_focus_peaking
from ..video.multicam import GerenciadorMulticam
from ..video.pipeline import OuvinteImagem, PipelineVideo


def imagem_de_array(imagem: np.ndarray) -> QImage:
    """Copia um ndarray RGB (HxWx3 uint8) para um ``QImage`` independente do buffer."""
    h, w = imagem.shape[:2]
    arr = np.ascontiguousarray(imagem)
    return QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class AdaptadorCliente(QObject):
    """Conecta um ``ClienteCelCam`` + ``PipelineVideo`` à UI via sinais.

    ``frame_disponivel`` é coalescido: se a UI ainda não consumiu o frame anterior, o
    novo apenas substitui o pendente (sem fila, sem acumular latência).
    """

    conexao = Signal(dict)
    estado_sync = Signal(dict)
    evento_foco = Signal(dict)
    erro = Signal(dict)
    latencia = Signal(float)
    video = Signal(dict)
    frame_disponivel = Signal()
    autenticacao = Signal(dict)  # {"estado": "ok" | "pin_invalido" | "obrigatoria"}

    def __init__(self, cliente: ClienteCelCam, pipeline: PipelineVideo, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.cliente = cliente
        self.pipeline = pipeline
        self._trava = threading.Lock()
        self._pendente: tuple[QImage, int, int] | None = None
        self._ultimo_estado: dict | None = None
        self.focus_peaking = threading.Event()  # UI escreve, thread de vídeo lê
        pipeline.ao_imagem = self._ao_imagem
        cliente.ouvir(self._ao_evento)
        cliente.ouvir_frames(self._ao_frame)

    # ------------------------------------------------- threads de rede -> Qt
    def _ao_evento(self, ev: Evento) -> None:
        d: dict[str, Any] = dict(ev.dados)
        if ev.nome == "estado_sync":
            estado = d["estado"]
            self.pipeline.aplicar_estado(estado)  # espelho/Fit-Fill valem já para o próximo frame
            self.estado_sync.emit(estado)
        elif ev.nome == "conexao":
            self.conexao.emit(d)
        elif ev.nome == "autenticacao":
            self.autenticacao.emit(d)
        elif ev.nome == "evento_foco":
            self.evento_foco.emit(d)
        elif ev.nome == "erro":
            self.erro.emit(d)
        elif ev.nome == "latencia":
            self.latencia.emit(float(d.get("rtt_ms", 0.0)))
        elif ev.nome == "video":
            if d.get("ativo"):
                self.pipeline.reiniciar()
            self.video.emit(d)

    def _ao_frame(self, frame: FrameVideo) -> None:
        self.pipeline.processar(frame)

    def _ao_imagem(self, imagem: np.ndarray, larg_img: int, alt_img: int) -> None:
        # Overlay só no preview: o array do pipeline (webcam/gravador/snapshot) fica intacto.
        if self.focus_peaking.is_set():
            imagem = aplicar_focus_peaking(imagem)
        qimg = imagem_de_array(imagem)
        with self._trava:
            ja_pendente = self._pendente is not None
            self._pendente = (qimg, larg_img, alt_img)
        if not ja_pendente:
            self.frame_disponivel.emit()

    # ---------------------------------------------------------- thread da UI
    def definir_focus_peaking(self, ativo: bool) -> None:
        if ativo:
            self.focus_peaking.set()
        else:
            self.focus_peaking.clear()

    def pegar_frame(self) -> tuple[QImage, int, int] | None:
        """Último frame pendente (e libera o próximo sinal)."""
        with self._trava:
            quadro, self._pendente = self._pendente, None
        return quadro

    def enviar(self, comando: dict[str, Any]) -> bool:
        return self.cliente.enviar(comando)

    def conectar(self) -> None:
        self.cliente.conectar()

    def encerrar(self) -> None:
        """Desconecta sem bloquear a UI (o ``join`` das threads roda em segundo plano)."""
        self.pipeline.ao_imagem = None
        threading.Thread(target=self.cliente.desconectar, name="celcam-desconectar", daemon=True).start()


class AdaptadorSecundario(QObject):
    """Câmera extra do modo multicâmera: só entrega vídeo (os controles ficam na principal).

    O ``pipeline`` próprio aplica rotação, espelho e Fit/Fill **deste** celular e repassa o
    frame a ``ao_imagem`` (a saída da janela). Sem webcam, gravador nem efeitos.
    """

    conexao = Signal(str, str, str)  # id, estado, detalhe
    autenticacao = Signal(str, str)  # id, "ok" | "pin_invalido" | "obrigatoria"

    def __init__(
        self,
        id_fonte: str,
        cliente: ClienteCelCam,
        pipeline: PipelineVideo,
        multicam: GerenciadorMulticam,
        ao_imagem: OuvinteImagem,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.id_fonte = id_fonte
        self.cliente = cliente
        self.pipeline = pipeline
        self.multicam = multicam
        pipeline.ao_imagem = ao_imagem
        cliente.ouvir(self._ao_evento)
        cliente.ouvir_frames(pipeline.processar)

    def _ao_evento(self, ev: Evento) -> None:
        d = ev.dados
        if ev.nome == "estado_sync":
            self.pipeline.aplicar_estado(d["estado"])
        elif ev.nome == "video":
            if d.get("ativo"):
                self.pipeline.reiniciar()
            else:
                self.multicam.limpar_quadro(self.id_fonte)
        elif ev.nome == "conexao":
            estado = str(d.get("estado", ""))
            if estado != CONECTADO:
                self.multicam.limpar_quadro(self.id_fonte)
            self.conexao.emit(self.id_fonte, estado, str(d.get("detalhe", "")))
        elif ev.nome == "autenticacao":
            self.autenticacao.emit(self.id_fonte, str(d.get("estado", "")))

    def conectar(self) -> None:
        self.cliente.conectar()

    def encerrar(self) -> None:
        """Desconecta sem bloquear a UI."""
        self.pipeline.ao_imagem = None
        threading.Thread(target=self.cliente.desconectar, name="celcam-desconectar", daemon=True).start()


class PonteServicos(QObject):
    """Sinais para ADB e mDNS (callbacks vêm das threads desses serviços)."""

    adb_mudou = Signal(object)  # EstadoAdb
    wifi_encontrado = Signal(object)  # DispositivoWifi
    wifi_removido = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.adb = PonteAdb(ao_mudar=self._adb)
        self.mdns = DescobertaMdns(ao_encontrar=self._wifi_encontrado, ao_remover=self._wifi_removido)

    def iniciar(self) -> None:
        self.adb.iniciar()
        self.mdns.iniciar()

    def parar(self) -> None:
        self.adb.parar()
        self.mdns.parar()

    def _adb(self, estado: EstadoAdb) -> None:
        self.adb_mudou.emit(estado)

    def _wifi_encontrado(self, d: DispositivoWifi) -> None:
        self.wifi_encontrado.emit(d)

    def _wifi_removido(self, nome: str) -> None:
        self.wifi_removido.emit(nome)
