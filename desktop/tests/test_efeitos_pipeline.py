"""Cadeia de efeitos (Auto-Framing → Fundo Virtual) no pipeline, só com fakes."""

import threading
from types import SimpleNamespace

import numpy as np
import pytest
from test_ui import ESTADO, WebcamFalsa, _gerar_stream_h264, app, esperar_qt  # noqa: E402, F401

from celcam.perfil import RepositorioPerfis, chave_dispositivo
from celcam.rede.protocolo import FrameVideo, TipoFrame
from celcam.ui.janela_principal import JanelaPrincipal
from celcam.video import efeitos as modulo
from celcam.video.cor import ConfigCor
from celcam.video.efeitos import ConfigEfeitosVisuais, EfeitosVisuais
from celcam.video.overlays import ConfigOverlays
from celcam.video.pipeline import PipelineVideo
from celcam.video.processador import ProcessadorFrame

LIGADO = ConfigEfeitosVisuais(fundo_modo="cor", auto_framing=True)


class Etapa:
    """Processador falso: soma ``marca`` ao quadro e registra a chamada."""

    def __init__(self, nome, marca, chamadas):
        self.nome, self.marca, self.chamadas = nome, marca, chamadas
        self.controlador = SimpleNamespace(zoom_max=0.0, suavidade="")
        self.segmentador = self.detector = None
        self.reinicios = 0
        self.falhar = False
        self.saida = None

    def reiniciar(self):
        self.reinicios += 1

    def processar(self, imagem):
        self.chamadas.append((self.nome, imagem))
        if self.falhar:
            raise RuntimeError("efeito quebrou")
        self.saida = imagem + np.uint8(self.marca)
        return self.saida


class GerenciadorFalso:
    def __init__(self, diretorio):
        self.diretorio_cache = diretorio
        self.baixados = []

    def modelo_disponivel(self, chave):
        return False

    def caminho_modelo(self, chave):
        return self.diretorio_cache / chave

    def garantir_modelo(self, chave):
        self.baixados.append(chave)
        return self.caminho_modelo(chave)


@pytest.fixture
def cadeia(tmp_path):
    chamadas = []
    fundo, framing = Etapa("fundo", 2, chamadas), Etapa("framing", 1, chamadas)
    ef = EfeitosVisuais(GerenciadorFalso(tmp_path), fundo, framing)
    return SimpleNamespace(ef=ef, fundo=fundo, framing=framing, chamadas=chamadas)


def _quadro():
    return np.zeros((4, 4, 3), dtype=np.uint8)


def test_desligado_nao_faz_trabalho(cadeia):
    imagem = _quadro()
    assert cadeia.ef.processar(imagem) is imagem
    assert not cadeia.chamadas
    assert cadeia.ef.preparar_modelos() == ("", False)


def test_ordem_framing_depois_fundo_e_config_repassada(cadeia):
    cadeia.ef.definir_config(LIGADO)
    saida = cadeia.ef.processar(_quadro())
    assert [nome for nome, _ in cadeia.chamadas] == ["framing", "fundo"]
    assert cadeia.chamadas[1][1] is cadeia.framing.saida
    assert (saida == 3).all()
    assert cadeia.fundo.fundo_modo == "cor"
    assert cadeia.framing.controlador.zoom_max == 2.0


@pytest.mark.parametrize("quebrada, esperado", [("framing", 2), ("fundo", 1)])
def test_falha_em_um_efeito_mantem_o_outro(cadeia, quebrada, esperado):
    getattr(cadeia, quebrada).falhar = True
    cadeia.ef.definir_config(LIGADO)
    assert (cadeia.ef.processar(_quadro()) == esperado).all()


def test_religar_e_reiniciar_zeram_estado_temporal(cadeia):
    def reinicios():
        cadeia.ef.processar(_quadro())
        return cadeia.fundo.reinicios, cadeia.framing.reinicios

    cadeia.ef.definir_config(LIGADO)
    assert reinicios() == (1, 1)
    assert reinicios() == (1, 1)
    cadeia.ef.definir_config(ConfigEfeitosVisuais())
    cadeia.ef.definir_config(LIGADO)  # desligou e religou sem frame no meio
    assert reinicios() == (2, 2)
    cadeia.ef.reiniciar()
    assert reinicios() == (3, 3)


