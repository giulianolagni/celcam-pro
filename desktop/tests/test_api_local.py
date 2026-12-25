"""API local: rotas, token, proteções de navegador e a integração com a janela."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from celcam import __version__
from celcam.app import PORTA_API as PORTA_APP
from celcam.app import criar_parser
from celcam.perfil import RepositorioPerfis
from celcam.rede.api_local import PORTA_API, AcaoIndisponivel, ServidorApiLocal, montar_catalogo
from celcam.rede.descoberta import DispositivoWifi
from celcam.ui.janela_principal import JanelaPrincipal
from celcam.ui.ponte_qt import AdaptadorSecundario


def _pedir(porta, metodo, caminho, corpo=None, cabecalhos=None):
    conexao = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    try:
        if isinstance(corpo, dict):
            corpo = json.dumps(corpo).encode("utf-8")
        conexao.request(metodo, caminho, body=corpo, headers=cabecalhos or {})
        resposta = conexao.getresponse()
        return resposta.status, json.loads(resposta.read() or b"{}")
    finally:
        conexao.close()


@pytest.fixture
def api():
    recebidas: list[tuple[str, dict]] = []

    def _registrar(nome):
        return lambda payload: recebidas.append((nome, payload))

    def _indisponivel(_payload):
        raise AcaoIndisponivel("sem conexão")

    def _invalida(_payload):
        raise ValueError("payload ruim")

    def _quebrada(_payload):
        raise RuntimeError("bug")

    criados: list[ServidorApiLocal] = []

    def _criar(**kwargs):
        servidor = ServidorApiLocal(
            porta=0,
            obter_status=lambda: {"gravando": False},
            acoes={
                "gravar": _registrar("gravar"), "foto": _registrar("foto"), "mudo": _indisponivel,
                "cena": _invalida, "multicam": _quebrada,
            },
            obter_cenas=lambda: ["Estúdio"],
            obter_cameras=lambda: ["cam1", "cam2"],
            **kwargs,
        )
        assert servidor.iniciar()
        criados.append(servidor)
        servidor.recebidas = recebidas
        return servidor

    yield _criar
    for servidor in criados:
        servidor.parar()


def test_status_inclui_versao_e_url_do_stream(api):
    servidor = api()
    codigo, corpo = _pedir(servidor.porta, "GET", "/api/status")
    assert codigo == 200
    assert corpo == {
        "gravando": False,
        "versao": __version__,
        "url_stream": f"http://127.0.0.1:{servidor.porta}/stream.mjpeg",
    }
    assert __version__ == "2.0.0"


def test_catalogo_de_acoes(api):
    codigo, corpo = _pedir(api().porta, "GET", "/api/acoes")
    assert codigo == 200
    assert all(set(a) >= {"nome", "metodo", "rota", "payload"} for a in corpo["acoes"])
    nomes = [a["nome"] for a in corpo["acoes"]]
    assert "Cena: Estúdio" in nomes and "Câmera: cam2" in nomes
    assert {a["rota"] for a in montar_catalogo()} == {"/api/gravar", "/api/foto", "/api/mudo", "/api/multicam"}


@pytest.mark.parametrize(
    "caminho, corpo, payload",
    [
        ("/api/gravar", {"ativo": True}, {"ativo": True}),
        ("/api/gravar", None, {}),
        ("/api/acao", {"acao": "gravar", "ativo": False}, {"ativo": False}),
        ("/api/acao", {"acao": "gravar", "payload": {"ativo": True}}, {"ativo": True}),
    ],
)
def test_post_executa_o_callback(api, caminho, corpo, payload):
    servidor = api()
    codigo, resposta = _pedir(servidor.porta, "POST", caminho, corpo)
    assert (codigo, resposta) == (202, {"ok": True, "acao": "gravar"})
    assert servidor.recebidas == [("gravar", payload)]


@pytest.mark.parametrize(
    "metodo, caminho, corpo, esperado",
    [
        ("POST", "/api/nada", None, 404),
        ("POST", "/outra", None, 404),
        ("GET", "/api/gravar", None, 404),
        ("POST", "/api/gravar", b"{quebrado", 400),
        ("POST", "/api/gravar", b"[1]", 400),
        ("POST", "/api/acao", {}, 400),
        ("POST", "/api/cena", {}, 400),
        ("POST", "/api/mudo", {}, 409),
        ("POST", "/api/multicam", {}, 500),
    ],
)
def test_erros_viram_status_http(api, metodo, caminho, corpo, esperado):
    servidor = api()
    codigo, resposta = _pedir(servidor.porta, metodo, caminho, corpo)
    assert codigo == esperado and resposta["ok"] is False
    assert servidor.recebidas == []


def test_corpo_grande_demais(api):
    codigo, _ = _pedir(api().porta, "POST", "/api/gravar", None, {"Content-Length": "1000000"})
    assert codigo == 413


def test_token(api):
    servidor = api(token="segredo")
    assert _pedir(servidor.porta, "GET", "/api/status")[0] == 401
    assert _pedir(servidor.porta, "GET", "/api/status?token=segredo")[0] == 401  # na URL só vale no stream
    assert _pedir(servidor.porta, "POST", "/api/foto", None, {"X-CelCam-Token": "errado"})[0] == 401
    assert servidor.recebidas == []
    cabecalho = {"X-CelCam-Token": "segredo"}
    assert _pedir(servidor.porta, "GET", "/api/status", cabecalhos=cabecalho)[0] == 200
    assert _pedir(servidor.porta, "POST", "/api/foto", None, cabecalho)[0] == 202


def test_bloqueia_site_aberto_no_navegador(api):
    servidor = api()
    csrf = {"Origin": "https://exemplo.com", "Content-Type": "text/plain"}
    assert _pedir(servidor.porta, "POST", "/api/gravar", {"ativo": True}, csrf)[0] == 403
    assert _pedir(servidor.porta, "GET", "/api/status", cabecalhos={"Host": "exemplo.com"})[0] == 403  # DNS rebinding
    assert servidor.recebidas == []
    local = {"Origin": "http://localhost:3000"}
    assert _pedir(servidor.porta, "POST", "/api/foto", None, local)[0] == 202


def test_parar_encerra_a_thread_e_libera_a_porta(api):
    servidor = api()
    porta = servidor.porta
    assert servidor.iniciar() is True  # chamar de novo não abre outro
    servidor.parar()
    servidor.parar()
    assert not servidor.ativo
    assert not [t for t in threading.enumerate() if t.name == "celcam-api"]
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", porta), timeout=0.5)


def test_porta_ocupada_nao_derruba_o_app(api):
    servidor = api()
    outro = ServidorApiLocal(porta=servidor.porta)
    assert outro.iniciar() is False
    outro.parar()


def test_parser_do_app():
    assert PORTA_APP == PORTA_API == 5548
    args = criar_parser().parse_args([])
    assert (args.porta_api, args.token_api, args.sem_api) == (5548, "", False)
    args = criar_parser().parse_args(["--porta-api", "6000", "--token-api", "x", "--sem-api"])
    assert (args.porta_api, args.token_api, args.sem_api) == (6000, "x", True)
    assert criar_parser().parse_args([]).fps_mjpeg == 30.0
    assert criar_parser().parse_args(["--fps-mjpeg", "15"]).fps_mjpeg == 15.0
    for ruim in (["--porta-api", "0"], ["--fps-mjpeg", "0"], ["--fps-mjpeg", "nan"], ["--fps-mjpeg", "x"]):
        with pytest.raises(SystemExit):
            criar_parser().parse_args(ruim)


def test_janela_repassa_o_fps_do_stream(app, tmp_path):
    j = JanelaPrincipal(
        usar_webcam=False, iniciar_servicos=False, perfis=RepositorioPerfis(tmp_path), porta_api=0, fps_mjpeg=12.0
    )
    assert j.api.mjpeg.fps == 12.0
    j.close()


# ------------------------------------------------------------------ integração com a janela
@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _esperar(app, condicao, limite_s=5.0):
    fim = time.monotonic() + limite_s
    while not condicao():
        assert time.monotonic() < fim, "tempo esgotado"
        app.processEvents()
        time.sleep(0.01)


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def janela(app, tmp_path):
    j = JanelaPrincipal(
        largura_saida=320, altura_saida=180, usar_webcam=False, iniciar_servicos=False,
        perfis=RepositorioPerfis(tmp_path), porta_api=0,
    )
    yield j
    j.close()


def test_janela_sem_porta_nao_abre_servidor(app, tmp_path):
    j = JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, perfis=RepositorioPerfis(tmp_path))
    assert j.api is None
    j.close()


def test_janela_executa_acoes_da_api_na_thread_da_ui(app, janela):
    porta = janela.api.porta
    assert _pedir(porta, "POST", "/api/gravar", {"ativo": True})[0] == 409  # sem celular
    assert _pedir(porta, "POST", "/api/foto")[0] == 409
    assert _pedir(porta, "POST", "/api/mudo")[0] == 409
    assert _pedir(porta, "POST", "/api/cena", {"nome": "nada"})[0] == 400
    for ruim in ({}, {"modo": "x"}, {"camera": "cam9"}, {"escala": "1"}, {"borda": 1}, {"outro": 1}):
        assert _pedir(porta, "POST", "/api/multicam", ruim)[0] == 400, ruim
    assert _pedir(porta, "POST", "/api/multicam", {"modo": "pip", "posicao": "sup_esq", "escala": 0.4})[0] == 202
    _esperar(app, lambda: janela.multicam.config.modo == "pip")
    config = janela.multicam.config
    assert (config.posicao, config.escala) == ("sup_esq", 0.4)
    assert janela.painel_multicam.combo_modo.currentData() == "pip"
    status = _pedir(porta, "GET", "/api/status")[1]
    assert status["modo_multicam"] == "pip" and status["camera_ativa"] == "cam1"
    assert status["gravando"] is False and status["conectado"] is False


def test_fechar_a_janela_encerra_o_servidor(app, janela):
    api = janela.api
    assert api.ativo
    janela.close()
    assert not api.ativo


def test_segunda_camera_entra_troca_e_sai(app, janela, monkeypatch):
    # sem rede: a thread da extra limparia o frame injetado (o caminho real está em test_e2e_multicam.py)
    monkeypatch.setattr(AdaptadorSecundario, "conectar", lambda self: None)
    assert janela.adicionar_camera("192.0.2.2") == ""  # sem a principal
    porta_morta = _porta_livre()
    janela.conectar_host("127.0.0.1", porta_morta)
    assert janela.adicionar_camera("endereço ruim!") == ""
    assert janela.conectar_camera_extra(DispositivoWifi("x", "127.0.0.1", porta_morta, porta_morta)) == ""
    extra = DispositivoWifi("y", "127.0.0.1", _porta_livre(), _porta_livre())
    assert janela.conectar_camera_extra(extra) == "cam2"
    assert janela.multicam.ids == ("cam1", "cam2")
    assert janela.painel_multicam.combo_camera.count() == 2

    # frames da câmera extra chegam à saída da janela
    janela._secundarias["cam2"].pipeline.ao_imagem(np.full((180, 320, 3), 200, np.uint8), 320, 180)
    pipeline = janela._adaptador.pipeline
    assert pipeline.ultimo_quadro is not None and pipeline.ultimo_quadro[0, 0, 0] == 200
    assert janela._api_quadro() is pipeline.ultimo_quadro  # principal caída, extra com sinal

    porta = janela.api.porta
    assert _pedir(porta, "POST", "/api/multicam", {"alternar": True})[0] == 202
    _esperar(app, lambda: janela.multicam.ativa == "cam2")
    enviados = []
    janela.enviar_comando = enviados.append
    janela._ao_foco_solicitado(0.5, 0.5)
    assert enviados == []  # o clique não foca o celular errado

    janela.remover_camera()
    assert janela.multicam.ids == ("cam1",) and janela.multicam.ativa == "cam1"
    janela._ao_foco_solicitado(0.5, 0.5)
    assert len(enviados) == 1

    assert janela.conectar_camera_extra(extra) == "cam2"
    janela.desconectar()
    assert janela.multicam.ids == ("cam1",)
    assert janela._api_quadro() is None
