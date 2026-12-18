"""Backend mfvcam: seleção Win11/Win10, RGB->NV12, cabeçalho/seqlock em buffer em memória e fallback."""

from __future__ import annotations

import struct

import numpy as np
import pytest

from celcam.video import backend_mfvcam as m
from celcam.video.webcam_virtual import EstadoWebcam, WebcamVirtual, backends_candidatos


def test_prioridade_win11_com_mfvcam():
    assert backends_candidatos("win32", build_windows=22631, mfvcam_disponivel=True) == [
        "mfvcam", "unitycapture", "obs",
    ]


def test_prioridade_win10_ou_sem_dll():
    assert backends_candidatos("win32", build_windows=19045, mfvcam_disponivel=True) == ["unitycapture", "obs"]
    assert backends_candidatos("win32", build_windows=22631, mfvcam_disponivel=False) == ["unitycapture", "obs"]
    assert backends_candidatos("linux") == ["v4l2loopback"]


def test_rgb_para_nv12_preto_branco_e_cores():
    preto = np.zeros((4, 4, 3), np.uint8)
    y, uv = m.rgb_para_nv12(preto)
    assert y.shape == (4, 4) and uv.shape == (2, 4)
    assert (y == 16).all() and (uv == 128).all()
    branco = np.full((4, 4, 3), 255, np.uint8)
    y, uv = m.rgb_para_nv12(branco)
    assert (y == 235).all() and (uv == 128).all()
    vermelho = np.zeros((2, 2, 3), np.uint8)
    vermelho[..., 0] = 255
    y, uv = m.rgb_para_nv12(vermelho)
    assert abs(int(y[0, 0]) - 82) <= 1
    assert uv[0, 0] < 128 < uv[0, 1]  # U baixo, V alto


def test_rgb_para_nv12_dimensoes_invalidas():
    with pytest.raises(ValueError):
        m.rgb_para_nv12(np.zeros((3, 4, 3), np.uint8))


def test_cabecalho_serializacao():
    cab = m.montar_cabecalho(1280, 720, 1280, frame_seq=6, active=1)
    assert len(cab) == 64
    d = m.ler_cabecalho(cab)
    assert d["magic"] == 0x4D564343 and d["version"] == 1 and d["format"] == 0x3231564E
    assert (d["width"], d["height"], d["stride"]) == (1280, 720, 1280)
    assert d["frame_seq"] == 6 and d["active"] == 1
    assert d["data_offset"] == 4096 and d["data_capacity"] == 3110400
    assert m.TAMANHO_SHM == 3114496


class ControleFalso:
    def __init__(self, hr=0):
        self.hr, self.chamadas = hr, []

    def iniciar(self):
        self.chamadas.append("iniciar")
        return self.hr

    def parar(self):
        self.chamadas.append("parar")
        return 0


def test_send_escreve_frame_e_seqlock():
    buf = bytearray(m.TAMANHO_SHM)
    struct.pack_into("<II", buf, 48, 1280, 720)  # consumer_width/height da DLL
    ctrl = ControleFalso()
    cam = m.CameraMFVCam(4, 2, 30, abrir_buffer=lambda: buf, controle=ctrl)
    img = np.zeros((2, 4, 3), np.uint8)
    img[..., 1] = 255
    cam.send(img)
    d = m.ler_cabecalho(buf)
    assert d["frame_seq"] == 2 and d["frame_seq"] % 2 == 0
    assert d["active"] == 1 and (d["width"], d["height"]) == (4, 2)
    assert (d["consumer_width"], d["consumer_height"]) == (1280, 720)  # preservado
    y, uv = m.rgb_para_nv12(img)
    assert bytes(buf[4096 : 4096 + 8]) == y.tobytes()
    assert bytes(buf[4096 + 8 : 4096 + 12]) == uv.tobytes()
    cam.send(img)
    assert m.ler_cabecalho(buf)["frame_seq"] == 4
    cam.close()
    assert m.ler_cabecalho(buf)["active"] == 0
    assert ctrl.chamadas == ["iniciar", "parar"]


def test_buffer_ausente_descarta_e_retenta_sem_travar():
    t = [0.0]
    tentativas = []
    buf = bytearray(m.TAMANHO_SHM)

    def abrir():
        tentativas.append(t[0])
        if len(tentativas) < 3:
            raise OSError("ainda não existe")
        return buf

    cam = m.CameraMFVCam(4, 2, 30, abrir_buffer=abrir, controle=ControleFalso(), relogio=lambda: t[0])
    img = np.zeros((2, 4, 3), np.uint8)
    cam.send(img)  # mesmo instante: nem tenta de novo
    assert len(tentativas) == 1 and not cam.buffer_conectado
    t[0] = 1.1
    cam.send(img)
    assert len(tentativas) == 2 and not cam.buffer_conectado
    t[0] = 2.2
    cam.send(img)
    assert cam.buffer_conectado and m.ler_cabecalho(buf)["frame_seq"] == 2


def test_dll_com_erro_levanta_para_fallback():
    with pytest.raises(RuntimeError):
        m.CameraMFVCam(4, 2, 30, abrir_buffer=lambda: bytearray(m.TAMANHO_SHM), controle=ControleFalso(hr=-2147467259))


def test_webcam_virtual_fallback_sem_dll_nao_levanta():
    cam = WebcamVirtual(backends=["mfvcam"], placeholder=False)
    status = cam.iniciar(640, 480, 30)  # sem DLL no ambiente de teste ou sem Windows
    assert status.estado in (EstadoWebcam.INDISPONIVEL, EstadoWebcam.ATIVA)
    assert cam.enviar(np.zeros((480, 640, 3), np.uint8)) in (True, False)
    cam.parar()


def test_mfvcam_disponivel_nao_levanta_com_pasta_vazia(tmp_path):
    assert m.mfvcam_disponivel([tmp_path]) is False
    assert m.localizar_dll([tmp_path]) is None
