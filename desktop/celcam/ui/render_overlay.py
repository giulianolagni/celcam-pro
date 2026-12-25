"""Lower-third desenhado com Qt. Chamar somente na thread da UI."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath


def renderizar_lower_third_qt(
    titulo: str,
    subtitulo: str,
    largura_frame: int,
    altura_frame: int,
    cor_fundo: str,
    cor_texto: str,
    cor_destaque: str,
    opacidade: int,
) -> np.ndarray:
    """Card RGBA ``HxWx4`` (alfa não pré-multiplicado); ``(0, 0, 4)`` sem texto.

    A opacidade vale para o fundo do card; o texto e a barra ficam opacos.
    """
    linhas = []
    for texto, proporcao, minimo, negrito in (
        (titulo, 0.042, 12, True),
        (subtitulo, 0.028, 10, False),
    ):
        if texto.strip():
            fonte = QFont("Segoe UI")
            fonte.setPixelSize(max(minimo, round(altura_frame * proporcao)))
            fonte.setBold(negrito)
            linhas.append((texto.strip(), fonte, QFontMetrics(fonte)))
    if not linhas:
        return np.zeros((0, 0, 4), dtype=np.uint8)

    margem = max(6, round(altura_frame * 0.015))
    barra = max(3, round(altura_frame * 0.008))
    disponivel = max(1, round(largura_frame * 0.7) - barra - 2 * margem)
    textos = [
        metrica.elidedText(texto, Qt.TextElideMode.ElideRight, disponivel)
        for texto, _, metrica in linhas
    ]
    largura_texto = max(m.horizontalAdvance(t) for t, (_, _, m) in zip(textos, linhas))
    largura = barra + 2 * margem + largura_texto + 2
    altura = 2 * margem + sum(m.height() for _, _, m in linhas)

    imagem = QImage(largura, altura, QImage.Format.Format_RGBA8888)
    imagem.fill(Qt.GlobalColor.transparent)
    pintor = QPainter(imagem)
    try:
        pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
        pintor.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        contorno = QPainterPath()
        raio = margem * 0.8
        contorno.addRoundedRect(QRectF(0, 0, largura, altura), raio, raio)
        pintor.setClipPath(contorno)
        fundo = QColor(cor_fundo)
        fundo.setAlphaF(opacidade / 100.0)
        pintor.fillRect(0, 0, largura, altura, fundo)
        pintor.fillRect(0, 0, barra, altura, QColor(cor_destaque))
        pintor.setPen(QColor(cor_texto))
        y = margem
        for texto, (_, fonte, metrica) in zip(textos, linhas):
            pintor.setFont(fonte)
            pintor.drawText(barra + margem, y + metrica.ascent(), texto)
            y += metrica.height()
    finally:
        pintor.end()

    passo = imagem.bytesPerLine()
    dados = np.frombuffer(imagem.constBits(), dtype=np.uint8, count=passo * altura)
    # .copy(): o array não pode depender da memória do QImage.
    return dados.reshape(altura, passo)[:, : largura * 4].reshape(altura, largura, 4).copy()
