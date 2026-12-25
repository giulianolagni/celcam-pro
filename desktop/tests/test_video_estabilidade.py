"""Regressão do travamento em uso real: paisagem + Fit + ABR + proteção térmica.

Cenário: USB, 1280x720, H.264, Orientação = Paisagem, Enquadramento = Fit, proteção térmica e ABR ligados.
"""

from __future__ import annotations

import socket
import threading
import time

import numpy as np

from celcam.perfil import RepositorioPerfis
from celcam.rede.abr import ControladorABR, ConfigABR
from celcam.rede.cliente import ClienteCelCam
from celcam.rede.metricas import MetricasVideo
from celcam.video.processador import FIT, ProcessadorFrame
from celcam.video.webcam_virtual import WebcamVirtual

R720, R480_43, R360 = (1280, 720), (640, 480), (640, 360)


def _estado(*, largura=1280, altura=720, fps=30, bitrate=8000, alerta="normal", protecao=True):
    resolucoes = [{"largura": l, "altura": a} for l, a in (R360, R480_43, R720)]
    return {
        "dispositivo": {"modelo": "SM-G780F", "alerta_termico": alerta, "protecao_termica": protecao},
        "camera_ativa": "0",
        "cameras": [{"id": "0", "resolucoes": resolucoes, "fps": [15, 24, 30]}],
        "video": {"largura": largura, "altura": altura, "fps": fps, "bitrate_kbps": bitrate},
        "orientacao": {"modo": "paisagem", "enquadramento": "fit"},
    }


def _abr(**cfg) -> ControladorABR:
    c = ControladorABR(ConfigABR(amostras_para_degradar=1, cooldown_degradar_s=0.0, **cfg))
    c.observar_estado(_estado())
    return c


def test_paisagem_fit_preenche_a_saida_sem_barras():
    processador = ProcessadorFrame(1920, 1080, FIT)
    quadro = np.full((720, 1280, 3), 200, dtype=np.uint8)
    for rotacao in (0, 180):  # as únicas rotações que o app envia em Paisagem
        assert processador.processar(quadro, rotacao).min() > 0


def test_abr_nao_reinicia_o_encoder_durante_a_protecao_termica():
    c = _abr()
    c.observar_estado(_estado(fps=15, largura=640, altura=360, alerta="critico"))
    cmds = []
    for i in range(30):
        cmds += c.atualizar(float(i), 300.0, 10.0)
    assert cmds and all(m["tipo"] == "config_bitrate" for m in cmds)
    assert c.alvo.resolucao == R720 and c.alvo.fps == 30  # o vídeo reduzido não vira o alvo


def test_abr_usa_o_fps_efetivo_do_celular():
    """Com o celular a 15 fps (calor), receber 15 fps é normal: nada a degradar."""
    c = _abr()
    c.observar_estado(_estado(fps=15, alerta="critico"))
    for i in range(10):
        assert c.atualizar(float(i), 20.0, 15.0) == []


def test_abr_sem_protecao_termica_continua_agindo_no_video():
    c = _abr()
    c.observar_estado(_estado(alerta="critico", protecao=False))
    cmds = []
    for i in range(30):
        cmds += c.atualizar(float(i), 300.0, 10.0)
    assert any(m["tipo"] == "config_video" for m in cmds)


def test_abr_nunca_troca_a_proporcao_paisagem():
    c = _abr()
    cmds = []
    for i in range(30):
        cmds += c.atualizar(float(i), 300.0, 10.0)
    resolucoes = [(m["largura"], m["altura"]) for m in cmds if "largura" in m]
    assert resolucoes == [R360]  # pula o 640x480 (4:3), que criaria barras pretas


def test_perfil_nao_grava_video_reduzido_pelo_calor(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado())
    repo.salvar_estado(_estado(largura=640, altura=360, fps=15, alerta="critico"))
    salvo = repo.carregar("SM-G780F")
    assert (salvo["largura"], salvo["altura"], salvo["fps"]) == (1280, 720, 30)


def test_abr_continua_ajustando_bitrate_se_conectar_com_o_celular_quente():
    c = ControladorABR(ConfigABR(amostras_para_degradar=1, cooldown_degradar_s=0.0))
    c.observar_estado(_estado(alerta="quente"))
    assert c.atualizar(0.0, 300.0, 10.0) == [{"tipo": "config_bitrate", "bitrate_kbps": 5600}]


