"""Widget de preview: vídeo com proporção exata, grid visual e foco por clique.

- O vídeo é o mesmo canvas enviado à webcam virtual (letterbox/pillarbox no widget).
- O grid é desenhado **apenas aqui**, via ``QPainter`` (nunca na webcam virtual).
- Clique esquerdo: converte para ``(x, y)`` normalizado (descontando barras e recorte Fill,
  ver :mod:`celcam.ui.geometria`), mostra o anel animado e emite ``foco_solicitado``.
- Clique direito: emite ``foco_auto_solicitado`` (volta ao AF contínuo).
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..i18n import t
from ..video.processador import FIT
from . import geometria, tema

GRID_DESLIGADO = "desligado"
GRID_TERCOS = "tercos"
GRID_MIRA_TERCOS = "mira_tercos"

_DURACAO_ANEL_MS = 700


class PreviewWidget(QWidget):
    foco_solicitado = Signal(float, float)
    foco_auto_solicitado = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._imagem: QImage | None = None
        self._larg_img = 0
        self._alt_img = 0
        self._enquadramento = FIT
        self._grid = GRID_DESLIGADO
        self._hud: list[str] = []
        # None = texto padrão, traduzido no momento da pintura (depende do idioma ativo)
        self._mensagem: str | None = None
        self._detalhe: str | None = None

        self._anel_pos: tuple[float, float] | None = None  # normalizado
        self._anel_resultado = "iniciado"
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(_DURACAO_ANEL_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(lambda _v: self.update())
        self._anim.finished.connect(self._fim_anel)

        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAutoFillBackground(False)

    # ------------------------------------------------------------------ API
    def definir_imagem(self, imagem: QImage, larg_img: int, alt_img: int) -> None:
        """``imagem``: canvas de saída; ``larg_img``/``alt_img``: dimensões da imagem após rotação."""
        self._imagem = imagem
        self._larg_img = larg_img
        self._alt_img = alt_img
        self.update()

    def limpar_imagem(self, mensagem: str | None = None, detalhe: str | None = None) -> None:
        self._imagem = None
        self._mensagem = mensagem
        self._detalhe = detalhe
        self.update()

    def definir_enquadramento(self, enquadramento: str) -> None:
        if enquadramento != self._enquadramento:
            self._enquadramento = enquadramento
            self.update()

    def definir_grid(self, modo: str) -> None:
        if modo != self._grid:
            self._grid = modo
            self.update()

    def definir_hud(self, linhas: list[str] | None) -> None:
        """HUD de estatísticas: só no preview (como o grid), nunca no frame da webcam."""
        linhas = list(linhas or [])
        if linhas != self._hud:
            self._hud = linhas
            self.update()

    @property
    def hud(self) -> list[str]:
        return self._hud

    @property
    def grid(self) -> str:
        return self._grid

    @property
    def tem_imagem(self) -> bool:
        return self._imagem is not None

    def mostrar_anel(self, x: float, y: float, resultado: str = "iniciado") -> None:
        """Anel animado de confirmação em ``(x, y)`` normalizados."""
        self._anel_pos = (x, y)
        self._anel_resultado = resultado
        self._anim.stop()
        self._anim.start()
        self.update()

    def definir_resultado_anel(self, resultado: str) -> None:
        """Atualiza a cor do anel em curso (ex.: ``falhou``) sem reiniciar a animação."""
        self._anel_resultado = resultado
        self.update()

    def _fim_anel(self) -> None:
        self._anel_pos = None
        self.update()

    # ------------------------------------------------------- mapeamento
    def _parametros(self) -> tuple[float, float, int, int, int, int, str] | None:
        if self._imagem is None or self._larg_img <= 0 or self._alt_img <= 0:
            return None
        return (
            float(self.width()),
            float(self.height()),
            self._imagem.width(),
            self._imagem.height(),
            self._larg_img,
            self._alt_img,
            self._enquadramento,
        )

    def mapear(self, px: float, py: float) -> tuple[float, float] | None:
        """Pixel do widget -> ``(x, y)`` normalizado (``None`` fora da imagem visível)."""
        p = self._parametros()
        return geometria.mapear_clique(px, py, *p) if p else None

    # --------------------------------------------------------------- mouse
    def mousePressEvent(self, evento) -> None:  # noqa: N802, ANN001
        if evento.button() == Qt.MouseButton.RightButton:
            self.foco_auto_solicitado.emit()
            return
        if evento.button() != Qt.MouseButton.LeftButton:
            return
        pos = evento.position()
        norm = self.mapear(pos.x(), pos.y())
        if norm is None:
            return
        self.mostrar_anel(norm[0], norm[1], "iniciado")
        self.foco_solicitado.emit(norm[0], norm[1])

    # ------------------------------------------------------------- pintura
    def paintEvent(self, _evento) -> None:  # noqa: N802, ANN001
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(tema.FUNDO))
        params = self._parametros()
        if params is None:
            self._pintar_vazio(p)
            return
        larg_w, alt_w, larg_s, alt_s = params[0], params[1], params[2], params[3]
        canvas = geometria.retangulo_canvas(larg_w, alt_w, larg_s, alt_s)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(QRectF(canvas.x, canvas.y, canvas.largura, canvas.altura), self._imagem)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._grid != GRID_DESLIGADO:
            vis = geometria.retangulo_visivel(*params)
            self._pintar_grid(p, QRectF(vis.x, vis.y, vis.largura, vis.altura))
        if self._anel_pos is not None:
            self._pintar_anel(p, params)
        if self._hud:
            vis = geometria.retangulo_visivel(*params)
            self._pintar_hud(p, vis.x, vis.y)

    def _pintar_hud(self, p: QPainter, x: float, y: float) -> None:
        p.setFont(tema.fonte_tabular(9))
        metrica = p.fontMetrics()
        margem, altura_linha = 8, metrica.height()
        largura = max(metrica.horizontalAdvance(linha) for linha in self._hud) + 2 * margem
        caixa = QRectF(x + margem, y + margem, largura, altura_linha * len(self._hud) + 2 * margem)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawRoundedRect(caixa, 8, 8)
        p.setPen(QColor(tema.TEXTO))
        for i, linha in enumerate(self._hud):
            base = caixa.top() + margem + i * altura_linha + metrica.ascent()
            p.drawText(QPointF(caixa.left() + margem, base), linha)

    def _pintar_vazio(self, p: QPainter) -> None:
        p.setPen(QColor(tema.TEXTO))
        fonte = p.font()
        fonte.setPointSize(14)
        p.setFont(fonte)
        r = QRectF(self.rect())
        mensagem = self._mensagem if self._mensagem is not None else t("Sem sinal de vídeo")
        detalhe = self._detalhe if self._detalhe is not None else t("Conecte o celular por USB ou Wi-Fi")
        p.drawText(r.adjusted(0, -12, 0, -12), Qt.AlignmentFlag.AlignCenter, mensagem)
        if detalhe:
            p.setPen(QColor(tema.TEXTO_SECUNDARIO))
            fonte.setPointSize(10)
            p.setFont(fonte)
            p.drawText(r.adjusted(0, 28, 0, 28), Qt.AlignmentFlag.AlignCenter, detalhe)

    def _pintar_grid(self, p: QPainter, r: QRectF) -> None:
        cor = QColor(255, 255, 255, 110)
        p.setPen(QPen(cor, 1))
        for i in (1, 2):
            x = r.left() + r.width() * i / 3
            y = r.top() + r.height() * i / 3
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        if self._grid == GRID_MIRA_TERCOS:
            c = r.center()
            tam = max(8.0, min(r.width(), r.height()) * 0.03)
            p.setPen(QPen(QColor(255, 255, 255, 200), 1.5))
            p.drawLine(QPointF(c.x() - tam, c.y()), QPointF(c.x() + tam, c.y()))
            p.drawLine(QPointF(c.x(), c.y() - tam), QPointF(c.x(), c.y() + tam))

    def _pintar_anel(self, p: QPainter, params: tuple) -> None:
        nx, ny = self._anel_pos  # type: ignore[misc]
        cx, cy = geometria.posicao_no_widget(nx, ny, *params)
        t = float(self._anim.currentValue() or 0.0)
        raio = 44.0 - 20.0 * min(1.0, t * 2.5)  # encolhe e estabiliza
        alfa = 255 if t < 0.6 else int(255 * (1.0 - (t - 0.6) / 0.4))
        cor = QColor(tema.ERRO if self._anel_resultado == "falhou" else tema.ACENTO)
        cor.setAlpha(max(0, alfa))
        p.setPen(QPen(cor, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), raio, raio)
        p.drawPoint(QPointF(cx, cy))
