"""Fundo virtual (desfoque, imagem, cor) e Chroma Key em NumPy + PyAV, sem Qt.

Nenhuma função altera as imagens recebidas.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import av
import numpy as np

from celcam.video.ia_modelos import SegmentadorPessoa
from celcam.video.processador import FILL, ajustar

MODOS_FUNDO = ("desligado", "desfoque", "imagem", "cor", "chroma")
_MODOS_IA = ("desfoque", "imagem", "cor")
COR_FUNDO_PADRAO = "#1e2430"
COR_CHROMA_VERDE = "#00b140"
COR_CHROMA_AZUL = "#0047bb"

PESO_MASCARA_NOVA = 0.7
PESO_MASCARA_ANTERIOR = 0.3

_FATOR_REDUCAO = 4
_RAIO_MAXIMO = 12
_LINHAS_POR_FAIXA = 32
# evita que o ruído de pixels quase pretos seja amplificado pela divisão pela luma
_LUMA_MINIMA = 8.0


def parsear_cor_hex(texto: str, padrao: str = COR_FUNDO_PADRAO) -> tuple[int, int, int]:
    """``#rrggbb`` → ``(r, g, b)``; texto inválido usa ``padrao``."""
    for candidato in (texto, padrao):
        if isinstance(candidato, str):
            digitos = candidato.strip().removeprefix("#")
            if len(digitos) == 6 and all(c in "0123456789abcdefABCDEF" for c in digitos):
                return int(digitos[:2], 16), int(digitos[2:4], 16), int(digitos[4:], 16)
    raise ValueError(f"cor inválida: {padrao!r}")


def gerar_fundo_cor(cor_hex: str, largura: int, altura: int) -> np.ndarray:
    return np.full((altura, largura, 3), parsear_cor_hex(cor_hex), dtype=np.uint8)


def _redimensionar(imagem: np.ndarray, largura: int, altura: int) -> np.ndarray:
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem), format="rgb24")
    return quadro.reformat(width=largura, height=altura, format="rgb24", interpolation="BILINEAR").to_ndarray()


