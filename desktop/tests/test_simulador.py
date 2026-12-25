"""Testes do simulador de celular (S24): estado/regras, cena, encoder e framing real."""

import json
import socket
import time
from pathlib import Path

import av
import numpy as np
import pytest

import simulador_celular as sim
from celcam.rede.protocolo import (
    DecodificadorFrames,
    DecodificadorLinhas,
    FrameVideo,
    TipoFrame,
    codificar_frame,
    codificar_mensagem,
)
from celcam.video.decodificador import DecodificadorH264
from celcam.video.processador import espelhar, rotacionar


def _erros(extras):
    return [e["codigo"] for e in extras if e["tipo"] == "erro"]


# ---------------------------------------------------------------- catálogo

def test_catalogo_s24_tem_todas_as_lentes():
    cams = {c["id"]: c for c in sim.catalogo_s24()}
    traseiras = [c for c in cams.values() if c["posicao"] == "traseira"]
    frontais = [c for c in cams.values() if c["posicao"] == "frontal"]
    assert {c["tipo_lente"] for c in traseiras} == {"ultra_wide", "principal", "tele"}
    assert cams["tras_ultra_wide"]["zoom"] == 0.6
    assert {c["tipo_lente"] for c in frontais} == {"aberta", "fechada"}
    assert all(c["tem_flash"] and c["nivel_maximo_flash"] == 5 for c in traseiras)
    assert all(not c["tem_flash"] and c["nivel_maximo_flash"] == 0 for c in frontais)


def test_estado_inicial_e_snapshot_completo():
    s = sim.EstadoCelular()
    snap = s.snapshot(1)
    assert snap["camera_ativa"] == "tras_principal" and len(snap["cameras"]) == 5
    assert snap["flash"] == {"ligado": False, "nivel": 1, "maximo": 5}
    assert snap["video"] == {"largura": 1920, "altura": 1080, "fps": 30, "bitrate_kbps": 5000,
                             "codec": "h264", "codecs_suportados": ["h264", "hevc"]}
    assert snap["ring_light"]["kelvin"] == 5000
    assert snap["foco"] == {"modo": "continuo", "distancia_dioptrias": 0.0, "max_dioptrias": 10.0, "suportado_manual": True}


# ------------------------------------------------------------ regras de domínio

def test_ring_light_e_dim_screen_sao_mutuamente_exclusivos():
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "config_dim", "ligado": True, "timer_s": 60})
    assert s.dim == {"ligado": True, "timer_s": 60}
    s.aplicar({"tipo": "config_ring_light", "ligado": True})
    assert s.ring["ligado"] and not s.dim["ligado"]
    s.aplicar({"tipo": "config_dim", "ligado": True})
    assert s.dim["ligado"] and not s.ring["ligado"]


def test_flash_na_frontal_nao_e_suportado_e_trocar_para_frontal_desliga_o_torch():
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "config_flash", "ligado": True, "nivel": 4})
    assert s.snapshot(1)["flash"] == {"ligado": True, "nivel": 4, "maximo": 5}
    s.aplicar({"tipo": "trocar_camera", "camera_id": "frontal_aberta"})
    assert s.snapshot(2)["flash"] == {"ligado": False, "nivel": 0, "maximo": 0}
    extras, sync = s.aplicar({"tipo": "config_flash", "ligado": True})
    assert _erros(extras) == ["nao_suportado"] and sync


def test_flash_nivel_fora_da_faixa_ignora_o_campo_e_aplica_o_resto():
    s = sim.EstadoCelular()
    extras, _ = s.aplicar({"tipo": "config_flash", "ligado": True, "nivel": 9})
    assert _erros(extras) == ["valor_fora_da_faixa"]
    assert s.flash_ligado and s.flash_nivel == 1


def test_inverter_camera_lembra_a_ultima_lente_de_cada_lado():
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "trocar_camera", "camera_id": "tras_tele"})
    s.aplicar({"tipo": "inverter_camera"})
    assert s.camera_ativa == "frontal_fechada"
    s.aplicar({"tipo": "trocar_camera", "camera_id": "frontal_aberta"})
    s.aplicar({"tipo": "inverter_camera"})
    assert s.camera_ativa == "tras_tele"
    s.aplicar({"tipo": "inverter_camera"})
    assert s.camera_ativa == "frontal_aberta"


