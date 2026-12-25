"""Testes do codec de framing de vídeo e do NDJSON de controle (lógica pura)."""

import json
import struct
from pathlib import Path

import pytest

from celcam.rede import protocolo as p
from celcam.rede.protocolo import (
    DecodificadorFrames,
    DecodificadorLinhas,
    ErroProtocolo,
    FrameVideo,
    TipoFrame,
    codificar_frame,
    codificar_mensagem,
)

ESQUEMA = Path(__file__).resolve().parents[2] / "protocolo" / "comandos.schema.json"


def test_exemplo_hexadecimal_do_protocolo():
    bruto = bytes.fromhex("00000003" "01" "00000000000F4240" "005A" "658884")
    frames = DecodificadorFrames().alimentar(bruto)
    assert frames == [FrameVideo(TipoFrame.IDR, 1_000_000, 90, bytes.fromhex("658884"))]
    assert codificar_frame(frames[0]) == bruto


def test_cabecalho_tem_15_bytes_big_endian():
    dados = codificar_frame(FrameVideo(TipoFrame.P, 5, 270, b"\x01\x02"))
    assert len(dados) == 15 + 2
    assert struct.unpack(">IBqH", dados[:15]) == (2, 2, 5, 270)


def test_fragmentacao_byte_a_byte_e_varios_frames_em_um_recv():
    originais = [
        FrameVideo(TipoFrame.CONFIG, 0, 0, b"\x00\x00\x00\x01\x67\x42\x00\x00\x00\x01\x68\xce"),
        FrameVideo(TipoFrame.IDR, 33_333, 90, bytes(range(200))),
        FrameVideo(TipoFrame.P, 66_666, 90, b"\xaa" * 1000),
    ]
    fluxo = b"".join(codificar_frame(f) for f in originais)

    byte_a_byte = DecodificadorFrames()
    recebidos = []
    for i in range(len(fluxo)):
        recebidos += byte_a_byte.alimentar(fluxo[i : i + 1])
    assert recebidos == originais
    assert byte_a_byte.bytes_pendentes == 0

    assert DecodificadorFrames().alimentar(fluxo) == originais


def test_frame_incompleto_fica_pendente():
    dec = DecodificadorFrames()
    dados = codificar_frame(FrameVideo(TipoFrame.IDR, 1, 0, b"x" * 50))
    assert dec.alimentar(dados[:30]) == []
    assert dec.bytes_pendentes == 30
    assert len(dec.alimentar(dados[30:])) == 1


@pytest.mark.parametrize(
    "cabecalho",
    [
        struct.pack(">IBqH", 0, 1, 0, 0),  # tamanho zero
        struct.pack(">IBqH", 16 * 1024 * 1024 + 1, 1, 0, 0),  # maior que 16 MiB
        struct.pack(">IBqH", 10, 7, 0, 0),  # tipo desconhecido
        struct.pack(">IBqH", 10, 1, 0, 45),  # rotação inválida
    ],
)
def test_erros_de_protocolo(cabecalho):
    with pytest.raises(ErroProtocolo):
        DecodificadorFrames().alimentar(cabecalho)


def test_codificar_payload_invalido():
    with pytest.raises(ErroProtocolo):
        codificar_frame(FrameVideo(TipoFrame.IDR, 0, 0, b""))


# ------------------------------------------------------------------ NDJSON

def test_ndjson_uma_linha_compacta_e_utf8():
    msg = {"tipo": "config_dim", "ligado": True, "texto": "ação"}
    dados = codificar_mensagem(msg)
    assert dados.endswith(b"\n") and dados.count(b"\n") == 1
    assert b" " not in dados.split(b'"texto"')[0]  # separadores compactos
    assert json.loads(dados) == msg


def test_ndjson_fragmentado_crlf_vazias_e_invalidas():
    dec = DecodificadorLinhas()
    fluxo = (
        b'{"tipo":"pong","t":1}\r\n'
        b"\n"
        b"isto nao e json\n"
        b'{"sem_tipo":1}\n'
        b'[1,2,3]\n'
        b'{"tipo":"erro","codigo":"interno","mensagem":"a\xc3\xa7\xc3\xa3o"}\n'
    )
    recebidas = []
    for i in range(0, len(fluxo), 7):
        recebidas += dec.alimentar(fluxo[i : i + 7])
    assert [m["tipo"] for m in recebidas] == ["pong", "erro"]
    assert recebidas[1]["mensagem"] == "ação"


def test_ndjson_linha_incompleta_aguarda_quebra():
    dec = DecodificadorLinhas()
    assert dec.alimentar(b'{"tipo":"po') == []
    assert dec.alimentar(b'ng"}') == []
    assert dec.alimentar(b"\n") == [{"tipo": "pong"}]


# ------------------------------------------------------------------ comandos

