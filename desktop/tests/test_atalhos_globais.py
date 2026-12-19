"""Atalhos globais com ``user32`` falso: registro, falhas, despacho do WM_HOTKEY e ligação com a janela."""

import ctypes
import logging
from ctypes import wintypes

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from celcam.perfil import RepositorioPerfis
from celcam.rede import protocolo as proto
from celcam.ui import atalhos_globais as ag
from celcam.ui.janela_principal import JanelaPrincipal


class User32Falso:
    def __init__(self, recusadas: str = "") -> None:
        self.recusadas = recusadas
        self.registros: list[tuple] = []
        self.liberados: list[int] = []

    def RegisterHotKey(self, hwnd, ident, modificadores, vk):  # noqa: N802
        self.registros.append((hwnd, ident, modificadores, vk))
        return 0 if chr(vk) in self.recusadas else 1

    def UnregisterHotKey(self, hwnd, ident):  # noqa: N802
        self.liberados.append(ident)
        return 1


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _disparar(app, atalhos, nome: str, tipo: bytes = b"windows_generic_MSG"):
    msg = wintypes.MSG()
    msg.message, msg.wParam = ag.WM_HOTKEY, ag.ATALHOS[nome][0]
    resultado = atalhos.nativeEventFilter(tipo, ctypes.addressof(msg))
    app.processEvents()
    return resultado


def _acoes(chamadas):
    return {nome: (lambda n=nome: chamadas.append(n)) for nome in ag.ATALHOS}


def test_registra_ctrl_alt_sem_repeticao_e_libera_uma_vez(app):
    u32 = User32Falso()
    atalhos = ag.AtalhosGlobais(_acoes([]), user32=u32)
    assert atalhos.ativar() == []
    assert atalhos.ativar() == []  # idempotente
    assert [chr(r[3]) for r in u32.registros] == ["C", "M", "P", "U"]
    assert all(r[0] is None and r[2] == 0x4000 | 0x0002 | 0x0001 for r in u32.registros)
    atalhos.desativar()
    atalhos.desativar()
    assert sorted(u32.liberados) == sorted(r[1] for r in u32.registros)


@pytest.mark.parametrize("tipo", [b"windows_generic_MSG", b"windows_dispatcher_MSG"])
def test_wm_hotkey_chama_a_acao(app, tipo):
    chamadas = []
    atalhos = ag.AtalhosGlobais(_acoes(chamadas), user32=User32Falso())
    atalhos.ativar()
    for nome in ag.ATALHOS:
        assert _disparar(app, atalhos, nome, tipo) == (True, 0)
    assert chamadas == list(ag.ATALHOS)
    atalhos.desativar()
    assert _disparar(app, atalhos, "pausar", tipo) == (False, 0)
    assert chamadas == list(ag.ATALHOS)


def test_falha_de_registro_vai_para_o_log_e_nao_derruba(app, caplog):
    u32 = User32Falso(recusadas="M")
    atalhos = ag.AtalhosGlobais(_acoes([]), user32=u32)
    with caplog.at_level(logging.WARNING):
        assert atalhos.ativar() == ["Ctrl+Alt+M"]
    assert "Ctrl+Alt+M" in caplog.text
    atalhos.desativar()
    assert ag.ATALHOS["espelho"][0] not in u32.liberados
    assert len(u32.liberados) == 3


def test_sem_user32_e_no_op(app):
    atalhos = ag.AtalhosGlobais(_acoes([]))  # conftest: sem user32, como fora do Windows
    assert not atalhos.disponivel
    assert atalhos.ativar() == []
    atalhos.desativar()


def _janela(monkeypatch, u32, repo) -> JanelaPrincipal:
    monkeypatch.setattr(ag, "_carregar_user32", lambda: u32)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    return JanelaPrincipal(usar_webcam=False, iniciar_servicos=False, perfis=repo)


def test_janela_menu_persiste_e_fechamento_libera(app, monkeypatch, tmp_path):
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: None))
    repo = RepositorioPerfis(tmp_path)
    assert repo.salvar_cena("Aula", {"grid": "tercos"})
    u32 = User32Falso()
    janela = _janela(monkeypatch, u32, repo)
    assert janela._acao_atalhos.isChecked() and len(u32.registros) == 4
    janela._acao_atalhos.trigger()
    assert len(u32.liberados) == 4
    assert not repo.atalhos_globais()
    assert repo.listar_cenas() == ["Aula"]
    janela.close()

    u32 = User32Falso()
    janela = _janela(monkeypatch, u32, repo)
    assert not janela._acao_atalhos.isChecked() and u32.registros == []
    janela._acao_atalhos.trigger()
    assert repo.atalhos_globais() and len(u32.registros) == 4
    janela.close()
    assert len(u32.liberados) == 4


def test_atalhos_usam_os_caminhos_dos_controles_com_janela_oculta(app, monkeypatch, tmp_path):
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: None))
    janela = _janela(monkeypatch, User32Falso(), RepositorioPerfis(tmp_path))
    enviados = []
    monkeypatch.setattr(janela, "enviar_comando", enviados.append)
    janela.hide()

    _disparar(app, janela.atalhos_globais, "pausar")
    assert janela._pausado and janela.btn_pausar.isChecked() and janela._acao_pausar.isChecked()
    _disparar(app, janela.atalhos_globais, "pausar")
    assert not (janela._pausado or janela.btn_pausar.isChecked() or janela._acao_pausar.isChecked())

    _disparar(app, janela.atalhos_globais, "mudo")  # sem canal de áudio: nada é enviado
    assert enviados == []
    janela._estado = {"audio": {"ativo": True, "mudo": False}}
    for nome in ("inverter_camera", "espelho", "mudo"):
        _disparar(app, janela.atalhos_globais, nome)
    assert enviados == [
        proto.cmd_inverter_camera(),
        proto.cmd_alternar_espelho("horizontal"),
        proto.cmd_config_audio(mudo=True),
    ]
    janela.close()
