"""Testes dos ajustes de cor e da LUT `.cube`."""

import time
from pathlib import Path

import numpy as np
import pytest

from celcam.video import cor
from celcam.video.cor import (
    ConfigCor,
    ErroLut,
    ProcessadorCor,
    ajustar_brilho_contraste,
    ajustar_nitidez,
    ajustar_saturacao,
    aplicar_lut,
    carregar_lut_cube,
)


def _imagem(altura: int = 150, largura: int = 97) -> np.ndarray:
    imagem = np.random.default_rng(7).integers(0, 256, (altura, largura, 3), dtype=np.uint8)
    imagem.flags.writeable = False  # qualquer mutação da entrada estoura
    return imagem


def _cube_3d(caminho: Path, n: int, funcao, cabecalho: str = "") -> Path:
    linhas = [cabecalho, f"LUT_3D_SIZE {n}"]
    for b in range(n):
        for g in range(n):
            for r in range(n):  # R varia mais rápido
                saida = funcao(r / (n - 1), g / (n - 1), b / (n - 1))
                linhas.append(" ".join(f"{v:.6f}" for v in saida))
    caminho.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return caminho


def _identidade(r, g, b):
    return r, g, b


# --- Configuração -----------------------------------------------------------


def test_config_padrao_neutra_e_ida_e_volta():
    config = ConfigCor()
    assert not config.ativo
    assert ConfigCor.de_dict(config.para_dict()) == config
    assert not ConfigCor(lut_caminho="x.cube", lut_intensidade=0).ativo
    assert ConfigCor(lut_caminho="x.cube").ativo
    assert ConfigCor(nitidez=1).ativo


def test_de_dict_sanitiza():
    config = ConfigCor.de_dict(
        {
            "brilho": 500,
            "contraste": float("nan"),
            "saturacao": "50",
            "nitidez": -3,
            "lut_caminho": 12,
            "lut_intensidade": float("inf"),
        }
    )
    assert config == ConfigCor(brilho=100)
    assert ConfigCor.de_dict(None) == ConfigCor()
    assert ConfigCor.de_dict({"brilho": True, "contraste": 10.6}) == ConfigCor(contraste=11)


# --- Ajustes ----------------------------------------------------------------


def test_fast_path_neutro_devolve_a_propria_imagem():
    imagem = _imagem()
    assert ProcessadorCor().processar(imagem, ConfigCor()) is imagem


def test_brilho_e_contraste_saturam_nos_limites():
    imagem = _imagem()
    assert (ajustar_brilho_contraste(imagem, 100, 0) == 255).all()
    assert (ajustar_brilho_contraste(imagem, -100, 0) == 0).all()
    assert np.array_equal(ajustar_brilho_contraste(imagem, 0, 0), imagem)
    claro = ajustar_brilho_contraste(imagem, 20, 0)
    assert np.array_equal(claro, np.clip(imagem.astype(int) + 51, 0, 255))
    forte = ajustar_brilho_contraste(imagem, 0, 100)
    assert np.abs(forte.astype(int) - np.clip(imagem * 2.0 - 127.5, 0, 255)).max() <= 0.5


def test_saturacao():
    imagem = _imagem()
    cinza = ajustar_saturacao(imagem, -100)
    assert np.array_equal(cinza[..., 0], cinza[..., 1])
    assert np.array_equal(cinza[..., 1], cinza[..., 2])
    referencia = imagem @ np.array([0.2126, 0.7152, 0.0722])
    assert np.abs(cinza[..., 0] - referencia).max() <= 1.5
    dobro = ajustar_saturacao(imagem, 100)
    y = cinza.astype(int)
    assert np.array_equal(dobro, np.clip(y + 2 * (imagem.astype(int) - y), 0, 255))


def test_nitidez_realca_bordas_e_preserva_areas_lisas():
    imagem = np.full((200, 40, 3), 80, dtype=np.uint8)
    imagem[:, 20:] = 170
    imagem.flags.writeable = False
    saida = ajustar_nitidez(imagem, 100)
    assert (saida[:, 19] < 80).all() and (saida[:, 20] > 170).all()
    assert (saida[:, :19] == 80).all() and (saida[:, 21:] == 170).all()


@pytest.mark.parametrize(
    "funcao",
    [
        lambda img: ajustar_nitidez(img, 70),
        lambda img: ajustar_saturacao(img, 40),
    ],
)
def test_faixas_nao_deixam_emendas(monkeypatch, funcao):
    monkeypatch.setattr(cor, "_filtrar", lambda *a, **k: None)  # as faixas são do NumPy
    imagem = _imagem()
    em_faixas = funcao(imagem)
    monkeypatch.setattr(cor, "_LINHAS_POR_FAIXA", 10_000)
    assert np.array_equal(em_faixas, funcao(imagem))


# --- LUT .cube --------------------------------------------------------------


