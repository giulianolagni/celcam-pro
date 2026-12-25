#!/usr/bin/env python
"""Simulador de celular (Galaxy S24) para o CelCam Pro.

Servidor real do protocolo v1 (``protocolo/PROTOCOLO.md``), sem precisar de aparelho:

- porta 5544: vídeo Annex-B emoldurado, gerado ao vivo com PyAV (H.264 pelo libx264 Baseline
  ou HEVC pelo libx265; sem B-frames, zerolatency), com ``SPS/PPS`` (ou ``VPS/SPS/PPS``) antes
  de cada IDR;
- porta 5545: controle NDJSON bidirecional; o simulador é a fonte única de verdade e
  emite ``estado_sync`` completo ao conectar, a cada alteração e periodicamente;
- porta 5546 (opcional): áudio PCM 16-bit LE, 48 kHz, mono, pacotes de 20 ms (1920 bytes) com
  cabeçalho ``CCAU`` + ``timestamp_us`` + ``tamanho``. Só flui com ``audio.ativo`` (comando
  ``config_audio``): senoide suave de 440 Hz, ou silêncio com ``audio.mudo``.

Aparelho simulado (Galaxy S24): 3 traseiras (Ultra-Wide 0.6x, Principal 1x, Telefoto 3x)
com flash de 5 níveis, e 2 frontais (Aberta/Wide e Fechada/Padrão) sem flash.

Cada frame desenha: relógio, câmera ativa, resolução/FPS/bitrate, nível de flash, ring
light (moldura luminosa na cor da temperatura), ponto de foco (clicado no PC ou toque) e
um bloco em movimento. O grid **nunca** é desenhado (é só visual nos previews).

Uso::

    python scripts/simulador_celular.py                      # 0.0.0.0:5544/5545, 1080p30
    python scripts/simulador_celular.py --resolucao 1280x720 --rotacao 90
    python scripts/simulador_celular.py --host 127.0.0.1 --porta-video 6544 --porta-controle 6545
    python scripts/simulador_celular.py --porta-audio 0      # áudio em porta efêmera (testes)
    python scripts/simulador_celular.py --sem-audio          # sem canal de áudio (servidor antigo)
    python scripts/simulador_celular.py --pin 042917         # exige PIN nas 3 portas (até em loopback)
    python scripts/simulador_celular.py --sem-hevc           # aparelho só H.264

Depois abra o app desktop (``python -m celcam``) e conecte por IP manual ``127.0.0.1``.
"""

from __future__ import annotations

import argparse
import copy
import logging
import math
import socket
import struct
import sys
import threading
import time
import unicodedata
from fractions import Fraction
from pathlib import Path
from typing import Any

import av
import numpy as np

_RAIZ = Path(__file__).resolve().parent.parent
if str(_RAIZ / "desktop") not in sys.path:  # permite rodar sem instalar o pacote
    sys.path.insert(0, str(_RAIZ / "desktop"))

from celcam.rede.protocolo import (  # noqa: E402
    BITRATES_VIDEO_KBPS,
    CODECS_VIDEO,
    MODOS_ESTABILIZACAO,
    MODOS_REDUCAO_RUIDO,
    PORTA_CONTROLE,
    PORTA_VIDEO,
    VERSAO_PROTOCOLO,
    DecodificadorLinhas,
    FrameVideo,
    TipoFrame,
    codificar_frame,
    codificar_mensagem,
    formatar_obturador,
)

log = logging.getLogger("simulador")

# ------------------------------------------------------------- canal de áudio
# Contrato: protocolo/PROTOCOLO.md, seção 1.1 (porta 5546).
PORTA_AUDIO = 5546
MAGIC_AUDIO = b"CCAU"
TAMANHO_CABECALHO_AUDIO = 16  # magic(4) + timestamp_us int64 BE (8) + tamanho uint32 BE (4)
TAXA_AUDIO_HZ = 48_000
CANAIS_AUDIO = 1
DURACAO_PACOTE_AUDIO_US = 20_000
AMOSTRAS_PACOTE_AUDIO = TAXA_AUDIO_HZ * DURACAO_PACOTE_AUDIO_US // 1_000_000  # 960
BYTES_PACOTE_AUDIO = AMOSTRAS_PACOTE_AUDIO * 2 * CANAIS_AUDIO  # 1920
FREQUENCIA_TESTE_HZ = 440.0
AMPLITUDE_TESTE = 0.2  # fração do fundo de escala: suave, sem estourar o volume do PC
TAMANHO_MAXIMO_PAYLOAD_AUDIO = 65_536
_FORMATO_CABECALHO_AUDIO = struct.Struct(">4sqI")
assert _FORMATO_CABECALHO_AUDIO.size == TAMANHO_CABECALHO_AUDIO


def codificar_pacote_audio(timestamp_us: int, pcm: bytes) -> bytes:
    """Serializa um pacote de áudio: ``CCAU`` + timestamp_us (BE) + tamanho (BE) + PCM s16le."""
    n = len(pcm)
    if not 0 < n <= TAMANHO_MAXIMO_PAYLOAD_AUDIO or n % 2:
        raise ValueError(f"tamanho de payload de áudio inválido: {n}")
    return _FORMATO_CABECALHO_AUDIO.pack(MAGIC_AUDIO, timestamp_us, n) + pcm


