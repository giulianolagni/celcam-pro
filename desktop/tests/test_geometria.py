"""Mapeamento clique -> (x, y) normalizado (letterbox/pillarbox, Fit, Fill, rotação e espelho)."""

import numpy as np
import pytest

from celcam.ui import geometria as g
from celcam.video.processador import FILL, FIT, ProcessadorFrame, espelhar, rotacionar

SAIDA = (1920, 1080)


def mapear(px, py, widget, img, enq=FIT, saida=SAIDA):
    return g.mapear_clique(px, py, widget[0], widget[1], saida[0], saida[1], img[0], img[1], enq)


def test_centro_e_cantos_sem_barras():
    w = (960, 540)
    assert mapear(480, 270, w, (1920, 1080)) == pytest.approx((0.5, 0.5))
    assert mapear(0, 0, w, (1920, 1080)) == pytest.approx((0.0, 0.0))
    assert mapear(960, 540, w, (1920, 1080)) == pytest.approx((1.0, 1.0))


def test_letterbox_do_widget_descontado():
    # widget quadrado: o canvas 16:9 ocupa y de 218.75 a 781.25
    w = (1000, 1000)
    assert mapear(500, 100, w, (1920, 1080)) is None  # barra superior
    assert mapear(500, 900, w, (1920, 1080)) is None  # barra inferior
    assert mapear(500, 500, w, (1920, 1080)) == pytest.approx((0.5, 0.5))
    x, y = mapear(250, 218.75 + 562.5 * 0.25, w, (1920, 1080))
    assert (x, y) == pytest.approx((0.25, 0.25))


def test_pillarbox_do_widget_descontado():
    w = (400, 900)  # canvas 16:9 ocupa 400x225 centralizado em y
    assert mapear(200, 100, w, (1920, 1080)) is None
    x, y = mapear(100, 450, w, (1920, 1080))
    assert (x, y) == pytest.approx((0.25, 0.5))


def test_fit_retrato_pillarbox_dentro_do_canvas():
    # imagem em retrato (1080x1920) em Fit no canvas 16:9; widget 960x540 (escala 0,5)
    w = (960, 540)
    img = (1080, 1920)
    largura_img = 1080 * (1080 / 1920) * 0.5  # 1080 de largura em canvas de 1080 de altura, escala 0,5 = 303,75 px
    x0 = (960 - largura_img) / 2
    assert mapear(x0 - 5, 270, w, img) is None  # faixa preta à esquerda
    assert mapear(960 - x0 + 5, 270, w, img) is None
    assert mapear(x0, 270, w, img) == pytest.approx((0.0, 0.5))
    assert mapear(480, 135, w, img) == pytest.approx((0.5, 0.25))


def test_fill_retrato_recorta_topo_e_base():
    w = (960, 540)
    img = (1080, 1920)
    esc = max(1920 / 1080, 1080 / 1920)
    altura = 1920 * esc
    topo = (altura - 1080) / 2 / altura  # fração cortada em cima
    x, y = mapear(480, 0, w, img, FILL)
    assert (x, y) == pytest.approx((0.5, topo))
    x, y = mapear(480, 540, w, img, FILL)
    assert y == pytest.approx(1 - topo)
    assert mapear(0, 270, w, img, FILL) == pytest.approx((0.0, 0.5))
    assert 0.3 < topo < 0.35


def test_fill_paisagem_4x3_corta_laterais_do_canvas():
    w = (960, 540)
    img = (1600, 1200)  # 4:3 em canvas 16:9: Fill corta topo/base
    x, y = mapear(480, 0, w, img, FILL)
    assert (x, y) == pytest.approx((0.5, 0.125))  # escala 1,2: imagem 1440 de altura, 360 cortados
    # Fit: 4:3 vira pillarbox no canvas
    assert mapear(10, 270, w, img, FIT) is None


@pytest.mark.parametrize("enq", [FIT, FILL])
@pytest.mark.parametrize("img", [(1920, 1080), (1080, 1920), (1280, 960)])
def test_inversa_ida_e_volta(enq, img):
    w = (1013.0, 641.0)
    for nx, ny in [(0.5, 0.5), (0.4, 0.55), (0.52, 0.48)]:
        px, py = g.posicao_no_widget(nx, ny, w[0], w[1], *SAIDA, *img, enq)
        r = g.mapear_clique(px, py, w[0], w[1], *SAIDA, *img, enq)
        assert r == pytest.approx((nx, ny), abs=1e-9)


def test_dimensoes_invalidas_retornam_none():
    assert g.mapear_clique(1, 1, 0, 100, 1920, 1080, 1920, 1080, FIT) is None
    assert g.mapear_clique(1, 1, 100, 100, 1920, 1080, 0, 0, FIT) is None


def _centroide_marcador(canvas):
    m = (canvas[:, :, 0] > 200) & (canvas[:, :, 1] < 80) & (canvas[:, :, 2] > 200)
    ys, xs = np.nonzero(m)
    assert len(xs) > 0
    return xs.mean() + 0.5, ys.mean() + 0.5


@pytest.mark.parametrize("enq", [FIT, FILL])
@pytest.mark.parametrize("rotacao", [0, 90, 180, 270])
@pytest.mark.parametrize("espelho_h,espelho_v", [(False, False), (True, False), (False, True)])
def test_clique_concorda_com_o_processador(enq, rotacao, espelho_h, espelho_v):
    """Marcador desenhado na imagem vista pelo usuário deve ser mapeado de volta ao mesmo ponto."""
    src = np.full((270, 480, 3), 50, dtype=np.uint8)  # 16:9 em paisagem, como o encoder
    src[100:110, 300:312] = (255, 0, 255)
    # ground truth: posição do marcador na imagem após rotação + espelho (referencial do protocolo)
    vista = espelhar(rotacionar(src, rotacao), espelho_h, espelho_v)
    cx, cy = _centroide_marcador(vista)
    alt_v, larg_v = vista.shape[:2]
    esperado = (cx / larg_v, cy / alt_v)

    proc = ProcessadorFrame(*SAIDA, enq)
    proc.espelho_horizontal, proc.espelho_vertical = espelho_h, espelho_v
    canvas = proc.processar(src, rotacao)
    assert canvas.shape == (1080, 1920, 3)
    mx, my = _centroide_marcador(canvas)

    # exibe o canvas num widget 1200x900 (letterbox) e clica no marcador
    larg_w, alt_w = 1200.0, 900.0
    k = min(larg_w / 1920, alt_w / 1080)
    ox, oy = (larg_w - 1920 * k) / 2, (alt_w - 1080 * k) / 2
    px, py = ox + mx * k, oy + my * k
    r = g.mapear_clique(px, py, larg_w, alt_w, 1920, 1080, larg_v, alt_v, enq)
    if enq == FILL and not (0 <= mx <= 1920 and 0 <= my <= 1080):
        pytest.skip("marcador recortado pelo Fill")
    assert r is not None
    assert r == pytest.approx(esperado, abs=0.012)
