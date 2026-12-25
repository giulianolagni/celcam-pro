"""Testes dos overlays (moldura, logo e lower-third)."""

from __future__ import annotations

import gc
import math
import time
from pathlib import Path

import av
import numpy as np
import pytest

from celcam.video import overlays as ov
from celcam.video.overlays import (
    ConfigOverlays,
    ProcessadorOverlays,
    compor_overlay_rgba,
    renderizar_lower_third_simples,
)


def _frame(altura: int = 180, largura: int = 320, valor: int = 40) -> np.ndarray:
    imagem = np.full((altura, largura, 3), valor, dtype=np.uint8)
    imagem.flags.writeable = False  # qualquer mutação da entrada estoura
    return imagem


def _salvar_png(caminho: Path, rgba: np.ndarray) -> Path:
    codec = av.CodecContext.create("png", "w")
    codec.width, codec.height = rgba.shape[1], rgba.shape[0]
    codec.pix_fmt = "rgba"
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgba), format="rgba")
    pacotes = codec.encode(quadro) + codec.encode(None)
    caminho.write_bytes(b"".join(bytes(p) for p in pacotes))
    return caminho


def _camada(cor=(255, 0, 0), alfa=255, altura=10, largura=20) -> np.ndarray:
    camada = np.empty((altura, largura, 4), dtype=np.uint8)
    camada[:] = (*cor, alfa)
    return camada


# --- Configuração -----------------------------------------------------------


def test_config_padrao_desligada_e_ida_e_volta():
    config = ConfigOverlays()
    assert not config.ativo
    assert ConfigOverlays.de_dict(config.para_dict()) == config
    assert ConfigOverlays.de_dict(None) == config


def test_config_sanitiza_valores():
    config = ConfigOverlays.de_dict(
        {
            "logo_ativo": "sim",
            "logo_posicao": "centro",
            "logo_escala_pct": 999,
            "logo_opacidade": math.nan,
            "texto_titulo": "a" * 200,
            "texto_subtitulo": 5,
            "texto_opacidade": -1,
            "texto_cor_fundo": "vermelho",
            "moldura_modo": [],
            "moldura_cor": "#ABCDEF",
            "moldura_espessura": math.inf,
        }
    )
    assert config.logo_ativo is False
    assert config.logo_posicao == "superior_direito"
    assert (config.logo_escala_pct, config.logo_opacidade) == (40, 90)
    assert len(config.texto_titulo) == 80 and config.texto_subtitulo == ""
    assert config.texto_opacidade == 20
    assert config.texto_cor_fundo == "#111827"
    assert (config.moldura_modo, config.moldura_cor) == ("desligada", "#abcdef")
    assert config.moldura_espessura == 10


def test_ativo_exige_conteudo():
    assert not ConfigOverlays(logo_ativo=True).ativo
    assert not ConfigOverlays(texto_ativo=True, texto_titulo="  ").ativo
    assert not ConfigOverlays(moldura_modo="imagem").ativo
    assert ConfigOverlays(moldura_modo="solida").ativo
    assert ConfigOverlays(texto_ativo=True, texto_subtitulo="x").ativo


# --- Composição RGBA --------------------------------------------------------


@pytest.mark.parametrize("alfa,esperado", [(0, 40), (128, 148), (255, 255)])
def test_compor_alfa_sem_mutar(alfa, esperado):
    base = _frame()
    saida = compor_overlay_rgba(base, _camada(alfa=alfa), 5, 5)
    assert saida[5, 5, 0] == esperado
    assert saida[0, 0, 0] == 40
    assert (base == 40).all()


def test_compor_recorta_nas_bordas():
    base = _frame()
    saida = compor_overlay_rgba(base, _camada(), -5, -4)
    assert (saida[:6, :15, 0] == 255).all()
    assert saida[6, 0, 0] == 40 and saida[0, 15, 0] == 40
    saida = compor_overlay_rgba(base, _camada(), 315, 175)
    assert (saida[175:, 315:, 0] == 255).all()
    for x, y in ((-20, 0), (320, 0), (0, -10), (0, 180), (1000, 1000)):
        assert np.array_equal(compor_overlay_rgba(base, _camada(), x, y), base)


# --- Logo -------------------------------------------------------------------


@pytest.mark.parametrize("posicao", ov.POSICOES_LOGO)
def test_logo_nos_quatro_cantos(tmp_path, posicao):
    caminho = _salvar_png(tmp_path / "logo.png", _camada(altura=20, largura=40))
    config = ConfigOverlays(
        logo_ativo=True,
        logo_caminho=str(caminho),
        logo_posicao=posicao,
        logo_escala_pct=25,
        logo_opacidade=100,
    )
    saida = ProcessadorOverlays().processar(_frame(), config)
    ys, xs = np.nonzero(saida[..., 0] > 200)
    # 25% de 320 = 80 px, proporção 2:1, margem de 3% de 180 = 5 px.
    assert (xs.max() - xs.min() + 1, ys.max() - ys.min() + 1) == (80, 40)
    assert xs.min() == (5 if posicao.endswith("esquerdo") else 320 - 80 - 5)
    assert ys.min() == (5 if posicao.startswith("superior") else 180 - 40 - 5)


