"""Laço de vídeo: ``FrameVideo`` -> decodificador H.264/HEVC ->processador -> webcam virtual + preview.

Roda inteiramente na thread de rede do vídeo (callback do ``ClienteCelCam``), sem
depender de Qt. O mesmo frame processado (rotação, espelho e Fit/Fill) vai para a
webcam virtual e para o preview. O grid **nunca** é desenhado aqui: ele é apenas
um overlay do widget de preview.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Protocol

import numpy as np

from ..rede.metricas import MetricasVideo
from ..rede.protocolo import FrameVideo, TipoFrame, ler_codec_video
from .decodificador import DecodificadorVideo
from .efeitos import EfeitosVisuais
from .gravador import Gravador
from .multicam import ID_PRINCIPAL, MODO_LADO_A_LADO, GerenciadorMulticam
from .placeholder import gerar_frame_pausa
from .processador import ALTURA_PADRAO, LARGURA_PADRAO, ProcessadorFrame, dimensoes_apos_rotacao

log = logging.getLogger(__name__)

# (imagem final RGB HxWx3, largura da imagem após rotação, altura da imagem após rotação)
OuvinteImagem = Callable[[np.ndarray, int, int], None]


class SaidaWebcam(Protocol):
    def enviar(self, imagem: np.ndarray) -> bool: ...


class PipelineVideo:
    def __init__(
        self,
        processador: ProcessadorFrame | None = None,
        webcam: SaidaWebcam | None = None,
        ao_imagem: OuvinteImagem | None = None,
        largura_saida: int = LARGURA_PADRAO,
        altura_saida: int = ALTURA_PADRAO,
        usar_gpu: bool = True,
        efeitos: EfeitosVisuais | None = None,
        ao_fallback_h264: Callable[[str], None] | None = None,
    ) -> None:
        self.processador = processador or ProcessadorFrame()
        self.efeitos = efeitos
        self.webcam = webcam
        self.ao_imagem = ao_imagem
        self.decodificador = DecodificadorVideo(usar_gpu=usar_gpu, ao_fallback_h264=ao_fallback_h264)
        self.metricas = MetricasVideo()
        # Modo privacidade "Volto já": flag thread-safe (UI escreve, thread de rede lê).
        self._pausado = threading.Event()
        self._largura_saida = largura_saida
        self._altura_saida = altura_saida
        self._quadro_pausa = gerar_frame_pausa(largura_saida, altura_saida)
        # Gravador local (opcional; dono é a janela). Recebe o mesmo frame da webcam virtual.
        self.gravador: Gravador | None = None
        # Último frame emitido (para o snapshot). Os frames não são alterados depois de emitidos.
        self.ultimo_quadro: np.ndarray | None = None
        # Multicâmera (opcional; dono é a janela). Este pipeline é a fonte ``id_fonte`` e a saída de todas.
        self.multicam: GerenciadorMulticam | None = None
        self.id_fonte = ID_PRINCIPAL
        # As outras câmeras publicam das threads delas; efeitos têm estado temporal e não são reentrantes.
        self._trava_saida = threading.Lock()

    @property
    def aceleracao_hw(self) -> str | None:
        return self.decodificador.aceleracao_hw

    @property
    def codec_ativo(self) -> str:
        return self.decodificador.codec_ativo

    @property
    def fps_real(self) -> float:
        return self.metricas.fps_real

    @property
    def bitrate_real_kbps(self) -> float:
        return self.metricas.bitrate_real_kbps

    @property
    def quadros_descartados(self) -> int:
        return self.metricas.quadros_descartados

    @property
    def pausado(self) -> bool:
        return self._pausado.is_set()

    def definir_pausado(self, ativo: bool) -> None:
        """Liga/desliga o modo privacidade. Ao pausar, mostra o frame de pausa mesmo sem frames novos."""
        # Se o celular parar de enviar, a webcam repete o frame de pausa em vez de "sem sinal".
        definir_ocioso = getattr(self.webcam, "definir_quadro_ocioso", None)
        if definir_ocioso is not None:
            definir_ocioso(self._quadro_pausa if ativo else None)
        if ativo:
            self._pausado.set()
            self._emitir(self._quadro_pausa, self._largura_saida, self._altura_saida)
        else:
            self._pausado.clear()

    def _emitir(self, imagem: np.ndarray, larg: int, alt: int) -> None:
        self.ultimo_quadro = imagem
        if self.gravador is not None:
            self.gravador.adicionar(imagem)
        if self.webcam is not None:
            self.webcam.enviar(imagem)
        if self.ao_imagem is not None:
            self.ao_imagem(imagem, larg, alt)

    def publicar_quadro(self, id_fonte: str, imagem: np.ndarray, larg_img: int, alt_img: int) -> None:
        """Recebe o frame já processado de uma câmera: composição, efeitos e saídas.

        Não faz nada se ``id_fonte`` não está no ar. A pausa vale para qualquer câmera.
        """
        multicam = self.multicam  # a UI pode soltar a referência ao encerrar a conexão
        if multicam is not None and not multicam.guardar(id_fonte, imagem):
            return  # fora do ar: só guarda, sem esperar os efeitos da câmera no ar
        with self._trava_saida:
            if multicam is not None:
                composta = multicam.compor(id_fonte, imagem)
                if composta is None:
                    return
                # No PiP o fundo mantém a geometria da câmera no ar; lado a lado ocupa a saída toda.
                if composta is not imagem and multicam.config.modo == MODO_LADO_A_LADO:
                    larg_img, alt_img = self._largura_saida, self._altura_saida
                imagem = composta
            if self.efeitos is not None and not self._pausado.is_set():
                imagem = self.efeitos.processar(imagem)
            # Os efeitos demoram: a pausa pode ter sido ligada enquanto rodavam.
            if self._pausado.is_set():
                imagem, larg_img, alt_img = self._quadro_pausa, self._largura_saida, self._altura_saida
            self._emitir(imagem, larg_img, alt_img)

    def aplicar_estado(self, estado_sync: dict) -> None:
        self.processador.aplicar_estado(estado_sync)
        self.decodificador.definir_codec(ler_codec_video(estado_sync)[0])

    def reiniciar(self) -> None:
        """Nova conexão de vídeo: aguarda novo IDR e zera medições."""
        self.decodificador.reiniciar()
        self.metricas.reiniciar()
        if self.efeitos is not None:
            self.efeitos.reiniciar()

    def processar(self, frame: FrameVideo) -> None:
        """Trata um frame do protocolo. Nunca levanta exceção (a rede não pode cair por isso)."""
        imagens = 0
        try:
            self.metricas.registrar_bytes(len(frame.payload))
            # O decodificador roda sempre (mantém a referência do codec); só a saída é trocada na pausa.
            for dec in self.decodificador.decodificar(frame):
                imagens += 1
                if self._pausado.is_set():
                    if self.multicam is None or self.multicam.conduz(self.id_fonte):
                        self._emitir(self._quadro_pausa, self._largura_saida, self._altura_saida)
                else:
                    imagem = self.processador.processar(dec.imagem, dec.rotacao_graus)
                    h, w = dec.imagem.shape[:2]
                    larg_img, alt_img = dimensoes_apos_rotacao(w, h, dec.rotacao_graus)
                    self.publicar_quadro(self.id_fonte, imagem, larg_img, alt_img)
                self.metricas.registrar_imagem()
        except Exception:  # noqa: BLE001
            log.exception("Falha ao processar frame de vídeo")
        if not imagens and frame.tipo != TipoFrame.CONFIG:
            self.metricas.registrar_descarte()
        self.metricas.medir()
