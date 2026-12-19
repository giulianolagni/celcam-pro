"""Áudio no PC: codec incremental, detecção de dispositivos virtuais, fallback sem sounddevice,
perfil, painel e E2E contra o simulador (porta de áudio efêmera)."""

from __future__ import annotations

import subprocess
import time
from types import SimpleNamespace

import numpy as np
import pytest

import simulador_celular as sim
from celcam.audio import dispositivos as disp
from celcam.audio.controlador import ControladorAudio
from celcam.audio.filtros import NoiseGate
from celcam.audio.reprodutor import ReprodutorAudio, nivel_pico
from celcam.perfil import RepositorioPerfis
from celcam.rede import protocolo as proto
from celcam.rede.ponte_adb import PonteAdb
from celcam.rede.protocolo import DecodificadorAudio, ErroProtocolo, PacoteAudio, codificar_pacote_audio


# ------------------------------------------------------------------ codec
def test_decodificador_audio_fragmentado_e_multiplos_pacotes():
    a = codificar_pacote_audio(PacoteAudio(0, bytes(1920)))
    b = codificar_pacote_audio(PacoteAudio(20_000, b"\x01\x00" * 960))
    fluxo = a + b
    d = DecodificadorAudio()
    saida = []
    for i in range(0, len(fluxo), 7):  # fragmentos de 7 bytes
        saida += d.alimentar(fluxo[i : i + 7])
    assert [p.timestamp_us for p in saida] == [0, 20_000]
    assert saida[1].pcm == b"\x01\x00" * 960 and d.bytes_pendentes == 0
    assert len(DecodificadorAudio().alimentar(fluxo)) == 2  # tudo de uma vez


def test_decodificador_audio_identico_ao_do_simulador():
    pcm = sim.gerar_pcm_senoide(0)
    assert codificar_pacote_audio(PacoteAudio(5, pcm)) == sim.codificar_pacote_audio(5, pcm)


@pytest.mark.parametrize(
    "cabecalho",
    [
        b"XXXX" + bytes(12),  # magic errado
        b"CCAU" + bytes(8) + (0).to_bytes(4, "big"),  # tamanho zero
        b"CCAU" + bytes(8) + (3).to_bytes(4, "big"),  # tamanho ímpar
        b"CCAU" + bytes(8) + (65_538).to_bytes(4, "big"),  # acima do máximo
    ],
)
def test_decodificador_audio_rejeita_invalidos(cabecalho):
    with pytest.raises(ErroProtocolo):
        DecodificadorAudio().alimentar(cabecalho)


def test_ler_audio_tolera_ausencia_e_lixo():
    assert proto.ler_audio({}).suportado is False
    assert proto.ler_audio({"audio": "x"}).suportado is False
    a = proto.ler_audio({"audio": {"ativo": True, "mudo": False, "taxa_hz": 48000, "canais": 1}})
    assert a.suportado and a.ativo and not a.mudo
    assert proto.cmd_config_audio(mudo=True) == {"tipo": "config_audio", "mudo": True}


# ----------------------------------------------------------- dispositivos
def test_eh_virtual_por_plataforma():
    assert disp.eh_virtual("CABLE Input (VB-Audio Virtual Cable)", "win32")
    assert not disp.eh_virtual("Alto-falantes (Realtek)", "win32")
    assert disp.eh_virtual("Null Output", "linux")
    assert not disp.eh_virtual("HDA Intel PCH", "linux")
    assert "VB-Cable" in disp.dica_virtual("win32") and "pactl load-module module-null-sink" in disp.dica_virtual("linux")


def _fake_sd(dispositivos, padrao=0):
    return SimpleNamespace(
        query_devices=lambda: dispositivos,
        query_hostapis=lambda: [{"name": "api"}],
        default=SimpleNamespace(device=[0, padrao]),
    )


def test_listar_saidas_filtra_entradas_apis_duplicadas_e_marca_virtual():
    devs = [
        {"name": "Alto-falantes", "max_output_channels": 2, "hostapi": 0},
        {"name": "Microfone", "max_output_channels": 0, "hostapi": 0},
        {"name": "CABLE Input", "max_output_channels": 2, "hostapi": 0},
        {"name": "CABLE Input", "max_output_channels": 2, "hostapi": 0},  # duplicado
        {"name": "Outra API", "max_output_channels": 2, "hostapi": 1},
    ]
    saidas = disp.listar_saidas(_fake_sd(devs, padrao=0), "win32")
    assert [s.nome for s in saidas] == ["Alto-falantes", "CABLE Input"]
    assert saidas[0].padrao and saidas[1].virtual and disp.existe_virtual(saidas)


