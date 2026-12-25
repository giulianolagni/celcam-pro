"""Auto-Framing (Center Stage): enquadra os rostos com um recorte digital suave.

Coordenadas normalizadas ``[0, 1]`` do frame; o alvo é ``(cx, cy, zoom)``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

import av
import numpy as np

from celcam.video.ia_modelos import CaixaRosto, DetectorRosto

SUAVIDADES_FRAMING = ("lenta", "normal", "rapida")
ZOOM_FRAMING_MIN = 1.2
ZOOM_FRAMING_MAX = 2.5

QUADRO_COMPLETO = (0.5, 0.5, 1.0)

# Constante de tempo da suavização exponencial, em segundos.
_TAU_S = {"lenta": 0.9, "normal": 0.45, "rapida": 0.2}
_DT_MAXIMO_S = 0.25  # pausas e engasgos não viram salto
_ZONA_MORTA_POSICAO = 0.03
_ZONA_MORTA_ZOOM = 0.05
_FRACAO_ALTURA_ROSTO = 0.35  # altura do rosto em relação ao recorte
_OCUPACAO_MAXIMA = 0.8  # margem para a união dos rostos caber no recorte
_HEADROOM = 0.08  # o rosto fica esta fração do recorte acima do centro


def _limitar(valor: float, minimo: float, maximo: float) -> float:
    return min(max(valor, minimo), maximo)


class ControladorAutoFraming:
    """Decide o alvo a partir dos rostos e o persegue suavemente."""

    def __init__(
        self,
        zoom_max: float = 2.0,
        suavidade: str = "normal",
        timeout_sem_rosto_s: float = 2.5,
    ) -> None:
        self.zoom_max = zoom_max
        self.suavidade = suavidade
        self.timeout_sem_rosto_s = timeout_sem_rosto_s
        self.reiniciar()

    @property
    def zoom_max(self) -> float:
        return self._zoom_max

    @zoom_max.setter
    def zoom_max(self, valor: float) -> None:
        self._zoom_max = _limitar(float(valor), ZOOM_FRAMING_MIN, ZOOM_FRAMING_MAX)

    @property
    def suavidade(self) -> str:
        return self._suavidade

    @suavidade.setter
    def suavidade(self, valor: str) -> None:
        self._suavidade = valor if valor in SUAVIDADES_FRAMING else "normal"

    def reiniciar(self) -> None:
        self.atual = QUADRO_COMPLETO
        self.alvo = QUADRO_COMPLETO
        self._sem_rosto_s = 0.0

    def atualizar(self, rostos: list[CaixaRosto] | None, dt: float) -> tuple[float, float, float]:
        """Avança ``dt`` segundos. ``rostos=None``: não houve detecção neste frame."""
        dt = max(dt, 0.0)
        if rostos:
            self._sem_rosto_s = 0.0
            self._travar_alvo(self._calcular_alvo(rostos))
        else:
            # Tempo real desde o último rosto visto; até o timeout, segura o alvo.
            self._sem_rosto_s += dt
            if self._sem_rosto_s >= self.timeout_sem_rosto_s:
                self.alvo = QUADRO_COMPLETO

        alfa = 1.0 - math.exp(-min(dt, _DT_MAXIMO_S) / _TAU_S[self.suavidade])
        novo = tuple(a + (b - a) * alfa for a, b in zip(self.atual, self.alvo))
        # Perto o bastante, encosta no alvo (a exponencial nunca chegaria exatamente).
        chegou = all(abs(a - b) < 1e-3 for a, b in zip(novo, self.alvo))
        self.atual = self.alvo if chegou else novo
        return self.atual

    def _calcular_alvo(self, rostos: list[CaixaRosto]) -> tuple[float, float, float]:
        x1, x2 = min(r.x1 for r in rostos), max(r.x2 for r in rostos)
        y1, y2 = min(r.y1 for r in rostos), max(r.y2 for r in rostos)
        largura, altura = max(x2 - x1, 1e-6), max(y2 - y1, 1e-6)
        zoom = min(_FRACAO_ALTURA_ROSTO / altura, _OCUPACAO_MAXIMA / altura, _OCUPACAO_MAXIMA / largura)
        zoom = _limitar(zoom, 1.0, self.zoom_max)
        meio = 0.5 / zoom
        cx = _limitar((x1 + x2) / 2.0, meio, 1.0 - meio)
        # y cresce para baixo: centro do recorte abaixo do rosto = rosto acima do centro.
        cy = _limitar((y1 + y2) / 2.0 + _HEADROOM / zoom, meio, 1.0 - meio)
        return cx, cy, zoom

    def _travar_alvo(self, novo: tuple[float, float, float]) -> None:
        """Zona morta: compara com o alvo travado, não com a posição suavizada."""
        cx, cy, zoom = self.alvo
        limite_excedido = self.alvo[2] > self.zoom_max  # o usuário reduziu o zoom máximo
        if (
            limite_excedido
            or math.hypot(novo[0] - cx, novo[1] - cy) >= _ZONA_MORTA_POSICAO
            or abs(novo[2] - zoom) / zoom >= _ZONA_MORTA_ZOOM
        ):
            self.alvo = novo

    def calcular_recorte(self, largura: int, altura: int) -> tuple[int, int, int, int]:
        """``(x0, y0, cw, ch)`` na proporção do frame, sempre dentro dele."""
        cx, cy, zoom = self.atual
        cw = int(_limitar(round(largura / zoom), 1, largura))
        ch = int(_limitar(round(cw * altura / largura), 1, altura))
        x0 = int(_limitar(round(cx * largura - cw / 2.0), 0, largura - cw))
        y0 = int(_limitar(round(cy * altura - ch / 2.0), 0, altura - ch))
        return x0, y0, cw, ch


def aplicar_recorte(imagem: np.ndarray, recorte: tuple[int, int, int, int]) -> np.ndarray:
    """Recorta o RGB e amplia de volta ao tamanho original (a própria imagem se cobrir tudo)."""
    altura, largura = imagem.shape[:2]
    x0, y0, cw, ch = recorte
    if (x0, y0, cw, ch) == (0, 0, largura, altura):
        return imagem
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem[y0 : y0 + ch, x0 : x0 + cw]), format="rgb24")
    return quadro.reformat(width=largura, height=altura, format="rgb24", interpolation="BILINEAR").to_ndarray()


class ProcessadorAutoFraming:
    """Detecta a cada ``intervalo_deteccao`` frames; suaviza e recorta em todos."""

    def __init__(
        self,
        detector: DetectorRosto | None = None,
        intervalo_deteccao: int = 3,
        controlador: ControladorAutoFraming | None = None,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self.detector = detector  # pode ser definido depois, quando o modelo carregar
        self.intervalo_deteccao = max(intervalo_deteccao, 1)
        self.controlador = controlador or ControladorAutoFraming()
        self._relogio = relogio
        self.reiniciar()

    def reiniciar(self) -> None:
        self.controlador.reiniciar()
        self._quadros = 0
        self._instante: float | None = None

    def processar(self, imagem: np.ndarray) -> np.ndarray:
        if self.detector is None:
            return imagem
        agora = self._relogio()
        dt = 0.0 if self._instante is None else agora - self._instante
        self._instante = agora
        # O detector sempre vê o frame original, nunca o recortado (evita realimentação).
        rostos = self.detector.detectar(imagem) if self._quadros % self.intervalo_deteccao == 0 else None
        self._quadros += 1
        self.controlador.atualizar(rostos, dt)
        altura, largura = imagem.shape[:2]
        return aplicar_recorte(imagem, self.controlador.calcular_recorte(largura, altura))
