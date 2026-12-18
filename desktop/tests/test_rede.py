"""Testes da ponte ADB, descoberta e do cliente (com servidor falso em sockets locais)."""

import socket
import threading
import time

import pytest

from celcam.rede import protocolo as p
from celcam.rede.cliente import CONECTADO, ClienteCelCam
from celcam.rede.descoberta import (
    EnderecoInvalido,
    dispositivo_de_servico,
    interpretar_endereco_manual,
)
from celcam.rede.ponte_adb import DispositivoAdb, escolher_dispositivo, interpretar_adb_devices

# ------------------------------------------------------------------- ADB

SAIDA_ADB = """List of devices attached
R5CX123ABC             device usb:1-3 product:e1sxxx model:SM_S921B device:e1s transport_id:2
emulator-5554          offline transport_id:3
0123456789             unauthorized usb:1-4 transport_id:4

"""


def test_interpretar_adb_devices():
    ds = interpretar_adb_devices(SAIDA_ADB)
    assert [(d.serial, d.estado) for d in ds] == [
        ("R5CX123ABC", "device"),
        ("emulator-5554", "offline"),
        ("0123456789", "unauthorized"),
    ]
    assert ds[0].modelo == "SM S921B" and ds[0].pronto and not ds[1].pronto


def test_interpretar_adb_devices_ignora_mensagens_do_daemon():
    saida = "* daemon not running; starting now at tcp:5037\n* daemon started successfully\nList of devices attached\n"
    assert interpretar_adb_devices(saida) == []


def test_escolher_dispositivo():
    a, b = DispositivoAdb("A", "device"), DispositivoAdb("B", "device")
    off = DispositivoAdb("C", "offline")
    assert escolher_dispositivo([off, a, b]) == a
    assert escolher_dispositivo([a, b], "B") == b
    assert escolher_dispositivo([a, off], "C") == a  # preferido não pronto: cai no primeiro pronto
    assert escolher_dispositivo([off]) is None


# ------------------------------------------------------------- descoberta

def test_endereco_manual():
    d = interpretar_endereco_manual(" 192.168.0.10 ")
    assert (d.host, d.porta_controle, d.porta_video) == ("192.168.0.10", 5545, 5544)
    assert interpretar_endereco_manual("10.0.0.2:6000").porta_controle == 6000
    assert interpretar_endereco_manual("celular.local").host == "celular.local"
    assert interpretar_endereco_manual("[::1]:5545").host == "::1"


@pytest.mark.parametrize("texto", ["", "  ", "192.168.0.10:abc", "10.0.0.1:99999", "ip inválido!", "[::1"])
def test_endereco_manual_invalido(texto):
    with pytest.raises(EnderecoInvalido):
        interpretar_endereco_manual(texto)


def test_dispositivo_de_servico_prefere_ipv4_e_le_porta_de_video():
    d = dispositivo_de_servico(
        "Galaxy S24._celcam._tcp.local.", ["fe80::1", "192.168.1.50"], 5545, {b"video": b"5544", b"proto": b"1"}
    )
    assert d is not None
    assert (d.nome, d.host, d.porta_controle, d.porta_video) == ("Galaxy S24", "192.168.1.50", 5545, 5544)
    assert dispositivo_de_servico("x._celcam._tcp.local.", [], 5545, {}) is None


# ---------------------------------------------------------------- cliente

