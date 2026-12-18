"""Canal de áudio (porta 5546) do simulador de celular: formato dos pacotes e ``config_audio``.

Usa sockets crus (sem o cliente Desktop): o receptor de áudio do PC é outra tarefa.
"""

from __future__ import annotations

import json
import socket
import struct
import time
from pathlib import Path

import numpy as np
import pytest
from jsonschema import Draft202012Validator

import simulador_celular as sim
from celcam.rede.protocolo import DecodificadorLinhas, codificar_mensagem

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "protocolo" / "comandos.schema.json").read_text("utf-8"))
VALIDADOR = Draft202012Validator(SCHEMA)


def _erros(extras):
    return [e["codigo"] for e in extras if e["tipo"] == "erro"]


# -------------------------------------------------------------- codec do pacote

def test_pacote_de_audio_tem_os_bytes_exatos_do_protocolo():
    pacote = sim.codificar_pacote_audio(1_000_000, bytes([0x00, 0x00, 0xFF, 0x7F]))
    assert pacote.hex(" ").upper() == "43 43 41 55 00 00 00 00 00 0F 42 40 00 00 00 04 00 00 FF 7F"
    assert sim.TAMANHO_CABECALHO_AUDIO == 16 and sim.MAGIC_AUDIO == b"CCAU"


def test_pacote_padrao_tem_1920_bytes_de_pcm_e_o_decodificador_tolera_fragmentos():
    assert sim.BYTES_PACOTE_AUDIO == 1920 and sim.AMOSTRAS_PACOTE_AUDIO == 960
    a = sim.codificar_pacote_audio(0, sim.gerar_pcm_senoide(0))
    b = sim.codificar_pacote_audio(20_000, sim.gerar_pcm_senoide(960))
    assert len(a) == 1936
    fluxo = a + b
    pacotes, sobra = sim.decodificar_pacotes_audio(fluxo[:1000])
    assert pacotes == [] and sobra == fluxo[:1000]
    pacotes, sobra = sim.decodificar_pacotes_audio(sobra + fluxo[1000:])
    assert [ts for ts, _ in pacotes] == [0, 20_000] and sobra == b""


def test_pacote_invalido_levanta_erro():
    with pytest.raises(ValueError):
        sim.codificar_pacote_audio(0, b"")
    with pytest.raises(ValueError):
        sim.codificar_pacote_audio(0, b"\x00\x00\x00")  # tamanho ímpar
    with pytest.raises(ValueError):
        sim.decodificar_pacotes_audio(b"XXXX" + bytes(12))


def test_senoide_e_suave_continua_e_nao_estoura():
    dados = np.frombuffer(sim.gerar_pcm_senoide(0, 1920), dtype="<i2")
    assert abs(int(dados.max())) <= int(0.2 * 32767) + 1 and abs(int(dados.min())) <= int(0.2 * 32767) + 1
    em_dois = np.frombuffer(sim.gerar_pcm_senoide(0) + sim.gerar_pcm_senoide(960), dtype="<i2")
    assert np.array_equal(dados, em_dois)  # fase contínua entre pacotes


# --------------------------------------------------------------- estado/regras

def test_sem_canal_de_audio_o_estado_sync_nao_tem_o_bloco_e_o_comando_e_nao_suportado():
    s = sim.EstadoCelular()
    assert "audio" not in s.snapshot(1)
    extras, _ = s.aplicar({"tipo": "config_audio", "ativo": True})
    assert _erros(extras) == ["nao_suportado"]
    assert not list(VALIDADOR.iter_errors(extras[0]))


def test_config_audio_e_parcial_e_o_snapshot_valida_no_schema():
    s = sim.EstadoCelular(audio_suportado=True)
    assert s.snapshot(1)["audio"] == {"ativo": False, "mudo": False, "taxa_hz": 48000, "canais": 1}
    extras, sync = s.aplicar({"tipo": "config_audio", "ativo": True})
    assert not extras and sync and s.snapshot(2)["audio"]["ativo"] is True
    s.aplicar({"tipo": "config_audio", "mudo": True})
    assert s.snapshot(3)["audio"] == {"ativo": True, "mudo": True, "taxa_hz": 48000, "canais": 1}
    s.aplicar({"tipo": "config_audio", "ativo": False})
    assert s.snapshot(4)["audio"]["mudo"] is True  # mudo é lembrado
    assert not list(VALIDADOR.iter_errors(s.snapshot(5)))
    extras, _ = s.aplicar({"tipo": "config_audio", "ativo": "sim", "mudo": False})
    assert _erros(extras) == ["comando_invalido"] and s.audio_mudo is False and s.audio_ativo is False


def test_sem_permissao_do_microfone_mantem_inativo_e_responde_nao_suportado():
    s = sim.EstadoCelular(audio_suportado=True)
    s.permissao_microfone = False
    extras, _ = s.aplicar({"tipo": "config_audio", "ativo": True})
    assert _erros(extras) == ["nao_suportado"] and s.snapshot(1)["audio"]["ativo"] is False


