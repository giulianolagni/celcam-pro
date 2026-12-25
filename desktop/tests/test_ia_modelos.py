from types import SimpleNamespace

import numpy as np
import pytest

from celcam.video import ia_modelos
from celcam.video.ia_modelos import MODELOS_IA, ErroModeloIA, GerenciadorModelosIA, SegmentadorONNX

ARQUIVO = MODELOS_IA["segmentacao"].arquivo
CONTEUDO = b"\x08\x07" + b"\x00" * 60_000
PONTEIRO_LFS = b"version https://git-lfs.github.com/spec/v1\n" + b"x" * 60_000


def _nao_baixar(url, destino):
    raise AssertionError("não deveria baixar")


def test_embutido_tem_prioridade_sobre_cache(tmp_path):
    embutido, cache = tmp_path / "embutido", tmp_path / "cache"
    for pasta in (embutido, cache):
        pasta.mkdir()
        (pasta / ARQUIVO).write_bytes(CONTEUDO)
    gerenciador = GerenciadorModelosIA([embutido], cache, _nao_baixar)
    assert gerenciador.garantir_modelo("segmentacao") == embutido / ARQUIVO

    (embutido / ARQUIVO).write_bytes(PONTEIRO_LFS)
    assert gerenciador.caminho_modelo("segmentacao") == cache / ARQUIVO


def test_download_atomico_e_reaproveitado(tmp_path):
    destinos = []

    def baixar(url, destino):
        assert url == MODELOS_IA["segmentacao"].url
        destinos.append(destino)
        destino.write_bytes(CONTEUDO)

    gerenciador = GerenciadorModelosIA([], tmp_path / "cache", baixar)
    assert not gerenciador.modelo_disponivel("segmentacao")
    caminho = gerenciador.garantir_modelo("segmentacao")
    assert caminho.read_bytes() == CONTEUDO
    assert gerenciador.garantir_modelo("segmentacao") == caminho
    assert [d.name for d in destinos] == [ARQUIVO + ".tmp"]
    assert not destinos[0].exists()


@pytest.mark.parametrize("conteudo", [PONTEIRO_LFS, b"pequeno", b"<html>" + b"x" * 60_000])
def test_rejeita_download_invalido(tmp_path, conteudo):
    gerenciador = GerenciadorModelosIA([], tmp_path, lambda url, d: d.write_bytes(conteudo))
    with pytest.raises(ErroModeloIA):
        gerenciador.garantir_modelo("segmentacao")
    assert list(tmp_path.iterdir()) == []


def test_falha_de_rede_vira_erro_do_modelo(tmp_path):
    def baixar(url, destino):
        destino.write_bytes(b"parcial")
        raise OSError("sem rede")

    with pytest.raises(ErroModeloIA):
        GerenciadorModelosIA([], tmp_path, baixar).garantir_modelo("segmentacao")
    assert list(tmp_path.iterdir()) == []


def test_onnx_ausente_nao_quebra(monkeypatch):
    def falhar(nome):
        raise ImportError(nome)

    monkeypatch.setattr(ia_modelos.importlib, "import_module", falhar)
    assert ia_modelos.onnx_disponivel() is False


class SessaoFake:
    def __init__(self, saida):
        self.saida = saida
        self.tensor = None

    def get_inputs(self):
        return [SimpleNamespace(name="x")]

    def run(self, nomes, entradas):
        self.tensor = entradas["x"]
        return [self.saida]


def _mapa(*valores):
    return np.stack([np.full((192, 192), v, np.float32) for v in valores])[np.newaxis]


@pytest.mark.parametrize(
    ("saida", "esperado"),
    [
        (_mapa(0.0, 2.0), 0.881),  # logits, 2 canais
        (_mapa(2.0, 0.0), 0.119),
        (_mapa(0.1, 0.9), 0.9),  # já é probabilidade: sem segundo softmax
        (_mapa(2.0), 0.881),  # 1 canal: sigmoide
    ],
)
def test_pre_e_pos_processamento(saida, esperado):
    sessao = SessaoFake(saida)
    mascara = SegmentadorONNX(sessao=sessao).segmentar(np.full((90, 160, 3), 255, np.uint8))
    assert sessao.tensor.shape == (1, 3, 192, 192)
    assert sessao.tensor.dtype == np.float32
    np.testing.assert_allclose(sessao.tensor, 1.0)
    assert mascara.shape == (90, 160)
    assert mascara.dtype == np.float32
    np.testing.assert_allclose(mascara, esperado, atol=0.01)


def test_segmentar_bruto_nao_amplia_nem_expoe_a_saida_da_sessao():
    sessao = SessaoFake(_mapa(0.1, 0.9))
    bruto = SegmentadorONNX(sessao=sessao).segmentar_bruto(np.full((90, 160, 3), 255, np.uint8))
    assert bruto.shape == (192, 192)
    assert bruto.dtype == np.float32
    np.testing.assert_allclose(bruto, 0.9)
    assert not np.shares_memory(bruto, sessao.saida)
