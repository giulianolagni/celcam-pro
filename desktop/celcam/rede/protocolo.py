"""Codec puro do protocolo CelCam Pro v1 (sem I/O).

- Vídeo (porta 5544): frames ``[4B tamanho][1B tipo][8B timestamp_us][2B rotacao][payload]``.
- Controle (porta 5545): NDJSON (um objeto JSON por linha, UTF-8, terminado em ``\\n``).

Tudo em big-endian. Veja ``protocolo/PROTOCOLO.md``.
"""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

PORTA_VIDEO = 5544
PORTA_CONTROLE = 5545
SERVICO_MDNS = "_celcam._tcp.local."
VERSAO_PROTOCOLO = 1

TAMANHO_CABECALHO = 15
TAMANHO_MAXIMO_PAYLOAD = 16 * 1024 * 1024  # 16 MiB
ROTACOES_VALIDAS = (0, 90, 180, 270)

_FORMATO_CABECALHO = struct.Struct(">IBqH")
assert _FORMATO_CABECALHO.size == TAMANHO_CABECALHO


class ErroProtocolo(Exception):
    """Violação do contrato de vídeo (a conexão de vídeo deve ser fechada)."""


class TipoFrame(IntEnum):
    CONFIG = 0  # SPS/PPS
    IDR = 1
    P = 2


@dataclass(frozen=True)
class FrameVideo:
    tipo: TipoFrame
    timestamp_us: int
    rotacao_graus: int
    payload: bytes


def codificar_frame(frame: FrameVideo) -> bytes:
    """Serializa um frame de vídeo (útil para testes e para o simulador)."""
    n = len(frame.payload)
    if not 0 < n <= TAMANHO_MAXIMO_PAYLOAD:
        raise ErroProtocolo(f"tamanho de payload inválido: {n}")
    cab = _FORMATO_CABECALHO.pack(n, int(frame.tipo), frame.timestamp_us, frame.rotacao_graus)
    return cab + frame.payload


class DecodificadorFrames:
    """Acumula bytes do socket e extrai frames completos.

    Robusto a fragmentação TCP: um frame pode chegar em vários ``recv`` e
    vários frames em um único ``recv``.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    @property
    def bytes_pendentes(self) -> int:
        return len(self._buffer)

    def alimentar(self, dados: bytes) -> list[FrameVideo]:
        self._buffer.extend(dados)
        frames: list[FrameVideo] = []
        while True:
            if len(self._buffer) < TAMANHO_CABECALHO:
                break
            tamanho, tipo, ts, rot = _FORMATO_CABECALHO.unpack_from(self._buffer, 0)
            if not 0 < tamanho <= TAMANHO_MAXIMO_PAYLOAD:
                raise ErroProtocolo(f"tamanho_payload inválido: {tamanho}")
            if tipo not in (0, 1, 2):
                raise ErroProtocolo(f"tipo de frame desconhecido: {tipo}")
            if rot not in ROTACOES_VALIDAS:
                raise ErroProtocolo(f"rotacao_graus inválida: {rot}")
            total = TAMANHO_CABECALHO + tamanho
            if len(self._buffer) < total:
                break
            payload = bytes(self._buffer[TAMANHO_CABECALHO:total])
            del self._buffer[:total]
            frames.append(FrameVideo(TipoFrame(tipo), ts, rot, payload))
        return frames

    def reiniciar(self) -> None:
        self._buffer.clear()


# ----------------------------------------------------------------- controle

def codificar_mensagem(mensagem: dict[str, Any]) -> bytes:
    """Serializa uma mensagem de controle em uma linha NDJSON (UTF-8, com ``\\n``)."""
    if "tipo" not in mensagem:
        raise ValueError("mensagem sem o campo 'tipo'")
    texto = json.dumps(mensagem, ensure_ascii=False, separators=(",", ":"))
    return texto.encode("utf-8") + b"\n"


class DecodificadorLinhas:
    """Acumula bytes e extrai mensagens NDJSON completas.

    Linhas vazias, JSON inválido, objetos sem ``tipo`` são ignorados (nunca
    fecham a conexão). ``\\r\\n`` é tolerado.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    def alimentar(self, dados: bytes) -> list[dict[str, Any]]:
        self._buffer.extend(dados)
        mensagens: list[dict[str, Any]] = []
        while True:
            pos = self._buffer.find(b"\n")
            if pos < 0:
                break
            linha = bytes(self._buffer[:pos])
            del self._buffer[: pos + 1]
            msg = interpretar_linha(linha)
            if msg is not None:
                mensagens.append(msg)
        return mensagens

    def reiniciar(self) -> None:
        self._buffer.clear()


