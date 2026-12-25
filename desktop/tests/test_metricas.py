"""Métricas do stream, diagnóstico de rede e preferência do HUD."""

from celcam.perfil import RepositorioPerfis
from celcam.rede.metricas import DiagnosticoRede, MetricasVideo, classificar_rede, linhas_hud, rotulo_decoder
from celcam.rede.protocolo import FrameVideo, TipoFrame
from celcam.video.pipeline import PipelineVideo


def test_janela_mede_fps_e_bitrate():
    agora = [0.0]
    m = MetricasVideo(lambda: agora[0])
    for _ in range(30):
        m.registrar_bytes(12_500)
        m.registrar_imagem()
    agora[0] = 0.5
    m.medir()
    assert m.fps_real == 0.0  # janela ainda incompleta
    agora[0] = 1.0
    m.medir()
    assert m.fps_real == 30.0
    assert m.bitrate_real_kbps == 3000.0


def test_descartes_ignoram_config_e_reiniciam():
    pipe = PipelineVideo()
    pipe.processar(FrameVideo(TipoFrame.CONFIG, 0, 0, b"\x00\x00\x00\x01\x67"))
    assert pipe.quadros_descartados == 0
    pipe.processar(FrameVideo(TipoFrame.P, 1, 0, b"\x00\x00\x00\x01\x41"))  # P antes do IDR
    assert pipe.quadros_descartados == 1
    pipe.reiniciar()
    assert pipe.quadros_descartados == 0


def test_classificacao_da_rede():
    assert classificar_rede(20, 30, 30) == "boa"
    assert classificar_rede(100, 30, 30) == "regular"
    assert classificar_rede(20, 23, 30) == "regular"
    assert classificar_rede(300, 30, 30) == "ruim"
    assert classificar_rede(20, 10, 30) == "ruim"


def test_diagnostico_sai_uma_unica_vez():
    d = DiagnosticoRede()
    assert d.amostrar(None, 30, 30) is None
    assert d.amostrar(20, 30, 30) is None
    assert d.amostrar(20, 30, 30) is None
    assert d.amostrar(20, 30, 30).startswith("Rede boa")
    assert d.amostrar(20, 30, 30) is None
    d.reiniciar()
    assert d.amostrar(20, 30, 30) is None


def test_linhas_do_hud():
    texto = " | ".join(linhas_hud(29.97, 8000, 42, 3))
    assert "30.0" in texto and "8000 kbps" in texto and "42 ms" in texto and texto.endswith("3")
    assert "—" in linhas_hud(None, None, None, 0)[0]


def test_hud_com_decoder():
    assert len(linhas_hud(30, 8000, 42, 0)) == 4
    assert linhas_hud(30, 8000, 42, 0, decoder="GPU (d3d11va)")[-1] == "Decoder     GPU (d3d11va)"
    assert linhas_hud(None, None, None, 0, "CPU")[-1] == "Decoder     CPU"


def test_rotulo_do_decoder_mostra_codec_e_aceleracao():
    assert rotulo_decoder("hevc", "d3d11va") == "HEVC (d3d11va)"
    assert rotulo_decoder("h264", None) == "H.264 (CPU)"
    assert linhas_hud(30, 8000, 42, 0, rotulo_decoder("hevc", None))[-1] == "Decoder     HEVC (CPU)"


def test_preferencia_mostrar_hud(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert repo.mostrar_hud() is False
    assert repo.definir_mostrar_hud(True)
    assert RepositorioPerfis(tmp_path).mostrar_hud() is True


def test_diagnostico_e_hud_em_ingles_com_restauracao():
    from celcam import i18n

    i18n.definir_idioma("en")
    try:
        d = DiagnosticoRede()
        assert d.amostrar(20.0, 30.0, 30.0) is None
        assert d.amostrar(20.0, 30.0, 30.0) is None
        assert d.amostrar(20.0, 30.0, 30.0) == "Network good: latency 20 ms, 30 of 30 FPS."
        ruim = DiagnosticoRede()
        for _ in range(2):
            ruim.amostrar(400.0, 5.0, 30.0)
        assert ruim.amostrar(400.0, 5.0, 30.0).startswith("Network poor: latency 400 ms")
        linhas = linhas_hud(30.0, 4000.0, 20.0, 2, "HEVC (CPU)")
        assert linhas[0] == f"{'FPS':<12}{30.0:6.1f}"
        assert linhas[1].startswith("Bitrate") and linhas[1].endswith("kbps")
        assert linhas[2].startswith("Latency")
        assert linhas[3].startswith("Dropped")
        assert linhas[4] == "Decoder     HEVC (CPU)"
    finally:
        i18n.definir_idioma("pt_BR")
    assert linhas_hud(None, None, None, 0)[0] == f"{'FPS':<12}{'—':>6}"