class CelularFalso:
    """Servidor mínimo com os dois canais em portas efêmeras."""

    def __init__(self):
        self.srv_controle = self._escutar()
        self.srv_video = self._escutar()
        self.porta_controle = self.srv_controle.getsockname()[1]
        self.porta_video = self.srv_video.getsockname()[1]
        self.recebido = []
        self.conexoes_controle = 0
        self.resposta_auth = ""  # "" = servidor sem PIN
        self._ctl = None
        self._fim = threading.Event()
        self._threads = [
            threading.Thread(target=self._aceitar_controle, daemon=True),
            threading.Thread(target=self._aceitar_video, daemon=True),
        ]
        for t in self._threads:
            t.start()

    @staticmethod
    def _escutar():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        s.settimeout(0.2)
        return s

    def _aceitar_controle(self):
        while not self._fim.is_set():
            try:
                c, _ = self.srv_controle.accept()
            except (socket.timeout, OSError):
                continue
            self.conexoes_controle += 1
            try:
                self._atender_controle(c)
            except OSError:
                pass  # o cliente fechou a conexão no meio do envio

    def _atender_controle(self, c):
        self._ctl = c
        dec = p.DecodificadorLinhas()
        c.settimeout(0.2)
        if self.resposta_auth:  # modo com PIN: aguarda "autenticar" antes de responder
            while not self.recebido and not self._fim.is_set():
                try:
                    dados = c.recv(4096)
                except socket.timeout:
                    continue
                if not dados:
                    return
                self.recebido.extend(dec.alimentar(dados))
            c.sendall(p.codificar_mensagem({"tipo": self.resposta_auth}))
            if self.resposta_auth != "autenticacao_ok":
                return  # o servidor real fecha a conexão após recusar
        c.sendall(p.codificar_mensagem({"tipo": "estado_sync", "versao_protocolo": 1, "seq": 1}))
        while not self._fim.is_set():
            try:
                dados = c.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not dados:
                break
            for m in dec.alimentar(dados):
                self.recebido.append(m)
                if m["tipo"] == "ping":
                    c.sendall(p.codificar_mensagem({"tipo": "pong", "t": m.get("t")}))

    def _aceitar_video(self):
        while not self._fim.is_set():
            try:
                v, _ = self.srv_video.accept()
            except (socket.timeout, OSError):
                continue
            try:
                self._atender_video(v)
            except OSError:
                pass  # o cliente fechou a conexão no meio do envio

    def _atender_video(self, v):
        # envia SPS/PPS + IDR em pedaços pequenos (fragmentação TCP)
        dados = p.codificar_frame(p.FrameVideo(p.TipoFrame.CONFIG, 0, 0, b"\x00\x00\x00\x01\x67\x00\x00\x00\x01\x68")) + \
            p.codificar_frame(p.FrameVideo(p.TipoFrame.IDR, 42, 90, b"\x65" * 100))
        for i in range(0, len(dados), 9):
            v.sendall(dados[i : i + 9])
        try:
            v.settimeout(5)
            while not self._fim.is_set() and v.recv(1024):
                pass
        except OSError:
            pass

    def derrubar_controle(self):
        if self._ctl:
            try:
                self._ctl.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # o cliente já encerrou esta conexão
            self._ctl.close()

    def fechar(self):
        self._fim.set()
        self.srv_controle.close()
        self.srv_video.close()


def esperar(condicao, tempo=5.0):
    limite = time.monotonic() + tempo
    while time.monotonic() < limite:
        if condicao():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def celular():
    c = CelularFalso()
    yield c
    c.fechar()


def test_cliente_recebe_estado_video_e_envia_comandos(celular):
    eventos, frames = [], []
    cli = ClienteCelCam("127.0.0.1", celular.porta_controle, celular.porta_video)
    cli.ouvir(eventos.append)
    cli.ouvir_frames(frames.append)
    cli.conectar()
    try:
        assert esperar(lambda: cli.estado_conexao == CONECTADO)
        assert esperar(lambda: cli.ultimo_estado_sync is not None)
        assert esperar(lambda: len(frames) == 2)
        assert [f.tipo for f in frames] == [p.TipoFrame.CONFIG, p.TipoFrame.IDR]
        assert frames[1].rotacao_graus == 90 and frames[1].timestamp_us == 42

        assert cli.enviar(p.cmd_foco_ponto(0.25, 0.75))
        assert esperar(lambda: any(m["tipo"] == "foco_ponto" for m in celular.recebido))
        foco = next(m for m in celular.recebido if m["tipo"] == "foco_ponto")
        assert (foco["x"], foco["y"]) == (0.25, 0.75)
        assert any(e.nome == "estado_sync" for e in eventos)
    finally:
        cli.desconectar()
    assert cli.enviar(p.cmd_ping()) is False  # desconectado: não envia


