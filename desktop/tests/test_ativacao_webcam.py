"""Fluxo de ativação da webcam virtual em 1 clique (UnityCapture + regsvr32 elevado)."""

import hashlib
import os
import sys
import time
from pathlib import Path, PureWindowsPath

import pytest
from PySide6.QtWidgets import QApplication

from celcam.ui import tema
from celcam.ui import janela_principal as jp
from celcam.video import ativacao_webcam as at
from celcam.video.webcam_virtual import EstadoWebcam, StatusWebcam


def fazer_dlls(pasta: Path, com32=True) -> at.DllsUnityCapture:
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / at.DLL_64).write_bytes(b"64")
    if com32:
        (pasta / at.DLL_32).write_bytes(b"32")
    return at.DllsUnityCapture(pasta / at.DLL_64, pasta / at.DLL_32 if com32 else None)


ATIVA = StatusWebcam(EstadoWebcam.ATIVA, backend="unitycapture", dispositivo="Unity Video Capture")
INDISP = StatusWebcam(EstadoWebcam.INDISPONIVEL, mensagem="x")


def ativar(reabrir, elevar=None, dlls="ok", windows=True, tentativas=3):
    chamadas = []

    def elevar_falso(arquivo, params):
        chamadas.append((arquivo, params))
        return 0

    resultado = at.ativar_webcam_virtual(
        reabrir,
        elevar=elevar or elevar_falso,
        localizar=lambda: at.DllsUnityCapture(Path("C:/x/UnityCaptureFilter64.dll"), Path("C:/x/UnityCaptureFilter32.dll"))
        if dlls == "ok" else None,
        windows=lambda: windows,
        mfvcam=lambda: None,
        tentativas=tentativas,
        dormir=lambda s: None,
    )
    return resultado, chamadas


# ------------------------------------------------------------------ localização / cópia
def test_localizar_dlls_procura_nas_pastas_candidatas(tmp_path):
    assert at.localizar_dlls([tmp_path / "nada"]) is None
    dlls = fazer_dlls(tmp_path / "unitycapture", com32=False)
    achado = at.localizar_dlls([tmp_path / "nada", tmp_path / "unitycapture"])
    assert achado == dlls and achado.dll32 is None


def test_parametros_copiam_para_pasta_protegida_conferem_hash_e_so_entao_registram(tmp_path):
    dlls = fazer_dlls(tmp_path / "origem")
    destino = tmp_path / "estavel"
    p = at.montar_parametros_cmd(dlls, r"C:\Windows", destino)
    assert p.index("icacls.exe") < p.index("copy /y") < p.index("findstr.exe") < p.index("regsvr32.exe")
    assert hashlib.sha256(b"64").hexdigest() in p and hashlib.sha256(b"32").hexdigest() in p
    assert f'/s "{destino / at.DLL_64}"' in p and f'/s "{dlls.dll64}"' not in p


def test_pasta_estavel_fica_em_program_files(monkeypatch):
    monkeypatch.setenv("ProgramFiles", "PF")
    assert at.pasta_estavel() == Path("PF") / "CelCamPro" / "unitycapture"
    assert at.pasta_estavel_mfvcam() == Path("PF") / "CelCamPro" / "mfvcam"


def test_parametros_registram_32_e_depois_64_com_regsvr32_silencioso():
    dlls = at.DllsUnityCapture(Path(r"C:\d\UnityCaptureFilter64.dll"), Path(r"C:\d\UnityCaptureFilter32.dll"))
    p = at.montar_parametros_cmd(dlls, r"C:\Windows")
    assert p.startswith('/c "') and p.endswith('"')
    assert p.index(r"SysWOW64\regsvr32.exe") < p.index(r"System32\regsvr32.exe")  # 64 bits é o último (exit code)
    assert p.count("/s") == 2 and r"C:\d\UnityCaptureFilter32.dll" in p
    assert "SysWOW64" not in at.montar_parametros_cmd(at.DllsUnityCapture(dlls.dll64, None), r"C:\Windows")


