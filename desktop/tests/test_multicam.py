"""Multicâmera: troca de ângulo, PiP, lado a lado e a ligação com o pipeline."""

from __future__ import annotations

import numpy as np
import pytest

from celcam.video.multicam import (
    MODO_LADO_A_LADO,
    MODO_PIP,
    MODO_UNICA,
    GerenciadorMulticam,
    compor_lado_a_lado,
    compor_pip,
    redimensionar_numpy,
)
from celcam.video.pipeline import PipelineVideo


def _cor(valor: int, largura: int = 320, altura: int = 180) -> np.ndarray:
    return np.full((altura, largura, 3), valor, dtype=np.uint8)


def _gerenciador(*ids: str) -> GerenciadorMulticam:
    g = GerenciadorMulticam()
    for id_fonte in ids or ("cam1", "cam2"):
        g.adicionar(id_fonte)
    return g


# ------------------------------------------------------------------ troca de ângulo
@pytest.mark.parametrize("modo", [MODO_UNICA, MODO_PIP, MODO_LADO_A_LADO])
def test_uma_camera_devolve_o_mesmo_array_em_qualquer_modo(modo):
    g = _gerenciador("cam1")
    g.definir_modo(modo)
    quadro = _cor(10)
    assert g.compor("cam1", quadro) is quadro


def test_so_a_camera_no_ar_gera_saida_e_a_troca_e_imediata():
    g = _gerenciador()
    um, dois = _cor(10), _cor(20)
    assert g.ativa == "cam1"
    assert g.compor("cam1", um) is um
    assert g.compor("cam2", dois) is None
    assert g.selecionar("cam2") is True
    assert g.compor("cam1", um) is None
    assert g.compor("cam2", dois) is dois
    assert g.selecionar("cam9") is False and g.ativa == "cam2"


def test_camera_sem_sinal_passa_a_vez_e_volta_a_assumir():
    g = _gerenciador()
    g.selecionar("cam2")
    assert g.compor("cam1", _cor(1)) is not None  # cam2 ainda sem imagem: a saída não congela
    assert g.compor("cam2", _cor(2)) is not None
    assert g.compor("cam1", _cor(1)) is None
    g.limpar_quadro("cam2")
    assert g.compor("cam1", _cor(1)) is not None
    assert g.compor("cam2", _cor(2)) is not None and g.conduz("cam2")


def test_remover_a_ativa_volta_para_outra_e_frame_atrasado_e_ignorado():
    g = _gerenciador()
    g.selecionar("cam2")
    g.remover("cam2")
    assert g.ativa == "cam1" and g.ids == ("cam1",)
    assert g.compor("cam2", _cor(2)) is None
    assert g.ids == ("cam1",)


def test_tem_imagem():
    g = _gerenciador()
    assert not g.tem_imagem()
    g.compor("cam2", _cor(1))
    assert g.tem_imagem()


# ------------------------------------------------------------------ PiP
@pytest.mark.parametrize(
    "posicao, canto", [("sup_esq", (0, 0)), ("sup_dir", (0, 1)), ("inf_esq", (1, 0)), ("inf_dir", (1, 1))]
)
def test_pip_posiciona_no_canto_sem_alterar_as_entradas(posicao, canto):
    principal, secundaria = _cor(10), _cor(200)
    saida = compor_pip(principal, secundaria, posicao, 0.25, borda=False)
    assert saida.shape == principal.shape and saida is not principal
    assert (principal == 10).all() and (secundaria == 200).all()
    linhas, colunas = np.nonzero(saida[..., 0] == 200)
    assert (colunas.max() - colunas.min() + 1, linhas.max() - linhas.min() + 1) == (80, 45)
    assert (int(linhas.mean() > 90), int(colunas.mean() > 160)) == canto


def test_pip_com_borda_e_escala_limitada():
    saida = compor_pip(_cor(10), _cor(200), "inf_dir", 0.25, borda=True)
    assert (saida == (230, 232, 235)).all(axis=2).any()
    enorme = compor_pip(_cor(10), _cor(200), "inf_dir", 5.0, borda=False)
    assert np.count_nonzero(enorme[..., 0] == 200) == 160 * 90  # no máximo 50%


def test_pip_com_secundaria_em_retrato_cabe_na_saida():
    saida = compor_pip(_cor(10), _cor(200, largura=90, altura=320), "sup_esq", 0.5, borda=True)
    assert saida.shape == (180, 320, 3)


def test_pip_posicao_invalida():
    with pytest.raises(ValueError):
        compor_pip(_cor(1), _cor(2), "meio")
    with pytest.raises(ValueError):
        _gerenciador().configurar_pip(posicao="meio")
    with pytest.raises(ValueError):
        _gerenciador().definir_modo("mosaico")


