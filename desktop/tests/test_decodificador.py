"""Testes do decodificador H.264 com um stream real gerado pelo libx264 (PyAV)."""

from fractions import Fraction

import av
import numpy as np
import pytest

import simulador_celular as sim
from celcam.rede.protocolo import FrameVideo, TipoFrame
from celcam.video import decodificador
from celcam.video.decodificador import DecodificadorH264
from celcam.video.pipeline import PipelineVideo


def _gerar_stream(largura=320, altura=240, quadros=6):
    """Gera (idr, [p...]) em Annex-B, Baseline, sem B-frames, como o encoder do celular."""
    ctx = av.CodecContext.create("libx264", "w")
    ctx.width, ctx.height = largura, altura
    ctx.pix_fmt = "yuv420p"
    ctx.framerate = 30
    ctx.time_base = Fraction(1, 30)
    ctx.options = {
        "profile": "baseline",
        "preset": "ultrafast",
        "tune": "zerolatency",
        "g": "30",
        "bf": "0",
    }
    pacotes = []
    for i in range(quadros):
        img = np.full((altura, largura, 3), (30 + i * 5, 120, 200), dtype=np.uint8)
        quadro = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
        quadro.pts = i
        pacotes += [bytes(p) for p in ctx.encode(quadro)]
    pacotes += [bytes(p) for p in ctx.encode(None)]
    assert pacotes and pacotes[0].startswith(b"\x00\x00\x00\x01") or pacotes[0].startswith(b"\x00\x00\x01")
    return pacotes[0], pacotes[1:]


@pytest.fixture(scope="module")
def stream():
    return _gerar_stream()


def test_decodifica_idr_e_p_em_rgb(stream):
    idr, ps = stream
    dec = DecodificadorH264()
    saidas = dec.decodificar(FrameVideo(TipoFrame.IDR, 1000, 90, idr))
    assert len(saidas) == 1
    img = saidas[0].imagem
    assert img.shape == (240, 320, 3) and img.dtype == np.uint8
    assert saidas[0].rotacao_graus == 90 and saidas[0].timestamp_us == 1000
    # cor aproximada do primeiro quadro (30,120,200) após ida e volta YUV/H.264
    media = img.reshape(-1, 3).mean(axis=0)
    assert np.allclose(media, (30, 120, 200), atol=12)

    total = 1
    for i, p in enumerate(ps):
        total += len(dec.decodificar(FrameVideo(TipoFrame.P, 2000 + i, 90, p)))
    assert total == 6
    assert dec.erros == 0


def test_p_antes_do_primeiro_idr_e_descartado(stream):
    _, ps = stream
    dec = DecodificadorH264()
    assert dec.decodificar(FrameVideo(TipoFrame.P, 1, 0, ps[0])) == []
    assert dec.frames_decodificados == 0


def test_dados_corrompidos_nao_levantam_excecao(stream):
    idr, ps = stream
    dec = DecodificadorH264()
    dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, idr))
    dec.decodificar(FrameVideo(TipoFrame.P, 2, 0, b"\x00\x00\x00\x01\x41" + b"\xff" * 20))
    # um novo IDR recupera o fluxo
    saidas = dec.decodificar(FrameVideo(TipoFrame.IDR, 3, 0, idr))
    assert len(saidas) == 1


def test_mudanca_de_resolucao_recria_decodificador():
    idr_a, _ = _gerar_stream(320, 240, 2)
    idr_b, _ = _gerar_stream(640, 360, 2)
    dec = DecodificadorH264()
    a = dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, idr_a))
    b = dec.decodificar(FrameVideo(TipoFrame.IDR, 2, 0, idr_b))
    assert a[0].imagem.shape[:2] == (240, 320)
    assert b[0].imagem.shape[:2] == (360, 640)


def test_reiniciar_exige_novo_idr(stream):
    idr, ps = stream
    dec = DecodificadorH264()
    dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, idr))
    dec.reiniciar()
    assert dec.decodificar(FrameVideo(TipoFrame.P, 2, 0, ps[0])) == []


@pytest.mark.parametrize(
    "plataforma, esperado",
    [
        ("win32", ("d3d11va", "dxva2", "cuda")),
        ("linux", ("vaapi", "cuda", "vdpau")),
        ("darwin", ("videotoolbox",)),
        ("outra", ()),
    ],
)
def test_candidatos_de_gpu_por_plataforma(plataforma, esperado):
    assert decodificador.dispositivos_hw_candidatos(plataforma) == esperado