def test_trocar_camera_ajusta_resolucao_e_fps_ao_que_a_lente_suporta():
    s = sim.EstadoCelular(video=(3840, 2160, 60, 18000))
    s.aplicar({"tipo": "trocar_camera", "camera_id": "tras_tele"})  # sem 4K
    assert (s.largura, s.altura, s.fps) == (1920, 1080, 60)
    s.aplicar({"tipo": "trocar_camera", "camera_id": "frontal_fechada"})  # só 24/30 fps
    assert (s.largura, s.altura, s.fps) == (1920, 1080, 30)
    extras, _ = s.aplicar({"tipo": "trocar_camera", "camera_id": "inexistente"})
    assert _erros(extras) == ["camera_indisponivel"] and s.camera_ativa == "frontal_fechada"


def test_config_video_valida_cada_campo_e_exige_par_largura_altura():
    s = sim.EstadoCelular()
    extras, _ = s.aplicar({"tipo": "config_video", "largura": 640, "altura": 480, "fps": 24, "bitrate_kbps": 2000})
    assert not extras and s.configuracao_encoder() == (640, 480, 24, 2000)
    extras, _ = s.aplicar({"tipo": "config_video", "largura": 1000, "altura": 500, "fps": 45, "bitrate_kbps": 1})
    assert _erros(extras) == ["valor_fora_da_faixa"] * 3
    assert s.configuracao_encoder() == (640, 480, 24, 2000)  # nada inválido foi aplicado
    extras, _ = s.aplicar({"tipo": "config_video", "largura": 1280})
    assert _erros(extras) == ["comando_invalido"]


def test_foco_ponto_auto_e_travar():
    s = sim.EstadoCelular()
    extras, _ = s.aplicar({"tipo": "foco_ponto", "x": 0.25, "y": 0.75})
    assert extras == [{"tipo": "evento_foco", "x": 0.25, "y": 0.75, "origem": "pc", "resultado": "focado"}]
    assert s.snapshot(1)["foco"]["modo"] == "ponto"
    s.aplicar({"tipo": "foco_travar"})
    assert s.foco_modo == "travado"
    s.aplicar({"tipo": "foco_travar", "travar": False})
    assert s.foco_modo == "continuo"
    s.aplicar({"tipo": "foco_ponto", "x": 0.1, "y": 0.1})
    s.aplicar({"tipo": "foco_auto"})
    assert s.foco_modo == "continuo" and s.foco_xy is None
    for ruim in ({"x": 1.5, "y": 0.5}, {"x": "a", "y": 0.5}, {"y": 0.5}):
        extras, _ = s.aplicar({"tipo": "foco_ponto", **ruim})
        assert _erros(extras) and s.foco_modo == "continuo"


def test_ping_responde_pong_sem_novo_sync_e_comando_desconhecido_gera_erro():
    s = sim.EstadoCelular()
    assert s.aplicar({"tipo": "ping", "t": 123}) == ([{"tipo": "pong", "t": 123}], False)
    extras, sync = s.aplicar({"tipo": "voar"})
    assert _erros(extras) == ["comando_invalido"] and sync


def test_alternar_espelho_e_grid_cicla():
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "alternar_espelho", "eixo": "horizontal"})
    assert s.espelho == {"horizontal": True, "vertical": False}
    s.aplicar({"tipo": "alternar_espelho", "eixo": "horizontal"})
    assert s.espelho["horizontal"] is False
    vistos = []
    for _ in range(3):
        s.aplicar({"tipo": "alternar_grid"})
        vistos.append(s.grid)
    assert vistos == ["tercos", "mira_tercos", "desligado"]


@pytest.mark.parametrize(
    "modo,dispositivo,esperado",
    [("automatico", 0, 0), ("automatico", 270, 270), ("paisagem", 90, 0), ("paisagem", 180, 180),
     ("retrato", 0, 90), ("retrato", 270, 270)],
)
def test_rotacao_dos_frames_conforme_modo(modo, dispositivo, esperado):
    s = sim.EstadoCelular(rotacao_dispositivo=dispositivo)
    s.aplicar({"tipo": "config_orientacao", "modo": modo})
    assert s.rotacao_graus == esperado


# -------------------------------------------------------------------- cena