# ------------------------------------------------------------------ fluxo de ativação
def test_ativacao_ok_registra_elevado_e_reabre_a_camera():
    abertas = []

    def reabrir():
        abertas.append(1)
        return ATIVA

    r, chamadas = ativar(reabrir)
    assert r.sucesso and len(abertas) == 1
    assert chamadas[0][0].lower().endswith("cmd.exe") and "regsvr32.exe" in chamadas[0][1]


def test_ativacao_reabre_com_tentativas_ate_o_windows_publicar_o_dispositivo():
    estados = iter([INDISP, INDISP, ATIVA])
    r, _ = ativar(lambda: next(estados), tentativas=4)
    assert r.sucesso


def test_ativacao_driver_registrado_mas_camera_nao_abre():
    r, _ = ativar(lambda: INDISP, tentativas=2)
    assert not r.sucesso and "reabra" in r.mensagem.lower()


def test_ativacao_uac_recusado_nao_levanta_e_nao_tenta_reabrir():
    def negar(*a):
        raise at.ErroElevacao("negado", cancelado=True)

    abertas = []
    r, _ = ativar(lambda: abertas.append(1), elevar=negar)
    assert not r.sucesso and "permissão" in r.mensagem.lower() and abertas == []


def test_ativacao_regsvr32_com_erro_e_excecao_inesperada_viram_mensagem():
    r, _ = ativar(lambda: ATIVA, elevar=lambda *a: 5)
    assert not r.sucesso and "5" in r.mensagem

    def estourar(*a):
        raise RuntimeError("boom")

    r2, _ = ativar(lambda: ATIVA, elevar=estourar)
    assert not r2.sucesso and "boom" in r2.mensagem


def test_ativacao_sem_dlls_ou_fora_do_windows_falha_graciosamente():
    r, ch = ativar(lambda: ATIVA, dlls=None)
    assert not r.sucesso and ch == []
    r2, ch2 = ativar(lambda: ATIVA, windows=False)
    assert not r2.sucesso and ch2 == []


# ------------------------------------------------------------------ UI (banner + botão)
@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(tema.FOLHA_ESTILO)
    return a


def esperar(app, cond, tempo=8.0):
    fim = time.monotonic() + tempo
    while time.monotonic() < fim:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    app.processEvents()
    return cond()


class WebcamFalsa:
    """Começa indisponível; ``iniciar`` passa a ATIVA depois que o 'driver' é registrado."""

    def __init__(self):
        self.status = INDISP
        self.registrado = False
        self.iniciadas = []

    def iniciar(self, l, a, fps):
        self.iniciadas.append((l, a, fps))
        self.status = ATIVA if self.registrado else INDISP
        return self.status

    def reconfigurar(self, l, a, fps):
        return self.status

    def enviar(self, img):
        return False

    def parar(self):
        pass


def test_banner_amigavel_com_botao_ativar_e_reabre_na_mesma_sessao(app, monkeypatch):
    monkeypatch.setattr(jp.ativacao_webcam, "ativacao_disponivel", lambda: True)
    webcam = WebcamFalsa()

    def ativar_falso(reabrir, **kw):
        webcam.registrado = True          # simula o regsvr32 elevado
        status = reabrir()
        return at.ResultadoAtivacao(status.ativa, "ok")

    monkeypatch.setattr(jp.ativacao_webcam, "ativar_webcam_virtual", ativar_falso)
    janela = jp.JanelaPrincipal(usar_webcam=True, iniciar_servicos=False)
    janela.webcam = webcam
    janela._iniciar_webcam(30)
    assert esperar(app, lambda: janela.btn_ativar_webcam.isVisibleTo(janela))
    texto = janela.lbl_banner.text()
    assert "ainda não está ativada" in texto and "continuam funcionando" in texto
    assert "unitycapture:" not in texto  # nada de erro técnico no banner

    assert janela.btn_ativar_webcam.text() == "Ativar Webcam Virtual"
    janela.btn_ativar_webcam.click()
    assert esperar(app, lambda: "Webcam virtual ativa" in janela.lbl_banner.text())
    assert not janela.btn_ativar_webcam.isVisibleTo(janela)
    assert webcam.iniciadas[-1][:2] == (janela.largura_saida, janela.altura_saida)
    janela.close()


