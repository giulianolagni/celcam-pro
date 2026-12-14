"""Configuração comum: Qt sem janela real (offscreen) para os testes de UI."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