def test_ponto_pre_espelho():
    assert sim.ponto_pre_espelho(0.2, 0.3, False, False) == (0.2, 0.3)
    assert sim.ponto_pre_espelho(0.2, 0.3, True, False) == pytest.approx((0.8, 0.3))
    assert sim.ponto_pre_espelho(0.2, 0.3, True, True) == pytest.approx((0.8, 0.7))


def _verde(img):
    return (img[:, :, 0] < 80) & (img[:, :, 1] > 200) & (img[:, :, 2] < 140)


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_cena_para_sensor_desfeita_pela_rotacao_do_protocolo(rot):
    cena = np.random.default_rng(1).integers(0, 255, (72, 128, 3), dtype=np.uint8)
    sensor = sim.cena_para_sensor(cena, rot)
    assert np.array_equal(rotacionar(sensor, rot), cena)


@pytest.mark.parametrize("espelho_h", [False, True])
def test_ponto_de_foco_fica_onde_o_usuario_clicou(espelho_h):
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "foco_ponto", "x": 0.7, "y": 0.3})
    if espelho_h:
        s.aplicar({"tipo": "alternar_espelho", "eixo": "horizontal"})
    cena = sim.renderizar_cena(s.snapshot_render(), 1000.0, 640, 360)
    vista = espelhar(cena, espelho_h, False)  # o que o PC exibe
    janela = _verde(vista)[: int(360 * 0.55), :]  # descarta o texto do rodapé
    ys, xs = np.nonzero(janela)
    assert len(xs) > 50
    assert xs.mean() / 639 == pytest.approx(0.7, abs=0.02)
    assert ys.mean() / 359 == pytest.approx(0.3, abs=0.02)


def test_cena_nunca_desenha_o_grid():
    s = sim.EstadoCelular()
    s.aplicar({"tipo": "alternar_grid", "modo": "mira_tercos"})
    a = sim.renderizar_cena(s.snapshot_render(), 5.0, 320, 180)
    s.aplicar({"tipo": "alternar_grid", "modo": "desligado"})
    b = sim.renderizar_cena(s.snapshot_render(), 5.0, 320, 180)
    assert np.array_equal(a, b)


def test_texto_ignora_acentos_e_desconhecidos():
    assert sim.mascara_texto("Padrão", 1).shape == sim.mascara_texto("PADRAO", 1).shape
    assert sim.mascara_texto("", 3).shape == (21, 0)


# ----------------------------------------------------------------- encoder

def test_separar_nals_com_start_codes_de_3_e_4_bytes():
    dados = b"\x00\x00\x00\x01\x67\xaa\x00\x00\x01\x68\xbb\x00\x00\x00\x01\x65\xcc"
    nals = sim.separar_nals(dados)
    assert [sim._tipo_nal(n) for n in nals] == [7, 8, 5]
    assert b"".join(nals) == dados


def test_encoder_gera_config_idr_e_p_decodificaveis_com_framing_fragmentado():
    estado = sim.EstadoCelular().snapshot_render()
    cod = sim.CodificadorH264(640, 480, 30, 2000)
    frames = []
    for i in range(6):
        cena = sim.renderizar_cena(estado, 100.0 + i / 30, 640, 480)
        for tipo, payload in cod.codificar(cena, forcar_idr=(i == 0)):
            frames.append(FrameVideo(tipo, i * 33_000, 90, payload))
    assert [f.tipo for f in frames] == [TipoFrame.CONFIG, TipoFrame.IDR] + [TipoFrame.P] * 5
    assert frames[0].payload.startswith(b"\x00\x00\x00\x01")
    assert frames[1].payload.count(b"\x00\x00\x00\x01\x67") == 0  # SPS só no frame CONFIG

    # byte a byte pela fronteira de rede e decodifica tudo
    bruto = b"".join(codificar_frame(f) for f in frames)
    dfr, dec = DecodificadorFrames(), DecodificadorH264()
    recebidos = []
    for i in range(0, len(bruto), 97):
        recebidos += dfr.alimentar(bruto[i : i + 97])
    assert recebidos == frames
    imagens = [im for f in recebidos for im in dec.decodificar(f)]
    assert len(imagens) == 6 and dec.erros == 0
    assert imagens[0].imagem.shape == (480, 640, 3) and imagens[0].rotacao_graus == 90


