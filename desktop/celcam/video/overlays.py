"""Overlays sobre a imagem: moldura, logo e texto (lower-third).

Puro NumPy + PyAV, sem Qt. A imagem é RGB ``uint8`` ``HxWx3``, as camadas são
RGBA ``uint8`` com alfa não pré-multiplicado, e nenhuma função pública altera a
entrada.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

import av
import numpy as np

_log = logging.getLogger(__name__)

POSICOES_LOGO = ("superior_esquerdo", "superior_direito", "inferior_esquerdo", "inferior_direito")
POSICOES_TEXTO = (
    "inferior_esquerdo",
    "inferior_centro",
    "inferior_direito",
    "superior_esquerdo",
    "superior_centro",
    "superior_direito",
)
MODOS_MOLDURA = ("desligada", "solida", "imagem")

MAX_TITULO = 80
MAX_SUBTITULO = 100

_COR_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_BLOCO_LINHAS = 36
_BLOCO_COLUNAS = 64


# --- Configuração -----------------------------------------------------------


def _inteiro(valor: object, padrao: int, minimo: int, maximo: int) -> int:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return padrao
    if isinstance(valor, float):
        if not math.isfinite(valor):
            return padrao
        valor = round(valor)
    return max(minimo, min(maximo, valor))


@dataclass(frozen=True)
class ConfigOverlays:
    """Configuração dos overlays. Por padrão tudo desligado."""

    logo_ativo: bool = False
    logo_caminho: str = ""
    logo_posicao: str = "superior_direito"
    logo_escala_pct: int = 15
    logo_opacidade: int = 90
    texto_ativo: bool = False
    texto_titulo: str = ""
    texto_subtitulo: str = ""
    texto_posicao: str = "inferior_esquerdo"
    texto_cor_fundo: str = "#111827"
    texto_cor_texto: str = "#ffffff"
    texto_cor_destaque: str = "#3b82f6"
    texto_opacidade: int = 85
    moldura_modo: str = "desligada"
    moldura_cor: str = "#3b82f6"
    moldura_espessura: int = 10
    moldura_imagem: str = ""
    moldura_opacidade: int = 100

    @classmethod
    def de_dict(cls, d: object) -> "ConfigOverlays":
        if not isinstance(d, dict):
            return cls()
        p = cls()

        def logico(chave: str) -> bool:
            valor = d.get(chave)
            return valor if isinstance(valor, bool) else getattr(p, chave)

        def texto(chave: str, maximo: int | None = None) -> str:
            valor = d.get(chave)
            return valor[:maximo] if isinstance(valor, str) else getattr(p, chave)

        def opcao(chave: str, opcoes: tuple[str, ...]) -> str:
            valor = d.get(chave)
            return valor if isinstance(valor, str) and valor in opcoes else getattr(p, chave)

        def cor(chave: str) -> str:
            valor = d.get(chave)
            valido = isinstance(valor, str) and _COR_HEX.fullmatch(valor)
            return valor.lower() if valido else getattr(p, chave)

        def numero(chave: str, minimo: int, maximo: int) -> int:
            return _inteiro(d.get(chave), getattr(p, chave), minimo, maximo)

        return cls(
            logo_ativo=logico("logo_ativo"),
            logo_caminho=texto("logo_caminho"),
            logo_posicao=opcao("logo_posicao", POSICOES_LOGO),
            logo_escala_pct=numero("logo_escala_pct", 5, 40),
            logo_opacidade=numero("logo_opacidade", 10, 100),
            texto_ativo=logico("texto_ativo"),
            texto_titulo=texto("texto_titulo", MAX_TITULO),
            texto_subtitulo=texto("texto_subtitulo", MAX_SUBTITULO),
            texto_posicao=opcao("texto_posicao", POSICOES_TEXTO),
            texto_cor_fundo=cor("texto_cor_fundo"),
            texto_cor_texto=cor("texto_cor_texto"),
            texto_cor_destaque=cor("texto_cor_destaque"),
            texto_opacidade=numero("texto_opacidade", 20, 100),
            moldura_modo=opcao("moldura_modo", MODOS_MOLDURA),
            moldura_cor=cor("moldura_cor"),
            moldura_espessura=numero("moldura_espessura", 2, 40),
            moldura_imagem=texto("moldura_imagem"),
            moldura_opacidade=numero("moldura_opacidade", 10, 100),
        )

    def para_dict(self) -> dict:
        return asdict(self)

    @property
    def logo_visivel(self) -> bool:
        return self.logo_ativo and bool(self.logo_caminho)

    @property
    def texto_visivel(self) -> bool:
        return self.texto_ativo and bool(self.texto_titulo.strip() or self.texto_subtitulo.strip())

    @property
    def moldura_visivel(self) -> bool:
        return self.moldura_modo == "solida" or (
            self.moldura_modo == "imagem" and bool(self.moldura_imagem)
        )

    @property
    def ativo(self) -> bool:
        return self.moldura_visivel or self.logo_visivel or self.texto_visivel


# --- Composição -------------------------------------------------------------


def _misturar(destino: np.ndarray, cor: np.ndarray, alfa: np.ndarray) -> None:
    """Blend inteiro no próprio ``destino``; exato em alfa 0 e 255."""
    soma = destino.astype(np.uint16)
    soma *= 255 - alfa
    soma += cor.astype(np.uint16) * alfa
    soma += 128
    soma += soma >> 8
    soma >>= 8
    destino[...] = soma


def _compor_em(destino: np.ndarray, camada: np.ndarray, x: int, y: int) -> None:
    """Compõe ``camada`` em ``destino`` (in-place), recortando o que sair do frame."""
    altura, largura = destino.shape[:2]
    x0, y0 = max(x, 0), max(y, 0)
    x1 = min(x + camada.shape[1], largura)
    y1 = min(y + camada.shape[0], altura)
    if x0 >= x1 or y0 >= y1:
        return
    recorte = camada[y0 - y : y1 - y, x0 - x : x1 - x]
    regiao = destino[y0:y1, x0:x1]
    # Alfa repetido por canal: bem mais rápido que o broadcast (h, w, 1).
    alfa = recorte[..., 3].astype(np.uint16).repeat(3).reshape(regiao.shape)
    _misturar(regiao, recorte[..., :3], alfa)


def compor_overlay_rgba(
    imagem_rgb: np.ndarray, camada_rgba: np.ndarray, x: int, y: int
) -> np.ndarray:
    saida = imagem_rgb.copy()
    _compor_em(saida, camada_rgba, x, y)
    return saida


def _com_opacidade(camada: np.ndarray, opacidade: int) -> np.ndarray:
    if opacidade >= 100:
        return camada
    saida = camada.copy()
    saida[..., 3] = (camada[..., 3].astype(np.uint16) * opacidade + 50) // 100
    saida.flags.writeable = False
    return saida


def _regioes_visiveis(camada: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Retângulos ``(x0, y0, x1, y1)``, em blocos, que têm algum pixel com alfa > 0."""
    alfa = camada[..., 3]
    altura, largura = alfa.shape
    linhas = range(0, altura, _BLOCO_LINHAS)
    colunas = range(0, largura, _BLOCO_COLUNAS)
    abertas: dict[tuple[int, int], int] = {}  # (x0, x1) -> y0
    regioes = []
    for y in [*linhas, altura]:
        trechos: list[tuple[int, int]] = []
        if y < altura:
            for x in colunas:
                if not alfa[y : y + _BLOCO_LINHAS, x : x + _BLOCO_COLUNAS].any():
                    continue
                fim = min(x + _BLOCO_COLUNAS, largura)
                if trechos and trechos[-1][1] == x:
                    trechos[-1] = (trechos[-1][0], fim)
                else:
                    trechos.append((x, fim))
        for trecho in [t for t in abertas if t not in trechos]:
            regioes.append((trecho[0], abertas.pop(trecho), trecho[1], y))
        for trecho in trechos:
            abertas.setdefault(trecho, y)
    return regioes