def test_listar_saidas_sem_sounddevice_ou_com_falha_devolve_vazio(monkeypatch):
    monkeypatch.setattr(disp, "importar_sounddevice", lambda: None)
    assert disp.listar_saidas() == []

    def quebra():
        raise RuntimeError("PortAudio")

    assert disp.listar_saidas(SimpleNamespace(query_devices=quebra)) == []


def test_escolher_saida_prefere_salvo_depois_virtual_e_nunca_alto_falante_no_automatico():
    caixa = disp.DispositivoSaida("Caixa", 0, False, True)
    cabo = disp.DispositivoSaida("CABLE Input", 1, True)
    assert disp.escolher_saida([caixa, cabo]) is cabo
    assert disp.escolher_saida([caixa, cabo], "Caixa") is caixa  # escolha explícita vale
    assert disp.escolher_saida([caixa, cabo], "Sumiu") is cabo  # preferido ausente
    assert disp.escolher_saida([caixa]) is None  # sem virtual: não toca (evita eco)
    assert disp.escolher_saida([]) is None


# -------------------------------------------------------------- reprodutor
def test_reprodutor_sem_sounddevice_nao_da_crash_e_mede_nivel(monkeypatch):
    monkeypatch.setattr("celcam.audio.reprodutor.importar_sounddevice", lambda: None)
    r = ReprodutorAudio()
    assert not r.disponivel and r.iniciar() is False and "sounddevice" in r.erro
    r.escrever(sim.gerar_pcm_senoide(0))
    assert r.nivel > 0.05
    r.parar()
    assert r.nivel == 0.0


def test_reprodutor_dispositivo_que_falha_ao_abrir_nao_levanta():
    def abre(**_):
        raise OSError("dispositivo ocupado")

    r = ReprodutorAudio(SimpleNamespace(RawOutputStream=abre))
    assert r.iniciar(disp.DispositivoSaida("X", 3)) is False and "ocupado" in r.erro


def test_reprodutor_callback_entrega_pcm_e_completa_com_silencio():
    r = ReprodutorAudio(SimpleNamespace(RawOutputStream=lambda **kw: SimpleNamespace(start=lambda: None, stop=lambda: None, close=lambda: None)))
    assert r.iniciar()
    r.escrever(b"\x01\x00" * 10)
    saida = bytearray(40)
    r._callback(saida, 20, None, None)
    assert bytes(saida[:20]) == b"\x01\x00" * 10 and bytes(saida[20:]) == bytes(20)


def test_nivel_pico():
    assert nivel_pico(bytes(100)) == 0.0 and nivel_pico(b"") == 0.0
    assert nivel_pico(np.array([32767, -100], dtype="<i2").tobytes()) == pytest.approx(1.0, abs=1e-3)


@pytest.mark.parametrize(
    "ganho, esperado",
    [
        (0.0, [0, 0, 0, 0]),
        (0.5, [500, -500, 15000, -16384]),
        (1.0, [1000, -1000, 30000, -32768]),
        (2.0, [2000, -2000, 32767, -32768]),  # satura, sem estouro circular
    ],
)
def test_ganho_aplicado_na_saida(ganho, esperado):
    r = ReprodutorAudio(SimpleNamespace())
    r._stream = object()
    r.ganho = ganho
    r.escrever(np.array([1000, -1000, 30000, -32768], dtype="<i2").tobytes())
    saida = bytearray(8)
    r._callback(saida, 4, None, None)
    assert np.frombuffer(bytes(saida), dtype="<i2").tolist() == esperado


def test_niveis_rms_e_pico():
    r = ReprodutorAudio(SimpleNamespace())
    onda = (16384 * np.sin(2 * np.pi * np.arange(960) / 48)).astype("<i2")
    r.escrever(onda.tobytes())
    assert r.nivel == pytest.approx(0.5, abs=1e-3)
    assert r.nivel_rms == pytest.approx(0.5 / np.sqrt(2), abs=1e-3)
    r.escrever(b"")
    assert r.nivel == 0.0 and r.nivel_rms == 0.0


