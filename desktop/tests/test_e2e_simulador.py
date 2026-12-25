"""E2E: cliente Desktop real (ClienteCelCam + decoder H.264 + pipeline) <-> simulador de celular.

Sockets reais em 127.0.0.1 com portas efêmeras (sem conflito com 5544/5545). Cada
mensagem de controle recebida também é validada contra ``protocolo/comandos.schema.json``.
"""

import json
import socket
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from jsonschema import Draft202012Validator

import simulador_celular as sim
from celcam.rede import protocolo as p
from celcam.rede.cliente import ClienteCelCam
from celcam.ui.geometria import mapear_clique
from celcam.video.decodificador import DecodificadorH264, detectar_codec_config
from celcam.video.pipeline import PipelineVideo
from celcam.video.processador import ProcessadorFrame, espelhar, rotacionar

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "protocolo" / "comandos.schema.json").read_text("utf-8"))
VALIDADOR = Draft202012Validator(SCHEMA)
TIMEOUT = 10.0


class Sessao:
    """Cliente Desktop conectado ao simulador, com coleta de estado, eventos e frames."""

    def __init__(self, simulador: sim.SimuladorCelular) -> None:
        self.sim = simulador
        self.cliente = ClienteCelCam("127.0.0.1", simulador.porta_controle, simulador.porta_video)
        self.decodificador = DecodificadorH264()
        self.estado: dict | None = None
        self.mensagens: list[dict] = []  # tudo que veio do celular (para validar no schema)
        self.eventos_foco: list[dict] = []
        self.erros: list[dict] = []
        self.frames_brutos: list[p.FrameVideo] = []
        self.ultimo: tuple[np.ndarray, int] | None = None  # (imagem do sensor, rotacao)
        self.n_decodificados = 0
        self._trava = threading.Lock()
        self.cliente.ouvir(self._ao_evento)
        self.cliente.ouvir_frames(self._ao_frame)

    def _ao_evento(self, ev) -> None:
        with self._trava:
            if ev.nome == "estado_sync":
                self.estado = ev.dados["estado"]
                self.mensagens.append(self.estado)
            elif ev.nome == "evento_foco":
                self.eventos_foco.append(ev.dados)
                self.mensagens.append({"tipo": "evento_foco", **ev.dados})
            elif ev.nome == "erro":
                self.erros.append(ev.dados)
                self.mensagens.append({"tipo": "erro", **ev.dados})

    def _ao_frame(self, frame: p.FrameVideo) -> None:
        self.frames_brutos.append(frame)
        for d in self.decodificador.decodificar(frame):
            self.ultimo = (d.imagem, d.rotacao_graus)
            self.n_decodificados += 1

    # ------------------------------------------------------------ utilidades
    def conectar(self) -> "Sessao":
        self.cliente.conectar()
        self.esperar(lambda: self.estado is not None and self.ultimo is not None, "estado_sync + primeiro frame")
        return self

    def enviar(self, comando: dict) -> None:
        assert self.cliente.enviar(comando), "falha ao enviar comando"

    def esperar(self, predicado, descricao: str = "condição", timeout: float = TIMEOUT):
        fim = time.monotonic() + timeout
        while time.monotonic() < fim:
            try:
                valor = predicado()
            except TypeError:  # estado/frame ainda None
                valor = None
            if valor:
                return valor
            time.sleep(0.02)
        raise AssertionError(f"timeout esperando: {descricao}")

    def comandar(self, comando: dict, predicado_estado, descricao: str):
        """Envia o comando e espera o ``estado_sync`` (confirmação do celular) satisfazer o predicado."""
        self.enviar(comando)
        return self.esperar(lambda: predicado_estado(self.estado), descricao)

    def esperar_imagem(self, predicado, descricao: str):
        return self.esperar(lambda: self.ultimo is not None and predicado(*self.ultimo), descricao)

    def vista(self) -> np.ndarray:
        """Imagem como o usuário vê: rotação do frame + espelho do último estado_sync."""
        img, rot = self.ultimo
        e = self.estado["espelho"]
        return espelhar(rotacionar(img, rot), e["horizontal"], e["vertical"])

    def taxa_fps(self, janela_s: float = 2.0) -> float:
        n0, t0 = self.n_decodificados, time.monotonic()
        time.sleep(janela_s)
        return (self.n_decodificados - n0) / (time.monotonic() - t0)

    def fechar(self) -> None:
        self.cliente.desconectar()
        for m in self.mensagens:
            erros = list(VALIDADOR.iter_errors(m))
            assert not erros, f"mensagem fora do schema: {m.get('tipo')}: {erros[0].message}"
        assert self.decodificador.erros == 0


