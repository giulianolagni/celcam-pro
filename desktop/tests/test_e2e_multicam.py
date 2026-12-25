"""E2E multicâmera: janela real <-> dois simuladores de celular (sockets em portas efêmeras).

cam1 transmite em paisagem e cam2 em retrato: na saída 16:9 só a cam2 deixa faixas pretas
nas laterais, então dá para saber qual das duas está no ar.
"""

from __future__ import annotations

import http.client
import json
import time

import pytest
from PySide6.QtWidgets import QApplication

import simulador_celular as sim
from celcam.perfil import RepositorioPerfis
from celcam.rede import protocolo as proto
from celcam.rede.descoberta import DispositivoWifi
from celcam.ui.janela_principal import JanelaPrincipal

TIMEOUT = 15.0


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _esperar(app, condicao, descricao, timeout=TIMEOUT):
    fim = time.monotonic() + timeout
    while not condicao():
        assert time.monotonic() < fim, f"timeout esperando: {descricao}"
        app.processEvents()
        time.sleep(0.01)


def _postar(porta, caminho, corpo=None) -> int:
    conexao = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    try:
        conexao.request("POST", caminho, body=json.dumps(corpo or {}).encode("utf-8"))
        resposta = conexao.getresponse()
        resposta.read()
        return resposta.status
    finally:
        conexao.close()


def _retrato(quadro) -> bool:
    return quadro is not None and not quadro[:, :40].any()


def _paisagem(quadro) -> bool:
    return quadro is not None and bool(quadro[:, :40].any())


@pytest.fixture
def celulares():
    video = (640, 360, 30, 2000)
    um = sim.SimuladorCelular("127.0.0.1", 0, 0, video=video, porta_audio=0).iniciar()
    dois = sim.SimuladorCelular("127.0.0.1", 0, 0, video=video, rotacao_dispositivo=90).iniciar()
    yield um, dois
    um.parar()
    dois.parar()


def test_duas_cameras_reais_troca_queda_e_acoes_da_api(app, tmp_path, monkeypatch, celulares):
    um, dois = celulares
    fotos = []
    monkeypatch.setattr(
        "celcam.ui.janela_principal.salvar_snapshot", lambda img: fotos.append(img) or tmp_path / "foto.png"
    )
    janela = JanelaPrincipal(
        largura_saida=320, altura_saida=180, usar_webcam=False, iniciar_servicos=False,
        perfis=RepositorioPerfis(tmp_path), porta_api=0,
    )
    monkeypatch.setattr(janela.audio, "iniciar", lambda *_a: None)  # nenhum som durante o teste
    janela.gravador.pasta = tmp_path / "videos"
    porta = janela.api.porta
    try:
        janela._conectar("127.0.0.1", um.porta_controle, um.porta_video)
        pipeline = janela._adaptador.pipeline
        _esperar(app, lambda: janela._conectado() and _paisagem(pipeline.ultimo_quadro), "imagem da cam1")

        destino = DispositivoWifi("dois", "127.0.0.1", dois.porta_controle, dois.porta_video)
        assert janela.conectar_camera_extra(destino) == "cam2"
        extra = janela._secundarias["cam2"]
        _esperar(app, lambda: extra.pipeline.ultimo_quadro is not None, "frame da cam2")
        assert _paisagem(pipeline.ultimo_quadro)  # cam2 conectada, mas fora do ar

        assert _postar(porta, "/api/multicam", {"camera": "cam2"}) == 202
        _esperar(app, lambda: _retrato(pipeline.ultimo_quadro), "cam2 no ar")

        # o espelho da cam1 não mexe no processamento da cam2
        janela.enviar_comando(proto.cmd_alternar_espelho("horizontal"))
        _esperar(app, lambda: janela.processador.espelho_horizontal, "espelho na cam1")
        assert extra.pipeline.processador.espelho_horizontal is False

        # ações da API com o celular conectado
        assert _postar(porta, "/api/gravar", {"ativo": True}) == 202
        _esperar(app, lambda: janela.gravador.gravando, "gravação")
        _esperar(app, lambda: janela.gravador.tempo_decorrido > 0.5, "alguns frames gravados")
        assert _postar(porta, "/api/gravar") == 202  # alterna: para
        _esperar(app, lambda: not janela.gravador.gravando, "fim da gravação")
        assert janela.gravador.caminho.parent == tmp_path / "videos" and janela.gravador.caminho.stat().st_size > 0

        assert _postar(porta, "/api/foto") == 202
        _esperar(app, lambda: fotos, "foto")

        assert _postar(porta, "/api/mudo", {"ativo": True}) == 202
        _esperar(app, lambda: proto.ler_audio(janela._estado).mudo, "mudo confirmado pelo celular")

        janela.salvar_cena("Estúdio")
        janela._cena_ativa = ""
        assert _postar(porta, "/api/cena", {"nome": "Estúdio"}) == 202
        _esperar(app, lambda: janela._api_status()["cena_ativa"] == "Estúdio", "cena aplicada")

        # a câmera no ar cai: a principal assume sozinha
        assert janela.multicam.ativa == "cam2"
        dois.parar()
        _esperar(app, lambda: _paisagem(pipeline.ultimo_quadro), "cam1 assumindo")
        assert janela.multicam.ativa == "cam2"  # a escolha é mantida para quando ela voltar
    finally:
        janela.close()
    assert not janela.api.ativo