def test_preparar_modelos(cadeia, monkeypatch):
    class Modelo:
        def __init__(self, caminho):
            self.caminho = caminho

    monkeypatch.setattr(modulo, "onnx_disponivel", lambda: True)
    monkeypatch.setattr(modulo, "SegmentadorONNX", Modelo)
    monkeypatch.setattr(modulo, "DetectorRostoONNX", Modelo)
    cadeia.ef.definir_config(LIGADO)
    mensagem, baixar = cadeia.ef.preparar_modelos()
    assert mensagem and baixar and not cadeia.ef.gerenciador.baixados
    assert cadeia.ef.preparar_modelos(forcar_download=True) == ("", False)
    assert cadeia.ef.gerenciador.baixados == ["segmentacao", "rosto"]
    assert cadeia.fundo.segmentador and cadeia.framing.detector


def test_preparar_modelos_rebaixa_cache_corrompido_e_nao_levanta(cadeia, monkeypatch):
    def quebrado(caminho):
        raise RuntimeError("onnx inválido")

    monkeypatch.setattr(modulo, "onnx_disponivel", lambda: True)
    monkeypatch.setattr(modulo, "SegmentadorONNX", quebrado)
    monkeypatch.setattr(modulo, "DetectorRostoONNX", lambda caminho: "detector")
    cadeia.ef.definir_config(ConfigEfeitosVisuais(fundo_modo="desfoque", auto_framing=True))
    mensagem, baixar = cadeia.ef.preparar_modelos(forcar_download=True)
    assert "onnx inválido" in mensagem and baixar
    assert cadeia.ef.gerenciador.baixados == ["segmentacao", "segmentacao", "rosto"]
    assert cadeia.framing.detector == "detector"
    monkeypatch.setattr(modulo, "onnx_disponivel", lambda: False)
    mensagem, baixar = cadeia.ef.preparar_modelos()
    assert mensagem and not baixar


def _pipeline(cadeia):
    webcam, previews, gravados = WebcamFalsa(), [], []
    pipe = PipelineVideo(
        ProcessadorFrame(640, 360), webcam, lambda img, w, h: previews.append(img), efeitos=cadeia.ef
    )
    pipe.gravador = SimpleNamespace(adicionar=gravados.append)
    cadeia.ef.definir_config(LIGADO)
    idr = FrameVideo(TipoFrame.IDR, 1, 0, _gerar_stream_h264(320, 180, 1)[0])
    return pipe, idr, webcam, previews, gravados


def test_pipeline_propaga_efeitos_para_todas_as_saidas(cadeia):
    pipe, idr, webcam, previews, gravados = _pipeline(cadeia)
    pipe.processar(idr)
    final = cadeia.fundo.saida
    assert pipe.ultimo_quadro is final and previews[0] is final and gravados[0] is final
    assert (webcam.quadros[0] == final).all()
    antes = cadeia.fundo.reinicios
    pipe.reiniciar()
    cadeia.ef.processar(_quadro())
    assert cadeia.fundo.reinicios == antes + 1


def test_pipeline_pausado_pula_efeitos(cadeia):
    pipe, idr, _, previews, _ = _pipeline(cadeia)
    pipe.definir_pausado(True)
    pipe.processar(idr)
    assert not cadeia.chamadas
    assert all(img is previews[0] for img in previews)


def test_pipeline_nao_emite_quadro_real_se_pausar_durante_os_efeitos(cadeia):
    pipe, idr, _, previews, _ = _pipeline(cadeia)
    original = cadeia.fundo.processar

    def pausar_no_meio(imagem):
        pipe.definir_pausado(True)
        return original(imagem)

    cadeia.fundo.processar = pausar_no_meio
    pipe.processar(idr)
    assert len(previews) == 2 and previews[1] is previews[0]