# ---------------------------------------------------------- atraso A/V
def test_atraso_retem_pcm_pelo_tempo_configurado():
    r = ReprodutorAudio(SimpleNamespace())
    r.atraso_ms = 100  # 100 ms = 9600 bytes a 48 kHz mono s16le
    bloco_a = np.full(4800, 1000, dtype="<i2").tobytes()
    bloco_b = np.full(4800, -1000, dtype="<i2").tobytes()
    assert r._processar(bloco_a) == b""  # ainda dentro da janela de atraso
    assert r._processar(bloco_b) == bloco_a  # sai exatamente o bloco de 100 ms atrás


def test_atraso_normaliza_para_passos_de_10_ms_entre_0_e_500():
    r = ReprodutorAudio(SimpleNamespace())
    esperados = {503: 500, 14: 10, 15: 20, -5: 0, 999: 500, 0: 0}
    for entrada, saida in esperados.items():
        r.atraso_ms = entrada
        assert r.atraso_ms == saida, entrada


def test_atraso_reduzido_libera_excedente_e_parar_zera_fila():
    r = ReprodutorAudio(SimpleNamespace())
    r.atraso_ms = 100
    r._processar(np.full(9600, 500, dtype="<i2").tobytes())  # 200 ms de entrada: 100 ms retidos
    r.atraso_ms = 0
    assert len(r._processar(b"")) == 9600  # reduzir o atraso libera o que estava retido
    r.atraso_ms = 100
    r._processar(np.full(4800, 7, dtype="<i2").tobytes())
    r.parar()
    assert r._processar(b"") == b""  # parar esvazia a fila (sem eco de conexão anterior)


def test_atraso_zero_e_bit_a_bit():
    r = ReprodutorAudio(SimpleNamespace())
    pcm = np.random.default_rng(3).integers(-32768, 32768, 960).astype("<i2").tobytes()
    assert r.atraso_ms == 0 and r._processar(pcm) == pcm


# -------------------------------------------------------------- noise gate
def _tom(amplitude, n=9600):
    return (amplitude * np.sin(2 * np.pi * np.arange(n) / 48)).astype("<i2")


def test_gate_atenua_ruido_abaixo_do_limiar_e_deixa_passar_sinal():
    ruido = np.random.default_rng(1).integers(-40, 41, 9600).astype("<i2")  # ~ -62 dBFS
    assert not NoiseGate().processar(ruido).any()
    tom = _tom(8000)
    saida = NoiseGate().processar(tom)
    assert np.array_equal(saida[960:], tom[960:]) and saida.dtype == tom.dtype
    assert abs(int(saida[13])) < abs(int(tom[13]))  # ataque em rampa


def test_gate_sem_descontinuidade_na_fronteira_de_blocos():
    sinal = np.concatenate([_tom(8000), _tom(40, 24000), _tom(8000)])
    inteiro = NoiseGate().processar(sinal)
    gate = NoiseGate()
    cortes = [0, 7, 340, 1300, 9601, 15000, 33599, sinal.size]
    fatiado = np.concatenate([gate.processar(sinal[a:b]) for a, b in zip(cortes, cortes[1:])])
    assert np.array_equal(inteiro, fatiado)
    assert np.abs(np.diff(NoiseGate().processar(np.full(24000, 8000, dtype="<i2")).astype(int))).max() <= 40


def test_gate_estereo_intercalado_usa_o_mesmo_ganho_nos_dois_canais():
    quadros = np.column_stack([_tom(8000, 960), np.full(960, 30, dtype="<i2")]).reshape(-1)
    saida = NoiseGate(canais=2).processar(quadros).reshape(-1, 2)
    assert np.all(saida[480:, 1] == 30)  # canal fraco segue aberto junto com o forte


