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
PORTA_AUDIO = 5546
SERVICO_MDNS = "_celcam._tcp.local."
VERSAO_PROTOCOLO = 1

TAMANHO_CABECALHO = 15
TAMANHO_MAXIMO_PAYLOAD = 16 * 1024 * 1024  # 16 MiB
ROTACOES_VALIDAS = (0, 90, 180, 270)
CODECS_VIDEO = ("h264", "hevc")
BITRATES_VIDEO_KBPS = (2000, 5000, 10000, 18000, 30000, 45000)

_FORMATO_CABECALHO = struct.Struct(">IBqH")
assert _FORMATO_CABECALHO.size == TAMANHO_CABECALHO


class ErroProtocolo(Exception):
    """Violação do contrato de vídeo (a conexão de vídeo deve ser fechada)."""


class TipoFrame(IntEnum):
    CONFIG = 0  # SPS/PPS (H.264) ou VPS/SPS/PPS (HEVC)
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
    codec: str | None = None,
) -> dict[str, Any]:
    if (largura is None) != (altura is None):
        raise ValueError("largura e altura devem vir juntas")
    if codec is not None and codec not in CODECS_VIDEO:
        raise ValueError(f"codec de vídeo inválido: {codec}")
    return _sem_nulos(
        "config_video", largura=largura, altura=altura, fps=fps, bitrate_kbps=bitrate_kbps, codec=codec
    )


def ler_codec_video(estado: dict[str, Any] | None) -> tuple[str, tuple[str, ...]]:
    """``(codec, codecs_suportados)`` de ``estado_sync.video``; ausente/inválido vira só ``h264``."""
    bloco = (estado or {}).get("video")
    if not isinstance(bloco, dict):
        return "h264", ("h264",)
    lista = bloco.get("codecs_suportados")
    lista = lista if isinstance(lista, list) else []
    suportados = tuple(c for c in CODECS_VIDEO if c == "h264" or c in lista)
    codec = bloco.get("codec")
    return (codec if codec in suportados else "h264"), suportados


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


def protecao_termica_agindo(estado: dict[str, Any] | None) -> bool:
    """O celular pode estar com FPS/resolução reduzidos pelo calor (proteção ligada e fora do normal)."""
    return ler_protecao_termica(estado) and ler_alerta_termico(estado) != "normal"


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


# ----------------------------------------- balanço de branco e exposição manual

MODOS_BALANCO_BRANCO = ("auto", "travado", "manual")
MODOS_EXPOSICAO_MANUAL = ("auto", "manual")
#: Obturadores "de fotografia" (ns), do mais rápido ao mais lento, oferecidos nos sliders.
OBTURADORES_PADRAO_NS: tuple[int, ...] = tuple(1_000_000_000 // d for d in (
    8000, 4000, 2000, 1000, 500, 250, 125, 100, 60, 50, 30, 25, 15, 10, 8, 4, 2, 1,
))


def cmd_config_balanco_branco(modo: str, kelvin: int | None = None) -> dict[str, Any]:
    """Balanço de branco: ``modo`` ``auto``/``travado``/``manual``; ``kelvin`` (opcional) para o manual."""
    if modo not in MODOS_BALANCO_BRANCO:
        raise ValueError(f"modo de balanço de branco inválido: {modo}")
    return _sem_nulos("config_balanco_branco", modo=modo, kelvin=None if kelvin is None else int(kelvin))


def cmd_config_exposicao_manual(
    ae_travado: bool | None = None,
    modo: str | None = None,
    iso: int | None = None,
    obturador_ns: int | None = None,
) -> dict[str, Any]:
    """Exposição manual (comando parcial): AE lock, modo ``auto``/``manual``, ISO e obturador em ns."""
    if modo is not None and modo not in MODOS_EXPOSICAO_MANUAL:
        raise ValueError(f"modo de exposição manual inválido: {modo}")
    return _sem_nulos(
        "config_exposicao_manual",
        ae_travado=None if ae_travado is None else bool(ae_travado),
        modo=modo,
        iso=None if iso is None else int(iso),
        obturador_ns=None if obturador_ns is None else int(obturador_ns),
    )


@dataclass(frozen=True)
class BalancoBranco:
    modo: str = "auto"
    kelvin: int = 0
    min_kelvin: int = 0
    max_kelvin: int = 0
    suportado_manual: bool = False

    @property
    def manual_disponivel(self) -> bool:
        return self.suportado_manual and self.max_kelvin > self.min_kelvin


