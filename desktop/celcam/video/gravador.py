"""Gravação local em MP4 (H.264) e snapshot (PNG/JPG), sem depender de Qt.

Os frames são os mesmos enviados à webcam virtual (o grid é só overlay do preview e
nunca chega aqui). A codificação roda numa thread própria, alimentada por uma fila.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Callable

import av
import numpy as np

log = logging.getLogger(__name__)

_BASE_TEMPO = Fraction(1, 1000)  # PTS em milissegundos de tempo real
_TAMANHO_FILA = 60
_FIM = None


def pasta_videos() -> Path:
    return Path.home() / "Videos" / "CelCamPro"


def pasta_fotos() -> Path:
    return Path.home() / "Pictures" / "CelCamPro"


def reservar_caminho(pasta: Path, extensao: str, agora: datetime | None = None) -> Path:
    """Cria (vazio) um arquivo ``CelCamPro_AAAAMMDD_HHMMSS.ext`` sem sobrescrever nenhum existente."""
    pasta.mkdir(parents=True, exist_ok=True)
    base = f"CelCamPro_{(agora or datetime.now()):%Y%m%d_%H%M%S}"
    n = 1
    while True:
        sufixo = "" if n == 1 else f"_{n}"
        caminho = pasta / f"{base}{sufixo}.{extensao}"
        try:
            caminho.open("xb").close()
            return caminho
        except FileExistsError:
            n += 1


def _dimensoes_pares(imagem: np.ndarray) -> np.ndarray:
    """yuv420p exige largura e altura pares: corta a sobra (ou duplica a borda se só há 1 px)."""
    h, w = imagem.shape[:2]
    if h < 2 or w < 2:
        imagem = np.pad(imagem, ((0, max(0, 2 - h)), (0, max(0, 2 - w)), (0, 0)), mode="edge")
        h, w = imagem.shape[:2]
    return np.ascontiguousarray(imagem[: h & ~1, : w & ~1])


def _encaixar(imagem: np.ndarray, largura: int, altura: int) -> np.ndarray:
    """Leva ``imagem`` ao tamanho do arquivo sem distorcer (preenche o resto com preto)."""
    h, w = imagem.shape[:2]
    if (w, h) == (largura, altura):
        return imagem
    escala = min(largura / w, altura / h)
    nw = max(2, min(largura, round(w * escala)))
    nh = max(2, min(altura, round(h * escala)))
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem), format="rgb24")
    redim = quadro.reformat(width=nw, height=nh, format="rgb24").to_ndarray()
    saida = np.zeros((altura, largura, 3), dtype=np.uint8)
    x0, y0 = (largura - nw) // 2, (altura - nh) // 2
    saida[y0 : y0 + nh, x0 : x0 + nw] = redim
    return saida


def salvar_snapshot(imagem: np.ndarray, pasta: Path | None = None, formato: str = "png") -> Path:
    """Salva um frame RGB (HxWx3 uint8) como PNG ou JPG e devolve o caminho."""
    if formato not in ("png", "jpg"):
        raise ValueError(f"formato não suportado: {formato}")
    quadro = av.VideoFrame.from_ndarray(np.ascontiguousarray(imagem), format="rgb24")
    codec = av.CodecContext.create("png" if formato == "png" else "mjpeg", "w")
    codec.width, codec.height = quadro.width, quadro.height
    codec.pix_fmt = "rgb24" if formato == "png" else "yuvj420p"
    codec.time_base = Fraction(1, 1)
    if formato == "jpg":
        quadro = quadro.reformat(format="yuvj420p")
    dados = b"".join(bytes(p) for p in [*codec.encode(quadro), *codec.encode(None)])
    caminho = reservar_caminho(pasta or pasta_fotos(), formato)
    try:
        caminho.write_bytes(dados)
    except OSError:
        caminho.unlink(missing_ok=True)
        raise
    return caminho


class Gravador:
    """Grava frames RGB em MP4. ``adicionar`` é thread-safe e nunca bloqueia nem levanta."""

    def __init__(self, pasta: Path | None = None, relogio: Callable[[], float] = time.monotonic) -> None:
        self.pasta = pasta or pasta_videos()
        self._relogio = relogio
        self._trava = threading.Lock()
        self._fila: queue.Queue | None = None
        self._thread: threading.Thread | None = None
        self._inicio = 0.0
        self.caminho: Path | None = None
        self.erro: str = ""
        self.descartados = 0

    @property
    def gravando(self) -> bool:
        return self._fila is not None

    @property
    def tempo_decorrido(self) -> float:
        return self._relogio() - self._inicio if self.gravando else 0.0

    def iniciar(self) -> Path:
        """Começa uma gravação. Levanta ``OSError`` se a pasta não puder ser usada."""
        with self._trava:
            if self._fila is not None:
                return self.caminho
            self.caminho = reservar_caminho(self.pasta, "mp4")
            self.erro = ""
            self.descartados = 0
            self._inicio = self._relogio()
            fila: queue.Queue = queue.Queue(_TAMANHO_FILA)
            self._thread = threading.Thread(
                target=self._codificar, args=(fila, self.caminho), name="celcam-gravador", daemon=True
            )
            self._thread.start()
            self._fila = fila
            return self.caminho

    def adicionar(self, imagem: np.ndarray) -> None:
        with self._trava:
            if self._fila is None:
                return
            if self._fila.full():  # codificador atrasado: descarta em vez de segurar a rede
                self.descartados += 1
                return
            ms = int((self._relogio() - self._inicio) * 1000)
            self._fila.put_nowait((np.array(imagem, copy=True), ms))

    def parar(self) -> Path | None:
        """Esvazia a fila, fecha o container e devolve o arquivo (``None`` se nada foi gravado)."""
        with self._trava:
            fila, thread = self._fila, self._thread
            if fila is None:
                return None
            self._fila = self._thread = None
            fim_ms = int((self._relogio() - self._inicio) * 1000)
        fila.put((_FIM, fim_ms))  # a thread sempre consome até aqui, mesmo após erro
        thread.join()
        return self.caminho if self.caminho is not None and self.caminho.exists() else None

    # ------------------------------------------------------- thread do codificador
    def _codificar(self, fila: queue.Queue, caminho: Path) -> None:
        container = None
        fluxo = None
        ultimo: np.ndarray | None = None
        ultimo_pts = -1
        falhou = False
        escritos = 0

        def _escrever(imagem: np.ndarray, ms: int) -> None:
            nonlocal ultimo_pts, escritos
            ultimo_pts = max(ms, ultimo_pts + 1)  # PTS estritamente crescente
            quadro = av.VideoFrame.from_ndarray(imagem, format="rgb24").reformat(format="yuv420p")
            quadro.pts = ultimo_pts
            quadro.time_base = _BASE_TEMPO
            container.mux(fluxo.encode(quadro))
            escritos += 1

        while True:
            imagem, ms = fila.get()
            if imagem is _FIM:
                break
            if falhou:
                continue
            try:
                imagem = _dimensoes_pares(imagem)
                if container is None:
                    container = av.open(str(caminho), "w", format="mp4")
                    fluxo = container.add_stream("libx264", rate=30)
                    fluxo.codec_context.height, fluxo.codec_context.width = imagem.shape[:2]
                    fluxo.codec_context.pix_fmt = "yuv420p"
                    fluxo.codec_context.time_base = _BASE_TEMPO
                    fluxo.codec_context.options = {"preset": "veryfast", "crf": "20", "bf": "0"}
                ultimo = _encaixar(imagem, fluxo.codec_context.width, fluxo.codec_context.height)
                _escrever(ultimo, ms)
            except Exception as e:  # noqa: BLE001 - gravação nunca derruba o app
                log.exception("Falha na gravação")
                self.erro = str(e)
                falhou = True

        try:
            if container is not None:
                # Repete o último frame no instante da parada: uma imagem parada (pausa) mantém a duração.
                if not falhou and ms > ultimo_pts + 100:
                    _escrever(ultimo, ms)
                if not falhou:
                    container.mux(fluxo.encode(None))
        except Exception as e:  # noqa: BLE001
            log.exception("Falha ao finalizar a gravação")
            self.erro = str(e)
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception as e:  # noqa: BLE001
                    log.exception("Falha ao fechar o arquivo da gravação")
                    self.erro = str(e)
            if escritos == 0:
                caminho.unlink(missing_ok=True)
