"""Focus Peaking: destaque de bordas e isolamento (só no preview)."""

import numpy as np

from celcam.ui.ponte_qt import AdaptadorCliente
from celcam.video.focus_peaking import aplicar_focus_peaking
from celcam.video.pipeline import PipelineVideo

COR = (0, 255, 100)


def _borda() -> np.ndarray:
    img = np.zeros((16, 16, 3), dtype=np.uint8)
    img[:, 8:] = 255
    return img


def test_imagem_uniforme_nao_recebe_destaque():
    img = np.full((12, 12, 3), 128, dtype=np.uint8)
    saida = aplicar_focus_peaking(img)
    assert np.array_equal(saida, img) and saida is not img


def test_borda_nitida_e_destacada_sem_mutar_a_original():
    img = _borda()
    saida = aplicar_focus_peaking(img)
    assert tuple(saida[8, 7]) == COR and tuple(saida[8, 8]) == COR
    assert tuple(saida[8, 2]) == (0, 0, 0)
    assert saida.dtype == np.uint8 and saida.flags.c_contiguous
    assert np.array_equal(img, _borda())


def test_imagem_menor_que_3x3_volta_inalterada():
    img = np.zeros((2, 5, 3), dtype=np.uint8)
    img[:, 2:] = 255
    assert np.array_equal(aplicar_focus_peaking(img), img)


class _Cliente:
    def ouvir(self, _):
        pass

    def ouvir_frames(self, _):
        pass


class _Saida:
    def __init__(self):
        self.quadros = []

    def enviar(self, imagem):
        self.quadros.append(imagem)
        return True

    adicionar = enviar


def test_peaking_so_altera_o_preview():
    webcam, gravador = _Saida(), _Saida()
    pipe = PipelineVideo(webcam=webcam)
    pipe.gravador = gravador
    adaptador = AdaptadorCliente(_Cliente(), pipe)
    adaptador.definir_focus_peaking(True)
    img = _borda()
    pipe._emitir(img, 16, 16)

    for quadro in (webcam.quadros[0], gravador.quadros[0], pipe.ultimo_quadro):
        assert np.array_equal(quadro, _borda())
    assert adaptador.pegar_frame()[0].pixelColor(8, 8).getRgb()[:3] == COR

    adaptador.definir_focus_peaking(False)
    pipe._emitir(img, 16, 16)
    assert adaptador.pegar_frame()[0].pixelColor(8, 8).getRgb()[:3] == (255, 255, 255)
