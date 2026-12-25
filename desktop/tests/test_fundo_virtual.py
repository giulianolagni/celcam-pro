import time

import av
import numpy as np
import pytest

from celcam.video.fundo_virtual import (
    COR_CHROMA_AZUL,
    COR_CHROMA_VERDE,
    ProcessadorFundoVirtual,
    _suprimir_vazamento_u8,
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


def _cena_1080p():
    """Silhueta de borda suave sobre tela verde com ruído."""
    yy, xx = np.mgrid[0:1080, 0:1920].astype(np.float32)
    distancia = np.hypot((xx - 960) / 460, (yy - 700) / 640)
    mascara = np.clip((1.02 - distancia) / 0.04, 0.0, 1.0).astype(np.float32)
    ruido = np.random.default_rng(2).integers(-6, 7, (1080, 1920, 3))
    tela = np.where(mascara[..., None] > 0.5, (180, 140, 120), parsear_cor_hex(COR_CHROMA_VERDE))
    return np.clip(tela + ruido, 0, 255).astype(np.uint8), mascara


def _melhor_ms(funcao, repeticoes=7):
    funcao()
    tempos = []
    for _ in range(repeticoes):
        inicio = time.perf_counter()
        funcao()
        tempos.append(time.perf_counter() - inicio)
    return min(tempos) * 1000


def test_desempenho_1080p():
    imagem, mascara = _cena_1080p()
    alfa = (mascara * 255.0 + 0.5).astype(np.uint8)
    fundo = gerar_fundo_cor("#1e2430", 1920, 1080)
    chave = parsear_cor_hex(COR_CHROMA_VERDE)
    chroma = ProcessadorFundoVirtual()
    chroma.fundo_modo = "chroma"
    pessoa = ProcessadorFundoVirtual(SegmentadorBrutoFake(mascara[::5, ::10][:192, :192]))
    pessoa.fundo_modo = "desfoque"
    tempos = {
        "desfoque": _melhor_ms(lambda: desfocar_imagem(imagem, 60)),
        "compor": _melhor_ms(lambda: compor_fundo(imagem, fundo, alfa)),
        "ema_192": _melhor_ms(lambda: pessoa._suavizar(np.ones((192, 192), np.float32))),
        "mascara_chroma": _melhor_ms(lambda: chroma._mascara_chroma(imagem, chave)),
        "spill": _melhor_ms(lambda: _suprimir_vazamento_u8(imagem, alfa, 1)),
        "chroma_total": _melhor_ms(lambda: chroma.processar(imagem)),
        "desfoque_total_sem_inferencia": _melhor_ms(lambda: pessoa.processar(imagem)),
    }
    tempos["desfoque_mais_compor"] = _melhor_ms(
        lambda: compor_fundo(imagem, desfocar_imagem(imagem, 60), alfa)
    )
    print("\n1080p (ms):", {nome: round(valor, 1) for nome, valor in tempos.items()})
    # limites com folga para máquinas de CI; a meta real é 9 e 15 ms
    assert tempos["desfoque_mais_compor"] < 33
    assert tempos["chroma_total"] < 50


class SegmentadorBrutoFake:
    """Como o ``SegmentadorONNX``: entrega a probabilidade ``192x192``."""

    def __init__(self, *mapas):
        self.mapas = list(mapas)

    def segmentar_bruto(self, imagem):
        return self.mapas.pop(0) if len(self.mapas) > 1 else self.mapas[0]

    def segmentar(self, imagem):
        raise AssertionError("deveria usar segmentar_bruto")


def _probabilidade(valor):
    return np.full((192, 192), valor, np.float32)


def test_ema_em_baixa_resolucao_reinicia_ao_trocar_tamanho():
    segmentador = SegmentadorBrutoFake(*[_probabilidade(v) for v in (1.0, 0.0, 0.0)])
    processador = ProcessadorFundoVirtual(segmentador)
    processador.fundo_modo, processador.fundo_cor = "cor", "#000000"
    imagem = _lisa((200, 200, 200))
    original = imagem.copy()
    assert processador.processar(imagem)[0, 0, 0] == 200
    assert processador.processar(imagem)[0, 0, 0] == 60  # 0.7 * 0 + 0.3 * 1
    assert processador._mascara.shape == (192, 192)
    assert processador.processar(_lisa((200, 200, 200), 72, 128)).max() == 0
    np.testing.assert_array_equal(imagem, original)


def test_ruido_nos_extremos_da_mascara_vira_opaco_ou_transparente():
    for probabilidade, esperado in ((0.99, 200), (0.01, 0)):
        processador = ProcessadorFundoVirtual(SegmentadorBrutoFake(_probabilidade(probabilidade)))
        processador.fundo_modo, processador.fundo_cor = "cor", "#000000"
        assert np.all(processador.processar(_lisa((200, 200, 200))) == esperado)


def test_fundo_de_cor_solida_e_cacheado_e_nunca_devolvido():
    processador = ProcessadorFundoVirtual(SegmentadorBrutoFake(_probabilidade(0.0)))
    processador.fundo_modo, processador.fundo_cor = "cor", "#010203"
    imagem = _lisa((200, 200, 200))
    fundo = processador._fundo_estatico(imagem, usar_imagem=False)
    assert processador._fundo_estatico(imagem, usar_imagem=False) is fundo
    assert not fundo.flags.writeable
    saida = processador.processar(imagem)
    assert saida is not fundo and saida.flags.writeable
    assert gerar_fundo_cor("#010203", 64, 36).flags.writeable


@pytest.mark.parametrize(("altura", "largura"), [(1, 3), (37, 61), (135, 241)])
def test_composicao_exata_e_sem_mutar(altura, largura):
    aleatorio = np.random.default_rng(3)
    frente, fundo = (aleatorio.integers(0, 256, (altura, largura, 3), np.uint8) for _ in range(2))
    for _ in range(2):  # o grafo reutilizado devolve o quadro atual, não o anterior
        alfa = aleatorio.integers(0, 256, (altura, largura), np.uint8)
        alfa.flat[:2] = 0, 255
        originais = frente.copy(), fundo.copy(), alfa.copy()
        peso = alfa[..., None].astype(np.uint32)
        esperado = (frente * peso + fundo * (255 - peso) + 127) // 255
        np.testing.assert_array_equal(compor_fundo(frente, fundo, alfa), esperado)
        np.testing.assert_array_equal(compor_fundo(frente, fundo, alfa.astype(np.float32) / 255), esperado)
        for atual, antes in zip((frente, fundo, alfa), originais):
            np.testing.assert_array_equal(atual, antes)
        frente = frente[::-1]  # entrada não contígua


def test_supressao_inteira_equivale_a_publica():
    imagem = _lisa((100, 200, 90), 1, 3)
    alfa = np.array([[255, 128, 3]], np.uint8)
    chave = parsear_cor_hex(COR_CHROMA_VERDE)
    publica = suprimir_vazamento_chroma(imagem, alfa.astype(np.float32) / 255, chave)
    np.testing.assert_allclose(_suprimir_vazamento_u8(imagem, alfa, 1), publica, atol=1)
    assert _suprimir_vazamento_u8(imagem, np.full((1, 3), 255, np.uint8), 1) is imagem
    assert imagem[0, 1].tolist() == [100, 200, 90]