@dataclass(frozen=True)
class ExposicaoManual:
    ae_travado: bool = False
    modo: str = "auto"
    iso: int = 0
    min_iso: int = 0
    max_iso: int = 0
    obturador_ns: int = 0
    min_obturador_ns: int = 0
    max_obturador_ns: int = 0
    suportado_manual: bool = False

    @property
    def manual_disponivel(self) -> bool:
        return (
            self.suportado_manual
            and self.max_iso > self.min_iso
            and self.max_obturador_ns > self.min_obturador_ns
        )


def ler_balanco_branco(estado: dict[str, Any] | None) -> BalancoBranco:
    """Extrai ``balanco_branco`` do ``estado_sync``; ausente/malformado vira ``auto`` sem suporte manual."""
    bruto = (estado or {}).get("balanco_branco")
    if not isinstance(bruto, dict):
        return BalancoBranco()
    modo = bruto.get("modo")
    modo = modo if modo in MODOS_BALANCO_BRANCO else "auto"
    minimo, maximo = _inteiro(bruto.get("min_kelvin")), _inteiro(bruto.get("max_kelvin"))
    suportado = bruto.get("suportado_manual") is True and maximo > minimo > 0
    if not suportado:
        return BalancoBranco(modo="travado" if modo == "travado" else "auto")
    kelvin = min(maximo, max(minimo, _inteiro(bruto.get("kelvin"), minimo)))
    return BalancoBranco(modo=modo, kelvin=kelvin, min_kelvin=minimo, max_kelvin=maximo, suportado_manual=True)


def ler_exposicao_manual(estado: dict[str, Any] | None) -> ExposicaoManual:
    """Extrai ``exposicao_manual`` do ``estado_sync``; ausente/malformado vira ``auto`` sem suporte manual."""
    bruto = (estado or {}).get("exposicao_manual")
    if not isinstance(bruto, dict):
        return ExposicaoManual()
    travado = bruto.get("ae_travado") is True
    modo = bruto.get("modo")
    modo = modo if modo in MODOS_EXPOSICAO_MANUAL else "auto"
    iso_min, iso_max = _inteiro(bruto.get("min_iso")), _inteiro(bruto.get("max_iso"))
    obt_min, obt_max = _inteiro(bruto.get("min_obturador_ns")), _inteiro(bruto.get("max_obturador_ns"))
    suportado = bruto.get("suportado_manual") is True and iso_max > iso_min > 0 and obt_max > obt_min > 0
    if not suportado:
        return ExposicaoManual(ae_travado=travado)
    return ExposicaoManual(
        ae_travado=travado,
        modo=modo,
        iso=min(iso_max, max(iso_min, _inteiro(bruto.get("iso"), iso_min))),
        min_iso=iso_min,
        max_iso=iso_max,
        obturador_ns=min(obt_max, max(obt_min, _inteiro(bruto.get("obturador_ns"), obt_min))),
        min_obturador_ns=obt_min,
        max_obturador_ns=obt_max,
        suportado_manual=True,
    )


def passos_obturador(minimo_ns: int, maximo_ns: int) -> list[int]:
    """Obturadores padrão dentro de ``minimo_ns..maximo_ns`` (se nenhum couber, os próprios limites)."""
    if maximo_ns <= 0 or maximo_ns < minimo_ns:
        return []
    dentro = [ns for ns in OBTURADORES_PADRAO_NS if minimo_ns <= ns <= maximo_ns]
    return dentro or sorted({minimo_ns, maximo_ns})


def indice_obturador_mais_proximo(passos: list[int], obturador_ns: int) -> int:
    """Índice do passo mais próximo de ``obturador_ns`` em escala logarítmica (0 se não há passos)."""
    if not passos:
        return 0
    alvo = math.log(max(1, obturador_ns))
    return min(range(len(passos)), key=lambda i: abs(math.log(passos[i]) - alvo))


def formatar_obturador(ns: int) -> str:
    """Rótulo ``1/60s`` (até 1/2 s, denominador arredondado) ou ``0.8s``/``2s`` acima disso."""
    if ns <= 0:
        return "—"
    segundos = ns / 1_000_000_000
    if segundos > 0.5 + 1e-6:
        return f"{segundos:.0f}s" if segundos >= 1 and segundos == round(segundos) else f"{segundos:.1f}s"
    return f"1/{round(1 / segundos)}s"