def interpretar_linha(linha: bytes | str) -> dict[str, Any] | None:
    """Converte uma linha NDJSON em dict; ``None`` se vazia/inválida."""
    if isinstance(linha, bytes):
        try:
            linha = linha.decode("utf-8")
        except UnicodeDecodeError:
            return None
    linha = linha.strip()
    if not linha:
        return None
    try:
        obj = json.loads(linha)
    except ValueError:
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("tipo"), str):
        return None
    return obj


# ------------------------------------------------------------------ comandos
# Construtores dos comandos PC -> celular (campos opcionais só entram se dados).

def _sem_nulos(tipo: str, **campos: Any) -> dict[str, Any]:
    msg: dict[str, Any] = {"tipo": tipo}
    msg.update({k: v for k, v in campos.items() if v is not None})
    return msg


def cmd_trocar_camera(camera_id: str) -> dict[str, Any]:
    return {"tipo": "trocar_camera", "camera_id": camera_id}


def cmd_inverter_camera() -> dict[str, Any]:
    return {"tipo": "inverter_camera"}


def cmd_config_flash(ligado: bool | None = None, nivel: int | None = None) -> dict[str, Any]:
    return _sem_nulos("config_flash", ligado=ligado, nivel=nivel)


def cmd_config_ring_light(
    ligado: bool | None = None,
    brilho: int | None = None,
    espessura: int | None = None,
    temperatura: str | None = None,
) -> dict[str, Any]:
    return _sem_nulos(
        "config_ring_light", ligado=ligado, brilho=brilho, espessura=espessura, temperatura=temperatura
    )


def cmd_config_video(
    largura: int | None = None,
    altura: int | None = None,
    fps: int | None = None,
    bitrate_kbps: int | None = None,
) -> dict[str, Any]:
    if (largura is None) != (altura is None):
        raise ValueError("largura e altura devem vir juntas")
    return _sem_nulos("config_video", largura=largura, altura=altura, fps=fps, bitrate_kbps=bitrate_kbps)


def cmd_config_bitrate(bitrate_kbps: int) -> dict[str, Any]:
    """Ajuste de bitrate ao vivo (ABR), sem reiniciar o encoder; faixa 500..50000 kbps."""
    return {"tipo": "config_bitrate", "bitrate_kbps": int(bitrate_kbps)}


def cmd_config_orientacao(modo: str | None = None, enquadramento: str | None = None) -> dict[str, Any]:
    return _sem_nulos("config_orientacao", modo=modo, enquadramento=enquadramento)


def cmd_alternar_espelho(eixo: str) -> dict[str, Any]:
    if eixo not in ("horizontal", "vertical"):
        raise ValueError(f"eixo inválido: {eixo}")
    return {"tipo": "alternar_espelho", "eixo": eixo}


def cmd_alternar_grid(modo: str | None = None) -> dict[str, Any]:
    return _sem_nulos("alternar_grid", modo=modo)


def cmd_config_dim(ligado: bool | None = None, timer_s: int | None = None) -> dict[str, Any]:
    return _sem_nulos("config_dim", ligado=ligado, timer_s=timer_s)


def cmd_foco_ponto(x: float, y: float) -> dict[str, Any]:
    """Foco por ponto; ``x``/``y`` normalizados 0..1 (limitados à faixa)."""
    return {"tipo": "foco_ponto", "x": min(1.0, max(0.0, float(x))), "y": min(1.0, max(0.0, float(y)))}


def cmd_foco_auto() -> dict[str, Any]:
    return {"tipo": "foco_auto"}


def cmd_foco_travar(travar: bool = True) -> dict[str, Any]:
    return {"tipo": "foco_travar", "travar": bool(travar)}