@pytest.fixture
def celular():
    with sim.SimuladorCelular("127.0.0.1", 0, 0, video=(1280, 720, 30, 5000)) as s:
        yield s


@pytest.fixture
def sessao(celular):
    s = Sessao(celular).conectar()
    yield s
    s.fechar()


def _cor_em(img, fx, fy):
    h, w = img.shape[:2]
    return img[int(fy * (h - 1)), int(fx * (w - 1))].astype(int)


def _verde(img):
    return (img[:, :, 0] < 80) & (img[:, :, 1] > 200) & (img[:, :, 2] < 140)


def _amarelo_flash(img):
    return (img[:, :, 0] > 200) & (img[:, :, 1] > 170) & (img[:, :, 2] < 120)


# ------------------------------------------------------------------ conexão

def test_conexao_recebe_estado_completo_e_video_h264(sessao):
    e = sessao.estado
    assert e["versao_protocolo"] == 1 and e["seq"] >= 1
    assert [c["id"] for c in e["cameras"]] == [
        "tras_ultra_wide", "tras_principal", "tras_tele", "frontal_aberta", "frontal_fechada"
    ]
    img, rot = sessao.ultimo
    assert img.shape == (720, 1280, 3) and rot == 0
    # ordem do protocolo: SPS/PPS (0) antes do primeiro IDR (1); nenhum P antes do IDR
    tipos = [f.tipo for f in sessao.frames_brutos]
    assert tipos[0] == p.TipoFrame.CONFIG and tipos[1] == p.TipoFrame.IDR
    assert sessao.frames_brutos[1].payload.startswith(b"\x00\x00\x00\x01")


def test_novo_cliente_de_video_recebe_config_idr_e_so_depois_p(celular):
    with socket.create_connection(("127.0.0.1", celular.porta_video), timeout=5) as s:
        s.settimeout(5)
        dec = p.DecodificadorFrames()
        frames = []
        while len(frames) < 4:
            frames += dec.alimentar(s.recv(65536))
    assert [f.tipo for f in frames[:3]] == [p.TipoFrame.CONFIG, p.TipoFrame.IDR, p.TipoFrame.P]
    assert all(f.timestamp_us >= 0 for f in frames) and frames[1].timestamp_us <= frames[2].timestamp_us


def test_nova_conexao_de_controle_substitui_a_anterior(celular):
    a = socket.create_connection(("127.0.0.1", celular.porta_controle), timeout=3)
    a.settimeout(3)
    assert a.recv(65536).startswith(b'{"tipo":"estado_sync"')
    b = socket.create_connection(("127.0.0.1", celular.porta_controle), timeout=3)
    b.settimeout(3)
    assert b.recv(65536).startswith(b'{"tipo":"estado_sync"')
    try:
        assert a.recv(65536) == b""  # a foi encerrada pelo servidor
    except ConnectionResetError:
        pass
    b.sendall(p.codificar_mensagem(p.cmd_ping(7)))
    assert b'"pong"' in b.recv(65536)
    a.close()
    b.close()


def test_controle_tolera_lixo_e_comando_desconhecido(sessao):
    sock = sessao.cliente._sock_controle
    sock.sendall(b"isto nao e json\n\n{\"semtipo\":1}\n")
    sessao.enviar({"tipo": "voar"})
    sessao.esperar(lambda: any(e["codigo"] == "comando_invalido" for e in sessao.erros), "erro comando_invalido")
    sessao.enviar(p.cmd_ping(1))
    sessao.esperar(lambda: sessao.cliente.latencia_ms is not None, "pong após lixo")


def test_telemetria_periodica_sem_comandos():
    with sim.SimuladorCelular("127.0.0.1", 0, 0, video=(640, 480, 24, 2000), intervalo_telemetria_s=0.2) as s:
        ses = Sessao(s).conectar()
        try:
            seq0 = ses.estado["seq"]
            ses.esperar(lambda: ses.estado["seq"] >= seq0 + 3, "sync periódico")
            assert 0 <= ses.estado["dispositivo"]["bateria_pct"] <= 100
        finally:
            ses.fechar()


# ------------------------------------------------------------------ câmeras

def test_trocar_todas_as_cameras_e_ver_cada_lente_no_video(sessao):
    ids = [c["id"] for c in sessao.estado["cameras"]]
    for indice, id_ in enumerate(ids):
        sessao.comandar(p.cmd_trocar_camera(id_), lambda e, i=id_: e["camera_ativa"] == i, f"camera_ativa={id_}")
        base = np.array(sim._PALETA_CAMERAS[indice], dtype=float)

        def mostra_a_lente(img, rot, base=base):
            fy = 0.30
            esperado = base * (0.45 + 0.55 * fy)
            return rot == 0 and np.abs(_cor_em(img, 0.97, fy) - esperado).max() < 20

        sessao.esperar_imagem(mostra_a_lente, f"frame da câmera {id_}")
    assert not sessao.erros