def test_reconectar_em_estado_critico_nao_sobe_o_video(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado())
    reduzido = dict(largura=640, altura=360, fps=15)
    assert repo.comandos_reaplicacao(_estado(**reduzido, alerta="critico")) == []
    for estado in (_estado(**reduzido, alerta="quente"), _estado(**reduzido, alerta="critico", protecao=False)):
        assert any(c["tipo"] == "config_video" for c in repo.comandos_reaplicacao(estado))


class _Camera:
    """Imita a câmera virtual: enviar depois de fechar é o que derrubaria o app."""

    abertas = 0

    def __init__(self, *_a, **_k):
        _Camera.abertas += 1
        self.fechada = False
        self.falhar = False
        self.device = "falsa"

    def send(self, _imagem):
        assert not self.fechada
        if self.falhar:
            raise OSError("falha passageira")

    def close(self):
        self.fechada = True


def _webcam(monkeypatch) -> WebcamVirtual:
    import celcam.video.backend_mfvcam as mf

    _Camera.abertas = 0
    monkeypatch.setattr(mf, "CameraMFVCam", _Camera)
    return WebcamVirtual(["mfvcam"], placeholder=False)


def test_mudar_so_o_fps_nao_recria_a_webcam_virtual(monkeypatch):
    webcam = _webcam(monkeypatch)
    webcam.iniciar(1920, 1080, 30)
    camera = webcam._camera
    for fps in (15, 24, 30):  # proteção térmica e ABR
        assert webcam.reconfigurar(1920, 1080, fps).ativa
    assert webcam._camera is camera and _Camera.abertas == 1
    webcam.reconfigurar(1280, 720, 30)
    assert _Camera.abertas == 2 and camera.fechada
    webcam.parar()


def test_falhas_esporadicas_de_envio_nao_derrubam_a_webcam(monkeypatch):
    webcam = _webcam(monkeypatch)
    webcam.iniciar(1920, 1080, 30)
    quadro = np.zeros((1080, 1920, 3), dtype=np.uint8)
    for _ in range(5):
        webcam._camera.falhar = True
        assert not webcam.enviar(quadro)
        webcam._camera.falhar = False
        assert webcam.enviar(quadro)
    assert webcam.status.ativa
    webcam.parar()


def test_metricas_zeram_quando_o_video_para():
    agora = [0.0]
    metricas = MetricasVideo(lambda: agora[0])
    for _ in range(30):
        metricas.registrar_imagem()
    agora[0] = 1.0
    metricas.medir()
    assert metricas.fps_real == 30.0
    agora[0] = 10.0
    assert metricas.fps_real == 0.0 and metricas.bitrate_real_kbps == 0.0


def test_video_parado_com_controle_vivo_reconecta():
    """Antes: o socket de vídeo mudo ficava aberto para sempre e a imagem congelava."""
    parar = threading.Event()
    conexoes_video: list[socket.socket] = []
    abertos: list[socket.socket] = []

    def servir(servidor: socket.socket, controle: bool) -> None:
        servidor.settimeout(0.2)
        while not parar.is_set():
            try:
                sock, _ = servidor.accept()
            except OSError:
                continue
            abertos.append(sock)
            if controle:
                sock.sendall(b'{"tipo":"autenticacao_ok"}\n')
            else:
                conexoes_video.append(sock)  # nunca envia nada

    servidores = [socket.create_server(("127.0.0.1", 0)) for _ in range(2)]
    threads = [threading.Thread(target=servir, args=(s, i == 0), daemon=True) for i, s in enumerate(servidores)]
    for t in threads:
        t.start()
    cliente = ClienteCelCam(
        "127.0.0.1", servidores[0].getsockname()[1], servidores[1].getsockname()[1], silencio_maximo_video_s=0.5
    )
    try:
        cliente.conectar()
        limite = time.monotonic() + 8
        while len(conexoes_video) < 2 and time.monotonic() < limite:
            time.sleep(0.05)
        assert len(conexoes_video) >= 2
    finally:
        cliente.desconectar()
        parar.set()
        for t in threads:
            t.join(2)
        for s in servidores + abertos:
            s.close()