# ------------------------------------------------------------------------ rede

class _Pc:
    """Cliente cru: controle NDJSON + áudio, contra um simulador em portas efêmeras."""

    def __init__(self, s: sim.SimuladorCelular):
        self.controle = socket.create_connection(("127.0.0.1", s.porta_controle), timeout=5)
        self.audio = socket.create_connection(("127.0.0.1", s.porta_audio), timeout=5)
        self.linhas = DecodificadorLinhas()
        self.mensagens: list[dict] = []
        self._buffer_audio = b""

    def ler_controle_ate(self, predicado, limite_s=5.0):
        fim = time.monotonic() + limite_s
        while time.monotonic() < fim:
            for m in self.mensagens:
                if predicado(m):
                    return m
            self.mensagens += self.linhas.alimentar(self.controle.recv(65536))
        raise AssertionError("mensagem esperada não chegou")

    def enviar(self, mensagem):
        self.controle.sendall(codificar_mensagem(mensagem))

    def ler_pacotes(self, quantidade):
        pacotes = []
        while len(pacotes) < quantidade:
            novos, self._buffer_audio = sim.decodificar_pacotes_audio(self._buffer_audio)
            pacotes += novos
            if len(pacotes) < quantidade:
                self._buffer_audio += self.audio.recv(65536)
        return pacotes

    def fechar(self):
        for s in (self.controle, self.audio):
            s.close()


@pytest.fixture
def celular():
    with sim.SimuladorCelular("127.0.0.1", 0, 0, porta_audio=0, video=(640, 480, 24, 2000)) as s:
        yield s


def test_audio_so_flui_ativo_envia_senoide_e_silencio_no_mudo(celular):
    assert celular.porta_audio and celular.porta_audio != celular.porta_controle
    pc = _Pc(celular)
    try:
        sync = pc.ler_controle_ate(lambda m: m["tipo"] == "estado_sync")
        assert sync["audio"] == {"ativo": False, "mudo": False, "taxa_hz": 48000, "canais": 1}
        assert not list(VALIDADOR.iter_errors(sync))
        time.sleep(0.2)
        assert celular.pacotes_audio_enviados == 0  # inativo: nada é enviado

        pc.enviar({"tipo": "config_audio", "ativo": True})
        pc.ler_controle_ate(lambda m: m["tipo"] == "estado_sync" and m["audio"]["ativo"])
        pacotes = pc.ler_pacotes(5)
        assert all(len(pcm) == 1920 for _, pcm in pacotes)
        tempos = [ts for ts, _ in pacotes]
        assert all(b - a == 20_000 for a, b in zip(tempos, tempos[1:]))  # relógio de amostras: 20 ms
        assert any(pcm != bytes(1920) for _, pcm in pacotes)  # senoide, não silêncio

        pc.enviar({"tipo": "config_audio", "mudo": True})
        pc.ler_controle_ate(lambda m: m["tipo"] == "estado_sync" and m["audio"]["mudo"])
        # Pacotes de senoide já a caminho podem chegar antes; em seguida só silêncio, na mesma cadência.
        recebidos = pc.ler_pacotes(25)
        silenciosos = [pcm == bytes(1920) for _, pcm in recebidos]
        assert silenciosos[-1] and all(silenciosos[silenciosos.index(True):])
        tempos = [ts for ts, _ in recebidos]
        assert all(b - a == 20_000 for a, b in zip(tempos, tempos[1:]))
    finally:
        pc.fechar()


def test_audio_ativo_sem_cliente_nao_derruba_nada(celular):
    pc = _Pc(celular)
    try:
        pc.audio.close()  # só o controle fica conectado
        pc.enviar({"tipo": "config_audio", "ativo": True})
        pc.ler_controle_ate(lambda m: m["tipo"] == "estado_sync" and m["audio"]["ativo"])
        pc.enviar({"tipo": "ping", "t": 7})
        assert pc.ler_controle_ate(lambda m: m["tipo"] == "pong")["t"] == 7
    finally:
        pc.controle.close()


def test_porta_de_audio_nula_desliga_o_canal():
    with sim.SimuladorCelular("127.0.0.1", 0, 0, video=(640, 480, 24, 2000)) as s:
        assert s.porta_audio is None
        c = socket.create_connection(("127.0.0.1", s.porta_controle), timeout=5)
        try:
            dec = DecodificadorLinhas()
            msgs = []
            while not msgs:
                msgs = dec.alimentar(c.recv(65536))
            assert "audio" not in msgs[0]
        finally:
            c.close()


def test_porta_de_audio_ocupada_desliga_so_o_audio():
    ocupada = socket.socket()
    ocupada.bind(("127.0.0.1", 0))
    ocupada.listen(1)
    try:
        with sim.SimuladorCelular("127.0.0.1", 0, 0, porta_audio=ocupada.getsockname()[1],
                                  video=(640, 480, 24, 2000)) as s:
            assert s.porta_audio is None and s.porta_controle
    finally:
        ocupada.close()
