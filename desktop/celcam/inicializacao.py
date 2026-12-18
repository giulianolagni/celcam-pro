"""Iniciar com o Windows: entrada em ``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run``.

Usa ``winreg`` do usuário atual (sem UAC). Fora do Windows é um no-op seguro: nada é
gravado e as funções devolvem ``False``. O ``winreg`` pode ser injetado nos testes.
"""

from __future__ import annotations

import logging
import sys
from types import ModuleType

log = logging.getLogger(__name__)

NOME_ENTRADA = "CelCamPro"
CHAVE_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
ARGUMENTO_MINIMIZADO = "--minimizado"


def _winreg() -> ModuleType | None:
    if not sys.platform.startswith("win"):
        return None
    try:
        import winreg  # noqa: PLC0415 - importado só no Windows
    except ImportError:  # pragma: no cover - Windows sempre tem winreg
        return None
    return winreg


def comando_inicializacao(executavel: str | None = None, frozen: bool | None = None) -> str:
    """Linha de comando gravada no Run: abre minimizado na bandeja (``--minimizado``)."""
    exe = executavel or sys.executable
    congelado = getattr(sys, "frozen", False) if frozen is None else frozen
    if congelado:
        return f'"{exe}" {ARGUMENTO_MINIMIZADO}'
    return f'"{exe}" -m celcam {ARGUMENTO_MINIMIZADO}'


def iniciar_com_windows_ativo(registro: ModuleType | None = None) -> bool:
    """``True`` se a entrada existe no Run do usuário atual."""
    wr = registro if registro is not None else _winreg()
    if wr is None:
        return False
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, CHAVE_RUN, 0, wr.KEY_READ) as chave:
            wr.QueryValueEx(chave, NOME_ENTRADA)
        return True
    except OSError:
        return False


def definir_iniciar_com_windows(
    ativo: bool, registro: ModuleType | None = None, comando: str | None = None
) -> bool:
    """Liga/desliga a entrada no Run. Devolve o estado efetivo (``False`` fora do Windows)."""
    wr = registro if registro is not None else _winreg()
    if wr is None:
        return False
    try:
        if ativo:
            cmd = comando or comando_inicializacao()
            with wr.OpenKey(wr.HKEY_CURRENT_USER, CHAVE_RUN, 0, wr.KEY_SET_VALUE) as chave:
                wr.SetValueEx(chave, NOME_ENTRADA, 0, wr.REG_SZ, cmd)
        else:
            with wr.OpenKey(wr.HKEY_CURRENT_USER, CHAVE_RUN, 0, wr.KEY_SET_VALUE) as chave:
                wr.DeleteValue(chave, NOME_ENTRADA)
    except FileNotFoundError:
        pass  # desligar algo que já não existe
    except OSError:
        log.warning("Não foi possível alterar a inicialização com o Windows", exc_info=True)
    return iniciar_com_windows_ativo(wr)