def test_idr_forcado_no_meio_do_stream_repete_config():
    estado = sim.EstadoCelular().snapshot_render()
    cod = sim.CodificadorH264(320, 240, 30, 2000)
    tipos = []
    for i in range(5):
        cena = sim.renderizar_cena(estado, 1.0 + i, 320, 240)
        tipos += [t for t, _ in cod.codificar(cena, forcar_idr=i in (0, 3))]
    assert tipos == [TipoFrame.CONFIG, TipoFrame.IDR, TipoFrame.P, TipoFrame.P,
                     TipoFrame.CONFIG, TipoFrame.IDR, TipoFrame.P]


# ---------------------------------------------------------------- exposição

def test_exposicao_snapshot_validacoes_e_reset_na_troca():
    s = sim.EstadoCelular()
    assert s.snapshot(1)["exposicao"] == {"ev": 0, "min_ev": -12, "max_ev": 12, "passo": 0.3333}
    extras, _ = s.aplicar({"tipo": "config_exposicao", "ev": -3})
    assert not extras and s.snapshot(2)["exposicao"]["ev"] == -3
    for ruim, codigo in ((13, "valor_fora_da_faixa"), (-13, "valor_fora_da_faixa"),
                         ("1", "comando_invalido"), (1.5, "comando_invalido"), (True, "comando_invalido"),
                         (None, "comando_invalido")):
        extras, _ = s.aplicar({"tipo": "config_exposicao", "ev": ruim})
        assert _erros(extras) == [codigo] and extras[0]["comando"] == "config_exposicao"
        assert s.ev == -3
    extras, _ = s.aplicar({"tipo": "config_exposicao"})
    assert _erros(extras) == ["comando_invalido"]
    s.aplicar({"tipo": "foco_auto"})
    assert s.ev == -3  # foco não mexe na exposição
    s.aplicar({"tipo": "inverter_camera"})
    assert s.ev == 0


def test_exposicao_escurece_e_clareia_a_cena():
    s = sim.EstadoCelular()

    def media(ev):
        s.ev = ev
        return float(sim.renderizar_cena(s.snapshot_render(), 0.0, 320, 180).mean())

    assert media(-6) < media(0) < media(6)


# --------------------------------------------------------------------- zoom

def test_zoom_snapshot_validacoes_e_reset_na_troca():
    s = sim.EstadoCelular()
    assert s.snapshot(1)["zoom"] == {"atual": 1.0, "min": 1.0, "max": 4.0}
    for bom in (2.5, 4, 1.0):
        extras, _ = s.aplicar({"tipo": "config_zoom", "zoom": bom})
        assert not extras and s.snapshot(2)["zoom"]["atual"] == float(bom)
    s.aplicar({"tipo": "config_zoom", "zoom": 3.0})
    for ruim, codigo in ((4.01, "valor_fora_da_faixa"), (0.9, "valor_fora_da_faixa"),
                         (float("nan"), "valor_fora_da_faixa"), ("2", "comando_invalido"),
                         (True, "comando_invalido"), (None, "comando_invalido")):
        extras, _ = s.aplicar({"tipo": "config_zoom", "zoom": ruim})
        assert _erros(extras) == [codigo] and extras[0]["comando"] == "config_zoom"
        assert s.zoom == 3.0
    extras, _ = s.aplicar({"tipo": "config_zoom"})
    assert _erros(extras) == ["comando_invalido"]
    s.aplicar({"tipo": "config_exposicao", "ev": 2})
    assert s.zoom == 3.0  # outros controles não mexem no zoom
    s.aplicar({"tipo": "inverter_camera"})
    assert s.zoom == 1.0


def test_aplicar_zoom_recorta_o_centro_e_reescala():
    img = np.zeros((90, 160, 3), dtype=np.uint8)
    img[:, 80:] = 200  # metade direita clara
    assert sim.aplicar_zoom(img, 1.0) is img
    z2 = sim.aplicar_zoom(img, 2.0)
    assert z2.shape == img.shape
    # recorte central x=40..120: 40 colunas escuras e 40 claras, esticadas para 160
    assert z2[:, :79].max() == 0 and z2[:, 81:].min() == 200
    z4 = sim.aplicar_zoom(img, 4.0)  # x=60..100
    assert z4[:, :78].max() == 0 and z4[:, 82:].min() == 200


