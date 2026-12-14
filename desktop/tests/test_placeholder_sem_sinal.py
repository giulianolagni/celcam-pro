"""Frame "sem sinal" e envio periódico do placeholder na webcam virtual."""

from __future__ import annotations

import numpy as np
import pytest

from celcam.video.placeholder import gerar_frame_sem_sinal
from celcam.video.webcam_virtual import EstadoWebcam, StatusWebcam, WebcamVirtual


@pytest.mark.parametrize("dims", [(1280, 720), (640, 480), (1080, 1920), (160, 90)])
def test_frame_sem_sinal_dimensoes_e_conteudo(dims):
    larg, alt = dims
    img = gerar_frame_sem_sinal(larg, alt)
    assert img.shape == (alt, larg, 3)
    assert img.dtype == np.uint8
    assert (img.max(axis=2) == 0).mean() > 0.9  # maioria preta
    centro = img[alt // 4 : 3 * alt // 4, larg // 8 : 7 * larg // 8]
    assert (centro.max(axis=2) > 100).any()  # texto claro no centro
    assert img[:2].max() == 0 and img[-2:].max() == 0  # bordas pretas


class CameraFalsa:
    def __init__(self):
        self.frames = []

    def send(self, frame):
        self.frames.append(frame)

    def close(self):
        pass


class Relogio:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def _webcam_ativa(relogio):
    cam = WebcamVirtual(backends=[], placeholder=False, relogio=relogio, timeout_sem_sinal_s=1.5)
    falsa = CameraFalsa()
    cam._camera = falsa
    cam._dims = (320, 180, 30)
    cam._status = StatusWebcam(EstadoWebcam.ATIVA)
    return cam, falsa


def test_placeholder_enviado_sem_fonte_com_resolucao_configurada():
    cam, falsa = _webcam_ativa(Relogio())
    assert cam.enviar_placeholder_se_ocioso() is True
    assert falsa.frames[0].shape == (180, 320, 3)


def test_placeholder_para_com_frames_reais_e_retoma_apos_timeout():
    rel = Relogio()
    cam, falsa = _webcam_ativa(rel)
    real = np.full((180, 320, 3), 7, dtype=np.uint8)

    assert cam.enviar(real)
    rel.t += 0.5
    assert cam.enviar_placeholder_se_ocioso() is False  # frame real recente
    assert len(falsa.frames) == 1

    rel.t += 1.0  # 1,5 s sem frame real
    assert cam.enviar_placeholder_se_ocioso() is True
    assert falsa.frames[-1].max() > 100

    assert cam.enviar(real)  # voltou o sinal: placeholder cessa imediatamente
    assert cam.enviar_placeholder_se_ocioso() is False


def test_placeholder_sem_camera_ativa_nao_faz_nada():
    cam = WebcamVirtual(backends=["inexistente"], placeholder=False)
    cam.iniciar(320, 180, 30)
    assert cam.enviar_placeholder_se_ocioso() is False