def test_logo_preserva_transparencia_e_aplica_opacidade(tmp_path):
    rgba = _camada(altura=40, largura=80)
    rgba[:, :40, 3] = 0
    caminho = _salvar_png(tmp_path / "logo.png", rgba)
    config = ConfigOverlays(
        logo_ativo=True,
        logo_caminho=str(caminho),
        logo_posicao="superior_esquerdo",
        logo_escala_pct=25,
        logo_opacidade=50,
    )
    saida = ProcessadorOverlays().processar(_frame(), config)
    assert saida[25, 15, 0] == 40  # metade transparente
    assert 140 <= saida[25, 70, 0] <= 155


def test_redimensionar_logo_nao_escurece_as_bordas(tmp_path):
    y, x = np.mgrid[:400, :400]
    rgba = np.zeros((400, 400, 4), dtype=np.uint8)  # fundo preto transparente
    rgba[(x - 200) ** 2 + (y - 200) ** 2 <= 180**2] = 255
    caminho = _salvar_png(tmp_path / "circulo.png", rgba)
    logo = ov.carregar_overlay_rgba(caminho, 47, 100)
    alfa = logo[..., 3]
    bordas = (alfa >= 32) & (alfa < 255)
    assert bordas.any()
    assert logo[..., :3][bordas].min() >= 240


# --- Moldura ----------------------------------------------------------------


def test_moldura_solida_so_nas_bordas_sem_blend_duplo():
    config = ConfigOverlays(
        moldura_modo="solida", moldura_cor="#ff0000", moldura_espessura=8, moldura_opacidade=50
    )
    saida = ProcessadorOverlays().processar(_frame(), config)
    assert saida[0, 0, 0] == saida[0, 100, 0] == saida[90, 0, 0] == saida[179, 319, 0]
    assert saida[0, 0, 0] > 140
    assert (saida[8:-8, 8:-8] == 40).all()


def test_moldura_imagem_com_centro_transparente(tmp_path):
    rgba = np.zeros((90, 160, 4), dtype=np.uint8)
    rgba[:] = (0, 255, 0, 255)
    rgba[10:-10, 10:-10, 3] = 0
    caminho = _salvar_png(tmp_path / "moldura.png", rgba)
    config = ConfigOverlays(moldura_modo="imagem", moldura_imagem=str(caminho))
    processador = ProcessadorOverlays()
    saida = processador.processar(_frame(), config)
    for y, x in ((0, 0), (90, 0), (90, 319), (179, 160)):
        assert saida[y, x, 1] == 255
    assert (saida[40:140, 40:280] == 40).all()


def test_regioes_cobrem_todos_os_pixels_visiveis():
    camada = np.zeros((300, 500, 4), dtype=np.uint8)
    camada[:20, :, 3] = 1
    camada[150:170, 200:210, 3] = 255
    camada[-5:, -5:, 3] = 9
    cobertura = np.zeros(camada.shape[:2], dtype=int)
    for x0, y0, x1, y1 in ov._regioes_visiveis(camada):
        cobertura[y0:y1, x0:x1] += 1
    assert cobertura.max() == 1  # sem sobreposição (evita blend duplo)
    assert (cobertura[camada[..., 3] > 0] == 1).all()


# --- Texto ------------------------------------------------------------------


