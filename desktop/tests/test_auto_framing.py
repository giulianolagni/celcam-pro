from types import SimpleNamespace

import numpy as np
import pytest

from celcam.video.auto_framing import (
    QUADRO_COMPLETO,
    ControladorAutoFraming,
    ProcessadorAutoFraming,
    aplicar_recorte,
)
from celcam.video.ia_modelos import CaixaRosto, DetectorRostoONNX

DT = 1 / 30


def _rosto(cx, cy, lado=0.2):
    return CaixaRosto(cx - lado / 2, cy - lado / 2, cx + lado / 2, cy + lado / 2, 0.9)


def _avancar(controlador, rostos, segundos):
    for _ in range(round(segundos / DT)):
        controlador.atualizar(rostos, DT)


def test_rosto_deslocado_converge_suavemente_com_headroom():
    controlador = ControladorAutoFraming()
    rosto = _rosto(0.65, 0.4)
    primeiro = controlador.atualizar([rosto], DT)
    assert 0.5 < primeiro[0] < controlador.alvo[0]  # sem salto
    _avancar(controlador, [rosto], 5)
    cx, cy, zoom = controlador.atual
    assert controlador.atual == controlador.alvo
    assert cx == pytest.approx(0.65)
    assert zoom == pytest.approx(1.75)
    assert cy > 0.4  # rosto acima do centro do recorte


def test_suavidades_tem_velocidades_distintas():
    posicoes = []
    for suavidade in ("lenta", "normal", "rapida"):
        controlador = ControladorAutoFraming(suavidade=suavidade)
        _avancar(controlador, [_rosto(0.7, 0.5)], 0.3)
        posicoes.append(controlador.atual[0])
    assert posicoes == sorted(posicoes) and len(set(posicoes)) == 3


def test_multiplos_rostos_enquadram_a_uniao():
    controlador = ControladorAutoFraming()
    rostos = [_rosto(0.2, 0.5, 0.15), _rosto(0.7, 0.5, 0.15)]
    _avancar(controlador, rostos, 5)
    x0, y0, cw, ch = controlador.calcular_recorte(1280, 720)
    for r in rostos:
        assert x0 <= r.x1 * 1280 and r.x2 * 1280 <= x0 + cw
        assert y0 <= r.y1 * 720 and r.y2 * 720 <= y0 + ch
    assert controlador.atual[0] == pytest.approx(0.45, abs=0.01)


def test_zona_morta_segura_micro_oscilacoes():
    controlador = ControladorAutoFraming()
    _avancar(controlador, [_rosto(0.6, 0.45)], 5)
    parado = controlador.atual
    for i in range(30):
        desvio = 0.01 if i % 2 else -0.01
        controlador.atualizar([_rosto(0.6 + desvio, 0.45, 0.2 + desvio / 5)], DT)
        assert controlador.atual == parado
    controlador.atualizar([_rosto(0.68, 0.45)], DT)
    assert controlador.atual != parado


def test_timeout_sem_rosto_volta_ao_quadro_completo():
    controlador = ControladorAutoFraming()
    _avancar(controlador, [_rosto(0.7, 0.4)], 5)
    enquadrado = controlador.atual
    _avancar(controlador, [], 2.3)
    assert controlador.atual == enquadrado
    _avancar(controlador, [], 6)
    assert controlador.atual == QUADRO_COMPLETO
    imagem = np.zeros((72, 128, 3), np.uint8)
    assert aplicar_recorte(imagem, controlador.calcular_recorte(128, 72)) is imagem


def test_retomar_de_pausa_nao_da_salto():
    controlador = ControladorAutoFraming()
    _avancar(controlador, [_rosto(0.7, 0.4)], 5)
    antes = controlador.atual
    controlador.atualizar(None, 10.0)
    assert controlador.atual == antes


