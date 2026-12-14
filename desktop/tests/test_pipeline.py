"""Pipeline de vídeo: H.264 -> processador -> webcam virtual + preview (sem Qt)."""

from test_ui import WebcamFalsa, _gerar_stream_h264  # noqa: E402  (reuso do gerador de stream real)

from celcam.rede.protocolo import FrameVideo, TipoFrame
from celcam.video.pipeline import PipelineVideo
from celcam.video.processador import ProcessadorFrame


class WebcamQueFalha(WebcamFalsa):
    def enviar(self, imagem):
        raise RuntimeError("driver sumiu")


def test_pipeline_entrega_mesmo_frame_a_webcam_e_ao_preview_com_dimensoes_rotacionadas():
    pacotes = _gerar_stream_h264(320, 180, 6)
    webcam, previews = WebcamFalsa(), []
    pipe = PipelineVideo(ProcessadorFrame(640, 360), webcam, lambda img, w, h: previews.append((img.copy(), w, h)))
    pipe.processar(FrameVideo(TipoFrame.P, 0, 90, pacotes[1]))  # P antes do IDR: descartado
    assert not previews
    pipe.processar(FrameVideo(TipoFrame.IDR, 1, 90, pacotes[0]))
    for i, pk in enumerate(pacotes[1:], start=2):
        pipe.processar(FrameVideo(TipoFrame.P, i, 90, pk))
    assert len(previews) == len(webcam.quadros) == 6
    img, larg_img, alt_img = previews[0]
    assert img.shape == (360, 640, 3)
    assert (larg_img, alt_img) == (180, 320)  # 320x180 girado 90 graus
    assert (img == webcam.quadros[0]).all()


def test_pipeline_nunca_propaga_excecao_da_webcam():
    pacotes = _gerar_stream_h264(320, 180, 2)
    pipe = PipelineVideo(ProcessadorFrame(640, 360), WebcamQueFalha())
    pipe.processar(FrameVideo(TipoFrame.IDR, 1, 0, pacotes[0]))  # não levanta
