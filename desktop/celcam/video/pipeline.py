"""Laço de vídeo: ``FrameVideo`` -> decodificador H.264 -> processador -> webcam virtual + preview.

Roda inteiramente na thread de rede do vídeo (callback do ``ClienteCelCam``), sem
depender de Qt. O mesmo frame processado (rotação, espelho e Fit/Fill) vai para a
webcam virtual e para o preview. O grid **nunca** é desenhado aqui: ele é apenas
um overlay do widget de preview.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Protocol

import numpy as np

from ..rede.protocolo import FrameVideo
from .decodificador import DecodificadorH264
from .processador import ProcessadorFrame, dimensoes_apos_rotacao

log = logging.getLogger(__name__)

_JANELA_MEDICAO_S = 1.0

# (imagem final RGB HxWx3, largura da imagem após rotação, altura da imagem após rotação)
OuvinteImagem = Callable[[np.ndarray, int, int], None]


class SaidaWebcam(Protocol):
    def enviar(self, imagem: np.ndarray) -> bool: ...


class PipelineVideo:
    def __init__(
        self,
        processador: ProcessadorFrame | None = None,
        webcam: SaidaWebcam | None = None,
        ao_imagem: OuvinteImagem | None = None,
    ) -> None:
        self.processador = processador or ProcessadorFrame()
        self.webcam = webcam
        self.ao_imagem = ao_imagem
        self.decodificador = DecodificadorH264()
        self.fps_real = 0.0
        self.bitrate_real_kbps = 0.0
        self._quadros_janela = 0
        self._bytes_janela = 0
        self._inicio_janela = time.monotonic()

    def aplicar_estado(self, estado_sync: dict) -> None:
        self.processador.aplicar_estado(estado_sync)

    def reiniciar(self) -> None:
        """Nova conexão de vídeo: aguarda novo IDR e zera medições."""
        self.decodificador.reiniciar()
        self.fps_real = 0.0
        self.bitrate_real_kbps = 0.0
        self._quadros_janela = 0
        self._bytes_janela = 0
        self._inicio_janela = time.monotonic()

    def processar(self, frame: FrameVideo) -> None:
        """Trata um frame do protocolo. Nunca levanta exceção (a rede não pode cair por isso)."""
        try:
            self._bytes_janela += len(frame.payload)
            for dec in self.decodificador.decodificar(frame):
                imagem = self.processador.processar(dec.imagem, dec.rotacao_graus)
                if self.webcam is not None:
                    self.webcam.enviar(imagem)
                if self.ao_imagem is not None:
                    h, w = dec.imagem.shape[:2]
                    larg_img, alt_img = dimensoes_apos_rotacao(w, h, dec.rotacao_graus)
                    self.ao_imagem(imagem, larg_img, alt_img)
                self._quadros_janela += 1
        except Exception:  # noqa: BLE001
            log.exception("Falha ao processar frame de vídeo")
        self._medir()

    def _medir(self) -> None:
        agora = time.monotonic()
        dt = agora - self._inicio_janela
        if dt >= _JANELA_MEDICAO_S:
            self.fps_real = self._quadros_janela / dt
            self.bitrate_real_kbps = self._bytes_janela * 8 / dt / 1000
            self._quadros_janela = 0
            self._bytes_janela = 0
            self._inicio_janela = agora