@pytest.mark.parametrize("cx", [0.02, 0.98])
@pytest.mark.parametrize("cy", [0.02, 0.98])
@pytest.mark.parametrize(("largura", "altura"), [(1920, 1080), (720, 1280), (641, 479)])
def test_recorte_nunca_estoura_e_preserva_formato(cx, cy, largura, altura):
    controlador = ControladorAutoFraming(zoom_max=2.5)
    imagem = np.zeros((altura, largura, 3), np.uint8)
    for _ in range(20):
        controlador.atualizar([_rosto(cx, cy, 0.04)], 0.1)
        x0, y0, cw, ch = controlador.calcular_recorte(largura, altura)
        assert 0 <= x0 and x0 + cw <= largura
        assert 0 <= y0 and y0 + ch <= altura
        assert abs(ch - cw * altura / largura) <= 1
    assert aplicar_recorte(imagem, (x0, y0, cw, ch)).shape == (altura, largura, 3)


class DetectorFake:
    def __init__(self):
        self.imagens = []

    def detectar(self, imagem):
        self.imagens.append(imagem)
        return [_rosto(0.7, 0.4)]


def test_throttle_detecta_um_a_cada_tres_frames_e_apos_reiniciar():
    detector = DetectorFake()
    instantes = iter(i * DT for i in range(100))
    processador = ProcessadorAutoFraming(detector, relogio=lambda: next(instantes))
    imagem = np.zeros((72, 128, 3), np.uint8)
    for _ in range(7):
        assert processador.processar(imagem).shape == imagem.shape
    assert len(detector.imagens) == 3  # frames 0, 3 e 6
    assert all(i is imagem for i in detector.imagens)
    assert processador.controlador.atual != QUADRO_COMPLETO
    processador.reiniciar()
    assert processador.controlador.atual == QUADRO_COMPLETO
    processador.processar(imagem)
    assert len(detector.imagens) == 4


def test_sem_detector_retorna_a_imagem_original():
    imagem = np.zeros((72, 128, 3), np.uint8)
    assert ProcessadorAutoFraming().processar(imagem) is imagem


class SessaoFake:
    def __init__(self, scores, caixas):
        self.saidas = [np.array([scores], np.float32), np.array([caixas], np.float32)]
        self.tensor = None

    def get_inputs(self):
        return [SimpleNamespace(name="input")]

    def run(self, nomes, entradas):
        self.tensor = entradas["input"]
        return self.saidas


@pytest.mark.parametrize("invertidas", [False, True])
def test_detector_decodifica_e_aplica_nms(invertidas):
    sessao = SessaoFake(
        scores=[[0.2, 0.8], [0.05, 0.95], [0.1, 0.9], [0.4, 0.6], [0.01, 0.99]],
        caixas=[
            [0.11, 0.1, 0.41, 0.4],  # sobrepõe a segunda: suprimida
            [0.1, 0.1, 0.4, 0.4],
            [0.6, 0.6, 1.2, 0.9],  # limitada a 1.0
            [0.0, 0.0, 0.1, 0.1],  # abaixo do limiar
            [0.5, 0.5, 0.5, 0.7],  # degenerada
        ],
    )
    if invertidas:
        sessao.saidas.reverse()
    rostos = DetectorRostoONNX(sessao=sessao).detectar(np.full((90, 160, 3), 255, np.uint8))
    assert sessao.tensor.shape == (1, 3, 240, 320)
    assert sessao.tensor.dtype == np.float32
    np.testing.assert_allclose(sessao.tensor, 1.0)
    assert [r.confianca for r in rostos] == pytest.approx([0.95, 0.9])
    assert (rostos[0].x1, rostos[0].y2) == pytest.approx((0.1, 0.4))
    assert rostos[1].x2 == 1.0


def test_detector_sem_rostos():
    sessao = SessaoFake(scores=[[0.9, 0.1]], caixas=[[0.1, 0.1, 0.2, 0.2]])
    assert DetectorRostoONNX(sessao=sessao).detectar(np.zeros((90, 160, 3), np.uint8)) == []