def formatar_iso(iso: int) -> str:
    return f"ISO {iso}"


def formatar_kelvin(kelvin: int) -> str:
    return f"{kelvin} K"


# ------------------------------------------- processamento de imagem e foco manual

MODOS_ESTABILIZACAO = ("desligada", "ois", "eis")
MODOS_REDUCAO_RUIDO = ("desligada", "rapida", "alta")
MODOS_FOCO = ("continuo", "travado", "ponto", "manual")


def cmd_config_processamento(
    estabilizacao: str | None = None,
    reducao_ruido: str | None = None,
    hdr: bool | None = None,
) -> dict[str, Any]:
    """Estabilização, redução de ruído e HDR (comando parcial)."""
    if estabilizacao is not None and estabilizacao not in MODOS_ESTABILIZACAO:
        raise ValueError(f"modo de estabilização inválido: {estabilizacao}")
    if reducao_ruido is not None and reducao_ruido not in MODOS_REDUCAO_RUIDO:
        raise ValueError(f"modo de redução de ruído inválido: {reducao_ruido}")
    return _sem_nulos(
        "config_processamento",
        estabilizacao=estabilizacao,
        reducao_ruido=reducao_ruido,
        hdr=None if hdr is None else bool(hdr),
    )


def cmd_config_foco_manual(distancia_dioptrias: float) -> dict[str, Any]:
    """Foco manual em dioptrias (0.0 = infinito)."""
    d = float(distancia_dioptrias)
    if not math.isfinite(d):
        raise ValueError(f"distância de foco inválida: {distancia_dioptrias}")
    return {"tipo": "config_foco_manual", "distancia_dioptrias": round(max(0.0, d), 4)}


@dataclass(frozen=True)
class ProcessamentoImagem:
    estabilizacao: str = "desligada"
    estabilizacao_modos: tuple[str, ...] = ("desligada",)
    reducao_ruido: str = "desligada"
    reducao_ruido_modos: tuple[str, ...] = ("desligada",)
    hdr: bool = False
    hdr_suportado: bool = False


@dataclass(frozen=True)
class FocoEstado:
    modo: str = "continuo"
    distancia_dioptrias: float = 0.0
    max_dioptrias: float = 0.0
    suportado_manual: bool = False