def test_lut_3d_identidade_e_cabecalho(tmp_path):
    cabecalho = '# comentário\n\nTITLE "Minha LUT"\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1'
    lut = carregar_lut_cube(_cube_3d(tmp_path / "id.cube", 5, _identidade, cabecalho))
    assert (lut.dimensao, lut.tamanho, lut.titulo) == (3, 5, "Minha LUT")
    assert lut.tabela.dtype == np.float32
    imagem = _imagem()
    assert np.array_equal(aplicar_lut(imagem, lut), imagem)


def test_lut_3d_ordem_r_g_b_e_intensidade(tmp_path):
    # Rotação de canais: troca de ordem na leitura daria outro resultado.
    lut = carregar_lut_cube(_cube_3d(tmp_path / "rot.cube", 4, lambda r, g, b: (g, b, r)))
    imagem = _imagem()
    esperado = imagem[..., [1, 2, 0]]
    assert np.array_equal(aplicar_lut(imagem, lut, 100), esperado)
    assert np.array_equal(aplicar_lut(imagem, lut, 0), imagem)
    meio = (imagem.astype(float) + esperado) / 2
    assert np.abs(aplicar_lut(imagem, lut, 50) - meio).max() <= 0.5


def test_lut_3d_trilinear_entre_os_nos(tmp_path):
    # Com 2 nós por eixo, r*g*b é reproduzido exatamente pela interpolação trilinear.
    lut = carregar_lut_cube(_cube_3d(tmp_path / "tri.cube", 2, lambda r, g, b: (r * g * b,) * 3))
    imagem = _imagem()
    normalizada = imagem / 255.0
    esperado = normalizada.prod(axis=2) * 255.0
    assert np.abs(aplicar_lut(imagem, lut)[..., 0] - esperado).max() <= 0.51


def test_lut_1d_inversao(tmp_path):
    caminho = tmp_path / "inv.cube"
    caminho.write_text("LUT_1D_SIZE 2\n1 1 1\n0 0 0\n", encoding="utf-8")
    lut = carregar_lut_cube(caminho)
    imagem = _imagem()
    assert lut.dimensao == 1
    assert np.array_equal(aplicar_lut(imagem, lut), 255 - imagem)
    assert np.array_equal(aplicar_lut(imagem, lut, 0), imagem)


@pytest.mark.parametrize("dimensao", [1, 3])
def test_lut_dominio(tmp_path, dimensao):
    dominio = "DOMAIN_MIN 0 0 0\nDOMAIN_MAX 2 2 2"
    caminho = tmp_path / "dom.cube"
    if dimensao == 3:
        _cube_3d(caminho, 3, _identidade, dominio)
    else:
        caminho.write_text(f"{dominio}\nLUT_1D_SIZE 2\n0 0 0\n1 1 1\n", encoding="utf-8")
    imagem = _imagem()
    saida = aplicar_lut(imagem, carregar_lut_cube(caminho))
    assert np.abs(saida - imagem / 2.0).max() <= 0.51


@pytest.mark.parametrize(
    "conteudo",
    [
        "",
        "LUT_1D_SIZE 3\n0 0 0\n1 1 1\n",
        "LUT_1D_SIZE 2\n0 0 0\nnan 1 1\n",
        "LUT_1D_SIZE 2\n0 0 0\n1 1\n",
        "LUT_1D_SIZE 2\n0 0 0\n1 1 x\n",
        "LUT_3D_SIZE 66\n",
        "LUT_1D_SIZE 1\n0 0 0\n",
        "LUT_1D_SIZE dois\n",
        "LUT_1D_SIZE 2\nLUT_3D_SIZE 2\n0 0 0\n1 1 1\n",
        "LUT_1D_SIZE 2\nDOMAIN_MAX 0 1 1\n0 0 0\n1 1 1\n",
    ],
)
def test_lut_invalida(tmp_path, conteudo):
    caminho = tmp_path / "ruim.cube"
    caminho.write_text(conteudo, encoding="utf-8")
    with pytest.raises(ErroLut):
        carregar_lut_cube(caminho)


def test_lut_ausente(tmp_path):
    with pytest.raises(ErroLut):
        carregar_lut_cube(tmp_path / "nao_existe.cube")


# --- Orquestrador -----------------------------------------------------------


def test_processador_ordem_das_etapas(tmp_path):
    caminho = _cube_3d(tmp_path / "rot.cube", 4, lambda r, g, b: (g, b, r))
    config = ConfigCor(brilho=10, contraste=20, saturacao=30, nitidez=40, lut_caminho=str(caminho))
    imagem = _imagem()
    esperado = ajustar_brilho_contraste(imagem, 10, 20)
    esperado = ajustar_saturacao(esperado, 30)
    esperado = aplicar_lut(esperado, carregar_lut_cube(caminho))
    esperado = ajustar_nitidez(esperado, 40)
    saida = ProcessadorCor().processar(imagem, config)
    assert np.abs(saida.astype(int) - esperado).max() <= 2
    assert not cor._falhas  # o caminho FFmpeg foi de fato usado