def test_zoom_amplia_a_cena_e_mostra_indicador():
    s = sim.EstadoCelular()
    normal = sim.renderizar_cena(s.snapshot_render(), 0.0, 320, 180)
    s.zoom = 3.0
    ampliada = sim.renderizar_cena(s.snapshot_render(), 0.0, 320, 180)
    assert ampliada.shape == normal.shape
    assert float(np.abs(ampliada.astype(int) - normal.astype(int)).mean()) > 5


def test_alerta_termico_histerese_e_protecao_no_snapshot():
    s = sim.EstadoCelular()
    disp = s.snapshot(1)["dispositivo"]
    assert disp["alerta_termico"] == "normal" and disp["protecao_termica"] is True
    for temp, esperado in ((41.9, "normal"), (42.0, "quente"), (40.5, "quente"), (39.9, "normal"),
                           (45.0, "critico"), (43.5, "critico"), (42.5, "quente"), (39.0, "normal")):
        s.temperatura_forcada = temp
        assert s.snapshot(2)["dispositivo"]["alerta_termico"] == esperado, temp
    extras, _ = s.aplicar({"tipo": "config_protecao_termica", "ativa": False})
    assert not extras and s.snapshot(3)["dispositivo"]["protecao_termica"] is False
    for ruim in ("sim", 1, None):
        extras, _ = s.aplicar({"tipo": "config_protecao_termica", "ativa": ruim})
        assert _erros(extras) == ["comando_invalido"]
    assert s.protecao_termica is False


@pytest.mark.parametrize("pin", ["12345", "1234567", "12345a", "١٢٣٤٥٦", ""])
def test_simulador_recusa_pin_que_nao_tem_6_digitos(pin):
    with pytest.raises(ValueError):
        sim.SimuladorCelular("127.0.0.1", 0, 0, pin=pin)
    with pytest.raises(SystemExit):
        sim.main(["--pin", pin])


def test_simulador_aceita_pin_com_zeros_a_esquerda():
    assert sim.SimuladorCelular("127.0.0.1", 0, 0, pin="000123").pin == "000123"


# --------------------------------------------------------------- HEVC e 4K60

precisa_x265 = pytest.mark.skipif(not sim.hevc_disponivel(), reason="PyAV sem libx265")


def _validar_no_schema(msg):
    jsonschema = pytest.importorskip("jsonschema")
    caminho = Path(__file__).resolve().parents[2] / "protocolo" / "comandos.schema.json"
    jsonschema.validate(msg, json.loads(caminho.read_text(encoding="utf-8")))


def test_troca_de_codec_4k60_e_snapshot_no_schema():
    s = sim.EstadoCelular()
    cmd = {"tipo": "config_video", "largura": 3840, "altura": 2160, "fps": 60, "bitrate_kbps": 45000,
           "codec": "hevc"}
    _validar_no_schema(cmd)
    extras, sync = s.aplicar(cmd)
    assert not extras and sync
    assert s.configuracao_encoder() == (3840, 2160, 60, 45000) and s.codec == "hevc"
    assert s.snapshot_render()["codec"] == "hevc"
    _validar_no_schema(s.snapshot(1))
    s.aplicar({"tipo": "inverter_camera"})
    assert s.codec == "hevc"  # o codec não depende da lente
    extras, _ = s.aplicar({"tipo": "config_video", "bitrate_kbps": 30000, "codec": "h264"})
    assert not extras and (s.bitrate_kbps, s.codec) == (30000, "h264")


@pytest.mark.parametrize(
    "codec,codigo",
    [(1, "comando_invalido"), (None, "comando_invalido"), ("av1", "valor_fora_da_faixa"),
     ("hevc", "nao_suportado")],
)
def test_erros_de_codec_em_aparelho_so_h264(codec, codigo):
    servidor = sim.SimuladorCelular("127.0.0.1", 0, 0, sem_hevc=True)
    s = servidor.estado
    snap = s.snapshot(1)
    assert snap["video"]["codecs_suportados"] == ["h264"]
    _validar_no_schema(snap)
    extras, sync = s.aplicar({"tipo": "config_video", "fps": 24, "codec": codec})
    assert _erros(extras) == [codigo] and extras[0]["comando"] == "config_video" and sync
    assert (s.codec, s.fps) == ("h264", 24)  # os outros campos valem


def test_sem_libx265_anuncia_apenas_h264(monkeypatch):
    monkeypatch.setattr(sim, "hevc_disponivel", lambda: False)
    assert sim.SimuladorCelular("127.0.0.1", 0, 0).estado.codecs_suportados == ("h264",)


