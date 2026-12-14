"""Decodificador H.264 (PyAV) de baixa latência.

Consome ``FrameVideo`` do protocolo (Annex-B) e devolve imagens RGB. Regras:

- frames P só são decodificados depois do primeiro IDR (com SPS/PPS conhecidos);
- SPS/PPS novos (mudança de resolução/FPS/bitrate) recriam o decodificador;
- erro de decodificação reinicia o decodificador e aguarda o próximo IDR (sem
  exceção para o chamador).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import av
import numpy as np

from ..rede.protocolo import FrameVideo, TipoFrame

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class FrameDecodificado:
    """Imagem RGB (altura x largura x 3, uint8) com os metadados do protocolo."""

    imagem: np.ndarray
    timestamp_us: int
    rotacao_graus: int


class DecodificadorH264:
    def __init__(self) -> None:
        self._ctx: av.CodecContext | None = None
        self._config: bytes | None = None  # último SPS/PPS recebido
        self._aguardando_idr = True
        self.frames_decodificados = 0
        self.erros = 0

    # ------------------------------------------------------------------ API
    def decodificar(self, frame: FrameVideo) -> list[FrameDecodificado]:
        """Decodifica um frame do protocolo. Retorna 0 ou mais imagens."""
        if frame.tipo == TipoFrame.CONFIG:
            if frame.payload != self._config:
                self._config = frame.payload
                self._recriar_contexto()
            # SPS/PPS isolados não geram imagem; alimentar o decodificador é inofensivo.
            self._alimentar(frame.payload, frame)
            return []

        if frame.tipo == TipoFrame.IDR:
            if self._ctx is None:
                self._recriar_contexto()
            self._aguardando_idr = False
        elif self._aguardando_idr or self._ctx is None:
            return []  # P antes do primeiro IDR: descartar

        return self._alimentar(frame.payload, frame)

    def reiniciar(self) -> None:
        """Descarta o estado e aguarda novo IDR (ex.: nova conexão)."""
        self._ctx = None
        self._config = None
        self._aguardando_idr = True

    # -------------------------------------------------------------- interno
    def _recriar_contexto(self) -> None:
        ctx = av.CodecContext.create("h264", "r")
        ctx.thread_type = "SLICE"  # sem frame-threading: evita latência extra
        ctx.thread_count = 1
        ctx.flags |= av.codec.context.Flags.low_delay
        self._ctx = ctx
        self._aguardando_idr = True

    def _alimentar(self, dados: bytes, origem: FrameVideo) -> list[FrameDecodificado]:
        if self._ctx is None:
            return []
        try:
            pacote = av.Packet(dados)
            saida: list[FrameDecodificado] = []
            for quadro in self._ctx.decode(pacote):
                imagem = quadro.to_ndarray(format="rgb24")
                saida.append(FrameDecodificado(imagem, origem.timestamp_us, origem.rotacao_graus))
                self.frames_decodificados += 1
            return saida
        except (av.error.FFmpegError, ValueError) as e:
            self.erros += 1
            log.warning("Falha ao decodificar H.264 (%s); aguardando novo IDR", e)
            # mantém a config para o próximo IDR, mas recria o contexto
            self._recriar_contexto()
            if self._config:
                try:
                    self._ctx.decode(av.Packet(self._config))  # type: ignore[union-attr]
                except (av.error.FFmpegError, ValueError):
                    pass
            return []