def test_inverter_camera_alterna_traseira_frontal_e_lembra_a_lente(sessao):
    sessao.comandar(p.cmd_trocar_camera("tras_tele"), lambda e: e["camera_ativa"] == "tras_tele", "tele")
    sessao.comandar(p.cmd_inverter_camera(), lambda e: e["camera_ativa"] == "frontal_fechada", "frontal")
    assert sessao.estado["flash"]["maximo"] == 0
    sessao.comandar(p.cmd_inverter_camera(), lambda e: e["camera_ativa"] == "tras_tele", "volta ao tele")
    assert sessao.estado["flash"]["maximo"] == 5


# -------------------------------------------------------------------- flash

def test_flash_ligar_e_variar_os_5_niveis_com_reflexo_no_video(sessao):
    sessao.comandar(p.cmd_config_flash(ligado=True, nivel=1),
                    lambda e: e["flash"] == {"ligado": True, "nivel": 1, "maximo": 5}, "flash nível 1")
    contagens = {}
    for nivel in range(1, 6):
        sessao.comandar(p.cmd_config_flash(nivel=nivel), lambda e, n=nivel: e["flash"]["nivel"] == n, f"nível {nivel}")
        sessao.esperar_imagem(
            lambda img, rot, n=nivel: _amarelo_flash(img).sum() > 0 and _barra_flash(img) == n,
            f"barra do flash com {nivel} segmentos",
        )
        contagens[nivel] = int(_amarelo_flash(sessao.ultimo[0]).sum())
    assert contagens[5] > contagens[1]
    sessao.comandar(p.cmd_config_flash(ligado=False), lambda e: not e["flash"]["ligado"], "flash desligado")
    sessao.esperar_imagem(lambda img, rot: _amarelo_flash(img).sum() == 0, "sem indicador de flash")