def test_uri_pareamento():
    from celcam.rede.pareamento import PareamentoInvalido, interpretar_uri_pareamento

    par = interpretar_uri_pareamento("celcam://conectar?ip=192.168.0.7&porta=5545&pin=123456")
    assert (par.host, par.porta, par.pin) == ("192.168.0.7", 5545, "123456")
    assert interpretar_uri_pareamento("celcam://conectar?ip=10.0.0.2").porta == 5545
    for ruim in ("http://x", "celcam://conectar?porta=5545", "celcam://conectar?ip=1.1.1.1&porta=abc",
                 "celcam://conectar?ip=1.1.1.1&pin=12"):
        with pytest.raises(PareamentoInvalido):
            interpretar_uri_pareamento(ruim)


def test_cliente_envia_autenticar_e_abre_video_apos_ok(celular):
    celular.resposta_auth = "autenticacao_ok"
    frames = []
    cli = ClienteCelCam("127.0.0.1", celular.porta_controle, celular.porta_video, pin="123456")
    cli.ouvir_frames(frames.append)
    cli.conectar()
    try:
        assert esperar(lambda: len(frames) == 2)
        assert {"tipo": "autenticar", "pin": "123456"} in celular.recebido
    finally:
        cli.desconectar()


def test_pin_invalido_para_reconexao_e_nao_abre_video(celular):
    celular.resposta_auth = "pin_invalido"
    eventos, frames = [], []
    cli = ClienteCelCam("127.0.0.1", celular.porta_controle, celular.porta_video, pin="000000")
    cli.ouvir(eventos.append)
    cli.ouvir_frames(frames.append)
    cli.conectar()
    try:
        assert esperar(lambda: any(e.nome == "autenticacao" and e.dados["estado"] == "pin_invalido" for e in eventos))
        assert esperar(lambda: not cli.ativo)
        time.sleep(0.8)  # além do backoff inicial: nenhuma nova tentativa
        assert celular.conexoes_controle == 1
        assert frames == []
    finally:
        cli.desconectar()


def test_cliente_mede_latencia_por_ping_pong(celular):
    cli = ClienteCelCam("127.0.0.1", celular.porta_controle, celular.porta_video)
    cli.conectar()
    try:
        assert esperar(lambda: cli.latencia_ms is not None)
        assert cli.latencia_ms < 1000
    finally:
        cli.desconectar()


def test_cliente_reconecta_apos_queda_do_controle(celular):
    cli = ClienteCelCam("127.0.0.1", celular.porta_controle, celular.porta_video)
    cli.conectar()
    try:
        assert esperar(lambda: celular.conexoes_controle == 1 and cli.estado_conexao == CONECTADO)
        celular.derrubar_controle()
        assert esperar(lambda: celular.conexoes_controle >= 2, tempo=8.0)
        assert esperar(lambda: cli.estado_conexao == CONECTADO)
    finally:
        cli.desconectar()


def test_cliente_sem_servidor_nao_levanta_excecao_e_desconecta_rapido():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    porta = s.getsockname()[1]
    s.close()  # porta livre e sem ninguém escutando
    cli = ClienteCelCam("127.0.0.1", porta, porta, reconectar=True)
    cli.conectar()
    time.sleep(0.6)
    inicio = time.monotonic()
    cli.desconectar()
    assert time.monotonic() - inicio < 3
    assert not cli.ativo


# ------------------------------------------- fechamento/reconexão concorrente
# Regressão do "[WinError 10038] Foi tentada uma operação em algum item que não é um soquete".