def decodificar_pacotes_audio(dados: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
    """Extrai pacotes completos de ``dados``. Devolve ``([(timestamp_us, pcm), ...], sobra)``."""
    pacotes: list[tuple[int, bytes]] = []
    pos = 0
    while len(dados) - pos >= TAMANHO_CABECALHO_AUDIO:
        magic, ts, n = _FORMATO_CABECALHO_AUDIO.unpack_from(dados, pos)
        if magic != MAGIC_AUDIO:
            raise ValueError("magic de áudio inválido")
        if not 0 < n <= TAMANHO_MAXIMO_PAYLOAD_AUDIO or n % 2:
            raise ValueError(f"tamanho de payload de áudio inválido: {n}")
        fim = pos + TAMANHO_CABECALHO_AUDIO + n
        if len(dados) < fim:
            break
        pacotes.append((ts, dados[pos + TAMANHO_CABECALHO_AUDIO:fim]))
        pos = fim
    return pacotes, dados[pos:]


def gerar_pcm_senoide(amostra_inicial: int, amostras: int = AMOSTRAS_PACOTE_AUDIO,
                      frequencia_hz: float = FREQUENCIA_TESTE_HZ,
                      amplitude: float = AMPLITUDE_TESTE) -> bytes:
    """PCM s16le mono de uma senoide com fase contínua a partir de ``amostra_inicial``."""
    k = np.arange(amostra_inicial, amostra_inicial + amostras, dtype=np.float64)
    onda = amplitude * 32767.0 * np.sin(2.0 * math.pi * frequencia_hz * k / TAXA_AUDIO_HZ)
    return np.rint(onda).astype("<i2").tobytes()

KELVIN = {"quente": 3200, "neutra": 5000, "fria": 6500}
COR_LUZ = {  # cor física aproximada de cada temperatura (RGB)
    "quente": (255, 177, 90),
    "neutra": (255, 228, 206),
    "fria": (220, 230, 255),
}
BITRATES_KBPS = BITRATES_VIDEO_KBPS
FPS_VALIDOS = (24, 30, 60)
COR_FOCO = (0, 255, 80)
COR_FLASH = (255, 220, 60)
NIVEL_MAXIMO_FLASH = 5

_RES_480 = {"largura": 640, "altura": 480}
_RES_720 = {"largura": 1280, "altura": 720}
_RES_1080 = {"largura": 1920, "altura": 1080}
_RES_4K = {"largura": 3840, "altura": 2160}


# ------------------------------------------------------------------ catálogo

# Compensação de exposição (mesma faixa em todas as lentes do simulador)
EV_MIN = -12
EV_MAX = 12
EV_PASSO = round(1 / 3, 4)  # 0.3333, como o Android arredonda

# Zoom contínuo (razão sobre a lente; mesma faixa em todas as lentes do simulador)
ZOOM_MIN = 1.0
ZOOM_MAX = 4.0

# Controles Pro: balanço de branco (Kelvin) e exposição manual (ISO/obturador).
# A frontal Aberta simula um aparelho sem MANUAL_POST_PROCESSING/MANUAL_SENSOR (nao_suportado).
SEM_CONTROLES_MANUAIS = {"frontal_aberta"}
KELVIN_MIN = 2500
KELVIN_MAX = 10000
KELVIN_PADRAO = 5000
ISO_MIN = 50
ISO_MAX = 3200
ISO_PADRAO = 400
OBTURADOR_MIN_NS = 62_500  # 1/16000 s
OBTURADOR_MAX_NS = 1_000_000_000  # 1 s
OBTURADOR_PADRAO_NS = 16_666_667  # 1/60 s
ISO_REFERENCIA = 400  # a cena é desenhada na exposição de referência (ISO 400, 1/60 s)

# Processamento de imagem e foco manual (a frontal Aberta simula suporte limitado).
MAX_DIOPTRIAS = 10.0
ESTABILIZACAO_LIMITADA = ("desligada", "eis")
REDUCAO_RUIDO_LIMITADA = ("desligada", "rapida")


def catalogo_s24() -> list[dict[str, Any]]:
    """Câmeras do Galaxy S24 exatamente como no exemplo do protocolo."""

    def cam(id_, rotulo, pos, lente, zoom, flash, res, fps):
        return {
            "id": id_,
            "rotulo": rotulo,
            "posicao": pos,
            "tipo_lente": lente,
            "zoom": zoom,
            "tem_flash": flash,
            "nivel_maximo_flash": NIVEL_MAXIMO_FLASH if flash else 0,
            "resolucoes": [dict(r) for r in res],
            "fps": list(fps),
        }

    return [
        cam("tras_ultra_wide", "Traseira Ultra-Wide 0.6x", "traseira", "ultra_wide", 0.6, True,
            [_RES_480, _RES_720, _RES_1080, _RES_4K], [24, 30, 60]),
        cam("tras_principal", "Traseira Principal 1x", "traseira", "principal", 1.0, True,
            [_RES_480, _RES_720, _RES_1080, _RES_4K], [24, 30, 60]),
        cam("tras_tele", "Traseira Telefoto 3x", "traseira", "tele", 3.0, True,
            [_RES_480, _RES_720, _RES_1080], [24, 30, 60]),
        cam("frontal_aberta", "Frontal Aberta (Wide)", "frontal", "aberta", 1.0, False,
            [_RES_720, _RES_1080], [24, 30]),
        cam("frontal_fechada", "Frontal Fechada (Padrão)", "frontal", "fechada", 1.25, False,
            [_RES_720, _RES_1080], [24, 30]),
    ]


def ponto_pre_espelho(x: float, y: float, horizontal: bool, vertical: bool) -> tuple[float, float]:
    """Converte um ponto do referencial do usuário (já espelhado) para o da imagem antes do espelho."""
    return (1.0 - x if horizontal else x), (1.0 - y if vertical else y)


def _numero(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _inteiro_json(v: Any) -> int | None:
    """Inteiro como o app Android o lê: ``3`` e ``3.0`` valem; ``3.5``, texto e booleano não."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


# -------------------------------------------------------------------- estado

class EstadoCelular:
    """Estado completo do celular simulado e regras de domínio (puro, sem rede)."""

    def __init__(
        self,
        rotacao_dispositivo: int = 0,
        video: tuple[int, int, int, int] = (1920, 1080, 30, 5000),
        conexao: str = "usb",
        audio_suportado: bool = False,
        codecs_suportados: tuple[str, ...] = CODECS_VIDEO,
    ) -> None:
        self.codec = "h264"
        self.codecs_suportados = tuple(codecs_suportados)
        self.cameras = catalogo_s24()
        self.camera_ativa = "tras_principal"
        self._ultima = {"traseira": "tras_principal", "frontal": "frontal_fechada"}
        self.flash_ligado = False
        self.flash_nivel = 1
        self.ring = {"ligado": False, "brilho": 80, "espessura": 40, "temperatura": "neutra"}
        self.espelho = {"horizontal": False, "vertical": False}
        self.grid = "desligado"
        self.largura, self.altura, self.fps, self.bitrate_kbps = video
        self.modo_orientacao = "automatico"
        self.enquadramento = "fit"
        self.rotacao_dispositivo = rotacao_dispositivo  # rotação de exibição com o aparelho girado
        self.dim = {"ligado": False, "timer_s": 0}
        self.foco_modo = "continuo"
        self.foco_xy: tuple[float, float] | None = None
        self.foco_distancia = 0.0  # dioptrias (0 = infinito)
        self.estabilizacao = "desligada"
        self.reducao_ruido = "rapida"
        self.hdr = False
        self.ev = 0
        self.zoom = 1.0
        self.wb_modo = "auto"  # auto | travado | manual
        self.kelvin = KELVIN_PADRAO
        self.ae_travado = False
        self.exp_modo = "auto"  # auto | manual
        self.iso = ISO_PADRAO
        self.obturador_ns = OBTURADOR_PADRAO_NS
        self.protecao_termica = True
        self.temperatura_forcada: float | None = None  # testes: simula aquecimento
        self.alerta_termico = "normal"
        self.conexao = conexao
        # Áudio (porta 5546): sem canal de áudio o bloco `audio` nem sai no estado_sync (servidor antigo).
        self.audio_suportado = audio_suportado
        self.audio_ativo = False
        self.audio_mudo = False
        self.permissao_microfone = True  # testes: False simula RECORD_AUDIO negada no celular
        self._inicio = time.monotonic()

    # --------------------------------------------------------------- consultas
    def camera(self, id_: str | None = None) -> dict[str, Any]:
        alvo = id_ or self.camera_ativa
        return next(c for c in self.cameras if c["id"] == alvo)

    @property
    def rotacao_graus(self) -> int:
        """Rotação horária enviada nos frames (0/90/180/270) conforme o modo de orientação."""
        d = self.rotacao_dispositivo % 360
        if self.modo_orientacao == "automatico":
            return d
        paisagem = d in (0, 180)
        if self.modo_orientacao == "paisagem":
            return d if paisagem else 0
        return d if not paisagem else 90  # retrato

    def configuracao_encoder(self) -> tuple[int, int, int, int]:
        return self.largura, self.altura, self.fps, self.bitrate_kbps

    @property
    def suporta_manual(self) -> bool:
        """A câmera ativa tem balanço de branco e exposição manuais?"""
        return self.camera_ativa not in SEM_CONTROLES_MANUAIS

    @property
    def estabilizacao_modos(self) -> tuple[str, ...]:
        return MODOS_ESTABILIZACAO if self.suporta_manual else ESTABILIZACAO_LIMITADA

    @property
    def reducao_ruido_modos(self) -> tuple[str, ...]:
        return MODOS_REDUCAO_RUIDO if self.suporta_manual else REDUCAO_RUIDO_LIMITADA

    @property
    def hdr_suportado(self) -> bool:
        return self.suporta_manual

    @property
    def max_dioptrias(self) -> float:
        return MAX_DIOPTRIAS if self.suporta_manual else 0.0

    @property
    def maximo_obturador_ns(self) -> int:
        """Teto do obturador: o menor entre o do sensor e a duração do quadro do FPS atual."""
        return max(OBTURADOR_MIN_NS, min(OBTURADOR_MAX_NS, 1_000_000_000 // max(1, self.fps)))

    def _normalizar_manual(self) -> None:
        """Reaplica o teto do obturador quando o FPS muda (para não derrubar o FPS do stream)."""
        self.obturador_ns = min(max(self.obturador_ns, OBTURADOR_MIN_NS), self.maximo_obturador_ns)

    def telemetria(self) -> dict[str, Any]:
        t = time.monotonic() - self._inicio
        temp = self.temperatura_forcada if self.temperatura_forcada is not None else 33.5 + min(t, 600) / 600 * 4.0
        self._atualizar_alerta_termico(temp)
        return {
            "bateria_pct": max(1, min(100, 87 - int(t // 600))),
            "carregando": True,
            "temperatura_c": round(temp, 1),
            "conexao": self.conexao,
            "alerta_termico": self.alerta_termico,
            "protecao_termica": self.protecao_termica,
        }

    def _atualizar_alerta_termico(self, temp: float) -> None:
        """Histerese idêntica ao app: quente >= 42, critico >= 45, normal só abaixo de 40."""
        if temp >= 45.0:
            self.alerta_termico = "critico"
        elif self.alerta_termico == "critico":
            self.alerta_termico = "normal" if temp < 40.0 else ("quente" if temp < 43.0 else "critico")
        elif temp >= 42.0 or (self.alerta_termico == "quente" and temp >= 40.0):
            self.alerta_termico = "quente"
        else:
            self.alerta_termico = "normal"

    def snapshot(self, seq: int) -> dict[str, Any]:
        cam = self.camera()
        snap = self._snapshot_base(seq, cam)
        if self.audio_suportado:
            # Mesma posição do app Android: logo antes de `dispositivo`.
            dispositivo = snap.pop("dispositivo")
            snap["audio"] = {
                "ativo": self.audio_ativo,
                "mudo": self.audio_mudo,
                "taxa_hz": TAXA_AUDIO_HZ,
                "canais": CANAIS_AUDIO,
            }
            snap["dispositivo"] = dispositivo
        return snap

    def _snapshot_base(self, seq: int, cam: dict[str, Any]) -> dict[str, Any]:
        return {
            "tipo": "estado_sync",
            "versao_protocolo": VERSAO_PROTOCOLO,
            "seq": seq,
            "cameras": copy.deepcopy(self.cameras),
            "camera_ativa": self.camera_ativa,
            "flash": {
                "ligado": self.flash_ligado and cam["tem_flash"],
                "nivel": min(self.flash_nivel, cam["nivel_maximo_flash"]) if cam["tem_flash"] else 0,
                "maximo": cam["nivel_maximo_flash"],
            },
            "ring_light": {**self.ring, "kelvin": KELVIN[self.ring["temperatura"]]},
            "espelho": dict(self.espelho),
            "grid": self.grid,
            "video": {
                "largura": self.largura,
                "altura": self.altura,
                "fps": self.fps,
                "bitrate_kbps": self.bitrate_kbps,
                "codec": self.codec,
                "codecs_suportados": list(self.codecs_suportados),
            },
            "orientacao": {
                "modo": self.modo_orientacao,
                "enquadramento": self.enquadramento,
                "rotacao_graus": self.rotacao_graus,
            },
            "dim": dict(self.dim),
            "foco": {
                "modo": self.foco_modo,
                "distancia_dioptrias": self.foco_distancia,
                "max_dioptrias": self.max_dioptrias,
                "suportado_manual": self.suporta_manual,
            },
            "processamento": {
                "estabilizacao": self.estabilizacao,
                "estabilizacao_modos": list(self.estabilizacao_modos),
                "reducao_ruido": self.reducao_ruido,
                "reducao_ruido_modos": list(self.reducao_ruido_modos),
                "hdr": self.hdr,
                "hdr_suportado": self.hdr_suportado,
            },
            "exposicao": {
                "ev": self.ev,
                "min_ev": EV_MIN,
                "max_ev": EV_MAX,
                "passo": EV_PASSO,
            },
            "zoom": {"atual": self.zoom, "min": ZOOM_MIN, "max": ZOOM_MAX},
            "balanco_branco": self._snapshot_balanco_branco(),
            "exposicao_manual": self._snapshot_exposicao_manual(),
            "dispositivo": self.telemetria(),
        }

    def _snapshot_balanco_branco(self) -> dict[str, Any]:
        manual = self.suporta_manual
        return {
            "modo": self.wb_modo,
            "kelvin": self.kelvin if manual else 0,
            "min_kelvin": KELVIN_MIN if manual else 0,
            "max_kelvin": KELVIN_MAX if manual else 0,
            "suportado_manual": manual,
        }

    def _snapshot_exposicao_manual(self) -> dict[str, Any]:
        manual = self.suporta_manual
        self._normalizar_manual()
        return {
            "ae_travado": self.ae_travado,
            "modo": self.exp_modo,
            "iso": self.iso if manual else 0,
            "min_iso": ISO_MIN if manual else 0,
            "max_iso": ISO_MAX if manual else 0,
            "obturador_ns": self.obturador_ns if manual else 0,
            "min_obturador_ns": OBTURADOR_MIN_NS if manual else 0,
            "max_obturador_ns": self.maximo_obturador_ns if manual else 0,
            "suportado_manual": manual,
        }

    def snapshot_render(self) -> dict[str, Any]:
        """Fotografia leve do estado usada para desenhar um frame (sem copiar o catálogo)."""
        cam = self.camera()
        return {
            "camera_id": cam["id"],
            "camera_indice": [c["id"] for c in self.cameras].index(cam["id"]),
            "rotulo": cam["rotulo"],
            "tem_flash": cam["tem_flash"],
            "flash_ligado": self.flash_ligado and cam["tem_flash"],
            "flash_nivel": self.flash_nivel,
            "flash_maximo": cam["nivel_maximo_flash"],
            "ring": dict(self.ring),
            "espelho": dict(self.espelho),
            "video": self.configuracao_encoder(),
            "codec": self.codec,
            "rotacao": self.rotacao_graus,
            "dim": self.dim["ligado"],
            "foco_modo": self.foco_modo,
            "foco_xy": self.foco_xy,
            "foco_distancia": self.foco_distancia,
            "ev": self.ev,
            "ev_passo": EV_PASSO,
            "zoom": self.zoom,
            "wb_modo": self.wb_modo,
            "kelvin": self.kelvin,
            "ae_travado": self.ae_travado,
            "exp_modo": self.exp_modo,
            "iso": self.iso,
            "obturador_ns": min(self.obturador_ns, self.maximo_obturador_ns),
        }

    # ----------------------------------------------------------------- comandos
    def aplicar(self, msg: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
        """Aplica um comando do PC. Retorna ``(mensagens_extras, emitir_sync)``."""
        tipo = msg.get("tipo")
        extras: list[dict[str, Any]] = []

        def erro(codigo: str, texto: str) -> None:
            e = {"tipo": "erro", "codigo": codigo, "mensagem": texto}
            if isinstance(tipo, str):
                e["comando"] = tipo
            extras.append(e)

        if tipo == "ping":
            t = msg.get("t")
            return [{"tipo": "pong", "t": t if isinstance(t, int) and not isinstance(t, bool) else 0}], False

        handler = getattr(self, f"_cmd_{tipo}", None) if isinstance(tipo, str) else None
        if handler is None:
            erro("comando_invalido", f"comando desconhecido: {tipo}")
            return extras, True
        handler(msg, erro, extras)
        return extras, True

    def _cmd_trocar_camera(self, msg, erro, extras) -> None:
        id_ = msg.get("camera_id")
        if not isinstance(id_, str) or id_ not in {c["id"] for c in self.cameras}:
            erro("camera_indisponivel", f"Falha ao abrir a câmera {id_}")
            return
        self._selecionar(id_)

    def _cmd_inverter_camera(self, msg, erro, extras) -> None:
        lado = "frontal" if self.camera()["posicao"] == "traseira" else "traseira"
        self._selecionar(self._ultima[lado])

    def _selecionar(self, id_: str) -> None:
        cam = self.camera(id_)
        self.camera_ativa = id_
        self.ev = 0  # a exposição volta a 0 ao trocar de câmera
        self.zoom = 1.0  # o zoom volta a 1.0 ao trocar de câmera
        self.wb_modo = "auto"  # balanço de branco e exposição manual voltam ao auto (valores são lembrados)
        self.ae_travado = False
        self.exp_modo = "auto"
        self.foco_modo = "continuo"
        self.foco_xy = None
        self.foco_distancia = 0.0
        self.estabilizacao = "desligada"
        self.reducao_ruido = "rapida" if "rapida" in self.reducao_ruido_modos else "desligada"
        self.hdr = False
        self._ultima[cam["posicao"]] = id_
        if not cam["tem_flash"]:
            self.flash_ligado = False
        # mantém a resolução/FPS atuais se a lente suportar; senão, a mais próxima
        areas = [(r["largura"], r["altura"]) for r in cam["resolucoes"]]
        if (self.largura, self.altura) not in areas:
            alvo = self.largura * self.altura
            menores = [a for a in areas if a[0] * a[1] <= alvo]
            self.largura, self.altura = max(menores, key=lambda a: a[0] * a[1]) if menores else areas[0]
        if self.fps not in cam["fps"]:
            menores = [f for f in cam["fps"] if f <= self.fps]
            self.fps = max(menores) if menores else cam["fps"][0]

    def _cmd_config_flash(self, msg, erro, extras) -> None:
        cam = self.camera()
        if not cam["tem_flash"]:
            erro("nao_suportado", f"A câmera {cam['id']} não tem flash")
            return
        if "ligado" in msg:
            if isinstance(msg["ligado"], bool):
                self.flash_ligado = msg["ligado"]
            else:
                erro("valor_fora_da_faixa", "ligado deve ser booleano")
        if "nivel" in msg:
            n = msg["nivel"]
            if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= cam["nivel_maximo_flash"]:
                self.flash_nivel = n
            else:
                erro("valor_fora_da_faixa", f"nivel deve estar em 1..{cam['nivel_maximo_flash']}")

    def _cmd_config_ring_light(self, msg, erro, extras) -> None:
        for campo, lo, hi in (("brilho", 10, 100), ("espessura", 1, 100)):
            if campo in msg:
                v = msg[campo]
                if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
                    self.ring[campo] = v
                else:
                    erro("valor_fora_da_faixa", f"{campo} deve estar em {lo}..{hi}")
        if "temperatura" in msg:
            if msg["temperatura"] in KELVIN:
                self.ring["temperatura"] = msg["temperatura"]
            else:
                erro("valor_fora_da_faixa", "temperatura deve ser quente, neutra ou fria")
        if "ligado" in msg:
            if isinstance(msg["ligado"], bool):
                self.ring["ligado"] = msg["ligado"]
                if msg["ligado"]:
                    self.dim["ligado"] = False  # Ring Light desliga o Dim Screen
            else:
                erro("valor_fora_da_faixa", "ligado deve ser booleano")

    def _cmd_config_video(self, msg, erro, extras) -> None:
        cam = self.camera()
        if ("largura" in msg) != ("altura" in msg):
            erro("comando_invalido", "largura e altura devem vir juntas")
        elif "largura" in msg:
            par = (msg["largura"], msg["altura"])
            if par in {(r["largura"], r["altura"]) for r in cam["resolucoes"]}:
                self.largura, self.altura = par
            else:
                erro("valor_fora_da_faixa", f"resolução {par[0]}x{par[1]} não suportada por {cam['id']}")
        if "fps" in msg:
            if msg["fps"] in cam["fps"] and not isinstance(msg["fps"], bool):
                self.fps = msg["fps"]
            else:
                erro("valor_fora_da_faixa", f"fps deve estar em {cam['fps']}")
        if "bitrate_kbps" in msg:
            if msg["bitrate_kbps"] in BITRATES_KBPS and not isinstance(msg["bitrate_kbps"], bool):
                self.bitrate_kbps = msg["bitrate_kbps"]
            else:
                erro("valor_fora_da_faixa", f"bitrate_kbps deve estar em {list(BITRATES_KBPS)}")
        if "codec" in msg:
            codec = msg["codec"]
            if not isinstance(codec, str):
                erro("comando_invalido", "codec deve ser texto")
            elif codec not in CODECS_VIDEO:
                erro("valor_fora_da_faixa", f"codec deve ser um de {list(CODECS_VIDEO)}")
            elif codec not in self.codecs_suportados:
                erro("nao_suportado", f"este aparelho não codifica em {codec}")
            else:
                self.codec = codec

    def recuar_para_h264(self) -> None:
        """Fallback quando o encoder HEVC falha: volta a H.264 e deixa de anunciar HEVC."""
        self.codec = "h264"
        self.codecs_suportados = ("h264",)

    def _cmd_config_orientacao(self, msg, erro, extras) -> None:
        if "modo" in msg:
            if msg["modo"] in ("automatico", "paisagem", "retrato"):
                self.modo_orientacao = msg["modo"]
            else:
                erro("valor_fora_da_faixa", "modo inválido")
        if "enquadramento" in msg:
            if msg["enquadramento"] in ("fit", "fill"):
                self.enquadramento = msg["enquadramento"]
            else:
                erro("valor_fora_da_faixa", "enquadramento inválido")

    def _cmd_alternar_espelho(self, msg, erro, extras) -> None:
        eixo = msg.get("eixo")
        if eixo in self.espelho:
            self.espelho[eixo] = not self.espelho[eixo]
        else:
            erro("comando_invalido", "eixo deve ser horizontal ou vertical")

    def _cmd_alternar_grid(self, msg, erro, extras) -> None:
        ciclo = ["desligado", "tercos", "mira_tercos"]
        if "modo" in msg:
            if msg["modo"] in ciclo:
                self.grid = msg["modo"]
            else:
                erro("valor_fora_da_faixa", "modo de grid inválido")
        else:
            self.grid = ciclo[(ciclo.index(self.grid) + 1) % len(ciclo)]

    def _cmd_config_dim(self, msg, erro, extras) -> None:
        if "timer_s" in msg:
            if msg["timer_s"] in (0, 30, 60) and not isinstance(msg["timer_s"], bool):
                self.dim["timer_s"] = msg["timer_s"]
            else:
                erro("valor_fora_da_faixa", "timer_s deve ser 0, 30 ou 60")
        if "ligado" in msg:
            if isinstance(msg["ligado"], bool):
                self.dim["ligado"] = msg["ligado"]
                if msg["ligado"]:
                    self.ring["ligado"] = False  # Dim Screen desliga o Ring Light
            else:
                erro("valor_fora_da_faixa", "ligado deve ser booleano")

    def _cmd_foco_ponto(self, msg, erro, extras) -> None:
        x, y = msg.get("x"), msg.get("y")
        if not (_numero(x) and _numero(y)):
            erro("comando_invalido", "foco_ponto exige x e y numéricos")
            return
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            erro("valor_fora_da_faixa", "x e y devem estar em 0.0..1.0")
            return
        self.foco_modo = "ponto"
        self.foco_xy = (float(x), float(y))
        extras.append({"tipo": "evento_foco", "x": float(x), "y": float(y), "origem": "pc", "resultado": "focado"})

    def _cmd_config_exposicao(self, msg, erro, extras) -> None:
        cam = self.camera()
        if EV_MIN == EV_MAX:
            erro("nao_suportado", f"A câmera {cam['id']} não suporta compensação de exposição")
            return
        ev = msg.get("ev")
        if not isinstance(ev, int) or isinstance(ev, bool):
            erro("comando_invalido", "config_exposicao exige ev inteiro")
            return
        if not EV_MIN <= ev <= EV_MAX:
            erro("valor_fora_da_faixa", f"ev deve estar em {EV_MIN}..{EV_MAX}")
            return
        self.ev = ev

    def _cmd_config_zoom(self, msg, erro, extras) -> None:
        cam = self.camera()
        if ZOOM_MIN == ZOOM_MAX:
            erro("nao_suportado", f"A câmera {cam['id']} não suporta zoom contínuo")
            return
        zoom = msg.get("zoom")
        if not isinstance(zoom, (int, float)) or isinstance(zoom, bool):
            erro("comando_invalido", "config_zoom exige zoom numérico")
            return
        if not (ZOOM_MIN <= zoom <= ZOOM_MAX):  # também recusa NaN
            erro("valor_fora_da_faixa", f"zoom deve estar em {ZOOM_MIN}..{ZOOM_MAX}")
            return
        self.zoom = float(zoom)

    def _cmd_config_balanco_branco(self, msg, erro, extras) -> None:
        """Mesma ordem do app: ``modo`` obrigatório, depois ``nao_suportado``, depois a faixa do ``kelvin``."""
        modo = msg.get("modo")
        if "modo" not in msg or modo is None:
            erro("comando_invalido", "config_balanco_branco exige modo")
            return
        if modo not in ("auto", "travado", "manual"):
            erro("valor_fora_da_faixa", "modo deve ser auto, travado ou manual")
            return
        kelvin = None
        aviso = None
        if "kelvin" in msg and msg["kelvin"] is not None:
            kelvin = _inteiro_json(msg["kelvin"])
            if kelvin is None:  # campo opcional mal tipado: descartado com aviso (o modo é aplicado)
                aviso = ("comando_invalido", "kelvin deve ser um inteiro")
        if (modo == "manual" or kelvin is not None) and not self.suporta_manual:
            erro("nao_suportado", f"A câmera {self.camera_ativa} não suporta balanço de branco manual")
            return
        if kelvin is not None:
            if KELVIN_MIN <= kelvin <= KELVIN_MAX:
                self.kelvin = kelvin
            else:
                aviso = ("valor_fora_da_faixa", f"kelvin deve estar em {KELVIN_MIN}..{KELVIN_MAX}")
        self.wb_modo = modo
        if aviso:
            erro(*aviso)

    def _cmd_config_exposicao_manual(self, msg, erro, extras) -> None:
        """Mesma ordem do app: ``nao_suportado`` rejeita tudo; depois faixas e conflito do AE lock."""
        modo = msg.get("modo")
        problemas: list[tuple[str, str]] = []  # avisos de tipo (só reportados se não houver erro de domínio)
        if modo is not None and modo not in ("auto", "manual"):
            problemas.append(("valor_fora_da_faixa", "modo deve ser auto ou manual"))
            modo = None
        ae = msg.get("ae_travado")
        if ae is not None and not isinstance(ae, bool):
            problemas.append(("comando_invalido", "ae_travado deve ser booleano"))
            ae = None
        iso = obturador = None
        if msg.get("iso") is not None:
            iso = _inteiro_json(msg["iso"])
            if iso is None:
                problemas.append(("comando_invalido", "iso deve ser um inteiro"))
        if msg.get("obturador_ns") is not None:
            obturador = _inteiro_json(msg["obturador_ns"])
            if obturador is None:
                problemas.append(("comando_invalido", "obturador_ns deve ser um inteiro"))

        if (modo == "manual" or iso is not None or obturador is not None) and not self.suporta_manual:
            erro("nao_suportado", f"A câmera {self.camera_ativa} não suporta exposição manual (ISO/obturador)")
            return

        self._normalizar_manual()
        dominio: list[tuple[str, str]] = []
        if iso is not None:
            if ISO_MIN <= iso <= ISO_MAX:
                self.iso = iso
            else:
                dominio.append(("valor_fora_da_faixa", f"iso deve estar em {ISO_MIN}..{ISO_MAX}"))
        if obturador is not None:
            if OBTURADOR_MIN_NS <= obturador <= self.maximo_obturador_ns:
                self.obturador_ns = obturador
            else:
                dominio.append((
                    "valor_fora_da_faixa",
                    f"obturador_ns deve estar em {OBTURADOR_MIN_NS}..{self.maximo_obturador_ns}",
                ))
        if modo is not None:
            self.exp_modo = modo
            if modo == "manual":
                self.ae_travado = False  # entrar no manual solta o AE lock
        if ae is not None:
            if ae and self.exp_modo == "manual":
                dominio.append(("comando_invalido", "ae_travado só vale no modo auto"))
            else:
                self.ae_travado = ae
        for codigo, texto in dominio + problemas:  # o erro de domínio tem precedência sobre o de tipo
            erro(codigo, texto)
            break


    def _cmd_config_audio(self, msg, erro, extras) -> None:
        """``config_audio {ativo?, mudo?}``: comando parcial, como no app Android."""
        if not self.audio_suportado:
            erro("nao_suportado", "este servidor não tem canal de áudio")
            return
        mal_tipado = [n for n in ("ativo", "mudo") if n in msg and not isinstance(msg[n], bool)]
        if mal_tipado:
            erro("comando_invalido", f"{mal_tipado[0]} deve ser booleano")  # o campo é descartado
        if isinstance(msg.get("mudo"), bool):
            self.audio_mudo = msg["mudo"]
        ativo = msg.get("ativo")
        if isinstance(ativo, bool):
            if ativo and not self.permissao_microfone:
                erro("nao_suportado", "Permissão do microfone não concedida no celular")
                self.audio_ativo = False
            else:
                self.audio_ativo = ativo

    def _cmd_config_protecao_termica(self, msg, erro, extras) -> None:
        ativa = msg.get("ativa")
        if not isinstance(ativa, bool):
            erro("comando_invalido", "config_protecao_termica exige ativa booleano")
            return
        self.protecao_termica = ativa

    def _cmd_config_processamento(self, msg, erro, extras) -> None:
        """Comando parcial: cada campo vale por si; só um erro é reportado, pela precedência."""
        falhas: dict[str, str] = {}
        for campo, validos, suportados in (
            ("estabilizacao", MODOS_ESTABILIZACAO, self.estabilizacao_modos),
            ("reducao_ruido", MODOS_REDUCAO_RUIDO, self.reducao_ruido_modos),
        ):
            modo = msg.get(campo)
            if modo is None:
                continue
            if modo not in validos:
                falhas["valor_fora_da_faixa"] = f"{campo} deve ser um de {list(validos)}"
            elif modo not in suportados:
                falhas["nao_suportado"] = f"A câmera {self.camera_ativa} não suporta {campo} {modo}"
            else:
                setattr(self, campo, modo)
        hdr = msg.get("hdr")
        if hdr is not None:
            if not isinstance(hdr, bool):
                falhas["comando_invalido"] = "hdr deve ser booleano"
            elif hdr and not self.hdr_suportado:
                falhas["nao_suportado"] = f"A câmera {self.camera_ativa} não suporta HDR"
            else:
                self.hdr = hdr
        for codigo in ("nao_suportado", "valor_fora_da_faixa", "comando_invalido"):
            if codigo in falhas:
                erro(codigo, falhas[codigo])
                break

    def _cmd_config_foco_manual(self, msg, erro, extras) -> None:
        d = msg.get("distancia_dioptrias")
        if not _numero(d) or (isinstance(d, float) and not math.isfinite(d)):
            erro("comando_invalido", "config_foco_manual exige distancia_dioptrias numérica")
            return
        if not self.suporta_manual:
            erro("nao_suportado", f"A câmera {self.camera_ativa} não suporta foco manual")
            return
        if not 0.0 <= d <= self.max_dioptrias:
            erro("valor_fora_da_faixa", f"distancia_dioptrias deve estar em 0.0..{self.max_dioptrias}")
            return
        self.foco_modo = "manual"
        self.foco_distancia = float(d)
        self.foco_xy = None

    def _cmd_foco_auto(self, msg, erro, extras) -> None:
        self.foco_modo = "continuo"
        self.foco_xy = None

    def _cmd_foco_travar(self, msg, erro, extras) -> None:
        travar = msg.get("travar", True)
        if not isinstance(travar, bool):
            erro("valor_fora_da_faixa", "travar deve ser booleano")
            return
        self.foco_modo = "travado" if travar else "continuo"
        if not travar:
            self.foco_xy = None


# --------------------------------------------------------------- fonte 5x7

_GLIFOS_TEXTO = {
    "0": ".###. #...# #..## #.#.# ##..# #...# .###.",
    "1": "..#.. .##.. ..#.. ..#.. ..#.. ..#.. .###.",
    "2": ".###. #...# ....# ...#. ..#.. .#... #####",
    "3": "####. ....# ....# .###. ....# ....# ####.",
    "4": "...#. ..##. .#.#. #..#. ##### ...#. ...#.",
    "5": "##### #.... ####. ....# ....# #...# .###.",
    "6": ".###. #.... #.... ####. #...# #...# .###.",
    "7": "##### ....# ...#. ..#.. .#... .#... .#...",
    "8": ".###. #...# #...# .###. #...# #...# .###.",
    "9": ".###. #...# #...# .#### ....# ....# .###.",
    "A": ".###. #...# #...# ##### #...# #...# #...#",
    "B": "####. #...# #...# ####. #...# #...# ####.",
    "C": ".###. #...# #.... #.... #.... #...# .###.",
    "D": "###.. #..#. #...# #...# #...# #..#. ###..",
    "E": "##### #.... #.... ####. #.... #.... #####",
    "F": "##### #.... #.... ####. #.... #.... #....",
    "G": ".###. #...# #.... #.### #...# #...# .####",
    "H": "#...# #...# #...# ##### #...# #...# #...#",
    "I": ".###. ..#.. ..#.. ..#.. ..#.. ..#.. .###.",
    "J": "..### ...#. ...#. ...#. ...#. #..#. .##..",
    "K": "#...# #..#. #.#.. ##... #.#.. #..#. #...#",
    "L": "#.... #.... #.... #.... #.... #.... #####",
    "M": "#...# ##.## #.#.# #.#.# #...# #...# #...#",
    "N": "#...# ##..# #.#.# #..## #...# #...# #...#",
    "O": ".###. #...# #...# #...# #...# #...# .###.",
    "P": "####. #...# #...# ####. #.... #.... #....",
    "Q": ".###. #...# #...# #...# #.#.# #..#. .##.#",
    "R": "####. #...# #...# ####. #.#.. #..#. #...#",
    "S": ".#### #.... #.... .###. ....# ....# ####.",
    "T": "##### ..#.. ..#.. ..#.. ..#.. ..#.. ..#..",
    "U": "#...# #...# #...# #...# #...# #...# .###.",
    "V": "#...# #...# #...# #...# #...# .#.#. ..#..",
    "W": "#...# #...# #...# #.#.# #.#.# ##.## #...#",
    "X": "#...# #...# .#.#. ..#.. .#.#. #...# #...#",
    "Y": "#...# #...# .#.#. ..#.. ..#.. ..#.. ..#..",
    "Z": "##### ....# ...#. ..#.. .#... #.... #####",
    ":": "..... ..#.. ..#.. ..... ..#.. ..#.. .....",
    ".": "..... ..... ..... ..... ..... .##.. .##..",
    ",": "..... ..... ..... ..... .##.. ..#.. .#...",
    "/": "....# ....# ...#. ..#.. .#... #.... #....",
    "-": "..... ..... ..... ##### ..... ..... .....",
    "+": "..... ..#.. ..#.. ##### ..#.. ..#.. .....",
    "(": "...#. ..#.. .#... .#... .#... ..#.. ...#.",
    ")": ".#... ..#.. ...#. ...#. ...#. ..#.. .#...",
    "%": "##..# ##..# ...#. ..#.. .#... #..## #..##",
    " ": "..... ..... ..... ..... ..... ..... .....",
}
_GLIFOS: dict[str, np.ndarray] = {
    c: np.array([[ch == "#" for ch in linha] for linha in desc.split()], dtype=bool)
    for c, desc in _GLIFOS_TEXTO.items()
}
_LARGURA_GLIFO = 6  # 5 colunas + 1 de espaço


def _normalizar_texto(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return "".join(c if c in _GLIFOS else " " for c in sem_acento.upper())


def mascara_texto(texto: str, escala: int) -> np.ndarray:
    """Máscara booleana do texto (fonte 5x7 ampliada ``escala`` vezes)."""
    texto = _normalizar_texto(texto)
    if not texto:
        return np.zeros((7 * escala, 0), dtype=bool)
    colunas = [np.pad(_GLIFOS[c], ((0, 0), (0, 1))) for c in texto]
    return np.kron(np.concatenate(colunas, axis=1), np.ones((escala, escala), dtype=bool))


def desenhar_retangulo(img: np.ndarray, x: int, y: int, w: int, h: int, cor) -> None:
    h_img, w_img = img.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(w_img, x + w), min(h_img, y + h)
    if x1 > x0 and y1 > y0:
        img[y0:y1, x0:x1] = cor


def desenhar_texto(img: np.ndarray, texto: str, x: int, y: int, escala: int, cor, fundo=(0, 0, 0)) -> int:
    """Desenha ``texto`` com fundo escuro e devolve a altura ocupada (para empilhar linhas)."""
    m = mascara_texto(texto, escala)
    h, w = m.shape
    pad = escala * 2
    desenhar_retangulo(img, x - pad, y - pad, w + 2 * pad, h + 2 * pad, fundo)
    h_img, w_img = img.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w_img, x + w), min(h_img, y + h)
    if x1 > x0 and y1 > y0:
        sub = m[y0 - y : y1 - y, x0 - x : x1 - x]
        img[y0:y1, x0:x1][sub] = cor
    return h + 3 * pad


# ------------------------------------------------------------------- cena

_PALETA_CAMERAS = [  # tom de fundo por câmera (facilita ver a troca no preview)
    (40, 70, 110),
    (45, 90, 70),
    (100, 60, 60),
    (80, 55, 110),
    (95, 85, 45),
]
_CACHE_FUNDO: dict[tuple, np.ndarray] = {}


def _fundo(indice: int, largura: int, altura: int) -> np.ndarray:
    chave = (indice, largura, altura)
    coluna = _CACHE_FUNDO.get(chave)
    if coluna is None:
        base = np.array(_PALETA_CAMERAS[indice % len(_PALETA_CAMERAS)], dtype=np.float32)
        fator = np.linspace(0.45, 1.0, altura, dtype=np.float32)[:, None, None]
        coluna = (base[None, None, :] * fator).astype(np.uint8)
        if len(_CACHE_FUNDO) > 32:
            _CACHE_FUNDO.clear()
        _CACHE_FUNDO[chave] = coluna
    img = np.empty((altura, largura, 3), dtype=np.uint8)
    img[:] = coluna
    return img


def _anel(img: np.ndarray, cx: float, cy: float, raio: float, espessura: float, cor) -> None:
    h, w = img.shape[:2]
    r = int(raio + espessura + 1)
    x0, x1 = max(0, int(cx) - r), min(w, int(cx) + r + 1)
    y0, y1 = max(0, int(cy) - r), min(h, int(cy) + r + 1)
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.ogrid[y0:y1, x0:x1]
    d = np.hypot(xx - cx, yy - cy)
    img[y0:y1, x0:x1][(d >= raio) & (d <= raio + espessura)] = cor


def renderizar_cena(estado: dict[str, Any], agora_s: float, largura: int, altura: int) -> np.ndarray:
    """Desenha a cena em pé (referencial do usuário, antes do espelho) em ``altura x largura``."""
    img = _fundo(estado["camera_indice"], largura, altura)
    menor = min(largura, altura)
    esc = max(1, round(menor / 200))
    margem = esc * 6
    y = margem

    # relógio de parede (com milissegundos) e dados da câmera
    ms = int((agora_s % 1) * 1000)
    hora = time.strftime("%H:%M:%S", time.localtime(agora_s))
    y += desenhar_texto(img, f"{hora}.{ms:03d}", margem, y, esc * 2, (255, 255, 255))
    y += desenhar_texto(img, estado["rotulo"], margem, y, esc, (230, 230, 230))
    larg, alt, fps, kbps = estado["video"]
    codec = "HEVC" if estado.get("codec") == "hevc" else "H.264"
    y += desenhar_texto(img, f"{larg}X{alt} {fps}FPS {kbps}KBPS {codec} ROT {estado['rotacao']}", margem, y, esc,
                        (200, 200, 200))
    if estado["dim"]:
        y += desenhar_texto(img, "DIM SCREEN", margem, y, esc, (255, 255, 255))

    # bloco em movimento (garante P-frames com conteúdo)
    pos = abs(((agora_s * 0.5) % 2.0) - 1.0)
    lado = max(4, int(menor * 0.06))
    desenhar_retangulo(img, int(pos * (largura - lado)), int(altura * 0.55), lado, lado, (255, 255, 255))

    # indicadores no rodapé: foco, ring light e flash
    base = altura - margem
    linhas: list[tuple[str, tuple[int, int, int]]] = []
    if estado["foco_modo"] == "ponto" and estado["foco_xy"]:
        fx, fy = estado["foco_xy"]
        linhas.append((f"FOCO PONTO {fx:.2f} {fy:.2f}", COR_FOCO))
    elif estado["foco_modo"] == "travado":
        linhas.append(("AF/AE TRAVADO", COR_FOCO))
    elif estado["foco_modo"] == "manual":
        linhas.append((f"MF {estado['foco_distancia']:.1f}D", COR_FOCO))
    else:
        linhas.append(("AF CONTINUO", (200, 200, 200)))
    if estado.get("wb_modo") == "travado":
        linhas.append(("AWB TRAVADO", COR_FOCO))
    elif estado.get("wb_modo") == "manual":
        linhas.append((f"AWB MANUAL {estado['kelvin']}K", COR_FOCO))
    if estado.get("exp_modo") == "manual":
        linhas.append((f"AE MANUAL ISO {estado['iso']} {formatar_obturador(estado['obturador_ns'])}", COR_FOCO))
    elif estado.get("ae_travado"):
        linhas.append(("AE TRAVADO", COR_FOCO))
    ring = estado["ring"]
    if ring["ligado"]:
        linhas.append((f"RING LIGHT {ring['brilho']}% {KELVIN[ring['temperatura']]}K", COR_LUZ[ring["temperatura"]]))
    if not estado["tem_flash"]:
        linhas.append(("SEM FLASH", (160, 160, 160)))
    elif estado["flash_ligado"]:
        linhas.append((f"FLASH {estado['flash_nivel']}/{estado['flash_maximo']}", COR_FLASH))
    else:
        linhas.append(("FLASH OFF", (160, 160, 160)))
    altura_linha = 7 * esc + 6 * esc
    topo = base - altura_linha * len(linhas)
    for i, (texto, cor) in enumerate(linhas):
        desenhar_texto(img, texto, margem, topo + i * altura_linha + esc * 2, esc, cor)
    if estado["tem_flash"] and estado["flash_ligado"]:  # barra de segmentos do flash
        seg_w, seg_h = esc * 8, esc * 4
        for n in range(estado["flash_maximo"]):
            cor = COR_FLASH if n < estado["flash_nivel"] else (70, 70, 70)
            desenhar_retangulo(img, margem + n * (seg_w + esc * 2), topo - seg_h - esc * 4, seg_w, seg_h, cor)

    # ring light: moldura luminosa na cor da temperatura
    if ring["ligado"]:
        cor = np.array(COR_LUZ[ring["temperatura"]], dtype=np.float32) * (ring["brilho"] / 100.0)
        cor = tuple(int(c) for c in cor)
        e = max(2, int(menor * 0.12 * ring["espessura"] / 100.0))
        img[:e, :] = cor
        img[-e:, :] = cor
        img[:, :e] = cor
        img[:, -e:] = cor

    # ponto de foco (no referencial antes do espelho, para ficar onde o usuário clicou)
    if estado["foco_modo"] == "ponto" and estado["foco_xy"]:
        fx, fy = ponto_pre_espelho(*estado["foco_xy"], estado["espelho"]["horizontal"], estado["espelho"]["vertical"])
        cx, cy = fx * (largura - 1), fy * (altura - 1)
        raio = menor * 0.05
        esp = max(2, esc)
        _anel(img, cx, cy, raio, esp, COR_FOCO)
        desenhar_retangulo(img, int(cx - raio * 1.5), int(cy - esp // 2), int(raio * 3), esp, COR_FOCO)
        desenhar_retangulo(img, int(cx - esp // 2), int(cy - raio * 1.5), esp, int(raio * 3), COR_FOCO)

    # compensação de exposição: brilho da cena multiplicado por 2**(EV em stops)
    ev_stops = estado.get("ev", 0) * estado.get("ev_passo", 0.0)
    if estado.get("exp_modo") == "manual":  # exposição manual: brilho relativo a ISO 400 e 1/60 s
        relativo = (estado["iso"] / ISO_REFERENCIA) * (estado["obturador_ns"] / OBTURADOR_PADRAO_NS)
        ev_stops = max(-5.0, min(5.0, math.log2(max(relativo, 1e-6))))
    if estado.get("wb_modo") == "manual":  # Kelvin alto = a câmera esquenta a imagem (mais vermelho, menos azul)
        t = max(-1.0, min(1.0, (estado["kelvin"] - KELVIN_PADRAO) / KELVIN_PADRAO))
        img = np.clip(img.astype(np.float32) * np.array([1 + 0.25 * t, 1.0, 1 - 0.25 * t], dtype=np.float32), 0, 255).astype(np.uint8)
    if ev_stops:
        img = np.clip(img.astype(np.float32) * (2.0 ** ev_stops), 0, 255).astype(np.uint8)

    # zoom contínuo: recorte central 1/zoom reescalado para o tamanho cheio (vizinho mais próximo)
    zoom = estado.get("zoom", 1.0)
    if zoom > 1.0:
        img = aplicar_zoom(img, zoom)
        rotulo_zoom = f"ZOOM {zoom:.1f}X"
        largura_texto = mascara_texto(rotulo_zoom, esc * 2).shape[1]
        desenhar_texto(img, rotulo_zoom, max(margem, largura - margem - largura_texto), margem, esc * 2, COR_FOCO)
    return img


def aplicar_zoom(img: np.ndarray, zoom: float) -> np.ndarray:
    """Recorta o centro (``1/zoom`` do quadro) e reescala para o tamanho original."""
    altura, largura = img.shape[:2]
    if zoom <= 1.0:
        return img
    c_larg = max(1, min(largura, round(largura / zoom)))
    c_alt = max(1, min(altura, round(altura / zoom)))
    x0, y0 = (largura - c_larg) // 2, (altura - c_alt) // 2
    colunas = x0 + (np.arange(largura) * c_larg // largura)
    linhas = y0 + (np.arange(altura) * c_alt // altura)
    return np.ascontiguousarray(img[linhas[:, None], colunas[None, :]])


def cena_para_sensor(cena: np.ndarray, rotacao_graus: int) -> np.ndarray:
    """Gira a cena em pé no sentido anti-horário, produzindo o buffer do sensor (o PC desfaz com ``rotacao_graus``)."""
    return np.ascontiguousarray(np.rot90(cena, k=(rotacao_graus % 360) // 90))


# --------------------------------------------------------------- codificador

def separar_nals(annexb: bytes) -> list[bytes]:
    """Divide um fluxo Annex-B em NAL units (cada uma mantendo o seu start code)."""
    posicoes = []
    i = 0
    n = len(annexb)
    while i + 3 <= n:
        j = annexb.find(b"\x00\x00\x01", i)
        if j < 0:
            break
        posicoes.append(j - 1 if j > 0 and annexb[j - 1] == 0 else j)
        i = j + 3
    if not posicoes:
        return [annexb] if annexb else []
    posicoes.append(n)
    return [annexb[posicoes[k] : posicoes[k + 1]] for k in range(len(posicoes) - 1)]


def _tipo_nal(nal: bytes, codec: str = "h264") -> int:
    inicio = 4 if nal.startswith(b"\x00\x00\x00\x01") else 3
    return (nal[inicio] >> 1) & 0x3F if codec == "hevc" else nal[inicio] & 0x1F


_NALS_CONFIG = {"h264": (7, 8), "hevc": (32, 33, 34)}  # SPS/PPS e VPS/SPS/PPS
_NALS_IDR = {"h264": (5,), "hevc": (19, 20)}  # IDR_W_RADL e IDR_N_LP no HEVC


def hevc_disponivel() -> bool:
    """O PyAV deste ambiente traz o encoder ``libx265``?"""
    return "libx265" in av.codecs_available


def _com_start_code_de_4_bytes(nal: bytes) -> bytes:
    """O protocolo exige start codes ``00 00 00 01`` em todas as NAL units."""
    return nal if nal.startswith(b"\x00\x00\x00\x01") else b"\x00" + nal


class CodificadorVideo:
    """libx264 Baseline ou libx265 Main, sem B-frames, como o encoder do celular."""

    def __init__(self, largura: int, altura: int, fps: int, bitrate_kbps: int, codec: str = "h264") -> None:
        if codec not in CODECS_VIDEO:
            raise ValueError(f"codec de vídeo inválido: {codec}")
        self.largura, self.altura, self.fps, self.bitrate_kbps = largura, altura, fps, bitrate_kbps
        self.codec = codec
        ctx = av.CodecContext.create("libx265" if codec == "hevc" else "libx264", "w")
        ctx.width, ctx.height = largura, altura
        ctx.pix_fmt = "yuv420p"
        ctx.framerate = fps
        ctx.time_base = Fraction(1, fps)
        ctx.bit_rate = bitrate_kbps * 1000
        opcoes = {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "g": str(fps * 2),
            "bf": "0",
            "forced-idr": "1",
        }
        if codec == "hevc":  # GOP fechado: quadros-chave são sempre IDR (nunca CRA)
            opcoes["x265-params"] = "open-gop=0:scenecut=0:repeat-headers=1:log-level=error"
        else:
            opcoes["profile"] = "baseline"
        ctx.options = opcoes
        self._ctx = ctx
        self._pts = 0
        self.config: bytes | None = None  # último SPS/PPS (ou VPS/SPS/PPS)

    def codificar(self, rgb: np.ndarray, forcar_idr: bool) -> list[tuple[TipoFrame, bytes]]:
        """Codifica um quadro e devolve ``[(tipo, payload)]`` (CONFIG antes de cada IDR)."""
        quadro = av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p")
        quadro.pts = self._pts
        self._pts += 1
        if forcar_idr:
            quadro.pict_type = av.video.frame.PictureType.I
        saida: list[tuple[TipoFrame, bytes]] = []
        for pacote in self._ctx.encode(quadro):
            dados = bytes(pacote)
            nals = [_com_start_code_de_4_bytes(n) for n in separar_nals(dados)]
            tipos = [_tipo_nal(n, self.codec) for n in nals]
            de_config = _NALS_CONFIG[self.codec]
            config = b"".join(n for n, t in zip(nals, tipos) if t in de_config)
            imagem = b"".join(n for n, t in zip(nals, tipos) if t not in de_config)
            if config:
                self.config = config
            if any(t in _NALS_IDR[self.codec] for t in tipos):
                if self.config:
                    saida.append((TipoFrame.CONFIG, self.config))
                saida.append((TipoFrame.IDR, imagem))
            elif imagem:
                saida.append((TipoFrame.P, imagem))
        return saida


CodificadorH264 = CodificadorVideo  # nome anterior, ainda usado por quem só quer H.264


# ---------------------------------------------------------------- servidor

class SimuladorCelular:
    """Servidor TCP real do protocolo (vídeo + controle) que simula um Galaxy S24.

    ``porta_video``/``porta_controle``/``porta_audio`` aceitam ``0`` (porta efêmera); as portas
    efetivas ficam nos mesmos atributos após :meth:`iniciar`.

    ``porta_audio`` é **opcional**: ``None`` (padrão) desliga o canal de áudio, e o ``estado_sync``
    sai sem o bloco ``audio`` (como um servidor antigo; ``config_audio`` responde ``nao_suportado``).
    Com uma porta, o simulador envia PCM 48 kHz mono em pacotes de 20 ms enquanto
    ``audio.ativo`` (ligado por ``config_audio``) e há cliente conectado: senoide de 440 Hz, ou
    silêncio (zeros) com ``audio.mudo``. Se a porta não abrir, o áudio é desligado com um aviso
    (o vídeo e o controle não são afetados).
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        porta_video: int = PORTA_VIDEO,
        porta_controle: int = PORTA_CONTROLE,
        rotacao_dispositivo: int = 0,
        video: tuple[int, int, int, int] = (1920, 1080, 30, 5000),
        intervalo_telemetria_s: float = 5.0,
        conexao: str = "usb",
        porta_audio: int | None = None,
        pin: str | None = None,
        timeout_autenticacao_s: float = 5.0,
        sem_hevc: bool = False,
    ) -> None:
        if pin is not None and not (len(pin) == 6 and pin.isascii() and pin.isdigit()):
            raise ValueError("pin deve ter exatamente 6 dígitos")
        # Com PIN o simulador exige autenticação MESMO em loopback (exceção só do simulador: o app real
        # isenta 127.0.0.1/adb forward; aqui isso permite exercitar o fluxo nos testes).
        self.pin = pin
        self.timeout_autenticacao_s = timeout_autenticacao_s
        self._ip_liberado: str | None = None
        self.host = host
        self.porta_video = porta_video
        self.porta_controle = porta_controle
        self.porta_audio = porta_audio
        self.intervalo_telemetria_s = intervalo_telemetria_s
        codecs = ("h264",) if sem_hevc or not hevc_disponivel() else CODECS_VIDEO
        self.estado = EstadoCelular(rotacao_dispositivo, video, conexao, audio_suportado=porta_audio is not None,
                                    codecs_suportados=codecs)

        self._parar = threading.Event()
        self._trava = threading.RLock()  # estado + seq
        self._trava_envio = threading.Lock()
        self._seq = 0
        self._srv_video: socket.socket | None = None
        self._srv_controle: socket.socket | None = None
        self._sock_controle: socket.socket | None = None
        self._sock_video: socket.socket | None = None
        self._srv_audio: socket.socket | None = None
        self._sock_audio: socket.socket | None = None
        self._idr_pendente = threading.Event()
        self._threads: list[threading.Thread] = []
        self.comandos_recebidos: list[dict[str, Any]] = []
        self.frames_enviados = 0
        self.pacotes_audio_enviados = 0

    # --------------------------------------------------------------- ciclo
    def iniciar(self) -> "SimuladorCelular":
        self._srv_video = self._escutar(self.porta_video)
        self._srv_controle = self._escutar(self.porta_controle)
        self.porta_video = self._srv_video.getsockname()[1]
        self.porta_controle = self._srv_controle.getsockname()[1]
        alvos = [
            (self._aceitar_controle, "sim-controle"),
            (self._aceitar_video, "sim-aceita-video"),
            (self._laco_video, "sim-video"),
            (self._laco_telemetria, "sim-telemetria"),
        ]
        if self.porta_audio is not None:
            try:
                self._srv_audio = self._escutar(self.porta_audio)
                self.porta_audio = self._srv_audio.getsockname()[1]
                alvos += [(self._aceitar_audio, "sim-aceita-audio"), (self._laco_audio, "sim-audio")]
            except OSError as e:  # áudio é opcional: só desliga o canal
                log.warning("Porta de áudio %s indisponível (%s); áudio desativado", self.porta_audio, e)
                self.porta_audio = None
                self.estado.audio_suportado = False
        for alvo, nome in alvos:
            t = threading.Thread(target=alvo, name=nome, daemon=True)
            t.start()
            self._threads.append(t)
        log.info("Simulador S24 ouvindo: controle %s:%d, vídeo %s:%d, áudio %s",
                 self.host, self.porta_controle, self.host, self.porta_video, self.porta_audio or "desligado")
        return self

    def parar(self) -> None:
        self._parar.set()
        for s in (self._srv_video, self._srv_controle, self._sock_controle, self._sock_video,
                  self._srv_audio, self._sock_audio):
            self._fechar(s)
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(3.0)
        self._threads = []

    def __enter__(self) -> "SimuladorCelular":
        return self.iniciar()

    def __exit__(self, *exc) -> None:
        self.parar()

    def _escutar(self, porta: int) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform != "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, porta))
        s.listen(1)
        s.settimeout(0.2)
        return s

    @staticmethod
    def _fechar(s: socket.socket | None) -> None:
        if s is None:
            return
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            s.close()
        except OSError:
            pass

    # ------------------------------------------------------------ controle
    def _aceitar(self, srv: socket.socket) -> socket.socket | None:
        try:
            sock, _ = srv.accept()
        except socket.timeout:
            return None
        except OSError:
            return None
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return sock

    def _aceitar_controle(self) -> None:
        while not self._parar.is_set():
            sock = self._aceitar(self._srv_controle)  # type: ignore[arg-type]
            if sock is None:
                continue
            # O handshake (se houver PIN) roda na thread da sessão: um intruso lento não trava o accept
            # e só substitui a sessão ativa depois de autenticar.
            threading.Thread(target=self._ler_controle, args=(sock,), name="sim-leitor", daemon=True).start()

    @staticmethod
    def _erro_auth(codigo: str, texto: str, comando: str | None = None) -> dict[str, Any]:
        e = {"tipo": "erro", "codigo": codigo, "mensagem": texto}
        if comando:
            e["comando"] = comando
        return e

    def _handshake(self, sock: socket.socket, decod: DecodificadorLinhas) -> tuple[bool, list[dict[str, Any]]]:
        """Handshake de PIN: a 1ª mensagem decide. Devolve ``(autenticado, mensagens_restantes)``.

        Em qualquer falha envia o ``erro`` adequado e devolve ``False`` (o chamador fecha a conexão).
        """
        fim = time.monotonic() + self.timeout_autenticacao_s
        sock.settimeout(0.05)
        while not self._parar.is_set() and time.monotonic() < fim:
            try:
                dados = sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                return False, []
            if not dados:
                return False, []
            msgs = decod.alimentar(dados)
            if not msgs:
                continue
            primeira, resto = msgs[0], msgs[1:]
            if primeira.get("tipo") != "autenticar":
                self._enviar(sock, self._erro_auth(
                    "autenticacao_obrigatoria", "envie autenticar antes de qualquer comando",
                    primeira.get("tipo") if isinstance(primeira.get("tipo"), str) else None))
                return False, []
            pin = primeira.get("pin")
            if not (isinstance(pin, str) and len(pin) == 6 and pin.isascii() and pin.isdigit() and pin == self.pin):
                self._enviar(sock, self._erro_auth("pin_invalido", "PIN inválido", "autenticar"))
                return False, []
            return True, resto
        if not self._parar.is_set():
            self._enviar(sock, self._erro_auth("autenticacao_obrigatoria", "tempo de autenticação esgotado"))
        return False, []

    def _ler_controle(self, sock: socket.socket) -> None:
        decod = DecodificadorLinhas()
        try:
            ip = sock.getpeername()[0]
        except OSError:
            self._fechar(sock)
            return
        restantes: list[dict[str, Any]] = []
        if self.pin is not None:
            ok, restantes = self._handshake(sock, decod)
            if not ok:
                self._fechar(sock)
                log.info("Controle: conexão de %s recusada (sem autenticação válida)", ip)
                return
        with self._trava:
            self._fechar(self._sock_controle)  # nova conexão (autenticada) substitui a anterior
            self._sock_controle = sock
            self._seq = 0
            if self.pin is not None:
                self._ip_liberado = ip
        log.info("Controle: cliente conectado")
        if self.pin is not None:
            self._enviar(sock, {"tipo": "autenticacao_ok"})
        self._enviar_sync(sock)
        for msg in restantes:
            self._tratar(sock, msg)
        sock.settimeout(0.5)
        while not self._parar.is_set():
            try:
                dados = sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not dados:
                break
            for msg in decod.alimentar(dados):
                self._tratar(sock, msg)
        with self._trava:
            if self._sock_controle is sock:
                self._sock_controle = None
                self._ip_liberado = None  # fim da sessão = fim da liberação de vídeo/áudio
        self._fechar(sock)
        log.info("Controle: cliente desconectado")

    def _liberado(self, sock: socket.socket) -> bool:
        """Vídeo/áudio: sem PIN tudo passa; com PIN só o IP da sessão de controle autenticada."""
        if self.pin is None:
            return True
        try:
            ip = sock.getpeername()[0]
        except OSError:
            return False
        with self._trava:
            return self._ip_liberado == ip

    def _tratar(self, sock: socket.socket, msg: dict[str, Any]) -> None:
        if msg.get("tipo") == "autenticar":  # já autenticado (ou sem PIN): idempotente
            self._enviar(sock, {"tipo": "autenticacao_ok"})
            return
        with self._trava:
            self.comandos_recebidos.append(msg)
            extras, emitir = self.estado.aplicar(msg)
        for e in extras:
            self._enviar(sock, e)
        if emitir:
            self._enviar_sync(sock)

    def _enviar(self, sock: socket.socket, mensagem: dict[str, Any]) -> bool:
        try:
            with self._trava_envio:
                sock.sendall(codificar_mensagem(mensagem))
            return True
        except OSError:
            return False

    def _enviar_sync(self, sock: socket.socket | None = None) -> None:
        with self._trava:
            sock = sock or self._sock_controle
            if sock is None or sock is not self._sock_controle:
                return
            self._seq += 1
            snap = self.estado.snapshot(self._seq)
        self._enviar(sock, snap)

    def _laco_telemetria(self) -> None:
        while not self._parar.wait(self.intervalo_telemetria_s):
            self._enviar_sync()

    # ----------------------------------------------- API para testes / uso manual
    def definir_rotacao_dispositivo(self, graus: int) -> None:
        """Simula girar o aparelho (modo ``automatico``); emite novo ``estado_sync``."""
        with self._trava:
            self.estado.rotacao_dispositivo = graus % 360
        self._enviar_sync()

    # --------------------------------------------------------------- vídeo
    def _aceitar_video(self) -> None:
        while not self._parar.is_set():
            sock = self._aceitar(self._srv_video)  # type: ignore[arg-type]
            if sock is None:
                continue
            if not self._liberado(sock):
                self._fechar(sock)  # sem sessão de controle autenticada: fecha sem enviar nada
                continue
            sock.settimeout(2.0)
            with self._trava:
                self._fechar(self._sock_video)
                self._sock_video = sock
            self._idr_pendente.set()  # novo cliente: SPS/PPS + IDR imediatos
            log.info("Vídeo: cliente conectado")

    def _laco_video(self) -> None:
        codificador: CodificadorVideo | None = None
        proximo = time.monotonic()
        t0 = time.monotonic()
        while not self._parar.is_set():
            sock = self._sock_video
            if sock is None:
                codificador = None
                self._parar.wait(0.02)
                proximo = time.monotonic()
                continue
            with self._trava:
                render = self.estado.snapshot_render()
            cfg = render["video"]
            codec = render["codec"]
            largura, altura, fps, _ = cfg
            rot = render["rotacao"]
            w_cena, h_cena = (altura, largura) if rot % 180 == 90 else (largura, altura)
            agora = time.time()
            cena = renderizar_cena(render, agora, w_cena, h_cena)
            sensor = cena_para_sensor(cena, rot)
            try:
                if codificador is None or (codificador.largura, codificador.altura, codificador.fps,
                                           codificador.bitrate_kbps, codificador.codec) != (*cfg, codec):
                    codificador = CodificadorVideo(*cfg, codec=codec)
                    self._idr_pendente.set()  # reconfiguração: configuração nova + IDR
                forcar = self._idr_pendente.is_set()
                self._idr_pendente.clear()
                pacotes = codificador.codificar(sensor, forcar)
            except Exception:
                if codec != "hevc":
                    raise
                log.warning("Encoder HEVC falhou; voltando para H.264", exc_info=True)
                with self._trava:
                    self.estado.recuar_para_h264()
                codificador = None
                self._enviar_sync()
                continue
            try:
                for tipo, payload in pacotes:
                    ts = int((time.monotonic() - t0) * 1_000_000)
                    sock.sendall(codificar_frame(FrameVideo(tipo, ts, rot, payload)))
                    if tipo != TipoFrame.CONFIG:
                        self.frames_enviados += 1
            except OSError:
                with self._trava:
                    if self._sock_video is sock:
                        self._sock_video = None
                self._fechar(sock)
                log.info("Vídeo: cliente desconectado")
                continue
            proximo += 1.0 / fps
            atraso = proximo - time.monotonic()
            if atraso > 0:
                self._parar.wait(atraso)
            else:
                proximo = time.monotonic()  # atrasado: não acumula latência

    # --------------------------------------------------------------- áudio
    def _aceitar_audio(self) -> None:
        while not self._parar.is_set():
            sock = self._aceitar(self._srv_audio)  # type: ignore[arg-type]
            if sock is None:
                continue
            if not self._liberado(sock):
                self._fechar(sock)
                continue
            sock.settimeout(2.0)
            with self._trava:
                self._fechar(self._sock_audio)  # nova conexão substitui a anterior
                self._sock_audio = sock
            log.info("Áudio: cliente conectado")

    def _laco_audio(self) -> None:
        """Um pacote de 20 ms por vez, na cadência do relógio; só com ``audio.ativo`` e cliente."""
        silencio = bytes(BYTES_PACOTE_AUDIO)
        amostras = 0  # amostras de senoide já geradas (fase contínua)
        ts_proximo_us = 0
        proximo = time.monotonic()
        t0 = time.monotonic()
        ocioso = True
        while not self._parar.is_set():
            sock = self._sock_audio
            with self._trava:
                ativo, mudo = self.estado.audio_ativo, self.estado.audio_mudo
            if sock is None or not ativo:
                ocioso = True
                self._parar.wait(0.01)
                continue
            if ocioso:  # recomeço: relógio de reprodução reiniciado a partir de agora, sem rajada
                ocioso = False
                proximo = time.monotonic()
                ts_proximo_us = max(ts_proximo_us, int((proximo - t0) * 1_000_000))
            if mudo:
                pcm = silencio
            else:
                pcm = gerar_pcm_senoide(amostras)
                amostras += AMOSTRAS_PACOTE_AUDIO
            try:
                sock.sendall(codificar_pacote_audio(ts_proximo_us, pcm))
            except OSError:
                with self._trava:
                    if self._sock_audio is sock:
                        self._sock_audio = None
                self._fechar(sock)
                log.info("Áudio: cliente desconectado")
                continue
            self.pacotes_audio_enviados += 1
            ts_proximo_us += DURACAO_PACOTE_AUDIO_US
            proximo += DURACAO_PACOTE_AUDIO_US / 1_000_000
            atraso = proximo - time.monotonic()
            if atraso > 0:
                self._parar.wait(atraso)
            else:
                proximo = time.monotonic()  # atrasado: não acumula latência


# --------------------------------------------------------------------- CLI

def _resolucao(texto: str) -> tuple[int, int]:
    try:
        l, a = texto.lower().split("x")
        return int(l), int(a)
    except ValueError as e:
        raise argparse.ArgumentTypeError("use LARGURAxALTURA, ex.: 1280x720") from e


def _pin(texto: str) -> str:
    if not (len(texto) == 6 and texto.isascii() and texto.isdigit()):
        raise argparse.ArgumentTypeError("o PIN deve ter exatamente 6 dígitos (ex.: 042917)")
    return texto


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Simulador de celular Galaxy S24 do CelCam Pro")
    ap.add_argument("--host", default="0.0.0.0", help="endereço de escuta (padrão 0.0.0.0)")
    ap.add_argument("--porta-video", type=int, default=PORTA_VIDEO)
    ap.add_argument("--porta-controle", type=int, default=PORTA_CONTROLE)
    ap.add_argument("--porta-audio", type=int, default=PORTA_AUDIO,
                    help="porta do canal de áudio (padrão 5546; 0 = efêmera)")
    ap.add_argument("--sem-audio", action="store_true",
                    help="desliga o canal de áudio (estado_sync sem o bloco 'audio')")
    ap.add_argument("--resolucao", type=_resolucao, default=(1920, 1080), help="ex.: 1280x720")
    ap.add_argument("--fps", type=int, default=30, choices=FPS_VALIDOS)
    ap.add_argument("--bitrate", type=int, default=5000, choices=BITRATES_KBPS, help="kbps")
    ap.add_argument("--rotacao", type=int, default=0, choices=(0, 90, 180, 270),
                    help="rotação do aparelho simulado (metadado dos frames)")
    ap.add_argument("--pin", type=_pin, default=None,
                    help="exige autenticação por PIN de 6 dígitos nas 3 portas, inclusive em loopback "
                         "(exceção do simulador; o app real isenta loopback)")
    ap.add_argument("--sem-hevc", action="store_true",
                    help="simula um aparelho que só codifica H.264")
    ap.add_argument("-v", "--verboso", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verboso else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    sim = SimuladorCelular(args.host, args.porta_video, args.porta_controle, args.rotacao,
                           (*args.resolucao, args.fps, args.bitrate),
                           porta_audio=None if args.sem_audio else args.porta_audio, pin=args.pin,
                           sem_hevc=args.sem_hevc)
    try:
        sim.iniciar()
    except OSError as e:
        print(f"Não foi possível abrir as portas: {e}", file=sys.stderr)
        return 1
    audio = f", áudio {sim.porta_audio}" if sim.porta_audio is not None else ""
    print(f"Simulador S24 no ar: controle {sim.porta_controle}, vídeo {sim.porta_video}{audio}. Ctrl+C para sair.")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        sim.parar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
