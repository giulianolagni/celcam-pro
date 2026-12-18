"""Ponte USB via ADB.

Detecta periodicamente (em thread própria, sem bloquear a UI) os dispositivos
Android conectados por ``adb devices -l`` e, ao encontrar um autorizado, executa
``adb forward`` das portas 5544 (vídeo), 5545 (controle) e 5546 (áudio). O cliente
então conecta em ``127.0.0.1``. A ausência do ``adb`` nunca causa crash.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .protocolo import PORTA_AUDIO, PORTA_CONTROLE, PORTA_VIDEO

log = logging.getLogger(__name__)

_TIMEOUT_COMANDO_S = 5.0
_INTERVALO_PADRAO_S = 2.0


@dataclass(frozen=True)
class DispositivoAdb:
    serial: str
    estado: str  # device | unauthorized | offline | ...
    modelo: str = ""

    @property
    def pronto(self) -> bool:
        return self.estado == "device"

    @property
    def rotulo(self) -> str:
        return f"{self.modelo or self.serial} ({self.serial})"


@dataclass(frozen=True)
class EstadoAdb:
    adb_disponivel: bool = False
    dispositivos: tuple[DispositivoAdb, ...] = ()
    serial_ativo: str | None = None  # dispositivo com portas encaminhadas
    encaminhado: bool = False
    mensagem: str = ""
    extras: dict = field(default_factory=dict, compare=False)


def localizar_adb() -> str | None:
    """Procura o executável ``adb`` no PATH e em locais usuais do Android SDK."""
    achado = shutil.which("adb")
    if achado:
        return achado
    nome = "adb.exe" if sys.platform == "win32" else "adb"
    candidatos: list[Path] = []
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        raiz = os.environ.get(var)
        if raiz:
            candidatos.append(Path(raiz) / "platform-tools" / nome)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidatos.append(Path(local) / "Android" / "Sdk" / "platform-tools" / nome)
    candidatos.append(Path.home() / "Android" / "Sdk" / "platform-tools" / nome)
    candidatos.append(Path.home() / "Library" / "Android" / "sdk" / "platform-tools" / nome)
    for c in candidatos:
        if c.is_file():
            return str(c)
    return None


def interpretar_adb_devices(saida: str) -> list[DispositivoAdb]:
    """Interpreta a saída de ``adb devices [-l]`` (função pura)."""
    dispositivos: list[DispositivoAdb] = []
    for linha in saida.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith(("List of devices", "*")):
            continue
        partes = linha.split()
        if len(partes) < 2:
            continue
        serial, estado = partes[0], partes[1]
        modelo = ""
        for p in partes[2:]:
            if p.startswith("model:"):
                modelo = p[len("model:"):].replace("_", " ")
        dispositivos.append(DispositivoAdb(serial, estado, modelo))
    return dispositivos


def escolher_dispositivo(
    dispositivos: list[DispositivoAdb] | tuple[DispositivoAdb, ...], preferido: str | None = None
) -> DispositivoAdb | None:
    """Escolhe qual dispositivo pronto usar: o preferido (se pronto), senão o primeiro."""
    prontos = [d for d in dispositivos if d.pronto]
    if preferido:
        for d in prontos:
            if d.serial == preferido:
                return d
    return prontos[0] if prontos else None


class PonteAdb:
    """Monitor periódico de dispositivos ADB com ``forward`` automático."""

    def __init__(
        self,
        ao_mudar: Callable[[EstadoAdb], None] | None = None,
        intervalo_s: float = _INTERVALO_PADRAO_S,
        portas: tuple[int, ...] = (PORTA_VIDEO, PORTA_CONTROLE, PORTA_AUDIO),
        caminho_adb: str | None = None,
    ) -> None:
        self._ao_mudar = ao_mudar
        self._intervalo = intervalo_s
        self._portas = portas
        self._adb = caminho_adb
        self._parar = threading.Event()
        self._acordar = threading.Event()
        self._thread: threading.Thread | None = None
        self._preferido: str | None = None
        self._estado = EstadoAdb()
        self._forward_feito_para: str | None = None

    @property
    def estado(self) -> EstadoAdb:
        return self._estado

    def iniciar(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._laco, name="celcam-adb", daemon=True)
        self._thread.start()

    def parar(self) -> None:
        self._parar.set()
        self._acordar.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(_TIMEOUT_COMANDO_S + 1)
        self._thread = None

    def escolher(self, serial: str | None) -> None:
        """Define o dispositivo preferido e força uma nova verificação imediata."""
        self._preferido = serial
        self._forward_feito_para = None
        self._acordar.set()

    def atualizar_agora(self) -> None:
        self._acordar.set()

    # ----------------------------------------------------------------- interno
    def _laco(self) -> None:
        while not self._parar.is_set():
            try:
                self._ciclo()
            except Exception:  # noqa: BLE001 - monitor nunca pode derrubar o app
                log.exception("Falha inesperada na ponte ADB")
            self._acordar.wait(self._intervalo)
            self._acordar.clear()

    def _executar(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        assert self._adb
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.run(
            [self._adb, *args],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_COMANDO_S,
            creationflags=flags,
            check=False,
        )

    def _ciclo(self) -> None:
        if not self._adb:
            self._adb = localizar_adb()
        if not self._adb:
            self._publicar(EstadoAdb(False, mensagem="adb não encontrado (instale o Android platform-tools)"))
            return
        try:
            r = self._executar(["devices", "-l"])
        except (OSError, subprocess.TimeoutExpired) as e:
            self._publicar(EstadoAdb(False, mensagem=f"falha ao executar o adb: {e}"))
            self._adb = None  # tenta localizar de novo no próximo ciclo
            return
        if r.returncode != 0:
            self._publicar(EstadoAdb(True, mensagem=(r.stderr or r.stdout).strip() or "adb devices falhou"))
            return

        dispositivos = interpretar_adb_devices(r.stdout)
        alvo = escolher_dispositivo(dispositivos, self._preferido)
        if alvo is None:
            self._forward_feito_para = None
            nao_autorizado = any(d.estado == "unauthorized" for d in dispositivos)
            msg = (
                "dispositivo não autorizado: aceite a depuração USB no celular"
                if nao_autorizado
                else "nenhum dispositivo USB detectado"
            )
            self._publicar(EstadoAdb(True, tuple(dispositivos), None, False, msg))
            return

        if self._forward_feito_para != alvo.serial:
            erro = self._fazer_forward(alvo.serial)
            if erro:
                self._publicar(EstadoAdb(True, tuple(dispositivos), alvo.serial, False, erro))
                return
            self._forward_feito_para = alvo.serial
        self._publicar(
            EstadoAdb(True, tuple(dispositivos), alvo.serial, True, f"portas encaminhadas para {alvo.rotulo}")
        )

    def _fazer_forward(self, serial: str) -> str:
        """Executa ``adb -s <serial> forward`` para todas as portas. Retorna erro ('' se ok)."""
        for porta in self._portas:
            try:
                r = self._executar(["-s", serial, "forward", f"tcp:{porta}", f"tcp:{porta}"])
            except (OSError, subprocess.TimeoutExpired) as e:
                return f"adb forward tcp:{porta} falhou: {e}"
            if r.returncode != 0:
                return f"adb forward tcp:{porta} falhou: {(r.stderr or r.stdout).strip()}"
        return ""

    def _publicar(self, novo: EstadoAdb) -> None:
        if novo == self._estado:
            return
        self._estado = novo
        if self._ao_mudar:
            try:
                self._ao_mudar(novo)
            except Exception:  # noqa: BLE001
                log.exception("Erro no ouvinte da ponte ADB")
