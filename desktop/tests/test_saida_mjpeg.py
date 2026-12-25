"""Stream MJPEG: frames JPEG, 503 sem vídeo, limite de FPS e desconexão sem vazar threads."""

from __future__ import annotations

import http.client
import time

import numpy as np
import pytest
from PySide6.QtGui import QImage

from celcam.rede.api_local import ServidorApiLocal
from celcam.video import saida_mjpeg
from celcam.video.saida_mjpeg import SaidaMjpeg, codificar_jpeg


def _quadro(valor: int = 120) -> np.ndarray:
    return np.full((72, 128, 3), valor, dtype=np.uint8)


class _Fonte:
    def __init__(self, quadro=None):
        self.quadro = quadro

    def __call__(self):
        return self.quadro


@pytest.fixture
def servidores():
    criados: list[ServidorApiLocal] = []

    def _criar(fonte, fps=100.0, **kwargs):
        servidor = ServidorApiLocal(porta=0, obter_quadro=fonte, fps_mjpeg=fps, **kwargs)
        assert servidor.iniciar()
        criados.append(servidor)
        return servidor

    yield _criar
    for servidor in criados:
        servidor.parar()


def _abrir(servidor, caminho="/stream.mjpeg", cabecalhos=None):
    conexao = http.client.HTTPConnection("127.0.0.1", servidor.porta, timeout=5)
    conexao.request("GET", caminho, headers=cabecalhos or {})
    return conexao, conexao.getresponse()


def _ler_parte(resposta) -> bytes:
    linha = resposta.fp.readline()
    while linha in (b"\r\n", b""):
        assert linha, "stream encerrado"
        linha = resposta.fp.readline()
    assert linha == b"--frame\r\n"
    cabecalhos = {}
    while (linha := resposta.fp.readline()) != b"\r\n":
        nome, valor = linha.decode("ascii").split(":", 1)
        cabecalhos[nome.lower()] = valor.strip()
    assert cabecalhos["content-type"] == "image/jpeg"
    return resposta.fp.read(int(cabecalhos["content-length"]))


def _esperar(condicao, limite_s=5.0):
    fim = time.monotonic() + limite_s
    while not condicao():
        assert time.monotonic() < fim, "tempo esgotado"
        time.sleep(0.01)


def test_codificar_jpeg_preserva_tamanho_e_cor():
    vermelho = np.zeros((48, 63, 3), dtype=np.uint8)  # largura ímpar: stride sem alinhamento
    vermelho[..., 0] = 250
    imagem = QImage.fromData(codificar_jpeg(vermelho))
    assert (imagem.width(), imagem.height()) == (63, 48)
    cor = imagem.pixelColor(10, 10)
    assert cor.red() > 230 and cor.green() < 20 and cor.blue() < 20


def test_sem_frame_responde_503(servidores):
    servidor = servidores(_Fonte(None))
    conexao, resposta = _abrir(servidor)
    assert resposta.status == 503
    conexao.close()
    assert servidor.mjpeg.clientes == 0


def test_stream_entrega_frames_novos(servidores):
    fonte = _Fonte(_quadro(30))
    servidor = servidores(fonte)
    conexao, resposta = _abrir(servidor)
    assert resposta.status == 200
    assert resposta.getheader("Content-Type") == "multipart/x-mixed-replace; boundary=frame"
    assert QImage.fromData(_ler_parte(resposta)).pixelColor(5, 5).red() < 60
    fonte.quadro = _quadro(220)
    assert QImage.fromData(_ler_parte(resposta)).pixelColor(5, 5).red() > 200
    conexao.close()


