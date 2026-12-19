"""Configuração comum: Qt sem janela real (offscreen) para os testes de UI."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
from pathlib import Path

# o simulador de celular vive em scripts/ (fora do pacote celcam)
_SCRIPTS = str(Path(__file__).resolve().parents[2] / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)


import pytest


@pytest.fixture(autouse=True)
def _dados_usuario_isolados(tmp_path, monkeypatch):
    """Nunca grava perfis no diretório de dados real do usuário durante os testes."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


@pytest.fixture(autouse=True)
def _sem_atalhos_globais_reais(monkeypatch):
    """Nenhum teste registra hotkeys de verdade (inclusive os que constroem a janela)."""
    monkeypatch.setattr("celcam.ui.atalhos_globais._carregar_user32", lambda: None)
