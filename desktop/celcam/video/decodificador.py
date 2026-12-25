"""Decodificador H.264/HEVC (PyAV) de baixa latência.

Consome ``FrameVideo`` do protocolo (Annex-B) e devolve imagens RGB. Regras:

- o codec é detectado pelas NAL units do ``CONFIG`` (o ``estado_sync`` é só uma dica
  enquanto não há ``CONFIG``, pois chega por outra conexão);
- frames P só são decodificados depois do primeiro IDR (com os parameter sets conhecidos);
- ``CONFIG`` novo (mudança de codec/resolução/FPS/bitrate) recria o decodificador;
- erro de decodificação reinicia o decodificador e aguarda o próximo IDR (sem
  exceção para o chamador);
- HEVC que falha também em CPU pede o fallback para H.264 (``ao_fallback_h264``).
"""

from __future__ import annotations

import logging
import sys
import threading
from dataclasses import dataclass
from typing import Callable, Iterator

import av
import numpy as np

from ..rede.protocolo import CODECS_VIDEO, FrameVideo, TipoFrame

log = logging.getLogger(__name__)

_ERROS_CPU_PARA_FALLBACK = 3
_NOMES_CODEC = {"h264": "H.264", "hevc": "HEVC"}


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


def _criar_contexto_hw(candidatos: tuple[str, ...], codec: str = "h264") -> tuple[av.CodecContext, str] | None:
    """Tenta criar um ``CodecContext`` com aceleração por GPU. Retorna ``None`` se indisponível."""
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
            ctx = av.CodecContext.create(codec, "r", hwaccel=hw)
            ctx.flags |= av.codec.context.Flags.low_delay
            return ctx, dev
        except Exception as e:  # noqa: BLE001
            log.debug("Falha ao inicializar decodificador GPU (%s): %s", dev, e)
    return None


def _cabecalhos_nal(payload: bytes) -> Iterator[int]:
    """Primeiro byte de cada NAL unit de um Annex-B."""
    i = payload.find(b"\x00\x00\x01")
    while 0 <= i < len(payload) - 3:
        yield payload[i + 3]
        i = payload.find(b"\x00\x00\x01", i + 3)


def detectar_codec_config(payload: bytes) -> str | None:
    """``"hevc"``/``"h264"`` pelas NAL units de um ``CONFIG``; ``None`` se não reconhecer.

    Vale só para ``CONFIG``: em slices (IDR/P) os tipos dos dois codecs colidem.
    """
    for b in _cabecalhos_nal(payload):
        if (b >> 1) & 0x3F in (32, 33, 34):  # VPS/SPS/PPS
            return "hevc"
        if b & 0x1F in (7, 8):  # SPS/PPS
            return "h264"
    return None


def _contem_sps(payload: bytes, codec: str = "h264") -> bool:
    """``True`` se o Annex-B já traz um SPS em linha (NAL 7 no H.264, 33 no HEVC)."""
    if codec == "hevc":
        return any((b >> 1) & 0x3F == 33 for b in _cabecalhos_nal(payload))
    return any(b & 0x1F == 7 for b in _cabecalhos_nal(payload))


@dataclass(frozen=True)
class FrameDecodificado:
    """Imagem RGB (altura x largura x 3, uint8) com os metadados do protocolo."""

    imagem: np.ndarray
    timestamp_us: int
    rotacao_graus: int