class _ContextoGpuQuebrado:
    def decode(self, _pacote):
        raise av.error.FFmpegError(1, "falha simulada")


class _ContextoQuebrado(_ContextoGpuQuebrado):
    """Contexto de CPU cuja decodificação sempre falha."""

    def __init__(self, _real):
        self.flags = 0


def _simular_gpu(monkeypatch):
    chamadas = []

    def criar(candidatos, codec):
        chamadas.append(codec)
        return _ContextoGpuQuebrado(), "d3d11va"

    monkeypatch.setattr(decodificador, "_criar_contexto_hw", criar)
    return chamadas


def test_sem_gpu_forca_cpu(stream, monkeypatch):
    chamadas = _simular_gpu(monkeypatch)
    dec = DecodificadorH264(usar_gpu=False)
    assert len(dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, stream[0]))) == 1
    assert dec.aceleracao_hw is None and chamadas == []


def test_erro_na_gpu_cai_para_cpu_e_definir_usar_gpu_reativa(stream, monkeypatch):
    chamadas = _simular_gpu(monkeypatch)
    idr, ps = stream
    dec = DecodificadorH264()
    assert dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, idr)) == []
    assert dec.erros == 1 and dec.aceleracao_hw is None
    assert len(dec.decodificar(FrameVideo(TipoFrame.IDR, 2, 0, idr))) == 1
    assert len(chamadas) == 1  # não tenta a GPU de novo sozinho

    dec.definir_usar_gpu(False)
    assert dec.decodificar(FrameVideo(TipoFrame.P, 3, 0, ps[0])) == []  # aguarda novo IDR
    assert len(dec.decodificar(FrameVideo(TipoFrame.IDR, 4, 0, idr))) == 1
    assert len(chamadas) == 1

    dec.definir_usar_gpu(True)
    dec.decodificar(FrameVideo(TipoFrame.P, 5, 0, ps[0]))
    assert len(chamadas) == 2 and dec.aceleracao_hw == "d3d11va"


def test_pipeline_repassa_usar_gpu(monkeypatch):
    chamadas = _simular_gpu(monkeypatch)
    pipe = PipelineVideo(usar_gpu=False)
    pipe.decodificador.decodificar(FrameVideo(TipoFrame.CONFIG, 0, 0, b"\x00\x00\x00\x01\x67"))
    assert pipe.aceleracao_hw is None and chamadas == []


# ---------------------------------------------------------------------- HEVC

CONFIG_H264 = b"\x00\x00\x00\x01\x67\x42\x00\x00\x00\x01\x68\xce"
CONFIG_HEVC = b"\x00\x00\x00\x01\x40\x01\x00\x00\x00\x01\x42\x01\x00\x00\x00\x01\x44\x01"
IDR_LIXO_HEVC = b"\x00\x00\x00\x01\x26\x01" + b"\xff" * 40


@pytest.fixture(scope="module")
def stream_hevc():
    """``(config, idr, [p...])`` do mesmo encoder libx265 do simulador."""
    if not sim.hevc_disponivel():
        pytest.skip("libx265 ausente no PyAV")
    cod = sim.CodificadorVideo(320, 240, 30, 2000, codec="hevc")
    frames = []
    for i in range(6):
        img = np.full((240, 320, 3), (30 + i * 5, 120, 200), dtype=np.uint8)
        frames += cod.codificar(img, i == 0)
    assert [t for t, _ in frames[:2]] == [TipoFrame.CONFIG, TipoFrame.IDR]
    return frames[0][1], frames[1][1], [d for t, d in frames[2:] if t == TipoFrame.P]


def test_detectar_codec_config():
    assert decodificador.detectar_codec_config(CONFIG_H264) == "h264"
    assert decodificador.detectar_codec_config(CONFIG_HEVC) == "hevc"
    assert decodificador.detectar_codec_config(b"") is None
    assert decodificador.detectar_codec_config(b"\x00\x00\x01\x06\x05") is None


def test_contem_sps_por_codec():
    assert decodificador._contem_sps(CONFIG_H264)
    assert decodificador._contem_sps(CONFIG_HEVC, "hevc")
    assert not decodificador._contem_sps(b"\x00\x00\x00\x01\x68\xce")
    assert not decodificador._contem_sps(b"\x00\x00\x00\x01\x40\x01", "hevc")


