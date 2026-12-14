"""Testes da bandeja do sistema: minimizar oculta, restaurar pelo ícone/ação e X encerra de vez."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from celcam.ui.janela_principal import JanelaPrincipal


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _janela(monkeypatch, bandeja_disponivel: bool) -> JanelaPrincipal:
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: bandeja_disponivel))
    return JanelaPrincipal(usar_webcam=False, iniciar_servicos=False)


def _processar(app) -> None:
    for _ in range(3):
        app.processEvents()


def test_minimizar_oculta_janela_e_mantem_icone(app, monkeypatch):
    j = _janela(monkeypatch, True)
    j.show()
    assert j.bandeja is not None and j.bandeja.isVisible()
    j.setWindowState(Qt.WindowState.WindowMinimized)
    _processar(app)
    assert not j.isVisible()
    assert j.bandeja.isVisible()
    j.close()


def test_restaurar_pelo_icone_e_pela_acao(app, monkeypatch):
    j = _janela(monkeypatch, True)
    j.show()
    j.setWindowState(Qt.WindowState.WindowMinimized)
    _processar(app)
    assert not j.isVisible()
    j.bandeja.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    assert j.isVisible() and not j.isMinimized()

    j.setWindowState(Qt.WindowState.WindowMinimized)
    _processar(app)
    assert not j.isVisible()
    j._acao_abrir.trigger()
    assert j.isVisible() and not j.isMinimized()
    j.close()


def test_sem_bandeja_minimiza_normalmente(app, monkeypatch):
    j = _janela(monkeypatch, False)
    j.show()
    assert j.bandeja is None
    j.setWindowState(Qt.WindowState.WindowMinimized)
    _processar(app)
    assert j.isMinimized()
    j.close()


def test_fechar_encerra_de_vez(app, monkeypatch):
    j = _janela(monkeypatch, True)
    chamadas = []
    monkeypatch.setattr(j, "_encerrar_adaptador", lambda: chamadas.append("adaptador"))
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: chamadas.append("quit")))
    j.show()
    assert j.close()
    assert not j.isVisible()
    assert not j.bandeja.isVisible()
    assert "adaptador" in chamadas and "quit" in chamadas
    assert not j._timer_telemetria.isActive()


def test_sair_do_menu_encerra_limpo(app, monkeypatch):
    j = _janela(monkeypatch, True)
    chamadas = []
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: chamadas.append("quit")))
    j.show()
    j._acao_sair.trigger()
    assert not j.isVisible()
    assert not j.bandeja.isVisible()
    assert "quit" in chamadas
