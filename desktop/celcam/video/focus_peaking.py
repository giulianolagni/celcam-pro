"""Focus Peaking: destaca bordas em foco sobre o preview. Lógica pura (NumPy), sem Qt.

É um auxílio visual só do PC: nunca vai para a webcam virtual nem para gravações.
"""

from __future__ import annotations

import numpy as np


def aplicar_focus_peaking(
    imagem: np.ndarray, limiar: int = 85, cor: tuple[int, int, int] = (0, 255, 100)
) -> np.ndarray:
    """Cópia RGB ``uint8`` contígua de ``imagem`` com as bordas (Sobel 3x3) pintadas de ``cor``."""
    saida = np.array(imagem, dtype=np.uint8, order="C", copy=True)
    altura, largura = saida.shape[:2]
    if altura < 3 or largura < 3:
        return saida
    # Luminância inteira aproximada (máximo 253: cabe em uint8; o gradiente cabe em int16).
    lum = ((saida[..., 0] >> 2) + (saida[..., 1] >> 1) + (saida[..., 2] >> 2)).astype(np.int16)
    cima, meio, baixo = lum[:-2], lum[1:-1], lum[2:]
    gx = (cima[:, 2:] + 2 * meio[:, 2:] + baixo[:, 2:]) - (cima[:, :-2] + 2 * meio[:, :-2] + baixo[:, :-2])
    gy = (baixo[:, :-2] + 2 * baixo[:, 1:-1] + baixo[:, 2:]) - (cima[:, :-2] + 2 * cima[:, 1:-1] + cima[:, 2:])
    saida[1:-1, 1:-1][np.abs(gx) + np.abs(gy) >= limiar] = cor
    return saida
