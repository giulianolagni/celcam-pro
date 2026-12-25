"""Cliente TCP (threaded) do protocolo CelCam Pro v1.

Mantém duas conexões com o celular (servidor):

- controle NDJSON (porta 5545): recebe ``estado_sync``/``evento_foco``/``erro``/``pong``
  e envia comandos;
- vídeo H.264 emoldurado (porta 5544): entrega ``FrameVideo`` a quem se registrar.

Regras:
- ordem de conexão: controle primeiro, depois vídeo;
- reconexão automática com backoff; se o controle cai, o vídeo também é refeito;
- o PC nunca assume estado otimista: ``enviar`` apenas despacha o comando e a UI
  reflete o que chegar em ``estado_sync``;
- callbacks são chamados nas threads de rede (a UI deve ressincronizar para a
  thread dela, por exemplo com sinais do Qt). Exceções em callbacks são
  registradas em log e nunca derrubam o cliente.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import protocolo
from .protocolo import (
    DecodificadorFrames,
    DecodificadorLinhas,
    ErroProtocolo,
    FrameVideo,
    PORTA_CONTROLE,
    PORTA_VIDEO,
)

log = logging.getLogger(__name__)

# Estados de conexão emitidos em eventos "conexao".
DESCONECTADO = "desconectado"
CONECTANDO = "conectando"
CONECTADO = "conectado"
RECONECTANDO = "reconectando"

_TIMEOUT_CONEXAO_S = 3.0
_TIMEOUT_LEITURA_S = 1.0
_INTERVALO_PING_S = 2.0
_SILENCIO_MAXIMO_S = 10.0
_SILENCIO_MAXIMO_VIDEO_S = 5.0  # o celular manda um IDR por segundo
_BACKOFF_INICIAL_S = 0.5
_BACKOFF_MAXIMO_S = 5.0


@dataclass(frozen=True)
class Evento:
    """Evento emitido pelo cliente.

    ``nome``: ``conexao`` | ``video`` | ``estado_sync`` | ``evento_foco`` | ``erro`` |
    ``pong`` | ``latencia``. ``dados`` carrega o conteúdo (ex.: o dict da mensagem).
    """

    nome: str
    dados: dict[str, Any] = field(default_factory=dict)


Ouvinte = Callable[[Evento], None]
OuvinteFrame = Callable[[FrameVideo], None]


class ClienteCelCam:
    def __init__(
        self,
        host: str = "127.0.0.1",
        porta_controle: int = PORTA_CONTROLE,
        porta_video: int = PORTA_VIDEO,
        reconectar: bool = True,
        pin: str = "",
        silencio_maximo_video_s: float = _SILENCIO_MAXIMO_VIDEO_S,
    ) -> None:
        self.silencio_maximo_video_s = silencio_maximo_video_s
        self.pin = pin or ""
        self._autenticado = threading.Event()
        self._falha_auth = False
        self._motivo_auth = ""
        self.host = host
        self.porta_controle = porta_controle
        self.porta_video = porta_video
        self.reconectar = reconectar

        self._ouvintes: list[Ouvinte] = []
        self._ouvintes_frame: list[OuvinteFrame] = []
        self._trava_ouvintes = threading.Lock()

        self._parar = threading.Event()
        self._controle_ok = threading.Event()
        self._sock_controle: socket.socket | None = None
        self._sock_video: socket.socket | None = None
        self._trava_envio = threading.Lock()
        self._trava_socks = threading.Lock()
        self._threads: list[threading.Thread] = []

        self._estado: str = DESCONECTADO
        self._ultimo_estado_sync: dict[str, Any] | None = None
        self._latencia_ms: float | None = None

    # ------------------------------------------------------------ registro
    def ouvir(self, ouvinte: Ouvinte) -> None:
        with self._trava_ouvintes:
            self._ouvintes.append(ouvinte)

    def ouvir_frames(self, ouvinte: OuvinteFrame) -> None:
        with self._trava_ouvintes:
            self._ouvintes_frame.append(ouvinte)

    def _emitir(self, nome: str, **dados: Any) -> None:
        with self._trava_ouvintes:
            ouvintes = list(self._ouvintes)
        evento = Evento(nome, dados)
        for o in ouvintes:
            try:
                o(evento)
            except Exception:  # noqa: BLE001 - callback de terceiros nunca derruba a rede
                log.exception("Erro em ouvinte do evento %s", nome)

    def _emitir_frame(self, frame: FrameVideo) -> None:
        with self._trava_ouvintes:
            ouvintes = list(self._ouvintes_frame)
        for o in ouvintes:
            try:
                o(frame)
            except Exception:  # noqa: BLE001
                log.exception("Erro em ouvinte de frame")

    # ------------------------------------------------------------- estado
    @property
    def estado_conexao(self) -> str:
        return self._estado

    @property
    def ultimo_estado_sync(self) -> dict[str, Any] | None:
        return self._ultimo_estado_sync

    @property
    def latencia_ms(self) -> float | None:
        """Último RTT medido via ping/pong (None se ainda não medido)."""
        return self._latencia_ms

    @property
    def ativo(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    def _definir_estado(self, estado: str, canal: str = "controle", detalhe: str = "") -> None:
        if estado == self._estado and not detalhe:
            return
        self._estado = estado
        self._emitir("conexao", estado=estado, canal=canal, detalhe=detalhe, host=self.host)

    # ----------------------------------------------------------- ciclo vida
    def conectar(self) -> None:
        """Inicia (de forma não bloqueante) as threads de conexão."""
        if self.ativo:
            return
        self._parar.clear()
        self._controle_ok.clear()
        self._autenticado.clear()
        self._falha_auth = False
        self._threads = [
            threading.Thread(target=self._laco_controle, name="celcam-controle", daemon=True),
            threading.Thread(target=self._laco_video, name="celcam-video", daemon=True),
        ]
        for t in self._threads:
            t.start()

    def desconectar(self, aguardar_s: float = 3.0) -> None:
        """Para as threads e fecha os sockets."""
        self._parar.set()
        self._controle_ok.clear()
        self._autenticado.clear()
        self._fechar_socket("controle")
        self._fechar_socket("video")
        limite = time.monotonic() + aguardar_s
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(max(0.0, limite - time.monotonic()))
        self._threads = []
        if self._estado != DESCONECTADO:
            self._definir_estado(DESCONECTADO)

    def _registrar_socket(self, qual: str, sock: socket.socket) -> bool:
        """Publica o socket como o atual do canal.

        Retorna ``False`` (e fecha o socket) se o cliente já foi parado: evita vazar um
        socket aberto quando ``desconectar()`` correu entre o ``connect`` e o registro.
        """
        with self._trava_socks:
            if self._parar.is_set():
                aceito = False
            else:
                aceito = True
                if qual == "controle":
                    self._sock_controle = sock
                else:
                    self._sock_video = sock
        if not aceito:
            self._fechar_objeto(sock)
        return aceito

    def _socket_vigente(self, qual: str, sock: socket.socket) -> bool:
        """``True`` enquanto ``sock`` ainda é o socket oficial do canal.

        Quando alguém chamou ``_fechar_socket`` (desconexão, queda do controle ou
        reconexão), o socket deixa de ser vigente e as threads leitoras devem sair em
        silêncio, sem chamar ``recv()`` num handle já fechado (``[WinError 10038]``).
        """
        if self._parar.is_set():
            return False
        with self._trava_socks:
            atual = self._sock_controle if qual == "controle" else self._sock_video
        return atual is sock

    @staticmethod
    def _fechar_objeto(sock: socket.socket) -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def _fechar_socket(self, qual: str) -> None:
        with self._trava_socks:
            sock = self._sock_controle if qual == "controle" else self._sock_video
            if qual == "controle":
                self._sock_controle = None
            else:
                self._sock_video = None
        if sock is not None:
            self._fechar_objeto(sock)

    # -------------------------------------------------------------- envio
    def enviar(self, mensagem: dict[str, Any]) -> bool:
        """Envia um comando pelo canal de controle. ``False`` se não conectado."""
        with self._trava_socks:
            sock = self._sock_controle
        if sock is None or not self._controle_ok.is_set():
            return False
        try:
            dados = protocolo.codificar_mensagem(mensagem)
            with self._trava_envio:
                sock.sendall(dados)
            return True
        except (OSError, ValueError):
            if self._socket_vigente("controle", sock):
                log.warning("Falha ao enviar %s", mensagem.get("tipo"))
            else:  # fechado de propósito durante o envio (desconexão/reconexão)
                log.debug("Envio de %s descartado: socket já fechado", mensagem.get("tipo"))
            return False

    # --------------------------------------------------------- laços de rede
    def _abrir(self, porta: int) -> socket.socket:
        sock = socket.create_connection((self.host, porta), timeout=_TIMEOUT_CONEXAO_S)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(_TIMEOUT_LEITURA_S)
        return sock

    def _espera_backoff(self, atual: float) -> float:
        self._parar.wait(atual)
        return min(atual * 2, _BACKOFF_MAXIMO_S)

    def _laco_controle(self) -> None:
        backoff = _BACKOFF_INICIAL_S
        primeira = True
        while not self._parar.is_set():
            self._definir_estado(CONECTANDO if primeira else RECONECTANDO)
            try:
                sock = self._abrir(self.porta_controle)
            except OSError as e:
                if self._parar.is_set():
                    break
                self._emitir("conexao", estado=self._estado, canal="controle", detalhe=str(e), host=self.host)
                if not self.reconectar:
                    self._definir_estado(DESCONECTADO, detalhe=str(e))
                    break
                primeira = False
                backoff = self._espera_backoff(backoff)
                continue

            if not self._registrar_socket("controle", sock):
                break  # desconectar() correu junto com a conexão
            backoff = _BACKOFF_INICIAL_S
            primeira = False
            self._controle_ok.set()
            self._definir_estado(CONECTADO)
            motivo = ""
            try:
                if self.pin:  # handshake: primeira mensagem do canal de controle
                    self.enviar({"tipo": "autenticar", "pin": self.pin})
                self._ler_controle(sock)
                motivo = "conexão encerrada pelo celular"
            except OSError as e:
                motivo = str(e)
            finally:
                self._controle_ok.clear()
                self._autenticado.clear()
                self._fechar_socket("controle")
                self._fechar_socket("video")  # vídeo é refeito após o controle
            if self._falha_auth:  # PIN recusado/ausente: reconectar não adianta
                self._parar.set()
                self._definir_estado(DESCONECTADO, detalhe=self._motivo_auth)
                break
            if self._parar.is_set():
                break
            if not self.reconectar:
                self._definir_estado(DESCONECTADO, detalhe=motivo)
                break
            self._definir_estado(RECONECTANDO, detalhe=motivo)
            backoff = self._espera_backoff(backoff)

    def _ler_controle(self, sock: socket.socket) -> None:
        decod = DecodificadorLinhas()
        ultimo_recebido = time.monotonic()
        ultimo_ping = 0.0
        while not self._parar.is_set():
            agora = time.monotonic()
            if agora - ultimo_ping >= _INTERVALO_PING_S:
                ultimo_ping = agora
                self.enviar(protocolo.cmd_ping(int(time.time() * 1000)))
            if not self._socket_vigente("controle", sock):
                return  # fechado de propósito: nunca chamar recv() em socket fechado
            try:
                dados = sock.recv(65536)
            except socket.timeout:
                if time.monotonic() - ultimo_recebido > _SILENCIO_MAXIMO_S:
                    raise OSError("sem resposta do celular (timeout)")
                continue
            except OSError:
                if not self._socket_vigente("controle", sock):
                    return  # [WinError 10038]/EBADF causado pelo nosso próprio fechamento
                raise
            if not dados:
                return
            ultimo_recebido = time.monotonic()
            for msg in decod.alimentar(dados):
                self._tratar_mensagem(msg)
                if self._falha_auth:
                    return

    def _tratar_mensagem(self, msg: dict[str, Any]) -> None:
        tipo = msg["tipo"]
        if tipo == "autenticacao_ok":
            self._autenticado.set()
            self._emitir("autenticacao", estado="ok")
        elif tipo in ("pin_invalido", "autenticacao_obrigatoria"):
            self._falha_auth = True
            self._motivo_auth = "PIN incorreto" if tipo == "pin_invalido" else "PIN obrigatório"
            self._emitir("autenticacao", estado="pin_invalido" if tipo == "pin_invalido" else "obrigatoria")
        elif tipo == "estado_sync":
            self._autenticado.set()  # servidor antigo (sem PIN) ou loopback isento
            self._ultimo_estado_sync = msg
            self._emitir("estado_sync", estado=msg)
        elif tipo == "evento_foco":
            self._emitir("evento_foco", **{k: v for k, v in msg.items() if k != "tipo"})
        elif tipo == "erro":
            self._emitir("erro", **{k: v for k, v in msg.items() if k != "tipo"})
        elif tipo == "pong":
            t = msg.get("t")
            if isinstance(t, int):
                rtt = max(0.0, time.time() * 1000 - t)
                self._latencia_ms = rtt
                self._emitir("latencia", rtt_ms=rtt)
            self._emitir("pong", t=t)
        # tipos desconhecidos: ignorados (compatibilidade futura)

    def _laco_video(self) -> None:
        backoff = _BACKOFF_INICIAL_S
        while not self._parar.is_set():
            if not self._controle_ok.wait(0.2):
                continue
            if not self._autenticado.wait(0.1):  # vídeo só após autenticacao_ok/estado_sync
                continue
            try:
                sock = self._abrir(self.porta_video)
            except OSError as e:
                if self._parar.is_set():
                    break
                self._emitir("video", ativo=False, detalhe=str(e))
                backoff = self._espera_backoff(backoff)
                continue
            if not self._registrar_socket("video", sock):
                break  # desconectar() correu junto com a conexão
            if not self._controle_ok.is_set():  # controle caiu durante a conexão
                self._fechar_socket("video")
                continue
            backoff = _BACKOFF_INICIAL_S
            self._emitir("video", ativo=True, detalhe="")
            motivo = ""
            try:
                self._ler_video(sock)
                motivo = "stream de vídeo encerrado"
            except (OSError, ErroProtocolo) as e:
                motivo = str(e)
            finally:
                self._fechar_socket("video")
            if self._parar.is_set():
                break  # encerramento solicitado: não notifica erro espúrio à UI
            self._emitir("video", ativo=False, detalhe=motivo)
            backoff = self._espera_backoff(backoff)

    def _ler_video(self, sock: socket.socket) -> None:
        decod = DecodificadorFrames()
        ultimo_recebido = time.monotonic()
        while self._controle_ok.is_set():
            if not self._socket_vigente("video", sock):
                return  # fechado de propósito: nunca chamar recv() em socket fechado
            try:
                dados = sock.recv(262144)
            except socket.timeout:
                if time.monotonic() - ultimo_recebido > self.silencio_maximo_video_s:
                    raise OSError("vídeo parado: reconectando")
                continue
            except OSError:
                if not self._socket_vigente("video", sock):
                    return  # [WinError 10038]/EBADF causado pelo nosso próprio fechamento
                raise
            if not dados:
                return
            for frame in decod.alimentar(dados):
                self._emitir_frame(frame)
            ultimo_recebido = time.monotonic()  # depois do processamento: PC lento não é silêncio