def _barra_flash(img) -> int:
    """Conta segmentos amarelos da barra (linha logo acima do texto de flash, canto inferior esquerdo)."""
    h, w = img.shape[:2]
    mascara = _amarelo_flash(img)[int(h * 0.60) : int(h * 0.82), : int(w * 0.30)]
    linhas = np.nonzero(mascara.sum(axis=1) > mascara.shape[1] * 0.02)[0]
    if len(linhas) == 0:
        return 0
    linha = mascara[linhas[len(linhas) // 2]]
    bordas = np.diff(np.concatenate([[0], linha.astype(int), [0]]))
    return int((bordas == 1).sum())


def test_flash_na_frontal_retorna_erro_nao_suportado(sessao):
    sessao.comandar(p.cmd_trocar_camera("frontal_aberta"), lambda e: e["camera_ativa"] == "frontal_aberta", "frontal")
    sessao.enviar(p.cmd_config_flash(ligado=True))
    sessao.esperar(lambda: any(e["codigo"] == "nao_suportado" for e in sessao.erros), "erro nao_suportado")
    assert sessao.estado["flash"] == {"ligado": False, "nivel": 0, "maximo": 0}


def test_flash_nivel_fora_da_faixa_gera_erro_e_mantem_estado(sessao):
    sessao.comandar(p.cmd_config_flash(ligado=True, nivel=2), lambda e: e["flash"]["nivel"] == 2, "nível 2")
    sessao.enviar(p.cmd_config_flash(nivel=6))
    sessao.esperar(lambda: any(e["codigo"] == "valor_fora_da_faixa" for e in sessao.erros), "erro de faixa")
    assert sessao.estado["flash"]["nivel"] == 2


# --------------------------------------------------------- ring light e dim

def test_ring_light_temperaturas_brilho_e_prioridade_sobre_dim(sessao):
    sessao.comandar(p.cmd_config_dim(ligado=True, timer_s=30),
                    lambda e: e["dim"] == {"ligado": True, "timer_s": 30}, "dim ligado")
    sessao.comandar(p.cmd_trocar_camera("frontal_fechada"), lambda e: e["camera_ativa"] == "frontal_fechada", "frontal")
    sessao.comandar(
        p.cmd_config_ring_light(ligado=True, brilho=100, espessura=50, temperatura="quente"),
        lambda e: e["ring_light"]["ligado"] and e["ring_light"]["kelvin"] == 3200, "ring quente",
    )
    assert sessao.estado["dim"]["ligado"] is False  # Ring Light desliga o Dim Screen
    sessao.esperar_imagem(lambda img, rot: _borda(img)[0] - _borda(img)[2] > 100, "moldura quente (R > B)")

    sessao.comandar(p.cmd_config_ring_light(temperatura="fria"),
                    lambda e: e["ring_light"]["kelvin"] == 6500, "ring fria")
    sessao.esperar_imagem(lambda img, rot: _borda(img)[2] - _borda(img)[0] > 15, "moldura fria (B > R)")

    sessao.comandar(p.cmd_config_ring_light(brilho=10),
                    lambda e: e["ring_light"]["brilho"] == 10, "brilho 10")
    sessao.esperar_imagem(lambda img, rot: max(_borda(img)) < 60, "moldura escura com brilho 10%")

    sessao.comandar(p.cmd_config_dim(ligado=True), lambda e: e["dim"]["ligado"], "dim religa")
    assert sessao.estado["ring_light"]["ligado"] is False  # Dim Screen desliga o Ring Light
    sessao.esperar_imagem(lambda img, rot: max(_borda(img)) < 100 and _cor_em(img, 0.02, 0.5).max() < 100,
                          "sem moldura")


def _borda(img):
    h, w = img.shape[:2]
    return _cor_em(img, 0.005, 0.5)


def test_dim_screen_com_timer(sessao):
    for timer in (30, 60, 0):
        sessao.comandar(p.cmd_config_dim(ligado=True, timer_s=timer),
                        lambda e, t=timer: e["dim"] == {"ligado": True, "timer_s": t}, f"dim timer {timer}")
    sessao.comandar(p.cmd_config_dim(ligado=False), lambda e: not e["dim"]["ligado"], "dim desligado")
    sessao.enviar(p.cmd_config_dim(timer_s=45))
    sessao.esperar(lambda: any(e["codigo"] == "valor_fora_da_faixa" for e in sessao.erros), "timer inválido")


# --------------------------------------------------------- resolução / FPS

def test_resolucao_fps_e_bitrate_reconfiguram_o_encoder(sessao):
    sessao.comandar(p.cmd_config_video(640, 480, 24, 2000),
                    lambda e: {"largura": 640, "altura": 480, "fps": 24, "bitrate_kbps": 2000}.items() <= e["video"].items(),
                    "480p24 2Mbps")
    sessao.esperar_imagem(lambda img, rot: img.shape == (480, 640, 3), "frames 640x480")
    # após reconfigurar: novo SPS/PPS (CONFIG) imediatamente antes de um IDR
    tipos = [f.tipo for f in sessao.frames_brutos]
    i = max(k for k, t in enumerate(tipos) if t == p.TipoFrame.CONFIG)
    assert tipos[i + 1] == p.TipoFrame.IDR
    assert 12 <= sessao.taxa_fps() <= 26  # ~24 fps, nunca 30

    sessao.comandar(p.cmd_config_video(fps=60), lambda e: e["video"]["fps"] == 60, "60 fps")
    assert sessao.taxa_fps() > 36

    sessao.comandar(p.cmd_config_video(1920, 1080, 30, 10000),
                    lambda e: e["video"]["largura"] == 1920 and e["video"]["bitrate_kbps"] == 10000, "1080p")
    sessao.esperar_imagem(lambda img, rot: img.shape == (1080, 1920, 3), "frames 1920x1080")


def test_resolucao_nao_suportada_pela_lente_e_recusada(sessao):
    sessao.comandar(p.cmd_trocar_camera("frontal_aberta"), lambda e: e["camera_ativa"] == "frontal_aberta", "frontal")
    sessao.enviar(p.cmd_config_video(3840, 2160))
    sessao.esperar(lambda: any(e["codigo"] == "valor_fora_da_faixa" for e in sessao.erros), "4K recusado")
    assert sessao.estado["video"]["largura"] == 1280
    sessao.enviar(p.cmd_config_video(fps=60))
    sessao.esperar(lambda: len(sessao.erros) >= 2, "60 fps recusado na frontal")
    assert sessao.estado["video"]["fps"] == 30


# --------------------------------------------------------------- orientação

def test_orientacao_retrato_paisagem_automatico_e_enquadramento(sessao, celular):
    sessao.comandar(p.cmd_config_orientacao(modo="retrato"),
                    lambda e: e["orientacao"]["modo"] == "retrato" and e["orientacao"]["rotacao_graus"] == 90, "retrato")
    sessao.esperar_imagem(lambda img, rot: rot == 90 and img.shape == (720, 1280, 3), "frames com rotacao 90")
    vista = sessao.vista()
    assert vista.shape == (1280, 720, 3)  # em pé
    assert vista[10:14, 10:14].mean() < 12  # caixa preta do relógio no canto superior esquerdo: imagem em pé

    sessao.comandar(p.cmd_config_orientacao(modo="paisagem"),
                    lambda e: e["orientacao"]["rotacao_graus"] == 0, "paisagem")
    sessao.esperar_imagem(lambda img, rot: rot == 0, "frames com rotacao 0")

    sessao.comandar(p.cmd_config_orientacao(modo="automatico", enquadramento="fill"),
                    lambda e: e["orientacao"]["modo"] == "automatico" and e["orientacao"]["enquadramento"] == "fill",
                    "automatico + fill")
    celular.definir_rotacao_dispositivo(270)  # girar o aparelho
    sessao.esperar(lambda: sessao.estado["orientacao"]["rotacao_graus"] == 270, "rotação 270 no estado")
    sessao.esperar_imagem(lambda img, rot: rot == 270, "frames com rotacao 270")
    assert sessao.vista()[10:14, 10:14].mean() < 12


# ------------------------------------------------------- espelho, grid, foco

def test_espelho_e_grid_no_estado_e_grid_nao_vai_para_o_video(sessao):
    sessao.comandar(p.cmd_alternar_espelho("horizontal"), lambda e: e["espelho"]["horizontal"], "espelho H")
    sessao.comandar(p.cmd_alternar_grid("mira_tercos"), lambda e: e["grid"] == "mira_tercos", "grid")
    # o encoder não espelha: a caixa do relógio continua no canto superior esquerdo do frame
    sessao.esperar_imagem(lambda img, rot: img[10:14, 10:14].mean() < 12, "relógio sem espelho no stream")
    sessao.comandar(p.cmd_alternar_grid(), lambda e: e["grid"] == "desligado", "grid cicla")


@pytest.mark.parametrize("espelho_h", [False, True])
@pytest.mark.parametrize("enquadramento", ["fit", "fill"])
@pytest.mark.parametrize("modo", ["paisagem", "retrato"])
def test_foco_por_clique_atravessa_letterbox_rotacao_e_espelho(sessao, modo, enquadramento, espelho_h):
    sessao.comandar(p.cmd_config_orientacao(modo=modo, enquadramento=enquadramento),
                    lambda e: e["orientacao"]["modo"] == modo and e["orientacao"]["enquadramento"] == enquadramento,
                    "orientação")
    if espelho_h:
        sessao.comandar(p.cmd_alternar_espelho("horizontal"), lambda e: e["espelho"]["horizontal"], "espelho")
    rot = 90 if modo == "retrato" else 0
    sessao.esperar_imagem(lambda img, r: r == rot, "frames na rotação do modo")

    # geometria real do desktop: widget 1000x700, saída 1920x1080 (letterbox), imagem após rotação
    larg_img, alt_img = (720, 1280) if modo == "retrato" else (1280, 720)
    clique = mapear_clique(560, 300, 1000, 700, 1920, 1080, larg_img, alt_img, enquadramento)
    assert clique is not None
    nx, ny = clique

    sessao.enviar(p.cmd_foco_ponto(nx, ny))
    sessao.esperar(lambda: sessao.estado["foco"]["modo"] == "ponto", "foco em ponto")
    sessao.esperar(lambda: sessao.eventos_foco, "evento_foco")
    ev = sessao.eventos_foco[-1]
    assert (ev["x"], ev["y"], ev["origem"]) == (pytest.approx(nx), pytest.approx(ny), "pc")

    # o ponto desenhado pelo celular, depois de rotação + espelho no PC, está onde se clicou
    def marcador_no_lugar(img, r):
        if r != rot:
            return False
        e = sessao.estado["espelho"]
        vista = espelhar(rotacionar(img, r), e["horizontal"], e["vertical"])
        h, w = vista.shape[:2]
        cx, cy, raio = nx * (w - 1), ny * (h - 1), min(w, h) * 0.09
        x0, x1, y0, y1 = int(cx - raio), int(cx + raio), int(cy - raio), int(cy + raio)
        janela = _verde(vista)[max(0, y0) : y1, max(0, x0) : x1]
        ys, xs = np.nonzero(janela)
        if len(xs) < 50:
            return False
        mx, my = xs.mean() + max(0, x0), ys.mean() + max(0, y0)
        return abs(mx - cx) < min(w, h) * 0.02 and abs(my - cy) < min(w, h) * 0.02

    sessao.esperar_imagem(marcador_no_lugar, "anel de foco na posição clicada")

    # voltar ao AF contínuo remove o marcador
    sessao.comandar(p.cmd_foco_auto(), lambda e: e["foco"]["modo"] == "continuo", "AF contínuo")
    sessao.esperar_imagem(lambda img, r: not marcador_no_lugar(img, r), "marcador removido")


def test_foco_travar_e_destravar(sessao):
    sessao.comandar(p.cmd_foco_travar(True), lambda e: e["foco"]["modo"] == "travado", "travado")
    sessao.comandar(p.cmd_foco_travar(False), lambda e: e["foco"]["modo"] == "continuo", "destravado")


# ----------------------------------------------- pipeline completo do desktop

class _WebcamFalsa:
    def __init__(self):
        self.imagens = []

    def enviar(self, imagem):
        self.imagens.append(imagem)
        return True


def test_pipeline_do_desktop_entrega_canvas_16x9_com_espelho_do_estado(celular):
    webcam = _WebcamFalsa()
    pipeline = PipelineVideo(ProcessadorFrame(1920, 1080), webcam)
    cliente = ClienteCelCam("127.0.0.1", celular.porta_controle, celular.porta_video)
    estados = []

    def ao_evento(ev):
        if ev.nome == "estado_sync":
            estados.append(ev.dados["estado"])
            pipeline.aplicar_estado(ev.dados["estado"])

    cliente.ouvir(ao_evento)
    cliente.ouvir_frames(pipeline.processar)
    cliente.conectar()
    try:
        fim = time.monotonic() + TIMEOUT
        while not webcam.imagens and time.monotonic() < fim:
            time.sleep(0.05)
        assert webcam.imagens and webcam.imagens[-1].shape == (1080, 1920, 3)

        cliente.enviar(p.cmd_config_orientacao(modo="retrato"))  # 720x1280 em pé -> pillarbox no 16:9
        fim = time.monotonic() + TIMEOUT
        while time.monotonic() < fim:
            img = webcam.imagens[-1]
            if img.shape == (1080, 1920, 3) and img[540, 5].max() < 10 and img[540, 960].max() > 20:
                break
            time.sleep(0.05)
        else:
            pytest.fail("pillarbox do retrato não apareceu na saída da webcam virtual")
        assert pipeline.decodificador.erros == 0
    finally:
        cliente.desconectar()


# --------------------------------------------------------------- 4K60 e HEVC

def test_4k60_e_troca_de_codec_h264_hevc_e2e(celular):
    if not sim.hevc_disponivel():
        pytest.skip("libx265 ausente no PyAV")
    ses = Sessao(celular)
    ses.decodificador = DecodificadorH264(usar_gpu=False)  # GPU do ambiente de teste pode não ter HEVC
    ses.conectar()

    def trocar(comando, predicado, descricao):
        assert not list(VALIDADOR.iter_errors(comando)), comando
        ses.enviar(comando)
        ses.esperar(lambda: predicado(ses.estado["video"]), descricao, timeout=30)

    def quadro_4k(codec):
        ses.esperar(
            lambda: ses.decodificador.codec_ativo == codec and ses.ultimo[0].shape == (2160, 3840, 3),
            f"quadros 4K em {codec}",
            timeout=30,
        )

    try:
        assert ses.estado["video"]["codec"] == "h264"
        assert ses.estado["video"]["codecs_suportados"] == ["h264", "hevc"]
        trocar(p.cmd_config_video(3840, 2160, 60, 45000),
               lambda v: (v["largura"], v["fps"], v["bitrate_kbps"]) == (3840, 60, 45000), "4K60 45 Mbps")
        quadro_4k("h264")

        for codec in ("hevc", "h264"):
            antes = len(ses.frames_brutos)
            trocar(p.cmd_config_video(codec=codec), lambda v, c=codec: v["codec"] == c, f"codec {codec}")
            ses.esperar(
                lambda c=codec, n=antes: any(
                    f.tipo == p.TipoFrame.CONFIG and detectar_codec_config(f.payload) == c
                    for f in ses.frames_brutos[n:]
                ),
                f"CONFIG {codec}",
                timeout=30,
            )
            decodificados = ses.n_decodificados
            ses.esperar(lambda n=decodificados: ses.n_decodificados > n + 2, f"vídeo em {codec}", timeout=30)
            quadro_4k(codec)
        assert not ses.erros
    finally:
        ses.fechar()


# ----------------------------------------------------------------- exposição

def test_exposicao_e2e_altera_brilho_erros_e_reset_na_troca_de_camera(sessao):
    assert sessao.estado["exposicao"] == {"ev": 0, "min_ev": -12, "max_ev": 12, "passo": 0.3333}
    base = float(sessao.ultimo[0].mean())
    sessao.comandar(p.cmd_config_exposicao(6), lambda e: e["exposicao"]["ev"] == 6, "ev 6")
    sessao.esperar(lambda: float(sessao.ultimo[0].mean()) > base + 5, "cena mais clara")
    sessao.enviar(p.cmd_config_exposicao(99))
    sessao.esperar(lambda: any(e["codigo"] == "valor_fora_da_faixa" for e in sessao.erros), "erro de faixa")
    assert sessao.estado["exposicao"]["ev"] == 6
    sessao.enviar({"tipo": "config_exposicao", "ev": "x"})
    sessao.esperar(lambda: any(e["codigo"] == "comando_invalido" for e in sessao.erros), "erro comando_invalido")
    sessao.comandar(p.cmd_trocar_camera("tras_tele"), lambda e: e["camera_ativa"] == "tras_tele", "troca")
    assert sessao.estado["exposicao"]["ev"] == 0


# ----------------------------------------------------------------- zoom

def test_zoom_e2e_amplia_cena_erros_e_reset_na_troca_de_camera(sessao):
    assert sessao.estado["zoom"] == {"atual": 1.0, "min": 1.0, "max": 4.0}
    base = sessao.ultimo[0].astype(int)
    sessao.comandar(p.cmd_config_zoom(3.0), lambda e: e["zoom"]["atual"] == 3.0, "zoom 3x")
    sessao.esperar(
        lambda: sessao.ultimo[0].shape == base.shape
        and float(abs(sessao.ultimo[0].astype(int) - base).mean()) > 5,
        "cena ampliada",
    )
    sessao.enviar(p.cmd_config_zoom(9.0))
    sessao.esperar(lambda: any(e["codigo"] == "valor_fora_da_faixa" for e in sessao.erros), "erro de faixa")
    assert sessao.estado["zoom"]["atual"] == 3.0
    sessao.enviar({"tipo": "config_zoom", "zoom": "x"})
    sessao.esperar(lambda: any(e["codigo"] == "comando_invalido" for e in sessao.erros), "erro comando_invalido")
    sessao.comandar(p.cmd_trocar_camera("tras_tele"), lambda e: e["camera_ativa"] == "tras_tele", "troca")
    assert sessao.estado["zoom"]["atual"] == 1.0


# ------------------------------------------------------- autenticação por PIN

PIN = "042917"


@pytest.fixture
def celular_pin():
    with sim.SimuladorCelular("127.0.0.1", 0, 0, video=(640, 480, 24, 2000), porta_audio=0, pin=PIN,
                              timeout_autenticacao_s=0.5) as s:
        yield s


class Bruto:
    """Socket cru no canal de controle (NDJSON) para exercitar o handshake."""

    def __init__(self, porta: int, timeout: float = 5.0) -> None:
        self.sock = socket.create_connection(("127.0.0.1", porta), timeout=timeout)
        self.dec = p.DecodificadorLinhas()
        self.fila: list[dict] = []

    def enviar(self, msg: dict) -> None:
        self.sock.sendall(p.codificar_mensagem(msg))

    def receber(self) -> dict | None:
        """Próxima mensagem, ou ``None`` se a conexão foi fechada."""
        while not self.fila:
            try:
                dados = self.sock.recv(65536)
            except OSError:
                return None
            if not dados:
                return None
            self.fila.extend(self.dec.alimentar(dados))
        return self.fila.pop(0)

    def fechou(self) -> bool:
        return self.receber() is None

    def fechar(self) -> None:
        self.sock.close()


def _autenticar(porta: int, pin: str = PIN) -> Bruto:
    c = Bruto(porta)
    c.enviar({"tipo": "autenticar", "pin": pin})
    assert c.receber() == {"tipo": "autenticacao_ok"}
    assert c.receber()["tipo"] == "estado_sync"
    return c


def _recebe_dados(porta: int, espera_s: float = 0.6) -> bytes | None:
    """Conecta e devolve o que chegou; ``b""`` se o servidor fechou sem enviar nada; ``None`` se seguiu aberto mudo."""
    s = socket.create_connection(("127.0.0.1", porta), timeout=espera_s)
    try:
        return s.recv(4096)
    except socket.timeout:
        return None
    except OSError:
        return b""
    finally:
        s.close()


def test_pin_correto_autentica_e_so_entao_envia_estado_sync(celular_pin):
    c = Bruto(celular_pin.porta_controle)
    c.enviar({"tipo": "autenticar", "pin": PIN})
    primeira, segunda = c.receber(), c.receber()
    assert primeira == {"tipo": "autenticacao_ok"}
    assert segunda["tipo"] == "estado_sync" and segunda["seq"] == 1
    assert not list(VALIDADOR.iter_errors(primeira)) and not list(VALIDADOR.iter_errors({"tipo": "autenticar", "pin": PIN}))
    c.enviar({"tipo": "ping", "t": 7})
    assert c.receber() == {"tipo": "pong", "t": 7}
    c.fechar()


@pytest.mark.parametrize("pin", ["000000", "42917", 42917, None])
def test_pin_errado_ou_malformado_gera_pin_invalido_e_fecha(celular_pin, pin):
    c = Bruto(celular_pin.porta_controle)
    c.enviar({"tipo": "autenticar", "pin": pin})
    erro = c.receber()
    assert erro["tipo"] == "erro" and erro["codigo"] == "pin_invalido" and erro["comando"] == "autenticar"
    assert not list(VALIDADOR.iter_errors(erro))
    assert c.fechou()
    c.fechar()


def test_comando_antes_de_autenticar_gera_autenticacao_obrigatoria_e_nao_aplica(celular_pin):
    c = Bruto(celular_pin.porta_controle)
    c.enviar({"tipo": "config_flash", "ligado": True})
    erro = c.receber()
    assert erro["codigo"] == "autenticacao_obrigatoria" and erro["comando"] == "config_flash"
    assert not list(VALIDADOR.iter_errors(erro))
    assert c.fechou()
    assert celular_pin.estado.flash_ligado is False and celular_pin.comandos_recebidos == []
    c.fechar()


def test_timeout_de_autenticacao_fecha_a_conexao_muda(celular_pin):
    c = Bruto(celular_pin.porta_controle)
    t0 = time.monotonic()
    assert c.receber()["codigo"] == "autenticacao_obrigatoria"
    assert c.fechou()
    assert 0.4 <= time.monotonic() - t0 < 3.0  # timeout interno de 0,5 s neste teste
    c.fechar()


def test_video_e_audio_bloqueados_antes_e_liberados_depois_de_autenticar(celular_pin):
    # antes: conexão fechada sem nenhum byte
    assert _recebe_dados(celular_pin.porta_video) == b""
    assert _recebe_dados(celular_pin.porta_audio) == b""
    c = _autenticar(celular_pin.porta_controle)
    # depois: o vídeo flui (cabeçalho do primeiro frame chega)
    v = socket.create_connection(("127.0.0.1", celular_pin.porta_video), timeout=5.0)
    assert len(v.recv(16)) > 0
    v.close()
    # sessão encerrada = liberação encerrada
    c.fechar()
    fim = time.monotonic() + 5.0
    while time.monotonic() < fim and celular_pin._ip_liberado is not None:
        time.sleep(0.02)
    assert _recebe_dados(celular_pin.porta_video) == b""


def test_intruso_nao_derruba_sessao_autenticada(celular_pin):
    legitimo = _autenticar(celular_pin.porta_controle)
    intruso = Bruto(celular_pin.porta_controle)
    intruso.enviar({"tipo": "autenticar", "pin": "999999"})
    assert intruso.receber()["codigo"] == "pin_invalido"
    mudo = Bruto(celular_pin.porta_controle)
    mudo.enviar({"tipo": "foco_auto"})
    assert mudo.receber()["codigo"] == "autenticacao_obrigatoria"
    legitimo.enviar({"tipo": "ping", "t": 1})
    assert legitimo.receber()["tipo"] in ("pong", "estado_sync")
    legitimo.enviar({"tipo": "config_dim", "ligado": True})
    fim = time.monotonic() + 5.0
    while time.monotonic() < fim and not celular_pin.estado.dim["ligado"]:
        time.sleep(0.02)
    assert celular_pin.estado.dim["ligado"] is True
    for c in (legitimo, intruso, mudo):
        c.fechar()


def test_cliente_antigo_sem_autenticar_nunca_recebe_estado(celular_pin):
    # cliente de desktop atual (sem suporte a PIN) é recusado: nunca recebe estado
    antigo = Sessao(celular_pin)
    antigo.cliente.conectar()
    time.sleep(0.8)
    assert antigo.estado is None
    antigo.cliente.desconectar()


def test_simulador_sem_pin_continua_sem_handshake(celular):
    c = Bruto(celular.porta_controle)
    assert c.receber()["tipo"] == "estado_sync"  # direto, sem autenticacao_ok
    c.enviar({"tipo": "autenticar", "pin": "123456"})  # inofensivo: responde ok, sem derrubar nada
    assert c.receber() == {"tipo": "autenticacao_ok"}
    c.fechar()
