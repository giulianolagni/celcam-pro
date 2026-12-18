"""Frame de "sem sinal": fundo preto com texto centralizado, gerado só com NumPy.

Evita a tela verde listrada padrão do UnityCapture quando o celular não envia
vídeo. Sem Qt (fonte bitmap 5x7 embutida), portanto seguro em qualquer thread e
em testes sem ``QApplication``.
"""

from __future__ import annotations

import numpy as np

TITULO = "CelCam Pro"
SUBTITULO = "Sem sinal - aguardando celular"
TITULO_PAUSA = "CAMERA PAUSADA"  # fonte 5x7 sem acentos: "Câmera pausada" vira "CAMERA PAUSADA"
SUBTITULO_PAUSA = "VOLTO JA"  # "Volto já" sem acento pela mesma razão

# Glifos 5x7 (linhas de cima para baixo; '#' = pixel aceso).
_GLIFOS: dict[str, tuple[str, ...]] = {
    " ": ("     ",) * 7,
    "-": ("     ", "     ", "     ", "#####", "     ", "     ", "     "),
    "A": (" ### ", "#   #", "#   #", "#####", "#   #", "#   #", "#   #"),
    "C": (" ####", "#    ", "#    ", "#    ", "#    ", "#    ", " ####"),
    "D": ("#### ", "#   #", "#   #", "#   #", "#   #", "#   #", "#### "),
    "E": ("#####", "#    ", "#    ", "#### ", "#    ", "#    ", "#####"),
    "G": (" ####", "#    ", "#    ", "# ###", "#   #", "#   #", " ####"),
    "I": ("#####", "  #  ", "  #  ", "  #  ", "  #  ", "  #  ", "#####"),
    "J": ("    #", "    #", "    #", "    #", "#   #", "#   #", " ### "),
    "L": ("#    ", "#    ", "#    ", "#    ", "#    ", "#    ", "#####"),
    "M": ("#   #", "## ##", "# # #", "# # #", "#   #", "#   #", "#   #"),
    "N": ("#   #", "##  #", "# # #", "#  ##", "#   #", "#   #", "#   #"),
    "O": (" ### ", "#   #", "#   #", "#   #", "#   #", "#   #", " ### "),
    "P": ("#### ", "#   #", "#   #", "#### ", "#    ", "#    ", "#    "),
    "R": ("#### ", "#   #", "#   #", "#### ", "# #  ", "#  # ", "#   #"),
    "S": (" ####", "#    ", "#    ", " ### ", "    #", "    #", "#### "),
    "T": ("#####", "  #  ", "  #  ", "  #  ", "  #  ", "  #  ", "  #  "),
    "U": ("#   #", "#   #", "#   #", "#   #", "#   #", "#   #", " ### "),
    "V": ("#   #", "#   #", "#   #", "#   #", "#   #", " # # ", "  #  "),
}


def _mascara_texto(texto: str, escala: int) -> np.ndarray:
    """Máscara booleana (altura x largura) do texto na escala dada."""
    colunas: list[np.ndarray] = []
    for ch in texto.upper():
        glifo = _GLIFOS.get(ch, _GLIFOS[" "])
        m = np.array([[c == "#" for c in linha] for linha in glifo], dtype=bool)
        colunas.append(m)
        colunas.append(np.zeros((7, 1), dtype=bool))  # espaçamento entre letras
    base = np.hstack(colunas[:-1]) if colunas else np.zeros((7, 1), dtype=bool)
    return np.kron(base, np.ones((escala, escala), dtype=bool)).astype(bool)


def _escala_para(texto: str, largura: int, fracao_largura: float, max_altura: int) -> int:
    larg_base = len(texto) * 6 - 1
    escala = int(largura * fracao_largura) // max(1, larg_base)
    return max(1, min(escala, max_altura // 7))


def _gerar_frame_texto(largura: int, altura: int, titulo: str, subtitulo: str) -> np.ndarray:
    """RGB uint8 (altura x largura x 3): fundo preto, título e subtítulo centralizados."""
    largura, altura = max(1, int(largura)), max(1, int(altura))
    img = np.zeros((altura, largura, 3), dtype=np.uint8)

    esc_t = _escala_para(titulo, largura, 0.5, altura // 5)
    esc_s = _escala_para(subtitulo, largura, 0.7, altura // 10)
    m_t = _mascara_texto(titulo, esc_t)
    m_s = _mascara_texto(subtitulo, esc_s)

    espaco = 4 * esc_s
    total = m_t.shape[0] + espaco + m_s.shape[0]
    y = max(0, (altura - total) // 2)
    for mascara, cor in ((m_t, 235), (m_s, 150)):
        h, w = mascara.shape
        x = max(0, (largura - w) // 2)
        recorte = mascara[: max(0, altura - y), :largura]
        rh, rw = recorte.shape
        if rh and rw:
            img[y : y + rh, x : x + rw][recorte] = cor
        y += h + espaco
    return img


def gerar_frame_sem_sinal(largura: int, altura: int) -> np.ndarray:
    """RGB uint8 (altura x largura x 3): "sem sinal" enquanto o celular não envia vídeo."""
    return _gerar_frame_texto(largura, altura, TITULO, SUBTITULO)


def gerar_frame_pausa(largura: int, altura: int) -> np.ndarray:
    """RGB uint8 (altura x largura x 3): "Câmera pausada / Volto já" (modo privacidade)."""
    return _gerar_frame_texto(largura, altura, TITULO_PAUSA, SUBTITULO_PAUSA)