def test_processador_sem_ffmpeg_cai_no_numpy(tmp_path, monkeypatch):
    monkeypatch.setattr(cor, "_filtrar", lambda *a, **k: None)
    caminho = _cube_3d(tmp_path / "rot.cube", 4, lambda r, g, b: (g, b, r))
    config = ConfigCor(brilho=10, contraste=20, saturacao=30, nitidez=40, lut_caminho=str(caminho))
    imagem = _imagem()
    esperado = ajustar_brilho_contraste(imagem, 10, 20)
    esperado = ajustar_saturacao(esperado, 30)
    esperado = aplicar_lut(esperado, carregar_lut_cube(caminho))
    esperado = ajustar_nitidez(esperado, 40)
    assert np.array_equal(ProcessadorCor().processar(imagem, config), esperado)


@pytest.mark.parametrize("saturacao", [0, 30])
def test_processador_com_lut_1d(tmp_path, saturacao):
    caminho = tmp_path / "inv.cube"
    caminho.write_text("LUT_1D_SIZE 2\n1 1 1\n0 0 0\n", encoding="utf-8")
    config = ConfigCor(brilho=10, contraste=20, saturacao=saturacao, lut_caminho=str(caminho))
    imagem = _imagem()
    esperado = ajustar_brilho_contraste(imagem, 10, 20)
    if saturacao:
        esperado = ajustar_saturacao(esperado, saturacao)
    esperado = aplicar_lut(esperado, carregar_lut_cube(caminho))
    saida = ProcessadorCor().processar(imagem, config)
    assert np.abs(saida.astype(int) - esperado).max() <= (2 if saturacao else 0)


def test_processador_cacheia_erro_e_limpa_ao_remover(tmp_path, monkeypatch):
    chamadas = []
    original = cor.carregar_lut_cube
    monkeypatch.setattr(cor, "carregar_lut_cube", lambda c: chamadas.append(c) or original(c))
    processador = ProcessadorCor()
    imagem = _imagem()
    ruim = ConfigCor(lut_caminho=str(tmp_path / "nao_existe.cube"))
    for _ in range(3):
        assert np.array_equal(processador.processar(imagem, ruim), imagem)
    assert len(chamadas) == 1 and processador.erro_lut

    processador.processar(imagem, ConfigCor())  # removida: caminho rápido
    assert processador.erro_lut == ""

    processador.processar(imagem, ruim)
    boa = _cube_3d(tmp_path / "id.cube", 2, _identidade)
    processador.processar(imagem, ConfigCor(lut_caminho=str(boa)))
    assert processador.erro_lut == ""


# --- Desempenho -------------------------------------------------------------


def _melhor_ms(funcao) -> float:
    tempos = []
    for _ in range(5):
        inicio = time.perf_counter()
        funcao()
        tempos.append(time.perf_counter() - inicio)
    return min(tempos) * 1000.0


def test_desempenho_1080p(tmp_path):
    imagem = _imagem(1080, 1920)
    lut = carregar_lut_cube(_cube_3d(tmp_path / "id33.cube", 33, _identidade))
    caminho_1d = tmp_path / "um.cube"
    caminho_1d.write_text("LUT_1D_SIZE 2\n1 1 1\n0 0 0\n", encoding="utf-8")
    lut_1d = carregar_lut_cube(caminho_1d)
    aplicar_lut(imagem, lut)  # aquece a tabela expandida
    tempos = {
        "brilho/contraste": _melhor_ms(lambda: ajustar_brilho_contraste(imagem, 10, 10)),
        "saturacao": _melhor_ms(lambda: ajustar_saturacao(imagem, 30)),
        "nitidez": _melhor_ms(lambda: ajustar_nitidez(imagem, 50)),
        "lut 1D": _melhor_ms(lambda: aplicar_lut(imagem, lut_1d)),
        "lut 3D 33": _melhor_ms(lambda: aplicar_lut(imagem, lut)),
    }
    processador = ProcessadorCor()
    config = ConfigCor(
        brilho=10, contraste=10, saturacao=30, nitidez=50, lut_caminho=str(tmp_path / "id33.cube")
    )
    processador.processar(imagem, config)  # monta o grafo
    tempos["cadeia completa"] = _melhor_ms(lambda: processador.processar(imagem, config))
    print(" | ".join(f"{nome}: {ms:.1f} ms" for nome, ms in tempos.items()))
    # Folga larga para não oscilar em máquinas lentas; os números reais vão no relatório.
    assert tempos["brilho/contraste"] < 40
    assert tempos["lut 1D"] < 60
    assert tempos["cadeia completa"] < 150
    assert sum(tempos.values()) < 600
    assert not cor._falhas
