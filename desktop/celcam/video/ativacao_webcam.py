"""Ativação da webcam virtual em 1 clique no Windows (UnityCapture embutido).

O empacotamento inclui ``UnityCaptureFilter64.dll``/``UnityCaptureFilter32.dll`` (licença MIT) em
``unitycapture/``. Ao clicar em "Ativar Webcam Virtual":

1. as DLLs são copiadas para uma pasta estável (``%ProgramFiles%\\CelCamPro\\unitycapture``), já elevado: o registro
   aponta para o caminho da DLL e atualizações do app não podem quebrá-lo (nem esbarrar em DLL em uso);
2. ``regsvr32 /s`` roda **elevado** (UAC, ``ShellExecuteExW`` com verbo ``runas``) e o app espera concluir;
3. a câmera virtual é reaberta na mesma sessão (com algumas tentativas), sem reiniciar nada.

Regra de ouro: nada aqui levanta exceção para a UI; qualquer falha vira ``ResultadoAtivacao`` com
mensagem amigável e o preview/controles continuam funcionando.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

DLL_64 = "UnityCaptureFilter64.dll"
DLL_32 = "UnityCaptureFilter32.dll"
PASTA_EMBUTIDA = "unitycapture"

_ERRO_CANCELADO_PELO_USUARIO = 1223  # ERROR_CANCELLED (UAC recusado)
_TEMPO_MAXIMO_REGSVR32_MS = 60_000


@dataclass(frozen=True)
class ResultadoAtivacao:
    sucesso: bool
    mensagem: str = ""


@dataclass(frozen=True)
class DllsUnityCapture:
    dll64: Path
    dll32: Path | None


def plataforma_windows() -> bool:
    return sys.platform.startswith("win")


def pastas_candidatas() -> list[Path]:
    """Onde procurar as DLLs: pacote PyInstaller, ao lado do executável e cache de desenvolvimento."""
    pastas: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        pastas.append(Path(meipass) / PASTA_EMBUTIDA)
    exe_dir = Path(os.path.dirname(sys.executable))
    pastas += [exe_dir / "_internal" / PASTA_EMBUTIDA, exe_dir / PASTA_EMBUTIDA]
    # desktop/vendor/unitycapture (cache do scripts/build_release.ps1; modo dev)
    pastas.append(Path(__file__).resolve().parents[2] / "vendor" / PASTA_EMBUTIDA)
    return pastas


def localizar_dlls(pastas: list[Path] | None = None) -> DllsUnityCapture | None:
    for pasta in pastas if pastas is not None else pastas_candidatas():
        dll64 = pasta / DLL_64
        if dll64.is_file():
            dll32 = pasta / DLL_32
            return DllsUnityCapture(dll64, dll32 if dll32.is_file() else None)
    return None


def ativacao_disponivel(pastas: list[Path] | None = None) -> bool:
    """Botão "Ativar Webcam Virtual" só faz sentido no Windows com as DLLs embutidas."""
    return plataforma_windows() and (localizar_dlls(pastas) is not None or localizar_mfvcam_win11() is not None)


def _base_protegida() -> Path:
    """``%ProgramFiles%\\CelCamPro``: só Administradores/SYSTEM escrevem (nunca uma pasta do usuário)."""
    return Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "CelCamPro"


def pasta_estavel() -> Path:
    return _base_protegida() / PASTA_EMBUTIDA


def _copia_protegida(origens: list[Path], destino: Path, windir: str) -> str:
    """Trecho do ``cmd.exe`` elevado: cria ``destino``, restringe a ACL, copia e confere o SHA-256.

    Tudo encadeado com ``&&``: qualquer falha impede o que vier depois. SIDs porque os nomes dos grupos
    mudam com o idioma do Windows (SYSTEM, Administradores, Usuários, LOCAL SERVICE).
    """
    acl = " ".join(
        f"*{sid}:(OI)(CI){direito}"
        for sid, direito in (("S-1-5-18", "F"), ("S-1-5-32-544", "F"), ("S-1-5-32-545", "RX"), ("S-1-5-19", "RX"))
    )
    passos = [rf'"{windir}\System32\icacls.exe" "{destino}" /inheritance:r /grant:r {acl} >nul']
    for origem in origens:
        alvo = destino / origem.name
        passos.append(f'copy /y "{origem}" "{alvo}"')
        arquivo = Path(origem)  # aceita PurePath, que não acessa o disco
        if arquivo.is_file():  # origem ausente: o próprio copy falha
            resumo = hashlib.sha256(arquivo.read_bytes()).hexdigest()
            passos.append(
                rf'{windir}\System32\certutil.exe -hashfile "{alvo}" SHA256'
                rf" | {windir}\System32\findstr.exe /i /x {resumo} >nul"
            )
    return f'mkdir "{destino}" 2>nul & ' + " && ".join(passos)


def montar_parametros_cmd(dlls: DllsUnityCapture, windir: str | None = None, destino: Path | None = None) -> str:
    """Argumentos do ``cmd.exe`` elevado: copia para ``destino``, registra a DLL 32 bits (WOW64) e a de 64 bits.

    Cópia ou conferência que falhar impede o registro. O código de saída é o do **último** comando
    (64 bits); falha no registro da DLL 32 bits não é fatal.
    """
    windir = windir or os.environ.get("SystemRoot", r"C:\Windows")
    destino = destino or pasta_estavel()
    reg64 = rf"{windir}\System32\regsvr32.exe"
    reg32 = rf"{windir}\SysWOW64\regsvr32.exe"
    origens = [d for d in (dlls.dll32, dlls.dll64) if d is not None]
    registros = [f'"{reg64}" /s "{destino / dlls.dll64.name}"']
    if dlls.dll32 is not None:
        registros.insert(0, f'"{reg32}" /s "{destino / dlls.dll32.name}"')
    return f'/c "{_copia_protegida(origens, destino, windir)} && (' + " & ".join(registros) + ')"'


def pasta_estavel_mfvcam() -> Path:
    """Pasta legível pelo Frame Server (LOCAL SERVICE não lê o perfil do usuário)."""
    return _base_protegida() / "mfvcam"


def localizar_mfvcam_win11() -> Path | None:
    """DLL ``celcam_mfvcam.dll`` se estiver no Windows 11 (build >= 22000); senão ``None``. Nunca levanta."""
    try:
        from celcam.video import backend_mfvcam as mf

        if mf.build_windows() < mf.BUILD_MINIMO_WIN11:
            return None
        return mf.localizar_dll()
    except Exception:  # noqa: BLE001
        return None


def montar_parametros_cmd_mfvcam(dll_origem: Path, destino: Path, windir: str | None = None) -> str:
    """``cmd.exe`` elevado (Windows 11): copia a DLL para ``destino`` (legível pelo Frame Server) e registra de lá.

    O código de saída é o do ``regsvr32`` (cópia ou conferência que falhar impede o registro via ``&&``).
    """
    windir = windir or os.environ.get("SystemRoot", r"C:\Windows")
    reg64 = rf"{windir}\System32\regsvr32.exe"
    alvo = destino / dll_origem.name
    return f'/c "{_copia_protegida([dll_origem], destino, windir)} && "{reg64}" /s "{alvo}""'


class ErroElevacao(Exception):
    """UAC recusado ou falha ao iniciar o processo elevado."""

    def __init__(self, mensagem: str, cancelado: bool = False) -> None:
        super().__init__(mensagem)
        self.cancelado = cancelado


def executar_elevado(arquivo: str, parametros: str, tempo_maximo_ms: int = _TEMPO_MAXIMO_REGSVR32_MS) -> int:
    """Executa ``arquivo parametros`` com UAC (``runas``), espera terminar e devolve o código de saída.

    Usa ``ShellExecuteExW`` (em vez de ``ShellExecuteW``) para obter o handle do processo e poder esperar.
    """
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
        ]

    seemask_nocloseprocess = 0x00000040
    sw_hide = 0
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    info.fMask = seemask_nocloseprocess
    info.lpVerb = "runas"
    info.lpFile = arquivo
    info.lpParameters = parametros
    info.nShow = sw_hide

    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        erro = ctypes.get_last_error() or kernel32.GetLastError()
        cancelado = erro == _ERRO_CANCELADO_PELO_USUARIO
        raise ErroElevacao("Permissão de administrador negada." if cancelado else f"Falha ao elevar (erro {erro}).", cancelado)
    try:
        if kernel32.WaitForSingleObject(info.hProcess, tempo_maximo_ms) != 0:
            raise ErroElevacao("O registro do driver demorou demais.")
        codigo = wintypes.DWORD(1)
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(codigo))
        return int(codigo.value)
    finally:
        kernel32.CloseHandle(info.hProcess)


def ativar_webcam_virtual(
    reabrir: Callable[[], object],
    *,
    elevar: Callable[[str, str], int] = executar_elevado,
    localizar: Callable[[], DllsUnityCapture | None] = localizar_dlls,
    windows: Callable[[], bool] = plataforma_windows,
    tentativas: int = 6,
    intervalo_s: float = 0.75,
    dormir: Callable[[float], None] = time.sleep,
    mfvcam: Callable[[], Path | None] = localizar_mfvcam_win11,
    destino_mfvcam: Callable[[], Path] = pasta_estavel_mfvcam,
) -> ResultadoAtivacao:
    """Registra o UnityCapture (UAC) e reabre a webcam virtual. **Nunca levanta.**

    ``reabrir`` deve (re)abrir a câmera virtual e devolver um ``StatusWebcam`` (ou qualquer objeto com
    ``.ativa``); é chamado até ``tentativas`` vezes porque o Windows pode levar um instante para
    publicar o novo dispositivo.
    """
    try:
        if not windows():
            return ResultadoAtivacao(False, "A ativação em 1 clique está disponível apenas no Windows.")
        cmd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
        dll_mf = mfvcam()
        if dll_mf is not None:
            # Windows 11: câmera nativa Media Foundation; UnityCapture segue como fallback.
            try:
                codigo_mf = elevar(cmd, montar_parametros_cmd_mfvcam(dll_mf, destino_mfvcam()))
            except ErroElevacao as e:
                if e.cancelado:
                    return ResultadoAtivacao(
                        False, "Permissão negada. Clique em \"Ativar Webcam Virtual\" e aceite o aviso do Windows."
                    )
                codigo_mf = -1
            if codigo_mf == 0:
                for i in range(max(1, tentativas)):
                    if getattr(reabrir(), "ativa", False):
                        return ResultadoAtivacao(True, "Webcam virtual ativada.")
                    if i < tentativas - 1:
                        dormir(intervalo_s)
            log.warning("mfvcam não ativou (código %s); tentando UnityCapture", codigo_mf)
        dlls = localizar()
        if dlls is None:
            return ResultadoAtivacao(
                False, "O driver de webcam virtual não está embutido nesta versão. Instale o OBS Virtual Camera."
            )
        try:
            codigo = elevar(cmd, montar_parametros_cmd(dlls))
        except ErroElevacao as e:
            msg = (
                "Permissão negada. Clique em \"Ativar Webcam Virtual\" e aceite o aviso do Windows."
                if e.cancelado
                else str(e)
            )
            return ResultadoAtivacao(False, msg)
        if codigo != 0:
            return ResultadoAtivacao(False, f"O Windows não conseguiu registrar o driver (código {codigo}).")

        for i in range(max(1, tentativas)):
            status = reabrir()
            if getattr(status, "ativa", False):
                return ResultadoAtivacao(True, "Webcam virtual ativada.")
            if i < tentativas - 1:
                dormir(intervalo_s)
        return ResultadoAtivacao(
            False, "Driver registrado, mas a webcam virtual não abriu. Feche e reabra o CelCam Pro."
        )
    except Exception as e:  # noqa: BLE001 - regra de ouro 5: nunca derrubar o app
        log.exception("Falha ao ativar a webcam virtual")
        return ResultadoAtivacao(False, f"Não foi possível ativar a webcam virtual: {e}")
