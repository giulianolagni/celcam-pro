"""Tema escuro técnico do Desktop (espelha os tokens do app Android).

Tokens: grid de 4/8/16/24 px, raios 12 (card) / 8 (interno) / 4 (selo), acento só em
estado ativo, header = superfície + borda sutil, números em fonte monoespaçada (``tnum``).
"""

from __future__ import annotations

from PySide6.QtGui import QFont, QFontDatabase

# Cores
FUNDO = "#0E0F11"
SUPERFICIE = "#16181B"
SUPERFICIE_ALTA = "#1E2124"
CONTORNO = "#2A2D32"
TEXTO = "#E6E8EB"
TEXTO_SECUNDARIO = "#8B9099"
ACENTO = "#4DA3FF"
ACENTO_TEXTO = "#06121F"
AVISO = "#E0A93B"
ERRO = "#E5534B"
OK = "#4CC38A"

# Espaços e raios
ESPACO_P = 4
ESPACO_M = 8
ESPACO_G = 16
ESPACO_XG = 24
RAIO_CARD = 12
RAIO_INTERNO = 8
RAIO_SELO = 4


def fonte_tabular(tamanho_pt: int = 10) -> QFont:
    """Fonte monoespaçada para números dinâmicos (FPS, latência, bitrate...)."""
    fonte = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    fonte.setPointSize(tamanho_pt)
    return fonte


FOLHA_ESTILO = f"""
QWidget {{ background: {FUNDO}; color: {TEXTO}; font-size: 10pt; }}
QMainWindow, QStatusBar {{ background: {FUNDO}; }}
QStatusBar {{ border-top: 1px solid {CONTORNO}; }}
QStatusBar::item {{ border: none; }}
QLabel {{ background: transparent; }}
QLabel[secundario="true"] {{ color: {TEXTO_SECUNDARIO}; }}
QFrame[card="true"] {{
    background: {SUPERFICIE}; border: 1px solid {CONTORNO}; border-radius: {RAIO_CARD}px;
}}
QFrame[card="true"] QLabel, QFrame[card="true"] QCheckBox {{ background: transparent; }}
QLabel[titulo="true"] {{ color: {TEXTO_SECUNDARIO}; font-size: 8pt; font-weight: 600; letter-spacing: 1px; }}
QLabel[numero="true"] {{ font-family: Consolas, "Cascadia Mono", "DejaVu Sans Mono", monospace; }}
QFrame#banner {{ background: {SUPERFICIE}; border: 1px solid {CONTORNO}; border-radius: {RAIO_INTERNO}px; }}
QFrame#banner[nivel="aviso"] {{ border-color: {AVISO}; }}
QFrame#banner[nivel="critico"] {{ border-color: {ERRO}; }}
QFrame#banner[nivel="ok"] {{ border-color: {CONTORNO}; }}
QProgressBar {{ background: {SUPERFICIE_ALTA}; border: 1px solid {CONTORNO}; border-radius: {RAIO_SELO}px; }}
QProgressBar::chunk {{ background: {ACENTO}; border-radius: {RAIO_SELO}px; }}
QPushButton {{
    background: {SUPERFICIE_ALTA}; border: 1px solid {CONTORNO}; border-radius: {RAIO_INTERNO}px;
    padding: 6px 12px; color: {TEXTO};
}}
QPushButton:hover {{ border-color: {TEXTO_SECUNDARIO}; }}
QPushButton:disabled {{ color: {TEXTO_SECUNDARIO}; background: {SUPERFICIE}; }}
QPushButton:checked {{ border-color: {ACENTO}; color: {ACENTO}; }}
QPushButton[principal="true"] {{ background: {ACENTO}; color: {ACENTO_TEXTO}; border-color: {ACENTO}; font-weight: 600; }}
QPushButton[principal="true"]:disabled {{ background: {SUPERFICIE_ALTA}; color: {TEXTO_SECUNDARIO}; border-color: {CONTORNO}; }}
QComboBox, QLineEdit, QListWidget {{
    background: {SUPERFICIE_ALTA}; border: 1px solid {CONTORNO}; border-radius: {RAIO_INTERNO}px; padding: 4px 8px;
}}
QComboBox QAbstractItemView {{ background: {SUPERFICIE_ALTA}; selection-background-color: {CONTORNO}; }}
QListWidget::item {{ padding: 4px 8px; border-radius: {RAIO_SELO}px; }}
QListWidget::item:selected {{ background: {CONTORNO}; color: {ACENTO}; }}
QSlider::groove:horizontal {{ height: 4px; background: {CONTORNO}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACENTO}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -6px 0; border-radius: 7px; background: {TEXTO}; }}
QSlider::handle:horizontal:disabled {{ background: {TEXTO_SECUNDARIO}; }}
QScrollArea {{ border: none; }}
QScrollBar:vertical {{ background: {FUNDO}; width: 8px; }}
QScrollBar::handle:vertical {{ background: {CONTORNO}; border-radius: 4px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QToolTip {{ background: {SUPERFICIE_ALTA}; color: {TEXTO}; border: 1px solid {CONTORNO}; }}
"""