class DecodificadorVideo:
    def __init__(self, *, usar_gpu: bool = True, ao_fallback_h264: Callable[[str], None] | None = None) -> None:
        self._usar_gpu = usar_gpu
        self.ao_fallback_h264 = ao_fallback_h264
        self._codec = "h264"
        self._codec_dica: str | None = None  # do estado_sync (escrito por outra thread)
        self._codec_config: str | None = None  # detectado no último CONFIG; tem prioridade
        self._erros_cpu = 0
        self._fallback_pedido = False
        self._hw_falhou = False
        self._recriar_pendente = threading.Event()
        self._aceleracao_hw: str | None = None
        self._ctx: av.CodecContext | None = None
        self._config: bytes | None = None  # último SPS/PPS (ou VPS/SPS/PPS) recebido
        self._aguardando_idr = True
        self.frames_decodificados = 0
        self.erros = 0

    @property
    def aceleracao_hw(self) -> str | None:
        """Backend de GPU ativo (ex.: ``'d3d11va'``) ou ``None`` quando em CPU."""
        return self._aceleracao_hw

    @property
    def codec_ativo(self) -> str:
        """``"h264"`` ou ``"hevc"``."""
        if self._codec_config is None and self._codec_dica is not None:
            return self._codec_dica
        return self._codec

    # ------------------------------------------------------------------ API
    def definir_codec(self, codec: str) -> None:
        """Codec esperado segundo o ``estado_sync`` (thread-safe; só vale sem ``CONFIG``)."""
        if codec in CODECS_VIDEO:
            self._codec_dica = codec

    def decodificar(self, frame: FrameVideo) -> list[FrameDecodificado]:
        """Decodifica um frame do protocolo. Retorna 0 ou mais imagens."""
        if self._recriar_pendente.is_set():
            self._recriar_pendente.clear()
            self._hw_falhou = False  # zerado aqui, na thread do decodificador
            self._recriar_contexto()
        dica = self._codec_dica
        if self._codec_config is None and dica is not None and dica != self._codec:
            self._trocar_codec(dica)
        if frame.tipo == TipoFrame.CONFIG:
            detectado = detectar_codec_config(frame.payload)
            if detectado is not None and detectado != self._codec:
                self._trocar_codec(detectado)
            self._codec_config = detectado
            if frame.payload != self._config or self._ctx is None:
                self._config = frame.payload
                self._recriar_contexto()
            # Parameter sets isolados não são um access unit: o libavcodec os rejeita como pacote
            # avulso. Ficam guardados e são prefixados ao próximo IDR.
            return []

        if frame.tipo == TipoFrame.IDR:
            if self._ctx is None:
                self._recriar_contexto()
            self._aguardando_idr = False
            if self._config and not _contem_sps(frame.payload, self._codec):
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
        self._codec_config = None
        self._erros_cpu = 0
        self._fallback_pedido = False
        self._aguardando_idr = True

    # -------------------------------------------------------------- interno
    def _trocar_codec(self, codec: str) -> None:
        """Nova tentativa do zero: a falha de GPU/CPU de um codec não vale para o outro."""
        self._codec = codec
        self._ctx = None
        self._config = None
        self._aceleracao_hw = None
        self._hw_falhou = False
        self._erros_cpu = 0
        self._fallback_pedido = False
        self._aguardando_idr = True

    def _pedir_fallback(self, motivo: str) -> None:
        """Avisa uma única vez por tentativa HEVC que este PC não decodifica o stream."""
        if self._codec != "hevc" or self._fallback_pedido:
            return
        self._fallback_pedido = True
        log.warning("HEVC indisponível (%s); pedindo H.264", motivo)
        if self.ao_fallback_h264 is not None:
            try:
                self.ao_fallback_h264(motivo)
            except Exception:  # noqa: BLE001 - o aviso nunca derruba o vídeo
                log.exception("Falha no aviso de fallback para H.264")

    def _recriar_contexto(self) -> None:
        self._ctx = None
        self._aceleracao_hw = None
        self._aguardando_idr = True
        nome = _NOMES_CODEC[self._codec]
        if self._usar_gpu and not self._hw_falhou:
            hw = _criar_contexto_hw(dispositivos_hw_candidatos(), self._codec)
            if hw is not None:
                self._ctx, self._aceleracao_hw = hw
                log.info("Decodificador %s usando GPU (%s)", nome, self._aceleracao_hw)
                return
        try:
            ctx = av.CodecContext.create(self._codec, "r")
            ctx.thread_type = "SLICE"  # sem frame-threading: evita latência extra
            ctx.thread_count = 0
            ctx.flags |= av.codec.context.Flags.low_delay
        except Exception as e:  # noqa: BLE001 - codec ausente no FFmpeg
            log.warning("Decodificador %s indisponível: %s", nome, e)
            self._pedir_fallback(str(e))
            return
        self._ctx = ctx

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
            if saida:
                self._erros_cpu = 0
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
                log.warning("Falha ao decodificar %s (%s); aguardando novo IDR", _NOMES_CODEC[self._codec], e)
                self._erros_cpu += 1
                if self._erros_cpu >= _ERROS_CPU_PARA_FALLBACK:
                    self._pedir_fallback(str(e))
            # mantém a config para o próximo IDR, mas recria o contexto
            self._recriar_contexto()
            if self._config and self._ctx is not None:
                try:
                    self._ctx.decode(av.Packet(self._config))
                except (av.error.FFmpegError, ValueError):
                    pass
            return []


DecodificadorH264 = DecodificadorVideo  # nome anterior, mantido por compatibilidade