def test_reprodutor_gate_desligado_e_bit_a_bit_e_zera_estado():
    r = ReprodutorAudio(SimpleNamespace())
    pcm = np.random.default_rng(2).integers(-32768, 32768, 960).astype("<i2").tobytes()
    assert r.noise_gate is False and r._processar(pcm) == pcm
    ruido = _tom(40, 960).tobytes()
    aberto = _tom(8000, 960).tobytes()
    r.noise_gate = True
    for zerar in (r.parar, r.reiniciar_filtros, lambda: (setattr(r, "noise_gate", False), setattr(r, "noise_gate", True))):
        r._processar(aberto)
        assert any(r._processar(ruido))  # sustentação mantém aberto
        zerar()
        assert not any(r._processar(ruido)) and r.nivel == 0.0 and r.noise_gate


def test_controlador_zera_gate_ao_reconectar():
    c = ControladorAudio(reprodutor=ReprodutorAudio(SimpleNamespace()))
    c.noise_gate = True
    c.reprodutor._processar(_tom(8000, 960).tobytes())
    c._ao_status(True, "")
    assert not any(c.reprodutor._processar(_tom(40, 960).tobytes()))


# ------------------------------------------------------------------ perfil
def _estado_audio(**audio):
    bloco = {"ativo": False, "mudo": False, "taxa_hz": 48000, "canais": 1}
    bloco.update(audio)
    return {"dispositivo": {"modelo": "S24"}, "audio": bloco}