def test_ativacao_que_falha_mantem_app_funcionando_e_mostra_motivo(app, monkeypatch):
    monkeypatch.setattr(jp.ativacao_webcam, "ativacao_disponivel", lambda: True)
    monkeypatch.setattr(
        jp.ativacao_webcam, "ativar_webcam_virtual", lambda reabrir, **kw: at.ResultadoAtivacao(False, "Permissão negada.")
    )
    janela = jp.JanelaPrincipal(usar_webcam=True, iniciar_servicos=False)
    janela.webcam = WebcamFalsa()
    janela._iniciar_webcam(30)
    assert esperar(app, lambda: janela.btn_ativar_webcam.isVisibleTo(janela))
    janela.btn_ativar_webcam.click()
    assert esperar(app, lambda: "Permissão negada." in janela.lbl_banner.text())
    assert janela.btn_ativar_webcam.isEnabled() and janela.btn_ativar_webcam.isVisibleTo(janela)
    assert "continuam funcionando" in janela.lbl_banner.text()
    janela.close()


def test_sem_dlls_embutidas_mantem_banner_tecnico_sem_botao(app, monkeypatch):
    monkeypatch.setattr(jp.ativacao_webcam, "ativacao_disponivel", lambda: False)
    janela = jp.JanelaPrincipal(usar_webcam=True, iniciar_servicos=False)
    janela.webcam._backends = []
    janela._iniciar_webcam(30)
    assert esperar(app, lambda: "indisponível" in janela.lbl_banner.text())
    assert not janela.btn_ativar_webcam.isVisibleTo(janela)
    janela.close()


# ------------------------------------------------------------------ Windows 11: mfvcam
def test_parametros_mfvcam_copiam_para_pasta_legivel_e_registram_de_la():
    p = at.montar_parametros_cmd_mfvcam(
        PureWindowsPath(r"C:\Users\x\app\_internal\mfvcam\celcam_mfvcam.dll"), PureWindowsPath(r"C:\ProgramData\CelCamPro\mfvcam"), r"C:\Windows"
    )
    assert p.startswith('/c "') and p.endswith('"')
    assert p.index("copy /y") < p.index("regsvr32.exe")
    assert r'/s "C:\ProgramData\CelCamPro\mfvcam\celcam_mfvcam.dll"' in p  # registra a cópia, não a origem
    assert r"C:\Windows\System32\regsvr32.exe" in p and "SysWOW64" not in p


def ativar_win11(reabrir, elevar, dlls_unity=True):
    return at.ativar_webcam_virtual(
        reabrir,
        elevar=elevar,
        localizar=lambda: at.DllsUnityCapture(Path("C:/x/UnityCaptureFilter64.dll"), None) if dlls_unity else None,
        windows=lambda: True,
        mfvcam=lambda: Path(r"C:\app\celcam_mfvcam.dll"),
        destino_mfvcam=lambda: Path(r"C:\ProgramData\CelCamPro\mfvcam"),
        tentativas=2,
        dormir=lambda s: None,
    )


def test_win11_registra_mfvcam_e_nao_toca_no_unitycapture_quando_abre():
    chamadas = []
    r = ativar_win11(lambda: ATIVA, lambda a, p: chamadas.append(p) or 0)
    assert r.sucesso and len(chamadas) == 1 and "celcam_mfvcam.dll" in chamadas[0]


def test_win11_cai_para_unitycapture_se_mfvcam_falha_ou_nao_abre():
    chamadas = []
    r = ativar_win11(lambda: ATIVA, lambda a, p: chamadas.append(p) or (1 if "mfvcam" in p else 0))
    assert r.sucesso and len(chamadas) == 2 and "UnityCaptureFilter64.dll" in chamadas[1]

    estados = iter([INDISP, INDISP, ATIVA])
    chamadas.clear()
    r2 = ativar_win11(lambda: next(estados), lambda a, p: chamadas.append(p) or 0)
    assert r2.sucesso and len(chamadas) == 2


def test_win11_uac_recusado_nao_tenta_fallback():
    def negar(*a):
        raise at.ErroElevacao("negado", cancelado=True)

    r = ativar_win11(lambda: ATIVA, negar)
    assert not r.sucesso and "permissão" in r.mensagem.lower()