def test_comandos_parciais_so_enviam_campos_presentes():
    assert p.cmd_config_flash(nivel=3) == {"tipo": "config_flash", "nivel": 3}
    assert p.cmd_config_flash(ligado=False) == {"tipo": "config_flash", "ligado": False}
    assert p.cmd_alternar_grid() == {"tipo": "alternar_grid"}
    assert p.cmd_foco_travar() == {"tipo": "foco_travar", "travar": True}


def test_config_video_exige_largura_e_altura_juntas():
    with pytest.raises(ValueError):
        p.cmd_config_video(largura=1280)
    assert p.cmd_config_video(fps=60) == {"tipo": "config_video", "fps": 60}


def test_foco_ponto_limita_a_faixa_0_1():
    assert p.cmd_foco_ponto(-0.2, 1.7) == {"tipo": "foco_ponto", "x": 0.0, "y": 1.0}


def test_alternar_espelho_valida_eixo():
    with pytest.raises(ValueError):
        p.cmd_alternar_espelho("diagonal")


def test_todos_os_comandos_validam_contra_o_schema():
    jsonschema = pytest.importorskip("jsonschema")
    esquema = json.loads(ESQUEMA.read_text(encoding="utf-8"))
    comandos = [
        p.cmd_trocar_camera("tras_ultra_wide"),
        p.cmd_inverter_camera(),
        p.cmd_config_flash(True, 3),
        p.cmd_config_ring_light(True, 90, 50, "quente"),
        p.cmd_config_video(1280, 720, 60, 10000),
        p.cmd_config_orientacao("paisagem", "fill"),
        p.cmd_alternar_espelho("horizontal"),
        p.cmd_alternar_grid("mira_tercos"),
        p.cmd_alternar_grid(),
        p.cmd_config_dim(True, 30),
        p.cmd_foco_ponto(0.5, 0.35),
        p.cmd_foco_auto(),
        p.cmd_foco_travar(True),
        p.cmd_config_bitrate(3500),
        p.cmd_config_exposicao(3),
        p.cmd_config_exposicao(0),
        p.cmd_config_zoom(2.5),
        p.cmd_config_zoom(1.0),
        p.cmd_config_protecao_termica(False),
        p.cmd_ping(1700000000123),
        p.cmd_config_processamento("eis", "alta", True),
        p.cmd_config_processamento(hdr=False),
        p.cmd_config_foco_manual(4.0),
        p.cmd_config_foco_manual(0.0),
    ]
    for cmd in comandos:
        jsonschema.validate(cmd, esquema)


# ----------------------------------------------------------------- codec

def test_cmd_config_video_com_codec_e_bitrates_4k60():
    assert p.BITRATES_VIDEO_KBPS == (2000, 5000, 10000, 18000, 30000, 45000)
    assert p.cmd_config_video(codec="hevc") == {"tipo": "config_video", "codec": "hevc"}
    assert "codec" not in p.cmd_config_video(fps=30)
    with pytest.raises(ValueError):
        p.cmd_config_video(codec="av1")


def test_ler_codec_video_tolera_ausencia_e_lixo():
    so_h264 = ("h264", ("h264",))
    for estado in (None, {}, {"video": None}, {"video": "x"}, {"video": {}},
                   {"video": {"codec": "hevc"}},  # sem a lista, HEVC não é anunciado
                   {"video": {"codec": 3, "codecs_suportados": "hevc"}}):
        assert p.ler_codec_video(estado) == so_h264, estado
    video = {"codec": "hevc", "codecs_suportados": ["hevc", "h264", "av1"]}
    assert p.ler_codec_video({"video": video}) == ("hevc", ("h264", "hevc"))
    assert p.ler_codec_video({"video": {**video, "codec": "av1"}}) == ("h264", ("h264", "hevc"))


def test_schema_config_video_e_estado_sync_com_e_sem_codec():
    jsonschema = pytest.importorskip("jsonschema")
    esquema = json.loads(ESQUEMA.read_text(encoding="utf-8"))

    def valido(msg):
        return jsonschema.Draft202012Validator(esquema).is_valid(msg)

    for kbps in p.BITRATES_VIDEO_KBPS:
        assert valido(p.cmd_config_video(3840, 2160, 60, kbps))
        assert valido(p.cmd_config_video(3840, 2160, 60, kbps, "hevc"))
    base = {"tipo": "config_video"}
    for ruim in ({"codec": "av1"}, {"codec": 1}, {"codec": None}, {"bitrate_kbps": 60000}):
        assert not valido({**base, **ruim}), ruim

    # os blocos de `video` são conferidos direto no subesquema de estado_sync
    video = esquema["$defs"]["estado_sync"]["properties"]["video"]
    validador = jsonschema.Draft202012Validator({**video, "$defs": esquema["$defs"]})
    antigo = {"largura": 1920, "altura": 1080, "fps": 30, "bitrate_kbps": 5000}
    assert validador.is_valid(antigo)  # servidor sem codec
    assert validador.is_valid({**antigo, "codec": "hevc", "codecs_suportados": ["h264", "hevc"]})
    for ruim in ({"codec": "av1"}, {"codecs_suportados": []}, {"codecs_suportados": ["hevc"]}):
        assert not validador.is_valid({**antigo, **ruim}), ruim