def test_decodifica_hevc_e_ignora_estado_sync_atrasado(stream_hevc):
    config, idr, ps = stream_hevc
    dec = DecodificadorH264(usar_gpu=False)
    dec.decodificar(FrameVideo(TipoFrame.CONFIG, 0, 0, config))
    dec.definir_codec("h264")  # sync antigo chegando depois do CONFIG
    total = len(dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, idr)))
    for p in ps:
        total += len(dec.decodificar(FrameVideo(TipoFrame.P, 2, 0, p)))
    assert total == 1 + len(ps) and dec.erros == 0 and dec.codec_ativo == "hevc"


def test_troca_de_hevc_para_h264_pelo_config(stream, stream_hevc):
    config, idr, _ = stream_hevc
    dec = DecodificadorH264(usar_gpu=False)
    dec.definir_codec("hevc")
    assert dec.codec_ativo == "hevc"
    dec.decodificar(FrameVideo(TipoFrame.CONFIG, 0, 0, config))
    assert len(dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, idr))) == 1
    dec.decodificar(FrameVideo(TipoFrame.CONFIG, 2, 0, CONFIG_H264))
    assert dec.codec_ativo == "h264"
    # o CONFIG falso só troca o codec; o IDR real traz seus próprios SPS/PPS
    assert len(dec.decodificar(FrameVideo(TipoFrame.IDR, 3, 0, stream[0]))) == 1


def test_falha_de_gpu_no_hevc_nao_vale_para_o_h264(monkeypatch):
    chamadas = _simular_gpu(monkeypatch)
    avisos = []
    dec = DecodificadorH264(ao_fallback_h264=avisos.append)
    dec.decodificar(FrameVideo(TipoFrame.CONFIG, 0, 0, CONFIG_HEVC))
    dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, IDR_LIXO_HEVC))
    assert dec.aceleracao_hw is None and avisos == []  # GPU falhou: tenta a CPU antes
    dec.decodificar(FrameVideo(TipoFrame.CONFIG, 2, 0, CONFIG_H264))
    assert chamadas == ["hevc", "h264"] and dec.aceleracao_hw == "d3d11va"


def test_fallback_h264_uma_vez_por_tentativa_apos_erros_hevc_em_cpu(monkeypatch):
    criar = av.CodecContext.create
    monkeypatch.setattr(decodificador.av.CodecContext, "create", lambda *a, **k: _ContextoQuebrado(criar(*a, **k)))
    avisos = []
    dec = DecodificadorH264(usar_gpu=False, ao_fallback_h264=avisos.append)

    def falhar(vezes):
        for i in range(vezes):
            dec.decodificar(FrameVideo(TipoFrame.CONFIG, i, 0, CONFIG_HEVC))
            dec.decodificar(FrameVideo(TipoFrame.IDR, i, 0, IDR_LIXO_HEVC))

    falhar(2)
    assert avisos == []
    falhar(5)
    assert len(avisos) == 1
    dec.reiniciar()  # nova conexão: nova tentativa
    falhar(3)
    assert len(avisos) == 2


def test_hevc_ausente_no_ffmpeg_pede_fallback_sem_excecao(monkeypatch):
    def sem_codec(*_a, **_k):
        raise ValueError("codec desconhecido")

    monkeypatch.setattr(decodificador.av.CodecContext, "create", sem_codec)
    avisos = []
    dec = DecodificadorH264(usar_gpu=False, ao_fallback_h264=avisos.append)
    dec.decodificar(FrameVideo(TipoFrame.CONFIG, 0, 0, CONFIG_HEVC))
    assert dec.decodificar(FrameVideo(TipoFrame.IDR, 1, 0, IDR_LIXO_HEVC)) == []
    assert avisos == ["codec desconhecido"]


def test_pipeline_sincroniza_codec_e_repassa_fallback():
    avisos = []
    pipe = PipelineVideo(usar_gpu=False, ao_fallback_h264=avisos.append)
    assert pipe.codec_ativo == "h264"
    pipe.aplicar_estado({"video": {"codec": "hevc", "codecs_suportados": ["h264", "hevc"]}})
    assert pipe.codec_ativo == "hevc" and pipe.decodificador.ao_fallback_h264 == avisos.append
