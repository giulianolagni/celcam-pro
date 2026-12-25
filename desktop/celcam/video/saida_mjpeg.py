"""Stream HTTP-MJPEG (``multipart/x-mixed-replace``) do último frame processado, para o OBS.

Não abre porta própria: ``api_local`` serve ``GET /stream.mjpeg`` chamando ``atender``
na thread da requisição. O frame é **puxado** por ``obter_quadro`` (sem clientes não há
custo nenhum) e o JPEG é reaproveitado entre clientes.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from typing import Callable

import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage

log = logging.getLogger(__name__)

LIMITE = "frame"
TIPO_CONTEUDO = f"multipart/x-mixed-replace; boundary={LIMITE}"
FPS_PADRAO = 30.0
QUALIDADE_PADRAO = 80
MAX_CLIENTES = 8
_REPETIR_S = 1.0  # sem frame novo, reenvia: é escrevendo que se descobre quem desconectou
_PASSO_ENVIO_S = 0.2
_CLIENTE_TRAVADO_S = 10.0  # sem aceitar nenhum byte por este tempo, o cliente é descartado

ObterQuadro = Callable[[], "np.ndarray | None"]


def codificar_jpeg(imagem: np.ndarray, qualidade: int = QUALIDADE_PADRAO) -> bytes:
    """Frame RGB (HxWx3 uint8) em JPEG."""
    arr = np.ascontiguousarray(imagem)
    altura, largura = arr.shape[:2]
    quadro = QImage(arr.data, largura, altura, 3 * largura, QImage.Format.Format_RGB888)
    dados = QByteArray()
    buffer = QBuffer(dados)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not quadro.save(buffer, "JPG", qualidade):
        raise RuntimeError("falha ao codificar o JPEG")
    buffer.close()
    return bytes(dados.data())


class SaidaMjpeg:
    def __init__(
        self,
        obter_quadro: ObterQuadro,
        fps: float = FPS_PADRAO,
        qualidade: int = QUALIDADE_PADRAO,
        max_clientes: int = MAX_CLIENTES,
        repetir_s: float = _REPETIR_S,
    ) -> None:
        if fps <= 0:
            raise ValueError("fps deve ser positivo")
        self._obter_quadro = obter_quadro
        self.fps = float(fps)
        self.qualidade = qualidade
        self.max_clientes = max_clientes
        self.repetir_s = repetir_s
        self._parar = threading.Event()
        self._condicao = threading.Condition()
        self._conexoes: set[socket.socket] = set()
        self._trava_cache = threading.Lock()
        self._cache: tuple[np.ndarray, bytes] | None = None

    @property
    def clientes(self) -> int:
        with self._condicao:
            return len(self._conexoes)

    def reativar(self) -> None:
        self._parar.clear()

    def quadro_atual(self) -> np.ndarray | None:
        try:
            return self._obter_quadro()
        except Exception:  # noqa: BLE001 - a fonte nunca derruba a requisição
            log.exception("Falha ao obter o frame do stream")
            return None

    def jpeg_de(self, quadro: np.ndarray) -> bytes:
        """JPEG de ``quadro``; o mesmo objeto (os frames emitidos são imutáveis) não é recodificado."""
        with self._trava_cache:
            if self._cache is None or self._cache[0] is not quadro:
                self._cache = (quadro, codificar_jpeg(quadro, self.qualidade))
            return self._cache[1]

    def atender(self, handler: BaseHTTPRequestHandler) -> bool:
        """Transmite até o cliente sair ou ``parar``.

        Devolve ``False`` **sem escrever nada** se não há frame ou há clientes demais
        (quem chamou responde 503).
        """
        quadro = self.quadro_atual()
        conexao = handler.connection
        if quadro is None:
            return False
        with self._condicao:
            if self._parar.is_set() or len(self._conexoes) >= self.max_clientes:
                return False
            self._conexoes.add(conexao)
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", TIPO_CONTEUDO)
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Connection", "close")
            handler.end_headers()
            self._transmitir(handler, quadro)
        except OSError:  # cliente desconectou (no Windows: ConnectionAbortedError) ou travou
            log.debug("Cliente do stream MJPEG desconectado")
        except Exception:  # noqa: BLE001
            log.exception("Falha no stream MJPEG")
        finally:
            with self._condicao:
                self._conexoes.discard(conexao)
                self._condicao.notify_all()
        return True

    def _transmitir(self, handler: BaseHTTPRequestHandler, quadro: np.ndarray | None) -> None:
        periodo = 1.0 / self.fps
        enviado: np.ndarray | None = None
        ultimo_envio = float("-inf")
        sem_sinal: bytes | None = None
        dimensoes = (720, 1280, 3)
        proximo = time.monotonic()
        while not self._parar.is_set():
            inicio = time.monotonic()
            if (quadro is not None and quadro is not enviado) or inicio - ultimo_envio >= self.repetir_s:
                if quadro is None:  # a fonte sumiu no meio: placeholder preto
                    if sem_sinal is None:
                        sem_sinal = codificar_jpeg(np.zeros(dimensoes, dtype=np.uint8), self.qualidade)
                    jpeg = sem_sinal
                else:
                    jpeg = self.jpeg_de(quadro)
                    dimensoes = quadro.shape
                self._enviar(
                    handler.connection,
                    f"--{LIMITE}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                    + jpeg
                    + b"\r\n",
                )
                enviado, ultimo_envio = quadro, inicio
            # Prazo acumulado: no Windows a espera arredonda para ~15 ms e, somando de período em
            # período a partir do agora, 30 FPS viravam ~21. Muito atrasado, não tenta compensar.
            agora = time.monotonic()
            proximo = max(proximo + periodo, agora - periodo)
            self._parar.wait(max(0.0, proximo - agora))
            quadro = self.quadro_atual()

    def _enviar(self, conexao: socket.socket, dados: bytes) -> None:
        """``sendall`` em passos curtos: no Windows, ``shutdown`` não acorda um envio bloqueado."""
        conexao.settimeout(_PASSO_ENVIO_S)
        restante = memoryview(dados)
        limite = time.monotonic() + _CLIENTE_TRAVADO_S
        while restante:
            if self._parar.is_set():
                raise ConnectionAbortedError("stream encerrado")
            try:
                enviados = conexao.send(restante)
            except TimeoutError:
                if time.monotonic() >= limite:
                    raise
                continue
            restante = restante[enviados:]
            limite = time.monotonic() + _CLIENTE_TRAVADO_S

    def parar(self, espera_s: float = 2.0) -> None:
        """Encerra os clientes (inclusive os travados num envio) e espera as threads saírem."""
        self._parar.set()
        with self._condicao:
            for conexao in list(self._conexoes):
                try:
                    conexao.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            self._condicao.wait_for(lambda: not self._conexoes, timeout=espera_s)
        with self._trava_cache:
            self._cache = None