def test_modo_pip_no_gerenciador_usa_a_outra_camera_como_miniatura():
    g = _gerenciador()
    g.definir_modo(MODO_PIP)
    g.configurar_pip(posicao="sup_esq", escala=0.25, borda=False)
    um = _cor(10)
    assert g.compor("cam1", um) is um  # a outra ainda não mandou imagem
    g.compor("cam2", _cor(200))
    saida = g.compor("cam1", um)
    assert saida[20, 20, 0] == 200 and saida[150, 300, 0] == 10
    g.selecionar("cam2")  # trocar o ângulo inverte fundo e miniatura
    saida = g.compor("cam2", _cor(200))
    assert saida[20, 20, 0] == 10 and saida[150, 300, 0] == 200


def test_tres_cameras_pip_usa_a_seguinte_em_ciclo():
    g = _gerenciador("cam1", "cam2", "cam3")
    g.definir_modo(MODO_PIP)
    g.configurar_pip(borda=False, posicao="sup_esq")
    for id_fonte, valor in (("cam1", 10), ("cam2", 20), ("cam3", 30)):
        g.compor(id_fonte, _cor(valor))
    g.selecionar("cam3")
    assert g.compor("cam3", _cor(30))[20, 20, 0] == 10


def test_redimensionar_numpy():
    quadro = _cor(77)
    assert redimensionar_numpy(quadro, 320, 180) is quadro
    for largura, altura in ((80, 45), (1, 1), (640, 360)):
        reduzido = redimensionar_numpy(quadro, largura, altura)
        assert reduzido.shape == (altura, largura, 3) and reduzido.dtype == np.uint8
        assert (reduzido == 77).all()
    xadrez = (np.indices((4, 4)).sum(axis=0) % 2 * 200).astype(np.uint8)
    assert (redimensionar_numpy(np.dstack([xadrez] * 3), 2, 2) == 100).all()  # média, sem serrilhado


# ------------------------------------------------------------------ lado a lado
@pytest.mark.parametrize("largura", [320, 321])
def test_lado_a_lado_ocupa_a_resolucao_de_saida(largura):
    saida = compor_lado_a_lado(_cor(10, largura=largura), _cor(200))
    assert saida.shape == (180, largura, 3)
    assert abs(int(saida[90, 10, 0]) - 10) <= 1 and abs(int(saida[90, -10, 0]) - 200) <= 1


def test_lado_a_lado_no_gerenciador_coloca_a_ativa_a_esquerda():
    g = _gerenciador()
    g.definir_modo(MODO_LADO_A_LADO)
    g.compor("cam2", _cor(200))
    assert g.compor("cam1", _cor(10))[90, 10, 0] < 50
    assert g.saida_direta("cam1") is False
    g.selecionar("cam2")
    assert g.compor("cam2", _cor(200))[90, 10, 0] > 150
    g.remover("cam2")
    assert g.saida_direta("cam1") is True


# ------------------------------------------------------------------ pipeline
class _Webcam:
    def __init__(self):
        self.quadros = []

    def enviar(self, imagem):
        self.quadros.append(imagem)
        return True

    def definir_quadro_ocioso(self, _quadro):
        pass


class _Efeitos:
    def __init__(self):
        self.entradas = []

    def processar(self, imagem):
        self.entradas.append(imagem)
        return imagem


def _pipeline(g):
    webcam, imagens = _Webcam(), []
    pipeline = PipelineVideo(
        webcam=webcam, largura_saida=320, altura_saida=180, usar_gpu=False,
        efeitos=_Efeitos(), ao_imagem=lambda img, w, h: imagens.append((img, w, h)),
    )
    pipeline.multicam = g
    return pipeline, webcam, imagens


def test_pipeline_compoe_antes_dos_efeitos_e_so_emite_a_camera_no_ar():
    g = _gerenciador()
    g.definir_modo(MODO_PIP)
    pipeline, webcam, imagens = _pipeline(g)
    pipeline.publicar_quadro("cam2", _cor(200), 320, 180)
    assert webcam.quadros  # cam1 sem imagem: cam2 assume
    webcam.quadros.clear()
    pipeline.publicar_quadro("cam1", _cor(10), 180, 320)
    pipeline.publicar_quadro("cam2", _cor(200), 320, 180)
    assert len(webcam.quadros) == 1
    assert pipeline.efeitos.entradas[-1] is webcam.quadros[-1] is pipeline.ultimo_quadro
    assert imagens[-1][1:] == (180, 320)  # no PiP vale a geometria do fundo
    g.definir_modo(MODO_LADO_A_LADO)
    pipeline.publicar_quadro("cam1", _cor(10), 180, 320)
    assert imagens[-1][1:] == (320, 180)


def test_pausa_bloqueia_todas_as_cameras():
    g = _gerenciador()
    pipeline, webcam, _ = _pipeline(g)
    pipeline.publicar_quadro("cam1", _cor(10), 320, 180)
    g.selecionar("cam2")
    pipeline.definir_pausado(True)
    pausa = webcam.quadros[-1]
    webcam.quadros.clear()
    for _ in range(3):
        pipeline.publicar_quadro("cam2", _cor(200), 320, 180)
        pipeline.publicar_quadro("cam1", _cor(10), 320, 180)
    assert webcam.quadros and all(q is pausa for q in webcam.quadros)
    assert pipeline.ultimo_quadro is pausa