def test_pipeline_sobrevive_a_excecao_no_efeito(cadeia):
    cadeia.framing.falhar = cadeia.fundo.falhar = True
    pipe, idr, webcam, previews, _ = _pipeline(cadeia)
    pipe.processar(idr)
    assert len(previews) == len(webcam.quadros) == 1


# ------------------------------------------------------- integração com a janela
def test_janela_integra_efeitos_sem_travar_e_persiste_no_perfil(app, tmp_path):
    perfis = RepositorioPerfis(tmp_path / "perfis")
    janela = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, perfis=perfis)
    janela.efeitos = EfeitosVisuais(GerenciadorFalso(tmp_path))
    liberar, chamadas = threading.Event(), []

    def preparar(forcar_download=False, ao_status=None):
        chamadas.append(forcar_download)
        liberar.wait(5)
        return "Modelos de IA não baixados.", True

    janela.efeitos.preparar_modelos = preparar
    painel = janela.painel_controles
    try:
        janela._estado = ESTADO
        janela._conectar("127.0.0.1", 1, 2)  # portas fechadas: só monta o pipeline
        assert janela._adaptador.pipeline.efeitos is janela.efeitos

        painel.chk_auto_framing.setChecked(True)  # retorna com a preparação ainda bloqueada
        assert janela.efeitos.config.auto_framing and perfis.efeitos_ia(ESTADO)["auto_framing"]
        assert painel.btn_ia_baixar.isHidden()
        liberar.set()
        assert esperar_qt(app, lambda: not painel.btn_ia_baixar.isHidden())
        assert painel.lbl_ia_status.text() == "Modelos de IA não baixados."

        painel.slider_ia_zoom.slider.setValue(14)  # ajuste que não pede outro modelo
        assert esperar_qt(app, lambda: janela.efeitos.config.auto_framing_zoom_max == 1.4)
        assert chamadas == [False]
        painel.setEnabled(True)
        painel.btn_ia_baixar.click()
        assert esperar_qt(app, lambda: chamadas == [False, True])

        esperar_qt(app, lambda: False, 0.2)
        liberar.clear()
        painel.btn_ia_baixar.setVisible(True)
        painel.btn_ia_baixar.click()
        painel.chk_auto_framing.setChecked(False)  # desligou durante a preparação
        liberar.set()
        esperar_qt(app, lambda: False, 0.2)
        assert painel.lbl_ia_status.isHidden() and painel.btn_ia_baixar.isHidden()

        perfis.definir_efeitos_ia(ESTADO, {"fundo_modo": "desfoque"})
        janela._perfil_reaplicado = False
        janela._tratar_perfil(ESTADO)  # primeiro sync reaplica o perfil salvo
        assert janela.efeitos.config.fundo_modo == "desfoque"
        assert painel.combo_ia_fundo.currentData() == "desfoque"

        janela.restaurar_padrao()
        assert not janela.efeitos.config.ativo
        assert painel.combo_ia_fundo.currentData() == "desligado" and not painel.chk_auto_framing.isChecked()
        assert "efeitos_ia" not in perfis.carregar(chave_dispositivo(ESTADO))
    finally:
        liberar.set()
        janela.close()


# ------------------------------------------------------- cor/LUT e overlays
BORDA = ConfigOverlays(moldura_modo="solida", moldura_cor="#ff0000", moldura_espessura=4)


def test_ordem_completa_overlays_ficam_acima_da_cor(cadeia):
    cadeia.ef.definir_config(LIGADO)
    cadeia.ef.definir_cor(ConfigCor(saturacao=-100))
    cadeia.ef.definir_overlays(BORDA)
    entrada = np.full((32, 32, 3), (200, 40, 40), dtype=np.uint8)
    saida = cadeia.ef.processar(entrada)
    assert [nome for nome, _ in cadeia.chamadas] == ["framing", "fundo"]
    centro = saida[16, 16]
    assert centro[0] == centro[1] == centro[2]  # cor aplicada depois do fundo
    assert tuple(saida[0, 0]) == (255, 0, 0)  # moldura não passa pela saturação
    assert (entrada == (200, 40, 40)).all()


