"""Receptor TCP do áudio (porta 5546): thread própria, reconexão com backoff, nunca derruba o app."""

from __future__ import annotations

import logging
import socket
import threading
from typing import Callable

from ..rede.protocolo import DecodificadorAudio, ErroProtocolo, PORTA_AUDIO, PacoteAudio

log = logging.getLogger(__name__)

_TIMEOUT_CONEXAO_S = 2.0
_TIMEOUT_LEITURA_S = 0.5
_BACKOFF_INICIAL_S = 0.3
_BACKOFF_MAXIMO_S = 3.0


class ReceptorAudio:
    def __init__(
        self,
        host: str,
        ao_pacote: Callable[[PacoteAudio], None],
        porta: int = PORTA_AUDIO,
        ao_status: Callable[[bool, str], None] | None = None,
    ) -> None:
        self.host = host
        self.porta = porta
        self._ao_pacote = ao_pacote
        self._ao_status = ao_status
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self._trava = threading.Lock()
        self.conectado = False
        self.pacotes_recebidos = 0

    @property
    def ativo(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def iniciar(self) -> None:
        if self.ativo:
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._laco, name="celcam-audio", daemon=True)
        self._thread.start()

    def parar(self, aguardar_s: float = 2.0) -> None:
        self._parar.set()
        self._fechar()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(aguardar_s)
        self._thread = None
        self.conectado = False

    def _fechar(self) -> None:
        with self._trava:
            sock, self._sock = self._sock, None
        if sock is not None:
            for fn in (lambda: sock.shutdown(socket.SHUT_RDWR), sock.close):
                try:
                    fn()
                except OSError:
                    pass

    def _status(self, conectado: bool, detalhe: str) -> None:
        self.conectado = conectado
        if self._ao_status:
            try:
                self._ao_status(conectado, detalhe)
            except Exception:  # noqa: BLE001
                log.exception("Erro no ouvinte de status do áudio")

    def _laco(self) -> None:
        backoff = _BACKOFF_INICIAL_S
        while not self._parar.is_set():
            try:
                sock = socket.create_connection((self.host, self.porta), timeout=_TIMEOUT_CONEXAO_S)
            except OSError as e:
                if self._parar.is_set():
                    break
                self._status(False, str(e))
                self._parar.wait(backoff)
                backoff = min(backoff * 2, _BACKOFF_MAXIMO_S)
                continue
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(_TIMEOUT_LEITURA_S)
            with self._trava:
                if self._parar.is_set():
                    sock.close()
                    break
                self._sock = sock
            backoff = _BACKOFF_INICIAL_S
            self._status(True, "")
            motivo = "conexão de áudio encerrada"
            try:
                self._ler(sock)
            except ErroProtocolo as e:
                motivo = f"áudio inválido: {e}"
            except OSError as e:
                motivo = str(e)
            finally:
                self._fechar()
            if self._parar.is_set():
                break
            self._status(False, motivo)
            self._parar.wait(backoff)

    def _ler(self, sock: socket.socket) -> None:
        decod = DecodificadorAudio()
        while not self._parar.is_set():
            try:
                dados = sock.recv(16384)
            except socket.timeout:
                continue
            if not dados:
                return
            for pacote in decod.alimentar(dados):
                self.pacotes_recebidos += 1
                try:
                    self._ao_pacote(pacote)
                except Exception:  # noqa: BLE001
                    log.exception("Erro ao tratar pacote de áudio")