# --- Imagens do disco -------------------------------------------------------


def _ler_imagem(caminho: str, dimensionar: Callable[[int, int], tuple[int, int]]) -> np.ndarray:
    with av.open(caminho) as arquivo:
        quadro = next(arquivo.decode(video=0), None)
        if quadro is None:
            raise ValueError("Imagem sem quadros")
        largura, altura = dimensionar(quadro.width, quadro.height)
        original = quadro.reformat(format="rgba").to_ndarray()
    # Redimensiona com alfa pré-multiplicado: o RGB dos pixels transparentes
    # (em geral preto) não pode vazar para as bordas.
    alfa = original[..., 3:].astype(np.uint16)
    transparente = bool((alfa < 255).any())
    if transparente:
        original = original.copy()
        original[..., :3] = (original[..., :3] * alfa + 127) // 255
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(original), format="rgba")
    rgba = quadro.reformat(
        width=largura, height=altura, format="rgba", interpolation="BICUBIC"
    ).to_ndarray()
    rgba = np.array(rgba)  # cópia própria e contígua
    if transparente:
        alfa = rgba[..., 3:].astype(np.uint32)
        cor = (rgba[..., :3] * np.uint32(255) + alfa // 2) // np.maximum(alfa, 1)
        rgba[..., :3] = np.minimum(cor, 255)
    rgba.flags.writeable = False
    return rgba


@lru_cache(maxsize=4)
def _overlay_cache(caminho: str, mtime_ns: int, largura_alvo: int, altura_max: int) -> np.ndarray:
    def dimensionar(largura: int, altura: int) -> tuple[int, int]:
        escala = min(largura_alvo / largura, altura_max / altura)
        return max(1, round(largura * escala)), max(1, round(altura * escala))

    return _ler_imagem(caminho, dimensionar)


def carregar_overlay_rgba(caminho: Path, largura_alvo: int, altura_max: int) -> np.ndarray:
    """Logo em RGBA, mantendo a proporção. Cache por ``(caminho, mtime_ns, tamanho)``."""
    mtime = Path(caminho).stat().st_mtime_ns
    return _overlay_cache(str(caminho), mtime, largura_alvo, altura_max)


@lru_cache(maxsize=2)
def _moldura_cache(caminho: str, mtime_ns: int, largura: int, altura: int) -> np.ndarray:
    return _ler_imagem(caminho, lambda _l, _a: (largura, altura))


def carregar_moldura_rgba(caminho: Path, largura: int, altura: int) -> np.ndarray:
    """Moldura em RGBA esticada ao tamanho do frame."""
    mtime = Path(caminho).stat().st_mtime_ns
    return _moldura_cache(str(caminho), mtime, largura, altura)


# --- Lower-third sem Qt -----------------------------------------------------

# Fonte 5x7 de 0x20 (espaço) a 0x5F (_): 5 colunas por glifo, bit 0 no topo.
_FONTE = bytes.fromhex(
    # espaço ! " # $ % & '
    "0000000000 00005f0000 0007000700 147f147f14 242a7f2a12 2313086462 3649552250 0005030000 "
    # ( ) * + , - . /
    "001c224100 0041221c00 082a1c2a08 08083e0808 0050300000 0808080808 0060600000 2010080402 "
    # 0 1 2 3 4 5 6 7
    "3e5149453e 00427f4000 4261514946 2141454b31 1814127f10 2745454539 3c4a494930 0171090503 "
    # 8 9 : ; < = > ?
    "3649494936 064949291e 0036360000 0056360000 0008142241 1414141414 4122140800 0201510906 "
    # @ A B C D E F G
    "324979413e 7e1111117e 7f49494936 3e41414122 7f4141221c 7f49494941 7f09090101 3e41415132 "
    # H I J K L M N O
    "7f0808087f 00417f4100 2040413f01 7f08142241 7f40404040 7f0204027f 7f0408107f 3e4141413e "
    # P Q R S T U V W
    "7f09090906 3e4151215e 7f09192946 4649494931 01017f0101 3f4040403f 1f2040201f 7f2018207f "
    # X Y Z [ \ ] ^ _
    "6314081463 0304780403 6151494543 00007f4141 0204081020 41417f0000 0402010204 4040404040"
)


def _sem_acentos(texto: str) -> str:
    texto = texto.replace("—", "-").replace("–", "-")
    base = unicodedata.normalize("NFKD", texto)
    limpo = "".join(c for c in base if not unicodedata.combining(c)).upper()
    return "".join(c if " " <= c <= "_" else "?" for c in limpo)


def _mascara_texto(texto: str, escala: int, max_caracteres: int) -> np.ndarray:
    texto = _sem_acentos(texto)
    if len(texto) > max_caracteres:
        texto = texto[: max(0, max_caracteres - 3)] + "..."
    colunas = bytearray()
    for caractere in texto:
        inicio = (ord(caractere) - 0x20) * 5
        colunas += _FONTE[inicio : inicio + 5] + b"\0"
    bits = np.frombuffer(bytes(colunas[:-1]), dtype=np.uint8)
    mascara = ((bits[None, :] >> np.arange(7, dtype=np.uint8)[:, None]) & 1).astype(bool)
    return mascara.repeat(escala, axis=0).repeat(escala, axis=1)


def _rgb(cor: str) -> tuple[int, int, int]:
    return int(cor[1:3], 16), int(cor[3:5], 16), int(cor[5:7], 16)


def renderizar_lower_third_simples(
    titulo: str,
    subtitulo: str,
    largura_frame: int,
    altura_frame: int,
    cor_fundo: str = "#111827",
    cor_texto: str = "#ffffff",
    cor_destaque: str = "#3b82f6",
    opacidade: int = 85,
) -> np.ndarray:
    """Card RGBA com fonte bitmap (sem acentos); ``(0, 0, 4)`` se não houver texto."""
    linhas = [
        (texto.strip(), max(1, round(altura_frame * proporcao / 7)))
        for texto, proporcao in ((titulo, 0.036), (subtitulo, 0.024))
        if texto.strip()
    ]
    if not linhas:
        return np.zeros((0, 0, 4), dtype=np.uint8)
    margem = max(4, round(altura_frame * 0.015))
    barra = max(3, round(altura_frame * 0.008))
    disponivel = max(1, round(largura_frame * 0.7) - barra - 2 * margem)
    mascaras = [
        _mascara_texto(texto, escala, max(4, disponivel // (6 * escala))) for texto, escala in linhas
    ]
    vao = margem // 2
    altura = 2 * margem + sum(m.shape[0] for m in mascaras) + vao * (len(mascaras) - 1)
    largura = barra + 2 * margem + max(m.shape[1] for m in mascaras)

    card = np.empty((altura, largura, 4), dtype=np.uint8)
    card[:] = (*_rgb(cor_fundo), round(opacidade * 2.55))
    card[:, :barra] = (*_rgb(cor_destaque), 255)
    y = margem
    for mascara in mascaras:
        x = barra + margem
        card[y : y + mascara.shape[0], x : x + mascara.shape[1]][mascara] = (*_rgb(cor_texto), 255)
        y += mascara.shape[0] + vao
    return card


# --- Orquestrador -----------------------------------------------------------


def _posicionar(
    posicao: str, frame_l: int, frame_a: int, largura: int, altura: int
) -> tuple[int, int]:
    margem = round(min(frame_l, frame_a) * 0.03)
    vertical, horizontal = posicao.split("_")
    y = margem if vertical == "superior" else frame_a - altura - margem
    if horizontal == "esquerdo":
        x = margem
    elif horizontal == "direito":
        x = frame_l - largura - margem
    else:
        x = (frame_l - largura) // 2
    return x, y


class ProcessadorOverlays:
    """Aplica Moldura → Logo → Texto/Lower-Third."""

    def __init__(self) -> None:
        self._camada_texto: tuple[tuple, np.ndarray] | None = None
        self._texto_simples: tuple[tuple, np.ndarray] | None = None
        self._logo: tuple[np.ndarray, int, np.ndarray] | None = None
        self._moldura: tuple[np.ndarray, int, np.ndarray, list] | None = None
        self._caminhos = ("", "")
        self._falhas: set[str] = set()

    def definir_camada_texto(self, chave: tuple, camada_rgba: np.ndarray | None) -> None:
        """Injeta o card pré-renderizado (``None`` volta ao fallback). Thread-safe."""
        if camada_rgba is None:
            self._camada_texto = None
            return
        if self._camada_texto is not None and self._camada_texto[0] == chave:
            return
        copia = np.array(camada_rgba, dtype=np.uint8)
        copia.flags.writeable = False
        self._camada_texto = (chave, copia)  # troca de referência: atômica

    def processar(self, imagem_rgb: np.ndarray, config: ConfigOverlays) -> np.ndarray:
        caminhos = (config.logo_caminho, config.moldura_imagem)
        if caminhos != self._caminhos:
            self._caminhos = caminhos
            self._falhas.clear()
        if not config.ativo:
            return imagem_rgb

        saida: np.ndarray | None = None

        def destino() -> np.ndarray:  # uma única cópia para as três camadas
            nonlocal saida
            if saida is None:
                saida = imagem_rgb.copy()
            return saida

        altura, largura = imagem_rgb.shape[:2]
        if config.moldura_visivel:
            if config.moldura_modo == "solida":
                self._moldura_solida(destino(), config)
            else:
                self._moldura_png(destino, largura, altura, config)
        if config.logo_visivel:
            self._aplicar_logo(destino, largura, altura, config)
        if config.texto_visivel:
            card = self._card_texto(largura, altura, config)
            x, y = _posicionar(config.texto_posicao, largura, altura, card.shape[1], card.shape[0])
            _compor_em(destino(), card, x, y)
        return imagem_rgb if saida is None else saida

    def _moldura_solida(self, imagem: np.ndarray, config: ConfigOverlays) -> None:
        altura, largura = imagem.shape[:2]
        e = min(config.moldura_espessura, altura // 2, largura // 2)
        cor = np.array(_rgb(config.moldura_cor), dtype=np.uint8)
        alfa = np.uint16(round(config.moldura_opacidade * 2.55))
        # Laterais só entre as faixas horizontais: os cantos não recebem blend duplo.
        for faixa in (
            imagem[:e],
            imagem[altura - e :],
            imagem[e : altura - e, :e],
            imagem[e : altura - e, largura - e :],
        ):
            if config.moldura_opacidade >= 100:
                faixa[...] = cor
            else:
                _misturar(faixa, cor, alfa)

    def _carregar(self, caminho: str, carregar: Callable[[], np.ndarray]) -> np.ndarray | None:
        if caminho in self._falhas:
            return None
        try:
            return carregar()
        except Exception as erro:  # arquivo ausente, corrompido ou sem decodificador
            self._falhas.add(caminho)
            _log.warning("Imagem de overlay ignorada (%s): %s", caminho, erro)
            return None

    def _moldura_png(
        self,
        destino: Callable[[], np.ndarray],
        largura: int,
        altura: int,
        config: ConfigOverlays,
    ) -> None:
        caminho = config.moldura_imagem
        original = self._carregar(
            caminho, lambda: carregar_moldura_rgba(Path(caminho), largura, altura)
        )
        if original is None:
            return
        cache = self._moldura
        if cache is None or cache[0] is not original or cache[1] != config.moldura_opacidade:
            camada = _com_opacidade(original, config.moldura_opacidade)
            cache = (original, config.moldura_opacidade, camada, _regioes_visiveis(camada))
            self._moldura = cache
        _, _, camada, regioes = cache
        for x0, y0, x1, y1 in regioes:
            _compor_em(destino(), camada[y0:y1, x0:x1], x0, y0)

    def _aplicar_logo(
        self,
        destino: Callable[[], np.ndarray],
        largura: int,
        altura: int,
        config: ConfigOverlays,
    ) -> None:
        caminho = config.logo_caminho
        largura_alvo = max(1, round(largura * config.logo_escala_pct / 100))
        altura_max = max(1, altura - 2 * round(min(largura, altura) * 0.03))
        original = self._carregar(
            caminho, lambda: carregar_overlay_rgba(Path(caminho), largura_alvo, altura_max)
        )
        if original is None:
            return
        cache = self._logo
        if cache is None or cache[0] is not original or cache[1] != config.logo_opacidade:
            camada = _com_opacidade(original, config.logo_opacidade)
            cache = self._logo = (original, config.logo_opacidade, camada)
        camada = cache[2]
        x, y = _posicionar(config.logo_posicao, largura, altura, camada.shape[1], camada.shape[0])
        _compor_em(destino(), camada, x, y)

    def _card_texto(self, largura: int, altura: int, config: ConfigOverlays) -> np.ndarray:
        injetada = self._camada_texto
        if injetada is not None:
            return injetada[1]
        chave = (
            config.texto_titulo,
            config.texto_subtitulo,
            largura,
            altura,
            config.texto_cor_fundo,
            config.texto_cor_texto,
            config.texto_cor_destaque,
            config.texto_opacidade,
        )
        if self._texto_simples is None or self._texto_simples[0] != chave:
            self._texto_simples = (chave, renderizar_lower_third_simples(*chave))
        return self._texto_simples[1]
