"""Decodificador H.264 (PyAV) de baixa latência.

Consome ``FrameVideo`` do protocolo (Annex-B) e devolve imagens RGB. Regras:

- frames P só são decodificados depois do primeiro IDR (com SPS/PPS conhecidos);
- SPS/PPS novos (mudança de resolução/FPS/bitrate) recriam o decodificador;
- erro de decodificação reinicia o decodificador e aguarda o próximo IDR (sem
  exceção para o chamador).
"""

from __future__ import annotations

import logging
import sys
import threading
from dataclasses import dataclass

import av
import numpy as np

from ..rede.protocolo import FrameVideo, TipoFrame

log = logging.getLogger(__name__)


def dispositivos_hw_candidatos(plataforma: str | None = None) -> tuple[str, ...]:
    """Ordem de backends de decodificação por GPU para a plataforma."""
    plat = plataforma or sys.platform
    if plat.startswith("win"):
        return ("d3d11va", "dxva2", "cuda")
    if plat.startswith("linux"):
        return ("vaapi", "cuda", "vdpau")
    if plat == "darwin":
        return ("videotoolbox",)
    return ()


def _criar_contexto_hw(candidatos: tuple[str, ...]) -> tuple[av.CodecContext, str] | None:
    """Tenta criar um ``CodecContext`` H.264 com aceleração por GPU. Retorna ``None`` se indisponível."""
    try:
        from av.codec.hwaccel import HWAccel, hwdevices_available
    except ImportError:
        return None
    try:
        disponiveis = set(hwdevices_available())
    except Exception:  # noqa: BLE001
        return None
    for dev in candidatos:
        if dev not in disponiveis:
            continue
        try:
            hw = HWAccel(device_type=dev, allow_software_fallback=True)
            ctx = av.CodecContext.create("h264", "r", hwaccel=hw)
            ctx.flags |= av.codec.context.Flags.low_delay
            return ctx, dev
        except Exception as e:  # noqa: BLE001
            log.debug("Falha ao inicializar decodificador GPU (%s): %s", dev, e)
    return None


def _contem_sps(payload: bytes) -> bool:
    """``True`` se o Annex-B já traz um SPS (NAL tipo 7) em linha."""
    i = payload.find(b"\x00\x00\x01")
    while 0 <= i < len(payload) - 3:
        if payload[i + 3] & 0x1F == 7:
            return True
        i = payload.find(b"\x00\x00\x01", i + 3)
    return False


@dataclass(frozen=True)
class FrameDecodificado:
    """Imagem RGB (altura x largura x 3, uint8) com os metadados do protocolo."""

    imagem: np.ndarray
    timestamp_us: int
    rotacao_graus: int


class DecodificadorH264:
    def __init__(self, *, usar_gpu: bool = True) -> None:
        self._usar_gpu = usar_gpu
        self._hw_falhou = False
        self._recriar_pendente = threading.Event()
        self._aceleracao_hw: str | None = None
        self._ctx: av.CodecContext | None = None
        self._config: bytes | None = None  # último SPS/PPS recebido
        self._aguardando_idr = True
        self.frames_decodificados = 0
        self.erros = 0

    @property
    def aceleracao_hw(self) -> str | None:
        """Backend de GPU ativo (ex.: ``'d3d11va'``) ou ``None`` quando em CPU."""
        return self._aceleracao_hw

    # ------------------------------------------------------------------ API
    def decodificar(self, frame: FrameVideo) -> list[FrameDecodificado]:
        """Decodifica um frame do protocolo. Retorna 0 ou mais imagens."""
        if self._recriar_pendente.is_set():
            self._recriar_pendente.clear()
            self._hw_falhou = False  # zerado aqui, na thread do decodificador
            self._recriar_contexto()
        if frame.tipo == TipoFrame.CONFIG:
            if frame.payload != self._config:
                self._config = frame.payload
                self._recriar_contexto()
            # SPS/PPS isolados não são um access unit: o libavcodec os rejeita como pacote
            # avulso. Ficam guardados e são prefixados ao próximo IDR.
            return []

        if frame.tipo == TipoFrame.IDR:
            if self._ctx is None:
                self._recriar_contexto()
            self._aguardando_idr = False
            if self._config and not _contem_sps(frame.payload):
                frame = FrameVideo(frame.tipo, frame.timestamp_us, frame.rotacao_graus, self._config + frame.payload)
        elif self._aguardando_idr or self._ctx is None:
            return []  # P antes do primeiro IDR: descartar

        return self._alimentar(frame.payload, frame)

    def definir_usar_gpu(self, ativo: bool) -> None:
        """Liga/desliga a GPU (thread-safe); o contexto é recriado no próximo ``decodificar()``."""
        self._usar_gpu = bool(ativo)
        self._recriar_pendente.set()

    def reiniciar(self) -> None:
        """Descarta o estado e aguarda novo IDR (ex.: nova conexão)."""
        self._ctx = None
        self._config = None
        self._aguardando_idr = True

    # -------------------------------------------------------------- interno
    def _recriar_contexto(self) -> None:
        self._aceleracao_hw = None
        if self._usar_gpu and not self._hw_falhou:
            hw = _criar_contexto_hw(dispositivos_hw_candidatos())
            if hw is not None:
                self._ctx, self._aceleracao_hw = hw
                self._aguardando_idr = True
                log.info("Decodificador H.264 usando GPU (%s)", self._aceleracao_hw)
                return
        ctx = av.CodecContext.create("h264", "r")
        ctx.thread_type = "SLICE"  # sem frame-threading: evita latência extra
        ctx.thread_count = 0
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
            if self._aceleracao_hw is not None:
                log.warning(
                    "Falha na decodificação GPU (%s: %s); alternando para CPU",
                    self._aceleracao_hw,
                    e,
                )
                self._hw_falhou = True
            else:
                log.warning("Falha ao decodificar H.264 (%s); aguardando novo IDR", e)
            # mantém a config para o próximo IDR, mas recria o contexto
            self._recriar_contexto()
            if self._config:
                try:
                    self._ctx.decode(av.Packet(self._config))  # type: ignore[union-attr]
                except (av.error.FFmpegError, ValueError):
                    pass
            return []
