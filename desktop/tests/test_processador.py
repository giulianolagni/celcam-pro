"""Testes do processador de frames (rotação, espelho, Fit/Fill) e da webcam virtual."""

import numpy as np
import pytest

from celcam.video import processador as pr
from celcam.video.processador import ProcessadorFrame, retangulo_exibicao
from celcam.video.webcam_virtual import (
    EstadoWebcam,
    WebcamVirtual,
    backends_candidatos,
)


def imagem_teste(largura=4, altura=2):
    """Imagem com pixels distintos: canal R = coluna, G = linha."""
    img = np.zeros((altura, largura, 3), dtype=np.uint8)
    for y in range(altura):
        for x in range(largura):
            img[y, x] = (x * 10 + 10, y * 10 + 10, 200)
    return img


def test_rotacao_horaria():
    img = imagem_teste(4, 2)  # 2 linhas x 4 colunas
    r90 = pr.rotacionar(img, 90)
    assert r90.shape[:2] == (4, 2)
    # girar 90 horário: canto superior esquerdo original vai para o superior direito
    assert tuple(r90[0, 1]) == tuple(img[0, 0])
    assert tuple(r90[0, 0]) == tuple(img[1, 0])
    r180 = pr.rotacionar(img, 180)
    assert tuple(r180[0, 0]) == tuple(img[1, 3])
    r270 = pr.rotacionar(img, 270)
    assert r270.shape[:2] == (4, 2)
    assert tuple(r270[0, 0]) == tuple(img[0, 3])
    assert np.array_equal(pr.rotacionar(pr.rotacionar(img, 90), 270), img)


def test_rotacao_invalida():
    with pytest.raises(ValueError):
        pr.rotacionar(imagem_teste(), 45)


def test_espelho_horizontal_e_vertical():
    img = imagem_teste(4, 2)
    assert np.array_equal(pr.espelhar(img, True, False), img[:, ::-1])
    assert np.array_equal(pr.espelhar(img, False, True), img[::-1, :])
    assert np.array_equal(pr.espelhar(img, True, True), img[::-1, ::-1])
    assert pr.espelhar(img, False, False) is img


def test_dimensoes_apos_rotacao():
    assert pr.dimensoes_apos_rotacao(1920, 1080, 90) == (1080, 1920)
    assert pr.dimensoes_apos_rotacao(1920, 1080, 180) == (1920, 1080)


def test_retangulo_fit_retrato_em_16_9_gera_pillarbox():
    r = retangulo_exibicao(1080, 1920, 1920, 1080, "fit")
    assert r.altura == pytest.approx(1080)
    assert r.largura == pytest.approx(607.5)
    assert r.x == pytest.approx((1920 - 607.5) / 2)
    assert r.y == pytest.approx(0)


def test_retangulo_fill_cobre_toda_a_saida():
    r = retangulo_exibicao(1080, 1920, 1920, 1080, "fill")
    assert r.largura == pytest.approx(1920)
    assert r.altura == pytest.approx(3413.333, rel=1e-4)
    assert r.y < 0  # extrapola (recorte central)


def test_retangulo_16_9_identico_nao_tem_barras():
    r = retangulo_exibicao(1920, 1080, 1280, 720, "fit")
    assert (r.x, r.y, r.largura, r.altura) == (0, 0, 1280, 720)


def test_fit_retrato_tem_barras_pretas_laterais_sem_distorcer():
    proc = ProcessadorFrame(320, 180, "fit")
    retrato = np.full((160, 90, 3), 255, dtype=np.uint8)  # 9:16, branco
    saida = proc.processar(retrato)
    assert saida.shape == (180, 320, 3) and saida.dtype == np.uint8
    assert saida[:, :10].max() == 0 and saida[:, -10:].max() == 0  # pillarbox
    assert saida[90, 160].min() >= 250  # centro branco
    # largura útil = 180 * 9/16 ~ 101 px
    colunas_brancas = int((saida[90].min(axis=1) > 200).sum())
    assert 98 <= colunas_brancas <= 104


def test_fill_cobre_tudo_sem_barras():
    proc = ProcessadorFrame(320, 180, "fill")
    retrato = np.full((160, 90, 3), 255, dtype=np.uint8)
    saida = proc.processar(retrato)
    assert saida.shape == (180, 320, 3)
    assert saida.min() >= 250


def test_fill_recorta_o_centro():
    proc = ProcessadorFrame(8, 2, "fill")
    img = np.zeros((8, 2, 3), dtype=np.uint8)  # 2 colunas x 8 linhas
    img[3:5, :] = 255  # faixa central
    saida = proc.processar(img)
    assert saida.shape == (2, 8, 3)
    assert saida.min() > 200


def test_rotacao_do_frame_antes_do_ajuste():
    # paisagem 16x9 com rotacao 90 vira retrato 9x16 -> pillarbox em saída 16:9
    proc = ProcessadorFrame(160, 90, "fit")
    paisagem = np.full((90, 160, 3), 200, dtype=np.uint8)
    saida = proc.processar(paisagem, rotacao_graus=90)
    assert saida.shape == (90, 160, 3)
    assert saida[:, 0].max() == 0


def test_aplicar_estado_sync():
    proc = ProcessadorFrame()
    proc.aplicar_estado(
        {"espelho": {"horizontal": True, "vertical": False}, "orientacao": {"enquadramento": "fill"}}
    )
    assert proc.espelho_horizontal and not proc.espelho_vertical
    assert proc.enquadramento == "fill"
    proc.aplicar_estado({})  # sem campos: mantém enquadramento, zera espelho
    assert not proc.espelho_horizontal and proc.enquadramento == "fill"


def test_espelho_aplicado_no_processamento():
    proc = ProcessadorFrame(4, 2, "fit")
    img = imagem_teste(4, 2)
    assert np.array_equal(proc.processar(img), img)
    proc.espelho_horizontal = True
    assert np.array_equal(proc.processar(img), img[:, ::-1])


# -------------------------------------------------------------- webcam virtual

def test_webcam_virtual_sem_driver_nao_levanta_excecao():
    cam = WebcamVirtual(backends=["backend_inexistente"])
    status = cam.iniciar(320, 180, 30)
    assert status.estado == EstadoWebcam.INDISPONIVEL
    assert status.mensagem
    assert cam.enviar(np.zeros((180, 320, 3), dtype=np.uint8)) is False
    cam.parar()
    assert cam.status.estado == EstadoWebcam.PARADA


def test_webcam_virtual_sem_backends():
    status = WebcamVirtual(backends=[]).iniciar(640, 480, 30)
    assert status.estado == EstadoWebcam.INDISPONIVEL


def test_backends_por_plataforma():
    assert backends_candidatos("win32") == ["unitycapture", "obs"]
    assert backends_candidatos("linux") == ["v4l2loopback"]