def test_lower_third_simples():
    card = renderizar_lower_third_simples("São Paulo — Câmera 1", "Estúdio", 1920, 1080)
    assert card.shape[2] == 4 and card.dtype == np.uint8
    assert tuple(card[card.shape[0] // 2, 0]) == (59, 130, 246, 255)
    assert card[0, -1, 3] == 217
    assert (card[..., :3] == 255).all(axis=2).any()
    assert renderizar_lower_third_simples("", " ", 1920, 1080).size == 0
    longo = renderizar_lower_third_simples("W" * 80, "", 640, 360)
    assert longo.shape[1] <= 640 * 0.7


def test_fonte_tem_todos_os_glifos():
    assert len(ov._FONTE) == 64 * 5
    mascara = ov._mascara_texto("I", 1, 10)
    assert mascara[0].tolist() == [False, True, True, True, False]
    assert mascara[:, 2].all()


@pytest.mark.parametrize("posicao", ov.POSICOES_TEXTO)
def test_texto_nas_posicoes(posicao):
    config = ConfigOverlays(texto_ativo=True, texto_titulo="Ana", texto_posicao=posicao)
    saida = ProcessadorOverlays().processar(_frame(360, 640), config)
    ys, xs = np.nonzero((saida != 40).any(axis=2))
    assert (ys.mean() < 180) == posicao.startswith("superior")
    centro = (xs.min() + xs.max()) / 2
    if posicao.endswith("centro"):
        assert abs(centro - 320) <= 1
    else:
        assert (centro < 320) == posicao.endswith("esquerdo")


def test_camada_injetada_tem_prioridade_e_e_copiada():
    config = ConfigOverlays(texto_ativo=True, texto_titulo="Ana", texto_posicao="superior_esquerdo")
    processador = ProcessadorOverlays()
    camada = _camada(cor=(1, 2, 3))
    processador.definir_camada_texto(("a",), camada)
    camada[:] = 0
    assert tuple(processador.processar(_frame(), config)[5, 5]) == (1, 2, 3)
    processador.definir_camada_texto((), None)
    assert tuple(processador.processar(_frame(), config)[5, 5]) != (1, 2, 3)


@pytest.fixture(scope="module")
def app_qt():
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    ids = []
    for nome in ("segoeui", "segoeuib"):  # o offscreen não enxerga as fontes do sistema
        ids.append(QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{nome}.ttf"))
    yield app
    for ident in ids:
        if ident >= 0:
            QFontDatabase.removeApplicationFont(ident)


def test_lower_third_qt(app_qt):
    from celcam.ui.render_overlay import renderizar_lower_third_qt

    args = (1280, 720, "#111827", "#ffffff", "#3b82f6", 85)
    card = renderizar_lower_third_qt("São Paulo — Câmera 1", "Ao vivo", *args)
    gc.collect()
    assert card.dtype == np.uint8 and card.ndim == 3 and card.shape[2] == 4
    assert card.flags.c_contiguous and card.flags.owndata
    meio = card.shape[0] // 2
    assert tuple(card[meio, 0]) == (59, 130, 246, 255)
    assert card[0, 0, 3] == 0  # canto arredondado
    assert abs(int(card[meio, -2, 3]) - 217) <= 2
    assert (card[..., :3] > 240).all(axis=2).any()  # texto desenhado

    assert renderizar_lower_third_qt("", "", *args).size == 0
    longo = renderizar_lower_third_qt("Ç" * 80, "ã" * 100, *args)
    assert longo.shape[1] <= 1280 * 0.7 + 2

    config = ConfigOverlays(texto_ativo=True, texto_titulo="x")
    processador = ProcessadorOverlays()
    processador.definir_camada_texto(("qt",), card)
    assert not np.array_equal(processador.processar(_frame(720, 1280), config), _frame(720, 1280))


# --- Fast-path, erros e desempenho ------------------------------------------


def test_fast_path_desligado():
    base = _frame()
    assert ProcessadorOverlays().processar(base, ConfigOverlays()) is base


def test_caminho_inexistente_nao_reabre_o_disco(tmp_path, monkeypatch):
    chamadas = []

    def contar(nome):
        original = getattr(ov, nome)

        def envoltorio(*args):
            chamadas.append(nome)
            return original(*args)

        monkeypatch.setattr(ov, nome, envoltorio)

    contar("carregar_overlay_rgba")
    contar("carregar_moldura_rgba")
    corrompido = tmp_path / "ruim.png"
    corrompido.write_bytes(b"nao e png")
    config = ConfigOverlays(
        logo_ativo=True,
        logo_caminho=str(tmp_path / "sumiu.png"),
        moldura_modo="imagem",
        moldura_imagem=str(corrompido),
    )
    processador = ProcessadorOverlays()
    base = _frame()
    for _ in range(3):
        assert processador.processar(base, config) is base
    assert sorted(chamadas) == ["carregar_moldura_rgba", "carregar_overlay_rgba"]


def _melhor_ms(funcao) -> float:
    tempos = []
    for _ in range(7):
        inicio = time.perf_counter()
        funcao()
        tempos.append((time.perf_counter() - inicio) * 1000)
    return min(tempos)


def test_desempenho_1080p(tmp_path):
    base = _frame(1080, 1920)
    logo = _salvar_png(tmp_path / "logo.png", _camada(alfa=200, altura=100, largura=200))
    rgba = np.zeros((1080, 1920, 4), dtype=np.uint8)
    rgba[:] = (0, 255, 0, 255)
    rgba[40:-40, 40:-40, 3] = 0
    moldura = _salvar_png(tmp_path / "moldura.png", rgba)

    texto = {"texto_ativo": True, "texto_titulo": "São Paulo", "texto_subtitulo": "Câmera 1"}
    com_logo = {"logo_ativo": True, "logo_caminho": str(logo)}
    casos = {
        "solida": ConfigOverlays(moldura_modo="solida"),
        "solida_40px_50pct": ConfigOverlays(
            moldura_modo="solida", moldura_espessura=40, moldura_opacidade=50
        ),
        "logo": ConfigOverlays(**com_logo),
        "texto": ConfigOverlays(**texto),
        "moldura_png": ConfigOverlays(moldura_modo="imagem", moldura_imagem=str(moldura)),
        "tudo": ConfigOverlays(moldura_modo="solida", **com_logo, **texto),
    }
    tempos = {"copia": _melhor_ms(base.copy)}
    for nome, config in casos.items():
        processador = ProcessadorOverlays()
        processador.processar(base, config)  # aquece os caches
        tempos[nome] = _melhor_ms(lambda: processador.processar(base, config))
    print(" ".join(f"{n}={t:.2f}ms" for n, t in tempos.items()))
    assert tempos["tudo"] < 20 and tempos["moldura_png"] < 40