def test_perfil_salva_audio_e_reaplica_so_o_que_difere(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    assert repo.salvar_estado(_estado_audio(ativo=True, mudo=True))
    assert repo.carregar("S24")["audio_ativo"] is True
    cmds = repo.comandos_reaplicacao(_estado_audio())
    assert cmds == [proto.cmd_config_audio(ativo=True, mudo=True)]
    assert repo.comandos_reaplicacao(_estado_audio(ativo=True)) == [proto.cmd_config_audio(mudo=True)]
    assert repo.comandos_reaplicacao(_estado_audio(ativo=True, mudo=True)) == []


def test_perfil_sem_bloco_audio_ignora_audio(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    repo.salvar_estado(_estado_audio(ativo=True))
    antigo = {"dispositivo": {"modelo": "S24"}}  # servidor antigo
    assert repo.comandos_reaplicacao(antigo) == []
    repo.salvar_estado(antigo)
    assert "audio_ativo" not in repo.carregar("S24")


def test_perfil_dispositivo_de_audio_sobrevive_a_salvar_estado(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    est = _estado_audio()
    assert repo.dispositivo_audio(est) is None
    repo.definir_dispositivo_audio(est, "CABLE Input")
    repo.salvar_estado(est)
    assert repo.dispositivo_audio(est) == "CABLE Input"
    repo.definir_dispositivo_audio(est, None)
    assert repo.dispositivo_audio(est) is None


@pytest.mark.parametrize(
    "bruto, esperado",
    [('"abc"', 100), ("true", 100), ("NaN", 100), ("Infinity", 100), ("null", 100), ("-5", 0), ("999", 200), ("150", 150)],
)
def test_perfil_limita_ganho_no_carregamento(tmp_path, bruto, esperado):
    (tmp_path / "perfil.json").write_text(
        '{"versao": 1, "perfis": {"S24": {"audio_ganho": %s}}}' % bruto, encoding="utf-8"
    )
    assert RepositorioPerfis(tmp_path).ganho_audio(_estado_audio()) == esperado


def test_perfil_ganho_sobrevive_a_salvar_estado_e_volta_ao_restaurar(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    est = _estado_audio()
    assert repo.ganho_audio(est) == 100
    repo.definir_ganho_audio(est, 160)
    repo.salvar_estado(est)
    assert repo.ganho_audio(est) == 160
    repo.comandos_restaurar_padrao(est)
    assert repo.ganho_audio(est) == 100


def test_perfil_noise_gate_padrao_desligado_persiste_e_restaura(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    est = _estado_audio()
    (tmp_path / "perfil.json").write_text('{"versao": 1, "perfis": {"S24": {"audio_ganho": 120}}}', encoding="utf-8")
    assert repo.noise_gate_audio(est) is False  # perfil antigo
    repo.definir_noise_gate_audio(est, True)
    repo.salvar_estado(est)
    assert repo.noise_gate_audio(est) is True
    repo.comandos_restaurar_padrao(est)
    assert repo.noise_gate_audio(est) is False


def test_painel_noise_gate_emite_so_por_acao_do_usuario(app):
    from celcam.ui.painel_controles import PainelControles

    p = PainelControles()
    emitidos = []
    p.audio_noise_gate_alterado.connect(emitidos.append)
    assert not p.chk_noise_gate.isChecked()
    p.definir_noise_gate_audio(True)
    assert p.chk_noise_gate.isChecked() and emitidos == []
    p.setEnabled(True)  # o painel nasce desabilitado até a conexão
    p.chk_noise_gate.click()
    assert emitidos == [False]


def test_painel_ganho_emite_so_por_acao_do_usuario(app):
    from celcam.ui.painel_controles import PainelControles

    p = PainelControles()
    ganhos = []
    p.audio_ganho_alterado.connect(ganhos.append)
    p.definir_ganho_audio(150)
    assert p.slider_audio_ganho.valor.text() == "150%" and not p.slider_audio_ganho._timer.isActive()
    p.slider_audio_ganho.slider.setValue(70)
    p.slider_audio_ganho._timer.timeout.emit()
    assert ganhos == [70]


def test_perfil_atraso_audio_padrao_limita_persiste_e_sobrevive_a_salvar_estado(tmp_path):
    repo = RepositorioPerfis(tmp_path)
    est = _estado_audio()
    assert repo.atraso_audio(est) == 0
    repo.definir_atraso_audio(est, 230)
    repo.salvar_estado(est)
    assert repo.atraso_audio(est) == 230
    for bruto, esperado in (('"x"', 0), ("true", 0), ("999", 500), ("233", 230), ("-4", 0)):
        (tmp_path / "perfil.json").write_text('{"versao": 1, "perfis": {"S24": {"audio_atraso_ms": %s}}}' % bruto, encoding="utf-8")
        assert repo.atraso_audio(est) == esperado, bruto


def test_painel_atraso_reflete_salvo_e_emite_so_por_acao_do_usuario(app):
    from celcam.ui.painel_controles import PainelControles

    p = PainelControles()
    atrasos = []
    p.audio_atraso_alterado.connect(atrasos.append)
    p.definir_atraso_audio(150)
    assert p.slider_audio_atraso.valor.text() == "150 ms" and not p.slider_audio_atraso._timer.isActive()
    p.slider_audio_atraso.slider.setValue(20)
    p.slider_audio_atraso._timer.timeout.emit()
    assert atrasos == [200]


# ------------------------------------------------------------------- ponte
def test_ponte_adb_encaminha_video_controle_e_audio(monkeypatch):
    chamadas = []
    ponte = PonteAdb(caminho_adb="adb")
    monkeypatch.setattr(
        ponte, "_executar", lambda args: chamadas.append(args) or subprocess.CompletedProcess(args, 0, "", "")
    )
    assert ponte._fazer_forward("ABC") == ""
    portas = [a[3] for a in chamadas]
    assert portas == ["tcp:5544", "tcp:5545", "tcp:5546"]


# ---------------------------------------------------------------------- UI
@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    from celcam.ui import tema

    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(tema.FOLHA_ESTILO)
    return a


def test_painel_audio_reflete_estado_e_emite_comandos(app):
    from celcam.ui.painel_controles import PainelControles

    p = PainelControles()
    comandos = []
    p.comando.connect(comandos.append)
    p.aplicar_estado(_estado_audio(ativo=True, mudo=True))
    assert p.btn_audio_ativo.isChecked() and p.btn_audio_mudo.isChecked() and p.btn_audio_mudo.isEnabled()
    p.btn_audio_mudo.click()
    assert comandos[-1] == proto.cmd_config_audio(mudo=False)
    assert p.btn_audio_mudo.isChecked()  # só muda quando o celular confirmar
    p.aplicar_estado(_estado_audio())
    assert not p.btn_audio_mudo.isEnabled()
    p.aplicar_estado({"dispositivo": {"modelo": "velho"}})  # sem bloco audio
    assert not p.btn_audio_ativo.isEnabled() and "áudio" in p.lbl_audio_status.text()


def test_painel_audio_lista_dispositivos_e_dica(app):
    from celcam.ui.painel_controles import PainelControles

    p = PainelControles()
    escolhidos = []
    p.audio_dispositivo_alterado.connect(escolhidos.append)
    p.definir_saidas_audio([("Caixa", False), ("CABLE Input", True)], "CABLE Input", "instale o VB-Cable")
    assert p.combo_audio_dispositivo.count() == 3 and p.combo_audio_dispositivo.currentData() == "CABLE Input"
    assert not p.lbl_audio_dica.isHidden() and "VB-Cable" in p.lbl_audio_dica.text()
    p.combo_audio_dispositivo.setCurrentIndex(1)
    p.combo_audio_dispositivo.activated.emit(1)
    assert escolhidos == ["Caixa"]
    p.definir_saidas_audio([("Caixa", False)], None, "")
    assert p.lbl_audio_dica.isHidden()
    p.definir_nivel_audio(0.5, "recebendo")
    assert p.barra_audio.value() == 50 and p.lbl_audio_nivel.text() == "50%"


# --------------------------------------------------------------------- E2E
class _ReprodutorFalso(ReprodutorAudio):
    """Grava o PCM recebido; faz de conta que tem uma saída aberta."""

    def __init__(self):
        super().__init__(SimpleNamespace())
        self.gravado = bytearray()

    def iniciar(self, dispositivo=None):
        self._stream = object()
        return True

    def escrever(self, pcm):
        super().escrever(pcm)
        self.gravado += pcm


def _esperar(cond, limite_s=5.0):
    fim = time.monotonic() + limite_s
    while time.monotonic() < fim:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def celular():
    with sim.SimuladorCelular("127.0.0.1", 0, 0, porta_audio=0, video=(640, 480, 24, 2000)) as s:
        yield s


def _controlador():
    c = ControladorAudio(reprodutor=_ReprodutorFalso())
    c.saidas = [disp.DispositivoSaida("CABLE Input", 1, True)]
    return c


def test_e2e_recebe_senoide_e_mudo_vira_silencio(celular):
    c = _controlador()
    celular.estado.audio_ativo = True
    c.iniciar("127.0.0.1", celular.porta_audio)
    try:
        assert _esperar(lambda: len(c.reprodutor.gravado) >= 1920 * 5)
        assert c.status == "recebendo" and c.nivel > 0.05
        pcm = np.frombuffer(bytes(c.reprodutor.gravado[:1920 * 5]), dtype="<i2")
        assert np.abs(pcm).max() > 1000
        celular.estado.audio_mudo = True
        marca = len(c.reprodutor.gravado) + 1920 * 3  # descarta pacotes já em trânsito
        assert _esperar(lambda: len(c.reprodutor.gravado) >= marca + 1920 * 5)
        cauda = np.frombuffer(bytes(c.reprodutor.gravado[marca : marca + 1920 * 5]), dtype="<i2")
        assert not cauda.any() and c.nivel == 0.0
    finally:
        c.parar()
    assert c.status == "desligado" and not c.ativo


def test_e2e_sem_saida_segura_nao_toca_mas_mede_nivel(celular):
    c = ControladorAudio(reprodutor=ReprodutorAudio(SimpleNamespace(RawOutputStream=lambda **_: pytest.fail("não deveria abrir"))))
    c.saidas = [disp.DispositivoSaida("Caixa", 0, False, True)]  # sem virtual
    celular.estado.audio_ativo = True
    c.iniciar("127.0.0.1", celular.porta_audio)
    try:
        assert _esperar(lambda: c.nivel > 0.05)
        assert "evita eco" in c.status
    finally:
        c.parar()


def test_e2e_reconecta_quando_o_servidor_cai():
    s1 = sim.SimuladorCelular("127.0.0.1", 0, 0, porta_audio=0, video=(640, 480, 24, 2000))
    s1.iniciar()
    c = _controlador()
    s1.estado.audio_ativo = True
    c.iniciar("127.0.0.1", s1.porta_audio)
    try:
        assert _esperar(lambda: len(c.reprodutor.gravado) > 0)
        porta = s1.porta_audio
        s1.parar()
        assert _esperar(lambda: c.status == "conectando")  # perdeu a conexão, tentando de novo
        s2 = sim.SimuladorCelular("127.0.0.1", 0, 0, porta_audio=porta, video=(640, 480, 24, 2000))
        try:
            s2.iniciar()
            s2.estado.audio_ativo = True
            antes = len(c.reprodutor.gravado)
            assert _esperar(lambda: len(c.reprodutor.gravado) > antes, 8.0)
        finally:
            s2.parar()
    finally:
        c.parar()
