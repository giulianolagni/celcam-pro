"""Processamento de frames antes do preview e da webcam virtual.

Ordem (conforme PROTOCOLO.md): rotação horária do metadado do frame, depois
espelhamento (H/V) do ``estado_sync`` e por fim ajuste Fit/Fill para a saída
(16:9 por padrão) sem distorção. O grid nunca é desenhado aqui (apenas visual
no preview).
"""

from __future__ import annotations

from dataclasses import dataclass

import av
import numpy as np

FIT = "fit"
FILL = "fill"
LARGURA_PADRAO = 1920
ALTURA_PADRAO = 1080


@dataclass(frozen=True)
class RetanguloExibicao:
    """Retângulo (em pixels da saída) que a imagem ocupa. Pode extrapolar a saída no Fill."""

    x: float
    y: float
    largura: float
    altura: float


def dimensoes_apos_rotacao(largura: int, altura: int, rotacao_graus: int) -> tuple[int, int]:
    """Largura/altura da imagem depois de girar ``rotacao_graus`` (0/90/180/270)."""
    if rotacao_graus % 180 == 90:
        return altura, largura
    return largura, altura


def rotacionar(imagem: np.ndarray, rotacao_graus: int) -> np.ndarray:
    """Rotaciona no sentido **horário** (0/90/180/270)."""
    r = rotacao_graus % 360
    if r == 0:
        return imagem
    if r == 90:
        return np.rot90(imagem, k=-1)
    if r == 180:
        return np.rot90(imagem, k=2)
    if r == 270:
        return np.rot90(imagem, k=1)
    raise ValueError(f"rotação inválida: {rotacao_graus}")


def espelhar(imagem: np.ndarray, horizontal: bool, vertical: bool) -> np.ndarray:
    if horizontal:
        imagem = imagem[:, ::-1]
    if vertical:
        imagem = imagem[::-1, :]
    return imagem


def retangulo_exibicao(
    largura_src: int, altura_src: int, largura_dst: int, altura_dst: int, enquadramento: str
) -> RetanguloExibicao:
    """Região da saída ocupada pela imagem (sem distorção).

    Fit: caixa dentro da saída (letterbox/pillarbox). Fill: cobre a saída inteira e o
    retângulo extrapola a área visível (recorte central).
    """
    if min(largura_src, altura_src, largura_dst, altura_dst) <= 0:
        raise ValueError("dimensões devem ser positivas")
    if enquadramento == FILL:
        escala = max(largura_dst / largura_src, altura_dst / altura_src)
    else:
        escala = min(largura_dst / largura_src, altura_dst / altura_src)
    w = largura_src * escala
    h = altura_src * escala
    return RetanguloExibicao((largura_dst - w) / 2, (altura_dst - h) / 2, w, h)


def _redimensionar(imagem: np.ndarray, largura: int, altura: int) -> np.ndarray:
    if imagem.shape[1] == largura and imagem.shape[0] == altura:
        return imagem
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem), format="rgb24")
    return quadro.reformat(width=largura, height=altura, format="rgb24", interpolation="BILINEAR").to_ndarray()


def ajustar(imagem: np.ndarray, largura_dst: int, altura_dst: int, enquadramento: str) -> np.ndarray:
    """Ajusta ``imagem`` (HxWx3 uint8) à saída ``largura_dst x altura_dst`` sem distorcer."""
    alt_src, larg_src = imagem.shape[:2]
    if enquadramento == FILL:
        # recorta a região central com a proporção da saída e escala só ela
        escala = max(largura_dst / larg_src, altura_dst / alt_src)
        cw = min(larg_src, max(1, round(largura_dst / escala)))
        ch = min(alt_src, max(1, round(altura_dst / escala)))
        x0 = (larg_src - cw) // 2
        y0 = (alt_src - ch) // 2
        recorte = imagem[y0 : y0 + ch, x0 : x0 + cw]
        return _redimensionar(recorte, largura_dst, altura_dst)

    escala = min(largura_dst / larg_src, altura_dst / alt_src)
    nw = min(largura_dst, max(1, round(larg_src * escala)))
    nh = min(altura_dst, max(1, round(alt_src * escala)))
    redim = _redimensionar(imagem, nw, nh)
    if nw == largura_dst and nh == altura_dst:
        return redim
    saida = np.zeros((altura_dst, largura_dst, 3), dtype=np.uint8)
    x0 = (largura_dst - nw) // 2
    y0 = (altura_dst - nh) // 2
    saida[y0 : y0 + nh, x0 : x0 + nw] = redim
    return saida


class ProcessadorFrame:
    """Aplica rotação, espelhamento e Fit/Fill. Os parâmetros espelham o ``estado_sync``."""

    def __init__(
        self,
        largura_saida: int = LARGURA_PADRAO,
        altura_saida: int = ALTURA_PADRAO,
        enquadramento: str = FIT,
    ) -> None:
        self.largura_saida = largura_saida
        self.altura_saida = altura_saida
        self.enquadramento = enquadramento
        self.espelho_horizontal = False
        self.espelho_vertical = False

    def aplicar_estado(self, estado_sync: dict) -> None:
        """Atualiza espelho e enquadramento a partir de um ``estado_sync``."""
        espelho = estado_sync.get("espelho") or {}
        self.espelho_horizontal = bool(espelho.get("horizontal", False))
        self.espelho_vertical = bool(espelho.get("vertical", False))
        enq = (estado_sync.get("orientacao") or {}).get("enquadramento")
        if enq in (FIT, FILL):
            self.enquadramento = enq

    def processar(self, imagem: np.ndarray, rotacao_graus: int = 0) -> np.ndarray:
        """Retorna a imagem final ``altura_saida x largura_saida x 3`` (uint8, contígua)."""
        img = rotacionar(imagem, rotacao_graus)
        img = espelhar(img, self.espelho_horizontal, self.espelho_vertical)
        img = ajustar(img, self.largura_saida, self.altura_saida, self.enquadramento)
        return np.ascontiguousarray(img)