def test_cena_mostra_o_codec_ativo():
    s = sim.EstadoCelular()
    h264 = sim.renderizar_cena(s.snapshot_render(), 5.0, 640, 360)
    s.codec = "hevc"
    assert not np.array_equal(h264, sim.renderizar_cena(s.snapshot_render(), 5.0, 640, 360))


@precisa_x265
def test_encoder_hevc_gera_config_idr_e_p_decodificaveis():
    estado = sim.EstadoCelular().snapshot_render()
    cod = sim.CodificadorVideo(640, 480, 30, 2000, "hevc")
    saida = []
    for i in range(6):
        cena = sim.renderizar_cena(estado, 100.0 + i / 30, 640, 480)
        saida += cod.codificar(cena, forcar_idr=i in (0, 3))
    c, i_, p_ = TipoFrame.CONFIG, TipoFrame.IDR, TipoFrame.P
    assert [t for t, _ in saida] == [c, i_, p_, p_, c, i_, p_, p_]
    tipos_config = [sim._tipo_nal(n, "hevc") for n in sim.separar_nals(saida[0][1])]
    assert tipos_config == [32, 33, 34]
    assert all(n.startswith(b"\x00\x00\x00\x01") for _, d in saida for n in sim.separar_nals(d))
    for tipo, dados in saida:
        if tipo != c:
            assert not {32, 33, 34} & {sim._tipo_nal(n, "hevc") for n in sim.separar_nals(dados)}

    decodificador = av.CodecContext.create("hevc", "r")
    imagens, config = [], b""
    for tipo, dados in saida:
        if tipo == c:
            config = dados
            continue
        imagens += decodificador.decode(av.Packet(config + dados))
        config = b""
    imagens += decodificador.decode(None)
    assert [(q.width, q.height) for q in imagens] == [(640, 480)] * 6


@pytest.mark.parametrize("codec", ["h264", pytest.param("hevc", marks=precisa_x265)])
def test_encoder_4k60(codec):
    cod = sim.CodificadorVideo(3840, 2160, 60, 45000, codec)
    saida = cod.codificar(np.zeros((2160, 3840, 3), dtype=np.uint8), forcar_idr=True)
    assert [t for t, _ in saida] == [TipoFrame.CONFIG, TipoFrame.IDR]


def _ler_ate(sock, decodificador, condicao, prazo_s=10.0):
    fim = time.monotonic() + prazo_s
    while time.monotonic() < fim:
        for item in decodificador.alimentar(sock.recv(65536)):
            if condicao(item):
                return item
    raise AssertionError("condição não atendida no prazo")


def _config_hevc(frame):
    return frame.tipo == TipoFrame.CONFIG and sim._tipo_nal(frame.payload, "hevc") == 32


@precisa_x265
@pytest.mark.parametrize("falha", [False, True])
def test_troca_para_hevc_ao_vivo_e_fallback_quando_o_encoder_falha(monkeypatch, falha):
    if falha:
        original = sim.CodificadorVideo.__init__

        def quebrado(self, *args, **kwargs):
            if kwargs.get("codec") == "hevc":
                raise RuntimeError("sem HEVC no hardware")
            original(self, *args, **kwargs)

        monkeypatch.setattr(sim.CodificadorVideo, "__init__", quebrado)
    with sim.SimuladorCelular("127.0.0.1", 0, 0, video=(640, 480, 30, 2000)) as servidor:
        with socket.create_connection(("127.0.0.1", servidor.porta_controle), 5) as controle, \
                socket.create_connection(("127.0.0.1", servidor.porta_video), 5) as video:
            linhas, frames = DecodificadorLinhas(), DecodificadorFrames()
            _ler_ate(video, frames, lambda f: f.tipo == TipoFrame.IDR)
            controle.sendall(codificar_mensagem({"tipo": "config_video", "codec": "hevc"}))
            if falha:
                _ler_ate(controle, linhas, lambda m: m.get("tipo") == "estado_sync"
                         and m["video"]["codecs_suportados"] == ["h264"] and m["video"]["codec"] == "h264")
                _ler_ate(video, frames, lambda f: f.tipo == TipoFrame.IDR)  # o vídeo continua
            else:
                _ler_ate(video, frames, _config_hevc)
