"""Frames gerados só com NumPy: "sem sinal" e "Câmera pausada / Volto já" (modo privacidade)."""

import numpy as np
import pytest

from celcam.video.pipeline import PipelineVideo
from celcam.video.placeholder import gerar_frame_pausa, gerar_frame_sem_sinal
from celcam.video.webcam_virtual import WebcamVirtual


@pytest.mark.parametrize("gerador", [gerar_frame_pausa, gerar_frame_sem_sinal])
def test_frame_tem_shape_e_dtype_da_saida(gerador):
    img = gerador(1280, 720)
    assert img.shape == (720, 1280, 3)
    assert img.dtype == np.uint8


@pytest.mark.parametrize("gerador", [gerar_frame_pausa, gerar_frame_sem_sinal])
def test_frame_nao_e_vazio_e_tem_fundo_preto(gerador):
    img = gerador(640, 360)
    assert img.max() > 0  # há texto desenhado
    assert img[0, 0].tolist() == [0, 0, 0]  # canto superior esquerdo: fundo preto


def test_frame_pausa_difere_do_sem_sinal():
    assert not np.array_equal(gerar_frame_pausa(640, 360), gerar_frame_sem_sinal(640, 360))


def test_dimensoes_invalidas_nao_quebram():
    img = gerar_frame_pausa(0, -5)
    assert img.shape == (1, 1, 3)


def test_pausa_envia_frame_de_pausa_e_o_mantem_quando_ocioso():
    enviados = []

    class Camera:
        def send(self, imagem):
            enviados.append(imagem)

    agora = [0.0]
    webcam = WebcamVirtual(backends=[], placeholder=False, relogio=lambda: agora[0])
    webcam._camera, webcam._dims = Camera(), (320, 180, 30)
    pipeline = PipelineVideo(webcam=webcam, largura_saida=320, altura_saida=180)

    pipeline.definir_pausado(True)
    agora[0] = 10.0
    assert webcam.enviar_placeholder_se_ocioso()
    assert all(np.array_equal(q, gerar_frame_pausa(320, 180)) for q in enviados)

    pipeline.definir_pausado(False)
    assert webcam.enviar_placeholder_se_ocioso()
    assert np.array_equal(enviados[-1], gerar_frame_sem_sinal(320, 180))