def test_frame_repetido_e_reenviado_com_folga_e_codificado_uma_vez(servidores, monkeypatch):
    chamadas = []
    original = saida_mjpeg.codificar_jpeg
    monkeypatch.setattr(saida_mjpeg, "codificar_jpeg", lambda img, q: chamadas.append(1) or original(img, q))
    servidor = servidores(_Fonte(_quadro()))
    servidor.mjpeg.repetir_s = 0.1
    c1, r1 = _abrir(servidor)
    c2, r2 = _abrir(servidor)
    inicio = time.monotonic()
    for _ in range(3):
        _ler_parte(r1)
    assert time.monotonic() - inicio >= 0.15  # parado: não dispara a 100 FPS
    _ler_parte(r2)
    assert len(chamadas) == 1  # dois clientes, o mesmo frame: uma codificação
    c1.close()
    c2.close()


def test_limite_de_fps(servidores):
    class _SempreNovo:
        def __call__(self):
            return _quadro()

    servidor = servidores(_SempreNovo(), fps=20.0)
    conexao, resposta = _abrir(servidor)
    inicio = time.monotonic()
    for _ in range(5):
        _ler_parte(resposta)
    assert time.monotonic() - inicio >= 0.15  # 4 intervalos de 50 ms
    conexao.close()


def test_taxa_real_acompanha_o_fps_configurado(servidores):
    """A granularidade do relógio do Windows (~15 ms) não pode derrubar 30 FPS para ~21."""
    servidor = servidores(lambda: _quadro(), fps=30.0)
    conexao, resposta = _abrir(servidor)
    _ler_parte(resposta)
    inicio = time.monotonic()
    for _ in range(60):
        _ler_parte(resposta)
    taxa = 60 / (time.monotonic() - inicio)
    conexao.close()
    assert 26 <= taxa <= 33, f"{taxa:.1f} FPS"


def test_placeholder_quando_o_video_some_no_meio(servidores):
    fonte = _Fonte(_quadro(200))
    servidor = servidores(fonte)
    servidor.mjpeg.repetir_s = 0.05
    conexao, resposta = _abrir(servidor)
    _ler_parte(resposta)
    fonte.quadro = None
    for _ in range(20):
        imagem = QImage.fromData(_ler_parte(resposta))
        if imagem.pixelColor(5, 5).red() < 10:
            break
    assert imagem.pixelColor(5, 5).red() < 10 and (imagem.width(), imagem.height()) == (128, 72)
    conexao.close()


def test_cliente_que_sai_libera_a_thread_mesmo_com_imagem_parada(servidores):
    servidor = servidores(_Fonte(_quadro()))
    servidor.mjpeg.repetir_s = 0.05
    conexao, resposta = _abrir(servidor)
    _ler_parte(resposta)
    assert servidor.mjpeg.clientes == 1
    resposta.close()
    conexao.close()
    _esperar(lambda: servidor.mjpeg.clientes == 0)


def test_parar_encerra_clientes_inclusive_quem_nao_le(servidores):
    servidor = servidores(_Fonte(np.random.default_rng(1).integers(0, 255, (1080, 1920, 3), dtype=np.uint8)))
    servidor.mjpeg.repetir_s = 0.001
    conexao, _resposta = _abrir(servidor)
    _esperar(lambda: servidor.mjpeg.clientes == 1)
    time.sleep(0.2)  # enche os buffers: a escrita fica presa
    inicio = time.monotonic()
    servidor.parar()
    assert time.monotonic() - inicio < 4
    assert servidor.mjpeg.clientes == 0 and not servidor.ativo
    conexao.close()


def test_limite_de_clientes(servidores):
    servidor = servidores(_Fonte(_quadro()))
    servidor.mjpeg.max_clientes = 1
    c1, r1 = _abrir(servidor)
    _ler_parte(r1)
    c2, r2 = _abrir(servidor)
    assert r2.status == 503
    c1.close()
    c2.close()


def test_stream_com_token_aceita_na_url(servidores):
    servidor = servidores(_Fonte(_quadro()), token="segredo")
    conexao, resposta = _abrir(servidor)
    assert resposta.status == 401
    conexao.close()
    conexao, resposta = _abrir(servidor, "/stream.mjpeg?token=segredo")
    assert resposta.status == 200
    conexao.close()


def test_fps_invalido():
    with pytest.raises(ValueError):
        SaidaMjpeg(lambda: None, fps=0)