def cmd_config_exposicao(ev: int) -> dict[str, Any]:
    """Compensação de exposição: ``ev`` é índice em passos (0 = reset)."""
    return {"tipo": "config_exposicao", "ev": int(ev)}


def cmd_config_protecao_termica(ativa: bool) -> dict[str, Any]:
    """Liga/desliga a proteção térmica automática do celular."""
    return {"tipo": "config_protecao_termica", "ativa": bool(ativa)}


ALERTAS_TERMICOS = ("normal", "quente", "critico")


def ler_alerta_termico(estado: dict[str, Any] | None) -> str:
    """``dispositivo.alerta_termico`` do ``estado_sync``; ausente/inválido vira ``normal``."""
    disp = (estado or {}).get("dispositivo")
    valor = disp.get("alerta_termico") if isinstance(disp, dict) else None
    return valor if valor in ALERTAS_TERMICOS else "normal"


def ler_protecao_termica(estado: dict[str, Any] | None) -> bool:
    """``dispositivo.protecao_termica``; ausente (servidor antigo) vira ``True``."""
    disp = (estado or {}).get("dispositivo")
    valor = disp.get("protecao_termica") if isinstance(disp, dict) else None
    return valor if isinstance(valor, bool) else True


@dataclass(frozen=True)
class Exposicao:
    ev: int = 0
    min_ev: int = 0
    max_ev: int = 0
    passo: float = 0.0

    @property
    def suportada(self) -> bool:
        return self.min_ev != self.max_ev


def _inteiro(valor: Any, padrao: int = 0) -> int:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return padrao
    return int(valor)


def ler_exposicao(estado: dict[str, Any] | None) -> Exposicao:
    """Extrai ``exposicao`` do ``estado_sync``; ausente/malformado vira 'sem suporte'."""
    bruto = (estado or {}).get("exposicao")
    if not isinstance(bruto, dict):
        return Exposicao()
    minimo = _inteiro(bruto.get("min_ev"))
    maximo = _inteiro(bruto.get("max_ev"))
    if maximo < minimo:
        return Exposicao()
    passo = bruto.get("passo")
    passo_f = float(passo) if isinstance(passo, (int, float)) and not isinstance(passo, bool) else 0.0
    ev = min(maximo, max(minimo, _inteiro(bruto.get("ev"))))
    return Exposicao(ev=ev, min_ev=minimo, max_ev=maximo, passo=passo_f)


def formatar_ev(ev: int, passo: float) -> str:
    """Rótulo ``+0.5 EV`` / ``-1.0 EV`` / ``0.0 EV`` (uma casa, ponto, zero sem sinal)."""
    valor = round(ev * passo, 1)
    if valor == 0:
        return "0.0 EV"
    return f"{valor:+.1f} EV"


def cmd_config_zoom(zoom: float) -> dict[str, Any]:
    """Zoom contínuo em razão sobre a lente (1.0 = reset)."""
    return {"tipo": "config_zoom", "zoom": round(float(zoom), 4)}


@dataclass(frozen=True)
class ZoomEstado:
    atual: float = 1.0
    min: float = 1.0
    max: float = 1.0

    @property
    def suportado(self) -> bool:
        return self.max > self.min


def _real_positivo(valor: Any) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    f = float(valor)
    return f if math.isfinite(f) and f > 0 else None


def ler_zoom(estado: dict[str, Any] | None) -> ZoomEstado:
    """Extrai ``zoom`` do ``estado_sync``; ausente/malformado vira 1.0..1.0 (sem suporte)."""
    bruto = (estado or {}).get("zoom")
    if not isinstance(bruto, dict):
        return ZoomEstado()
    minimo = _real_positivo(bruto.get("min"))
    maximo = _real_positivo(bruto.get("max"))
    if minimo is None or maximo is None or maximo < minimo:
        return ZoomEstado()
    atual = _real_positivo(bruto.get("atual"))
    atual = minimo if atual is None else min(maximo, max(minimo, atual))
    return ZoomEstado(atual=atual, min=minimo, max=maximo)


def formatar_zoom(zoom: float) -> str:
    """Rótulo ``2.5x`` (uma casa, ponto decimal)."""
    return f"{zoom:.1f}x"


def cmd_ping(t: int | None = None) -> dict[str, Any]:
    return _sem_nulos("ping", t=t)
