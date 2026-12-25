import av
import numpy as np
import pytest

from celcam.video.fundo_virtual import (
    COR_CHROMA_AZUL,
    COR_CHROMA_VERDE,
    ProcessadorFundoVirtual,
    calcular_mascara_chroma,
    carregar_imagem_fundo,
    compor_fundo,
    desfocar_imagem,
    gerar_fundo_cor,
    parsear_cor_hex,
    suprimir_vazamento_chroma,
)


def _ruido(altura=72, largura=128):
    return np.random.default_rng(1).integers(0, 256, (altura, largura, 3), dtype=np.uint8)


def _lisa(cor, altura=36, largura=64):
    return np.full((altura, largura, 3), cor, dtype=np.uint8)


class SegmentadorFake:
    def __init__(self, *valores):
        self.valores = list(valores)

    def segmentar(self, imagem):
        return np.full(imagem.shape[:2], self.valores.pop(0), np.float32)


def test_cor_hex():
    assert parsear_cor_hex("#0047bb") == (0, 71, 187)
    assert parsear_cor_hex("xyz", "#010203") == (1, 2, 3)
    fundo = gerar_fundo_cor("#010203", 4, 2)
    assert fundo.shape == (2, 4, 3)
    assert fundo[1, 3].tolist() == [1, 2, 3]


def test_desfoque_reduz_variancia_sem_mutar():
    imagem = _ruido()
    original = imagem.copy()
    saida = desfocar_imagem(imagem, 60)
    assert saida.shape == imagem.shape and saida.dtype == np.uint8
    assert saida.var() < imagem.var() / 4
    np.testing.assert_array_equal(imagem, original)


def test_desfoque_preserva_cor_lisa():
    saida = desfocar_imagem(_lisa((200, 100, 50)), 100)
    np.testing.assert_allclose(saida, _lisa((200, 100, 50)), atol=2)


@pytest.mark.parametrize("cor", [COR_CHROMA_VERDE, COR_CHROMA_AZUL])
def test_chroma_separa_tela_inclusive_na_sombra(cor):
    chave = parsear_cor_hex(cor)
    telas = [chave, tuple(c // 2 for c in chave)]
    frente = [(0, 0, 0), (255, 255, 255), (128, 128, 128), (224, 172, 140), (120, 80, 60), (200, 30, 30)]
    imagem = np.array([telas + frente], dtype=np.uint8)
    mascara = calcular_mascara_chroma(imagem, chave)
    assert mascara.dtype == np.float32
    np.testing.assert_array_equal(mascara[0], [0, 0] + [1] * len(frente))


def test_chroma_chave_sem_cor_e_sem_suavizacao():
    imagem = np.array([[(0, 0, 0), (255, 255, 255)]], dtype=np.uint8)
    np.testing.assert_array_equal(calcular_mascara_chroma(imagem, (0, 0, 0), 35, 0)[0], [0, 1])


def test_supressao_de_spill_so_nas_bordas():
    imagem = _lisa((100, 200, 90), 1, 3)
    original = imagem.copy()
    mascara = np.array([[1.0, 0.5, 0.01]], np.float32)
    saida = suprimir_vazamento_chroma(imagem, mascara, parsear_cor_hex(COR_CHROMA_VERDE))
    assert saida[0, 0].tolist() == [100, 200, 90]
    assert saida[0, 1].tolist() == [100, 150, 90]
    assert saida[0, 2].tolist() == [100, 101, 90]
    np.testing.assert_array_equal(imagem, original)


def test_composicao_alfa():
    frente, fundo = _lisa((200, 200, 200), 1, 3), _lisa((0, 0, 0), 1, 3)
    saida = compor_fundo(frente, fundo, np.array([[0.0, 0.5, 1.0]], np.float32))
    assert saida[0, :, 0].tolist() == [0, 100, 200]
    assert saida.dtype == np.uint8 and saida.flags["C_CONTIGUOUS"]


def test_suavizacao_temporal_e_reinicio():
    processador = ProcessadorFundoVirtual(SegmentadorFake(1.0, 0.0, 0.0))
    processador.fundo_modo, processador.fundo_cor = "cor", "#000000"
    imagem = _lisa((200, 200, 200))
    assert processador.processar(imagem)[0, 0, 0] == 200
    assert processador.processar(imagem)[0, 0, 0] == 60  # 0.7 * 0 + 0.3 * 1
    processador.reiniciar()
    assert processador.processar(imagem)[0, 0, 0] == 0


@pytest.mark.parametrize("modo", ["desligado", "desfoque", "imagem", "cor"])
def test_sem_segmentador_devolve_original(modo):
    processador = ProcessadorFundoVirtual()
    processador.fundo_modo = modo
    imagem = _ruido()
    assert processador.processar(imagem) is imagem


def _gravar_png(caminho, imagem):
    with av.open(str(caminho), "w", format="image2") as saida:
        fluxo = saida.add_stream("png", rate=1)
        fluxo.height, fluxo.width = imagem.shape[:2]
        fluxo.pix_fmt = "rgb24"
        quadro = av.VideoFrame.from_ndarray(imagem, format="rgb24")
        for pacote in [*fluxo.encode(quadro), *fluxo.encode()]:
            saida.mux(pacote)


def test_carrega_imagem_png_e_usa_no_chroma(tmp_path):
    caminho = tmp_path / "fundo.png"
    _gravar_png(caminho, _lisa((10, 20, 30), 40, 40))
    carregada = carregar_imagem_fundo(caminho, 64, 36)
    assert carregada.shape == (36, 64, 3)
    np.testing.assert_allclose(carregada, _lisa((10, 20, 30)), atol=2)
    assert carregar_imagem_fundo(caminho, 64, 36) is carregada

    processador = ProcessadorFundoVirtual()
    processador.fundo_modo, processador.fundo_imagem = "chroma", str(caminho)
    saida = processador.processar(_lisa(parsear_cor_hex(COR_CHROMA_VERDE)))
    np.testing.assert_allclose(saida, carregada, atol=2)


@pytest.mark.parametrize("conteudo", [None, b"nao e imagem"])
def test_imagem_invalida_usa_cor(tmp_path, conteudo):
    caminho = tmp_path / "ruim.png"
    if conteudo:
        caminho.write_bytes(conteudo)
    processador = ProcessadorFundoVirtual()
    processador.fundo_modo, processador.fundo_imagem = "chroma", str(caminho)
    processador.fundo_cor = "#010203"
    imagem = _lisa(parsear_cor_hex(COR_CHROMA_VERDE))
    for _ in range(2):
        assert processador.processar(imagem)[0, 0].tolist() == [1, 2, 3]