def _media_movel(dados: np.ndarray, raio: int, eixo: int) -> np.ndarray:
    """Box blur 1D com bordas replicadas, custo independente do raio (soma acumulada)."""
    janela = 2 * raio + 1
    margens = [(0, 0)] * dados.ndim
    margens[eixo] = (raio + 1, raio)
    soma = np.cumsum(np.pad(dados, margens, mode="edge"), axis=eixo, dtype=np.int32)
    n = dados.shape[eixo]
    antes = [slice(None)] * dados.ndim
    depois = [slice(None)] * dados.ndim
    antes[eixo] = slice(0, n)
    depois[eixo] = slice(janela, janela + n)
    return (soma[tuple(depois)] - soma[tuple(antes)] + janela // 2) // janela


def desfocar_imagem(imagem: np.ndarray, intensidade: int = 60) -> np.ndarray:
    altura, largura = imagem.shape[:2]
    if intensidade <= 0:
        return imagem.copy()
    raio = max(1, round(min(intensidade, 100) / 100 * _RAIO_MAXIMO))
    reduzida = _redimensionar(
        imagem, max(1, largura // _FATOR_REDUCAO), max(1, altura // _FATOR_REDUCAO)
    ).astype(np.int32)
    for _ in range(3):
        reduzida = _media_movel(_media_movel(reduzida, raio, 0), raio, 1)
    return _redimensionar(reduzida.astype(np.uint8), largura, altura)


def _ycbcr(r, g, b):
    """BT.601 faixa completa, com Cb/Cr centrados em zero."""
    y = 0.299 * r + 0.587 * g + 0.114 * b
    return y, 0.564 * (b - y), 0.713 * (r - y)


def calcular_mascara_chroma(
    imagem_rgb: np.ndarray, cor_rgb: tuple[int, int, int], tolerancia: int = 35, suavizacao: int = 20
) -> np.ndarray:
    """``1.0`` = frente, ``0.0`` = fundo.

    A crominância é dividida pela luma, então a mesma tela na sombra continua
    sendo fundo. A distância é relativa à cor-chave (0 = igual, ~100 = neutro).
    Chave sem cor (preto/cinza/branco) usa a distância RGB.
    """
    pixels = imagem_rgb.astype(np.float32)
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    chave = tuple(float(c) for c in cor_rgb)
    yk, cbk, crk = _ycbcr(*chave)
    if np.hypot(cbk, crk) > 8.0:
        y, cb, cr = _ycbcr(r, g, b)
        y += _LUMA_MINIMA
        kb, kr = cbk / (yk + _LUMA_MINIMA), crk / (yk + _LUMA_MINIMA)
        cb /= y
        cr /= y
        cb -= kb
        cr -= kr
        distancia = np.sqrt(cb * cb + cr * cr)
        distancia *= np.float32(100.0 / np.hypot(kb, kr))
    else:
        distancia = np.sqrt((r - chave[0]) ** 2 + (g - chave[1]) ** 2 + (b - chave[2]) ** 2)
        distancia *= np.float32(100.0 / (255.0 * np.sqrt(3.0)))
    distancia -= np.float32(tolerancia)
    distancia /= np.float32(max(suavizacao, 0.5))
    return np.clip(distancia, 0.0, 1.0, out=distancia)


def suprimir_vazamento_chroma(
    imagem_rgb: np.ndarray, mascara: np.ndarray, cor_rgb: tuple[int, int, int]
) -> np.ndarray:
    """Limita o canal dominante da chave ao maior dos outros dois nas bordas (máscara < 1)."""
    saida = imagem_rgb.copy()
    canal = int(np.argmax(cor_rgb))
    if cor_rgb[canal] == sorted(cor_rgb)[1]:  # sem canal dominante
        return saida
    borda = (mascara > 0.0) & (mascara < 1.0)
    pixels = imagem_rgb[borda].astype(np.float32)
    outros = [i for i in range(3) if i != canal]
    excesso = np.maximum(pixels[:, canal] - pixels[:, outros].max(axis=1), 0.0)
    pixels[:, canal] -= excesso * (1.0 - mascara[borda])
    saida[borda] = (pixels + 0.5).astype(np.uint8)
    return saida


def compor_fundo(frente_rgb: np.ndarray, fundo_rgb: np.ndarray, mascara: np.ndarray) -> np.ndarray:
    """Composição alfa em inteiros (alfa de 8 bits)."""
    saida = np.empty_like(frente_rgb, order="C")
    # em faixas: os temporários cabem no cache da CPU em vez de ocupar o quadro inteiro
    for y in range(0, saida.shape[0], _LINHAS_POR_FAIXA):
        faixa = slice(y, y + _LINHAS_POR_FAIXA)
        alfa = (np.clip(mascara[faixa], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
        linhas = alfa.shape[0]
        # alfa repetido por canal: operandos 2D do mesmo formato, sem broadcast (usa SIMD)
        alfa = np.repeat(alfa, 3, axis=1).astype(np.uint16)
        mistura = frente_rgb[faixa].reshape(linhas, -1) * alfa
        mistura += fundo_rgb[faixa].reshape(linhas, -1) * (255 - alfa)
        # divisão por 255 com arredondamento usando só deslocamentos (não estoura uint16)
        mistura += 128
        mistura += mistura >> 8
        mistura >>= 8
        saida[faixa].reshape(linhas, -1)[...] = mistura
    return saida


@lru_cache(maxsize=2)
def _decodificar_fundo(caminho: str, mtime_ns: int, largura: int, altura: int) -> np.ndarray:
    with av.open(caminho) as recipiente:
        quadro = next(recipiente.decode(video=0))
        imagem = quadro.to_ndarray(format="rgb24")
    saida = np.ascontiguousarray(ajustar(imagem, largura, altura, FILL))
    saida.flags.writeable = False  # compartilhada pelo cache
    return saida


def carregar_imagem_fundo(caminho: Path, largura: int, altura: int) -> np.ndarray:
    """Imagem recortada (Fill) no tamanho pedido. Levanta exceção se ausente ou inválida."""
    return _decodificar_fundo(str(caminho), Path(caminho).stat().st_mtime_ns, largura, altura)


class ProcessadorFundoVirtual:
    """Aplica o modo de fundo configurado. ``segmentador`` pode ser atribuído depois."""

    def __init__(self, segmentador: SegmentadorPessoa | None = None) -> None:
        self.segmentador = segmentador
        self.fundo_modo = "desligado"
        self.desfoque_intensidade = 60
        self.fundo_imagem = ""
        self.fundo_cor = COR_FUNDO_PADRAO
        self.chroma_cor = COR_CHROMA_VERDE
        self.chroma_tolerancia = 35
        self.chroma_suavizacao = 20
        self._mascara: np.ndarray | None = None
        self._modo_mascara = ""
        self._imagem_com_falha: tuple | None = None

    def reiniciar(self) -> None:
        self._mascara = None
        self._imagem_com_falha = None

    def processar(self, imagem: np.ndarray) -> np.ndarray:
        modo = self.fundo_modo
        if modo != self._modo_mascara:
            self.reiniciar()
            self._modo_mascara = modo
        if modo == "chroma":
            chave = parsear_cor_hex(self.chroma_cor, COR_CHROMA_VERDE)
            mascara = self._mascara_chroma(imagem, chave)
            frente = suprimir_vazamento_chroma(imagem, mascara, chave)
            return compor_fundo(frente, self._fundo_estatico(imagem, usar_imagem=True), mascara)
        if modo not in _MODOS_IA or self.segmentador is None:
            return imagem
        mascara = self._suavizar(self.segmentador.segmentar(imagem))
        if modo == "desfoque":
            fundo = desfocar_imagem(imagem, self.desfoque_intensidade)
        else:
            fundo = self._fundo_estatico(imagem, usar_imagem=modo == "imagem")
        return compor_fundo(imagem, fundo, mascara)

    def _mascara_chroma(self, imagem: np.ndarray, chave: tuple[int, int, int]) -> np.ndarray:
        """Máscara calculada em meia resolução: em 1080p o cálculo cheio não cabe no quadro."""
        altura, largura = imagem.shape[:2]
        mascara = calcular_mascara_chroma(
            imagem[::2, ::2], chave, self.chroma_tolerancia, self.chroma_suavizacao
        )
        cinza = np.ascontiguousarray((mascara * 255.0 + 0.5).astype(np.uint8))
        quadro = av.VideoFrame.from_ndarray(cinza, format="gray")
        ampliado = quadro.reformat(width=largura, height=altura, format="gray", interpolation="BILINEAR")
        return ampliado.to_ndarray().astype(np.float32) / 255.0

    def _suavizar(self, nova: np.ndarray) -> np.ndarray:
        anterior = self._mascara
        if anterior is not None and anterior.shape == nova.shape:
            nova = PESO_MASCARA_NOVA * nova + PESO_MASCARA_ANTERIOR * anterior
        self._mascara = nova
        return nova

    def _fundo_estatico(self, imagem: np.ndarray, usar_imagem: bool) -> np.ndarray:
        """Imagem configurada, se válida; senão a cor de fundo."""
        altura, largura = imagem.shape[:2]
        if usar_imagem and self.fundo_imagem:
            pedido = (self.fundo_imagem, largura, altura)
            if pedido != self._imagem_com_falha:
                try:
                    return carregar_imagem_fundo(Path(self.fundo_imagem), largura, altura)
                except Exception:  # não tentar decodificar de novo a cada frame
                    self._imagem_com_falha = pedido
        return gerar_fundo_cor(self.fundo_cor, largura, altura)