@pytest.mark.parametrize("etapa", ["cor", "overlays"])
def test_cor_ou_overlays_sozinhos_saem_em_todas_as_saidas(cadeia, etapa):
    pipe, idr, webcam, previews, gravados = _pipeline(cadeia)
    cadeia.ef.definir_config(ConfigEfeitosVisuais())
    if etapa == "cor":
        cadeia.ef.definir_cor(ConfigCor(saturacao=-100))
    else:
        cadeia.ef.definir_overlays(BORDA)
    pipe.processar(idr)
    final = pipe.ultimo_quadro
    assert previews[0] is final and gravados[0] is final and (webcam.quadros[0] == final).all()
    pixel = final[0, 0]
    if etapa == "cor":
        assert pixel[0] == pixel[1] == pixel[2]
    else:
        assert tuple(pixel) == (255, 0, 0)


def test_falha_em_cor_ou_overlays_nao_derruba_a_cadeia(cadeia):
    def quebrar(imagem, config):
        raise RuntimeError("quebrou")

    cadeia.ef.processador_cor.processar = quebrar
    cadeia.ef.definir_cor(ConfigCor(brilho=10))
    cadeia.ef.definir_overlays(BORDA)
    assert tuple(cadeia.ef.processar(np.zeros((32, 32, 3), dtype=np.uint8))[0, 0]) == (255, 0, 0)
    cadeia.ef.processador_overlays.processar = quebrar
    entrada = _quadro()
    assert cadeia.ef.processar(entrada) is entrada


def test_camada_de_texto_troca_e_some_ao_desligar(cadeia):
    texto = ConfigOverlays(texto_ativo=True, texto_titulo="A")
    entrada = np.zeros((64, 64, 3), dtype=np.uint8)
    for vermelho in (200, 90):
        camada = np.full((4, 4, 4), (vermelho, 0, 0, 255), dtype=np.uint8)
        cadeia.ef.definir_overlays(texto, ((vermelho,), camada))
        assert cadeia.ef.processar(entrada).max() == vermelho
    cadeia.ef.definir_overlays(ConfigOverlays())
    assert cadeia.ef.processar(entrada) is entrada


def test_desligar_texto_durante_o_frame_nao_cai_no_texto_bitmap(cadeia):
    camada = np.full((4, 4, 4), (200, 0, 0, 255), dtype=np.uint8)
    cadeia.ef.definir_overlays(ConfigOverlays(texto_ativo=True, texto_titulo="A"), (("a",), camada))
    cadeia.ef.definir_cor(ConfigCor(brilho=1))

    def desligar_no_meio(imagem, config):
        cadeia.ef.definir_overlays(ConfigOverlays())
        return imagem

    cadeia.ef.processador_cor.processar = desligar_no_meio
    entrada = np.zeros((64, 64, 3), dtype=np.uint8)
    saida = cadeia.ef.processar(entrada)
    assert saida.max() == 200 and (saida == (200, 0, 0)).all(axis=2).sum() == 16
    assert cadeia.ef.processar(entrada) is entrada


def test_erro_de_lut_sem_frame_e_releitura_apos_limpar(cadeia, tmp_path):
    lut = tmp_path / "x.cube"
    lut.write_text("lixo", encoding="utf-8")
    com_lut = ConfigCor(lut_caminho=str(lut))
    cadeia.ef.definir_cor(com_lut)
    assert cadeia.ef.erro_lut
    cadeia.ef.processar(_quadro())
    cadeia.ef.definir_cor(ConfigCor())
    assert cadeia.ef.erro_lut == ""
    cadeia.ef.processar(_quadro())  # o processador esquece o caminho com erro
    lut.write_text("LUT_1D_SIZE 2\n1 1 1\n1 1 1\n", encoding="utf-8")
    cadeia.ef.definir_cor(com_lut)
    assert cadeia.ef.erro_lut == ""
    assert (cadeia.ef.processar(_quadro()) == 255).all()