def _modo_e_lista(bloco: dict[str, Any], campo: str, validos: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    lista = bloco.get(f"{campo}_modos")
    modos = tuple(m for m in validos if isinstance(lista, list) and m in lista) or ("desligada",)
    atual = bloco.get(campo)
    return (atual if atual in modos else modos[0]), modos


def ler_processamento(estado: dict[str, Any] | None) -> ProcessamentoImagem:
    """Bloco ``processamento`` do ``estado_sync``; ausente/malformado vira 'sem suporte'."""
    bloco = (estado or {}).get("processamento")
    if not isinstance(bloco, dict):
        return ProcessamentoImagem()
    estab, estab_modos = _modo_e_lista(bloco, "estabilizacao", MODOS_ESTABILIZACAO)
    ruido, ruido_modos = _modo_e_lista(bloco, "reducao_ruido", MODOS_REDUCAO_RUIDO)
    suportado = bloco.get("hdr_suportado") is True
    return ProcessamentoImagem(
        estabilizacao=estab,
        estabilizacao_modos=estab_modos,
        reducao_ruido=ruido,
        reducao_ruido_modos=ruido_modos,
        hdr=suportado and bloco.get("hdr") is True,
        hdr_suportado=suportado,
    )


def _real_nao_negativo(valor: Any) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return 0.0
    f = float(valor)
    return f if math.isfinite(f) and f > 0 else 0.0


def ler_foco(estado: dict[str, Any] | None) -> FocoEstado:
    """Bloco ``foco`` do ``estado_sync``; campos de foco manual ausentes viram 'sem suporte'."""
    bloco = (estado or {}).get("foco")
    if not isinstance(bloco, dict):
        return FocoEstado()
    modo = bloco.get("modo")
    modo = modo if modo in MODOS_FOCO else "continuo"
    maximo = _real_nao_negativo(bloco.get("max_dioptrias"))
    if bloco.get("suportado_manual") is not True or maximo <= 0:
        return FocoEstado(modo="continuo" if modo == "manual" else modo)
    distancia = min(maximo, _real_nao_negativo(bloco.get("distancia_dioptrias")))
    return FocoEstado(modo=modo, distancia_dioptrias=distancia, max_dioptrias=maximo, suportado_manual=True)


def formatar_distancia_foco(dioptrias: float) -> str:
    """Rótulo ``∞`` / ``1.5 m`` / ``25 cm`` a partir de dioptrias (1/m)."""
    if dioptrias <= 0.01:
        return "∞"
    metros = 1.0 / dioptrias
    return f"{metros:.1f} m" if metros >= 1.0 else f"{round(100.0 / dioptrias)} cm"


def cmd_ping(t: int | None = None) -> dict[str, Any]:
    return _sem_nulos("ping", t=t)


# -------------------------------------------------------------------- áudio
# Porta 5546: ``[4B "CCAU"][8B timestamp_us int64][4B tamanho uint32]`` + PCM s16le 48 kHz mono.
MAGIC_AUDIO = b"CCAU"
TAMANHO_CABECALHO_AUDIO = 16
TAMANHO_MAXIMO_PAYLOAD_AUDIO = 65_536
TAXA_AUDIO_HZ = 48_000
CANAIS_AUDIO = 1

_FORMATO_CABECALHO_AUDIO = struct.Struct(">4sqI")
assert _FORMATO_CABECALHO_AUDIO.size == TAMANHO_CABECALHO_AUDIO


@dataclass(frozen=True)
class PacoteAudio:
    timestamp_us: int
    pcm: bytes  # s16le, 48 kHz, mono


def codificar_pacote_audio(pacote: PacoteAudio) -> bytes:
    n = len(pacote.pcm)
    if not 0 < n <= TAMANHO_MAXIMO_PAYLOAD_AUDIO or n % 2:
        raise ErroProtocolo(f"tamanho de payload de áudio inválido: {n}")
    return _FORMATO_CABECALHO_AUDIO.pack(MAGIC_AUDIO, pacote.timestamp_us, n) + pacote.pcm


class DecodificadorAudio:
    """Acumula bytes do socket de áudio e extrai pacotes completos (tolera fragmentação TCP).

    Magic errado ou tamanho inválido (zero, ímpar, > 64 KiB) levantam ``ErroProtocolo``:
    o receptor deve fechar a conexão e reconectar.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()

    @property
    def bytes_pendentes(self) -> int:
        return len(self._buffer)

    def alimentar(self, dados: bytes) -> list[PacoteAudio]:
        self._buffer.extend(dados)
        pacotes: list[PacoteAudio] = []
        while len(self._buffer) >= TAMANHO_CABECALHO_AUDIO:
            magic, ts, n = _FORMATO_CABECALHO_AUDIO.unpack_from(self._buffer, 0)
            if magic != MAGIC_AUDIO:
                raise ErroProtocolo("magic de áudio inválido")
            if not 0 < n <= TAMANHO_MAXIMO_PAYLOAD_AUDIO or n % 2:
                raise ErroProtocolo(f"tamanho_payload de áudio inválido: {n}")
            total = TAMANHO_CABECALHO_AUDIO + n
            if len(self._buffer) < total:
                break
            pacotes.append(PacoteAudio(ts, bytes(self._buffer[TAMANHO_CABECALHO_AUDIO:total])))
            del self._buffer[:total]
        return pacotes

    def reiniciar(self) -> None:
        self._buffer.clear()


def cmd_config_audio(ativo: bool | None = None, mudo: bool | None = None) -> dict[str, Any]:
    """Comando parcial: só os campos informados são enviados."""
    return _sem_nulos("config_audio", ativo=ativo, mudo=mudo)


@dataclass(frozen=True)
class AudioEstado:
    suportado: bool = False
    ativo: bool = False
    mudo: bool = False
    taxa_hz: int = TAXA_AUDIO_HZ
    canais: int = CANAIS_AUDIO


def ler_audio(estado: dict[str, Any] | None) -> AudioEstado:
    """Bloco ``audio`` do ``estado_sync``; ausente/inválido (servidor antigo) vira ``suportado=False``."""
    bloco = (estado or {}).get("audio")
    if not isinstance(bloco, dict):
        return AudioEstado()
    return AudioEstado(
        suportado=True,
        ativo=bloco.get("ativo") is True,
        mudo=bloco.get("mudo") is True,
        taxa_hz=_inteiro(bloco.get("taxa_hz"), TAXA_AUDIO_HZ) or TAXA_AUDIO_HZ,
        canais=_inteiro(bloco.get("canais"), CANAIS_AUDIO) or CANAIS_AUDIO,
    )
