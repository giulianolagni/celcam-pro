"""Atalhos globais do Windows (``RegisterHotKey``): funcionam com a janela sem foco ou oculta na bandeja.

Sem dependências externas (ctypes). Fora do Windows tudo é no-op, e falhas de registro
(combinação já usada por outro programa) só vão para o log.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Callable, Mapping
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QTimer

log = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000  # segurar a tecla dispara uma vez só
MODIFICADORES = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT

# nome da ação -> (id do hotkey, tecla usada com Ctrl+Alt)
ATALHOS = {
    "inverter_camera": (0xA001, "C"),
    "espelho": (0xA002, "M"),
    "pausar": (0xA003, "P"),
    "mudo": (0xA004, "U"),
}


def _carregar_user32():
    """``user32`` no Windows (instância própria, para guardar o código de erro); ``None`` nos demais."""
    if not sys.platform.startswith("win"):
        return None
    try:
        return ctypes.WinDLL("user32", use_last_error=True)
    except OSError:
        log.warning("user32 indisponível: atalhos globais desativados", exc_info=True)
        return None


class AtalhosGlobais(QAbstractNativeEventFilter):
    """Registra os atalhos e chama ``acoes[nome]()`` quando o Windows entrega ``WM_HOTKEY``."""

    def __init__(self, acoes: Mapping[str, Callable[[], object]], user32=None) -> None:
        super().__init__()
        self._user32 = user32 if user32 is not None else _carregar_user32()
        self._acoes = {ident: acoes[nome] for nome, (ident, _tecla) in ATALHOS.items() if nome in acoes}
        self._registrados: list[int] = []
        self._instalado = False

    @property
    def disponivel(self) -> bool:
        return self._user32 is not None

    def ativar(self) -> list[str]:
        """Registra os atalhos (idempotente) e devolve as combinações que falharam."""
        app = QCoreApplication.instance()
        if self._user32 is None or app is None or self._instalado:
            return []
        falhas: list[str] = []
        for ident, tecla in ATALHOS.values():
            if ident not in self._acoes:
                continue
            combinacao = f"Ctrl+Alt+{tecla}"
            try:
                # hwnd nulo: o WM_HOTKEY vai para a fila da thread, mesmo com a janela oculta
                ok = self._user32.RegisterHotKey(None, ident, MODIFICADORES, ord(tecla))
                erro = 0 if ok else ctypes.get_last_error()
            except Exception:  # noqa: BLE001 - atalho nunca derruba o app
                log.warning("Falha ao registrar o atalho global %s", combinacao, exc_info=True)
                ok = False
            else:
                if not ok:
                    log.warning("Não foi possível registrar o atalho global %s (erro %s)", combinacao, erro)
            if ok:
                self._registrados.append(ident)
            else:
                falhas.append(combinacao)
        app.installNativeEventFilter(self)
        self._instalado = True
        return falhas

    def desativar(self) -> None:
        """Libera os atalhos registrados (seguro chamar mais de uma vez)."""
        for ident in self._registrados:
            try:
                self._user32.UnregisterHotKey(None, ident)
            except Exception:  # noqa: BLE001
                log.warning("Falha ao liberar o atalho global %#x", ident, exc_info=True)
        self._registrados.clear()
        app = QCoreApplication.instance()
        if self._instalado and app is not None:
            app.removeNativeEventFilter(self)
        self._instalado = False

    def nativeEventFilter(self, tipo, mensagem):  # noqa: N802
        try:
            if self._registrados and bytes(tipo).startswith(b"windows_"):
                msg = wintypes.MSG.from_address(int(mensagem))
                if msg.message == WM_HOTKEY and msg.wParam in self._registrados:
                    # fora do filtro nativo: a ação roda no próximo ciclo do loop de eventos
                    QTimer.singleShot(0, self._acoes[msg.wParam])
                    return True, 0
        except Exception:  # noqa: BLE001 - o filtro vê todas as mensagens: nunca pode propagar erro
            log.exception("Falha ao tratar um atalho global")
        return False, 0