# ----------------------------------------------------------------- exposição

def test_cmd_config_exposicao_serializa_ev_inteiro():
    assert p.cmd_config_exposicao(3) == {"tipo": "config_exposicao", "ev": 3}
    assert p.cmd_config_exposicao(0)["ev"] == 0
    assert b'"ev":-2' in p.codificar_mensagem(p.cmd_config_exposicao(-2))


def test_ler_exposicao_valida_e_com_fallback():
    e = p.ler_exposicao({"exposicao": {"ev": 3, "min_ev": -12, "max_ev": 12, "passo": 0.3333}})
    assert (e.ev, e.min_ev, e.max_ev, e.passo, e.suportada) == (3, -12, 12, 0.3333, True)
    for estado in ({}, None, {"exposicao": None}, {"exposicao": "x"}, {"exposicao": {"min_ev": 5, "max_ev": 2}}):
        e = p.ler_exposicao(estado)
        assert (e.ev, e.min_ev, e.max_ev, e.passo) == (0, 0, 0, 0.0) and not e.suportada
    assert not p.ler_exposicao({"exposicao": {"ev": 0, "min_ev": 0, "max_ev": 0, "passo": 0.5}}).suportada
    assert p.ler_exposicao({"exposicao": {"ev": 99, "min_ev": -2, "max_ev": 2, "passo": 1}}).ev == 2


@pytest.mark.parametrize(
    ("ev", "passo", "texto"),
    [(0, 0.3333, "0.0 EV"), (3, 0.3333, "+1.0 EV"), (-3, 0.3333, "-1.0 EV"), (-6, 0.3333, "-2.0 EV"),
     (1, 0.5, "+0.5 EV"), (1, 0.3333, "+0.3 EV"), (5, 0.0, "0.0 EV")],
)
def test_formatar_ev(ev, passo, texto):
    assert p.formatar_ev(ev, passo) == texto


# ----------------------------------------------------------------- zoom

def test_cmd_config_zoom_serializa_numero_arredondado():
    assert p.cmd_config_zoom(2.5) == {"tipo": "config_zoom", "zoom": 2.5}
    assert p.cmd_config_zoom(1)["zoom"] == 1.0
    assert p.cmd_config_zoom(3.30000004)["zoom"] == 3.3
    assert b'"zoom":1.0' in p.codificar_mensagem(p.cmd_config_zoom(1.0))


def test_ler_zoom_valida_limita_e_cai_para_sem_suporte():
    z = p.ler_zoom({"zoom": {"atual": 2.5, "min": 1.0, "max": 4.0}})
    assert (z.atual, z.min, z.max, z.suportado) == (2.5, 1.0, 4.0, True)
    for estado in ({}, None, {"zoom": None}, {"zoom": "x"}, {"zoom": {"min": 4, "max": 1}},
                   {"zoom": {"atual": 1, "min": "a", "max": 4}}, {"zoom": {"atual": 1, "min": 0, "max": 4}},
                   {"zoom": {"atual": 1, "min": 1, "max": float("inf")}}):
        z = p.ler_zoom(estado)
        assert (z.atual, z.min, z.max) == (1.0, 1.0, 1.0) and not z.suportado
    assert not p.ler_zoom({"zoom": {"atual": 1.0, "min": 1.0, "max": 1.0}}).suportado
    assert p.ler_zoom({"zoom": {"atual": 9, "min": 1, "max": 4}}).atual == 4
    assert p.ler_zoom({"zoom": {"atual": True, "min": 1, "max": 4}}).atual == 1.0


def test_formatar_zoom_uma_casa_com_ponto():
    assert p.formatar_zoom(1.0) == "1.0x"
    assert p.formatar_zoom(2.55) in ("2.5x", "2.6x")
    assert p.formatar_zoom(3.3) == "3.3x"


def test_leitura_alerta_e_protecao_termica_toleram_ausencia():
    assert p.ler_alerta_termico(None) == "normal"
    assert p.ler_alerta_termico({"dispositivo": {"alerta_termico": "critico"}}) == "critico"
    assert p.ler_alerta_termico({"dispositivo": {"alerta_termico": "lava"}}) == "normal"
    assert p.ler_protecao_termica({"dispositivo": {}}) is True  # servidor antigo
    assert p.ler_protecao_termica({"dispositivo": {"protecao_termica": False}}) is False
