"""Gravação MP4 e snapshot: arquivos reais reabertos com PyAV."""

from datetime import datetime

import av
import numpy as np
import pytest

from celcam.video.gravador import Gravador, reservar_caminho, salvar_snapshot
from celcam.video.pipeline import PipelineVideo


def _quadro(largura, altura, valor=128):
    return np.full((altura, largura, 3), valor, dtype=np.uint8)


def _ler(caminho):
    with av.open(str(caminho)) as c:
        return [(f.width, f.height, f.time) for f in c.decode(video=0)]


class _Relogio:
    agora = 100.0

    def __call__(self):
        return self.agora


def test_grava_frames_com_pts_de_tempo_real(tmp_path):
    relogio = _Relogio()
    g = Gravador(tmp_path, relogio)
    g.iniciar()
    for i in range(5):
        relogio.agora = 100.0 + i * 0.2
        g.adicionar(_quadro(64, 48, i * 40))
    caminho = g.parar()
    quadros = _ler(caminho)
    assert len(quadros) == 5
    assert {(w, h) for w, h, _ in quadros} == {(64, 48)}
    assert [t for *_, t in quadros] == pytest.approx([0.0, 0.2, 0.4, 0.6, 0.8], abs=0.002)
    assert not g.gravando


def test_imagem_parada_mantem_a_duracao_ate_parar(tmp_path):
    relogio = _Relogio()
    g = Gravador(tmp_path, relogio)
    g.iniciar()
    g.adicionar(_quadro(64, 48))
    relogio.agora += 3.0
    assert [t for *_, t in _ler(g.parar())] == pytest.approx([0.0, 3.0], abs=0.002)


def test_tamanho_impar_e_mudanca_de_resolucao(tmp_path):
    g = Gravador(tmp_path, _Relogio())  # relógio parado: PTS ainda precisa ser crescente
    g.iniciar()
    for largura, altura in ((65, 49), (65, 49), (48, 64), (128, 96)):
        g.adicionar(_quadro(largura, altura))
    quadros = _ler(g.parar())
    assert [(w, h) for w, h, _ in quadros] == [(64, 48)] * 4
    assert g.erro == ""


def test_parar_sem_frames_nao_deixa_arquivo(tmp_path):
    g = Gravador(tmp_path)
    g.iniciar()
    assert g.parar() is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("formato", ["png", "jpg"])
def test_snapshot_decodifica(tmp_path, formato):
    caminho = salvar_snapshot(_quadro(33, 21, 200), tmp_path, formato)
    assert caminho.suffix == f".{formato}"
    with av.open(str(caminho)) as c:
        imagem = next(c.decode(video=0)).to_ndarray(format="rgb24")
    assert imagem.shape == (21, 33, 3)
    assert abs(int(imagem.mean()) - 200) <= 3


def test_nome_com_timestamp_nao_sobrescreve(tmp_path):
    agora = datetime(2026, 1, 2, 3, 4, 5)
    a = reservar_caminho(tmp_path, "mp4", agora)
    b = reservar_caminho(tmp_path, "mp4", agora)
    assert a.name == "CelCamPro_20260102_030405.mp4"
    assert b.name == "CelCamPro_20260102_030405_2.mp4"


def test_pipeline_em_pausa_grava_o_frame_de_pausa(tmp_path):
    pipe = PipelineVideo(largura_saida=64, altura_saida=48)
    pipe.gravador = Gravador(tmp_path)
    pipe.gravador.iniciar()
    pipe.definir_pausado(True)
    caminho = pipe.gravador.parar()
    with av.open(str(caminho)) as c:
        gravado = next(c.decode(video=0)).to_ndarray(format="rgb24")
    assert np.abs(gravado.astype(int) - pipe.ultimo_quadro.astype(int)).mean() < 8
