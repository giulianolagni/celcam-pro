"""Geometria pura do preview: mapeamento clique <-> coordenada normalizada.

O frame exibido segue duas etapas de enquadramento:

1. a imagem (já rotacionada e espelhada) é ajustada (Fit/Fill) ao *canvas* de saída
   (o mesmo frame enviado à webcam virtual, ex.: 1920x1080);
2. o canvas é exibido no widget com letterbox/pillarbox (sempre Fit).

O protocolo define ``foco_ponto`` no referencial da **imagem como o usuário a vê**
(após rotação e espelho), *antes* do ajuste Fit/Fill do PC. Portanto o clique precisa
descontar o letterbox/pillarbox do widget, as faixas pretas do Fit e o recorte do Fill.

Tudo aqui é função pura (sem Qt) para ser testável.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..video.processador import FILL, FIT, retangulo_exibicao


@dataclass(frozen=True)
class Retangulo:
    x: float
    y: float
    largura: float
    altura: float

    @property
    def direita(self) -> float:
        return self.x + self.largura

    @property
    def baixo(self) -> float:
        return self.y + self.altura

    def contem(self, px: float, py: float) -> bool:
        return self.x <= px <= self.direita and self.y <= py <= self.baixo

    def interseccao(self, outro: "Retangulo") -> "Retangulo":
        x0 = max(self.x, outro.x)
        y0 = max(self.y, outro.y)
        x1 = min(self.direita, outro.direita)
        y1 = min(self.baixo, outro.baixo)
        return Retangulo(x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0))


def retangulo_canvas(larg_widget: float, alt_widget: float, larg_saida: int, alt_saida: int) -> Retangulo:
    """Área do widget ocupada pelo canvas de saída (letterbox/pillarbox)."""
    escala = min(larg_widget / larg_saida, alt_widget / alt_saida)
    w, h = larg_saida * escala, alt_saida * escala
    return Retangulo((larg_widget - w) / 2, (alt_widget - h) / 2, w, h)


def retangulo_imagem(
    larg_widget: float,
    alt_widget: float,
    larg_saida: int,
    alt_saida: int,
    larg_img: int,
    alt_img: int,
    enquadramento: str,
) -> Retangulo:
    """Retângulo da imagem **inteira** em coordenadas do widget (pode extrapolar no Fill)."""
    canvas = retangulo_canvas(larg_widget, alt_widget, larg_saida, alt_saida)
    ri = retangulo_exibicao(larg_img, alt_img, larg_saida, alt_saida, FILL if enquadramento == FILL else FIT)
    k = canvas.largura / larg_saida
    return Retangulo(canvas.x + ri.x * k, canvas.y + ri.y * k, ri.largura * k, ri.altura * k)


def retangulo_visivel(
    larg_widget: float,
    alt_widget: float,
    larg_saida: int,
    alt_saida: int,
    larg_img: int,
    alt_img: int,
    enquadramento: str,
) -> Retangulo:
    """Parte da imagem realmente visível no widget (sem barras e sem o recorte do Fill)."""
    canvas = retangulo_canvas(larg_widget, alt_widget, larg_saida, alt_saida)
    img = retangulo_imagem(larg_widget, alt_widget, larg_saida, alt_saida, larg_img, alt_img, enquadramento)
    return img.interseccao(canvas)


def mapear_clique(
    px: float,
    py: float,
    larg_widget: float,
    alt_widget: float,
    larg_saida: int,
    alt_saida: int,
    larg_img: int,
    alt_img: int,
    enquadramento: str,
) -> tuple[float, float] | None:
    """Converte um clique (pixels do widget) em ``(x, y)`` normalizados 0..1 da imagem.

    ``larg_img``/``alt_img`` são as dimensões da imagem **após rotação** (antes de Fit/Fill).
    Retorna ``None`` se o clique cair fora da imagem visível (barras do letterbox/pillarbox).
    """
    if min(larg_widget, alt_widget, larg_saida, alt_saida, larg_img, alt_img) <= 0:
        return None
    visivel = retangulo_visivel(larg_widget, alt_widget, larg_saida, alt_saida, larg_img, alt_img, enquadramento)
    if visivel.largura <= 0 or visivel.altura <= 0 or not visivel.contem(px, py):
        return None
    img = retangulo_imagem(larg_widget, alt_widget, larg_saida, alt_saida, larg_img, alt_img, enquadramento)
    nx = min(1.0, max(0.0, (px - img.x) / img.largura))
    ny = min(1.0, max(0.0, (py - img.y) / img.altura))
    return nx, ny


def posicao_no_widget(
    nx: float,
    ny: float,
    larg_widget: float,
    alt_widget: float,
    larg_saida: int,
    alt_saida: int,
    larg_img: int,
    alt_img: int,
    enquadramento: str,
) -> tuple[float, float]:
    """Inverso de :func:`mapear_clique`: posição em pixels do widget de ``(nx, ny)``."""
    img = retangulo_imagem(larg_widget, alt_widget, larg_saida, alt_saida, larg_img, alt_img, enquadramento)
    return img.x + nx * img.largura, img.y + ny * img.altura