class SocketQueFalhaSeFechado:
    """Imita o Windows: ``recv`` bloqueia e, se o handle é fechado por outra thread,
    levanta ``OSError`` 10038; chamar ``recv`` depois de fechado também levanta."""

    def __init__(self):
        self.fechado = threading.Event()
        self.recv_apos_fechar = 0
        self.em_recv = threading.Event()

    def recv(self, _n):
        if self.fechado.is_set():
            self.recv_apos_fechar += 1
            raise OSError(10038, "Foi tentada uma operação em algum item que não é um soquete")
        self.em_recv.set()
        self.fechado.wait(5)
        raise OSError(10038, "Foi tentada uma operação em algum item que não é um soquete")

    def sendall(self, _dados):
        if self.fechado.is_set():
            raise OSError(10038, "Foi tentada uma operação em algum item que não é um soquete")

    def shutdown(self, _how):
        self.fechado.set()

    def close(self):
        self.fechado.set()


@pytest.mark.parametrize("canal", ["controle", "video"])
def test_leitor_sai_em_silencio_quando_o_socket_e_fechado_por_outra_thread(canal):
    cli = ClienteCelCam("127.0.0.1", 1, 1, reconectar=False)
    cli._controle_ok.set()
    falso = SocketQueFalhaSeFechado()
    assert cli._registrar_socket(canal, falso)
    ler = cli._ler_controle if canal == "controle" else cli._ler_video
    resultado = []

    def laco():
        try:
            ler(falso)
            resultado.append("ok")
        except BaseException as e:  # noqa: BLE001
            resultado.append(e)

    t = threading.Thread(target=laco, daemon=True)
    t.start()
    assert falso.em_recv.wait(3)
    cli._fechar_socket(canal)  # fechamento concorrente (reconexão/desconexão)
    t.join(3)
    assert not t.is_alive()
    assert resultado == ["ok"]  # nenhum OSError 10038 propagado
    assert falso.recv_apos_fechar == 0


def test_leitor_nao_chama_recv_em_socket_ja_fechado():
    cli = ClienteCelCam("127.0.0.1", 1, 1, reconectar=False)
    cli._controle_ok.set()
    falso = SocketQueFalhaSeFechado()
    assert cli._registrar_socket("video", falso)
    cli._fechar_socket("video")
    cli._ler_video(falso)
    assert falso.recv_apos_fechar == 0


def test_registrar_socket_apos_parar_fecha_o_socket_sem_vazar():
    cli = ClienteCelCam("127.0.0.1", 1, 1)
    cli._parar.set()
    falso = SocketQueFalhaSeFechado()
    assert cli._registrar_socket("controle", falso) is False
    assert falso.fechado.is_set()
    assert cli._sock_controle is None


def test_conectar_e_desconectar_em_rajada_nao_gera_erro_espurio(celular):
    """Encerra/reconecta o cliente repetidamente, inclusive derrubando o controle no meio,
    e garante que nenhuma exceção de thread nem evento de erro de socket chegue à UI."""
    excecoes = []
    antigo = threading.excepthook
    threading.excepthook = lambda args: excecoes.append(args.exc_value)
    eventos = []
    try:
        cli = ClienteCelCam("127.0.0.1", celular.porta_controle, celular.porta_video)
        cli.ouvir(eventos.append)
        for i in range(8):
            cli.conectar()
            if i % 2 == 0:
                esperar(lambda: cli.estado_conexao == CONECTADO, tempo=3.0)
                celular.derrubar_controle()  # queda do controle: vídeo é refeito
                time.sleep(0.05)
            cli.desconectar()
            assert not cli.ativo
    finally:
        threading.excepthook = antigo

    assert excecoes == []
    suspeitos = ("10038", "não é um soquete", "Bad file descriptor", "closed")
    for e in eventos:
        detalhe = str(e.dados.get("detalhe", ""))
        if e.nome in ("conexao", "video") and detalhe:
            assert not any(s in detalhe for s in suspeitos), (e.nome, detalhe)
    assert cli.estado_conexao == "desconectado"
