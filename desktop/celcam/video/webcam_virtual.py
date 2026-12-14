"""Webcam virtual via ``pyvirtualcam`` com fallback gracioso.

Backends tentados, em ordem:
- Windows: ``unitycapture`` (UnityCapture) e depois ``obs`` (OBS Virtual Camera);
- Linux: ``v4l2loopback``;
- macOS: ``obs``.

Se nenhum driver estiver instalado (ou ``pyvirtualcam`` indisponível), a classe
**nunca levanta exceção**: o status passa a ``INDISPONIVEL`` com uma mensagem
para o banner da UI, e ``enviar`` vira um no-op. Preview e controles continuam
funcionando normalmente.
"""

from __future__ import annotations

import logging
import sys
import threading
from dataclasses import dataclass
from enum import Enum

import numpy as np

log = logging.getLogger(__name__)


class EstadoWebcam(str, Enum):
    PARADA = "parada"
    ATIVA = "ativa"
    INDISPONIVEL = "indisponivel"


@dataclass(frozen=True)
class StatusWebcam:
    estado: EstadoWebcam = EstadoWebcam.PARADA
    backend: str = ""
    dispositivo: str = ""
    mensagem: str = ""

    @property
    def ativa(self) -> bool:
        return self.estado == EstadoWebcam.ATIVA


def backends_candidatos(plataforma: str | None = None) -> list[str]:
    """Ordem de backends do ``pyvirtualcam`` para a plataforma (função pura)."""
    plat = plataforma or sys.platform
    if plat.startswith("win"):
        return ["unitycapture", "obs"]
    if plat.startswith("linux"):
        return ["v4l2loopback"]
    if plat == "darwin":
        return ["obs"]
    return []


def dica_instalacao(plataforma: str | None = None) -> str:
    plat = plataforma or sys.platform
    if plat.startswith("win"):
        return "Instale o UnityCapture ou o OBS Virtual Camera (veja scripts/instalar_webcam_win.ps1)."
    if plat.startswith("linux"):
        return "Instale e carregue o v4l2loopback (veja scripts/instalar_webcam_linux.sh)."
    return "Instale o OBS com a câmera virtual habilitada."


class WebcamVirtual:
    """Saída de vídeo para um driver de webcam virtual."""

    def __init__(self, backends: list[str] | None = None) -> None:
        self._backends = backends if backends is not None else backends_candidatos()
        self._camera = None
        self._status = StatusWebcam()
        self._trava = threading.Lock()
        self._dims: tuple[int, int, int] | None = None
        self._falhas_envio = 0

    @property
    def status(self) -> StatusWebcam:
        return self._status

    def iniciar(self, largura: int, altura: int, fps: int) -> StatusWebcam:
        """Abre o primeiro backend disponível. Nunca levanta exceção."""
        with self._trava:
            self._fechar_sem_trava()
            self._dims = (largura, altura, fps)
            try:
                import pyvirtualcam
            except Exception as e:  # noqa: BLE001 - pacote ausente/quebrado
                self._status = StatusWebcam(
                    EstadoWebcam.INDISPONIVEL, mensagem=f"pyvirtualcam indisponível: {e}"
                )
                return self._status

            erros: list[str] = []
            for backend in self._backends:
                try:
                    cam = pyvirtualcam.Camera(
                        width=largura,
                        height=altura,
                        fps=max(1, fps),
                        fmt=pyvirtualcam.PixelFormat.RGB,
                        backend=backend,
                        print_fps=False,
                    )
                except Exception as e:  # noqa: BLE001 - driver ausente é esperado
                    erros.append(f"{backend}: {e}")
                    continue
                self._camera = cam
                self._falhas_envio = 0
                self._status = StatusWebcam(
                    EstadoWebcam.ATIVA, backend=backend, dispositivo=str(getattr(cam, "device", ""))
                )
                log.info("Webcam virtual ativa (%s)", self._status.dispositivo)
                return self._status

            detalhe = "; ".join(erros) if erros else "nenhum backend disponível nesta plataforma"
            log.warning("Webcam virtual indisponível: %s", detalhe)
            self._status = StatusWebcam(
                EstadoWebcam.INDISPONIVEL,
                mensagem=f"Webcam virtual indisponível. {dica_instalacao()} ({detalhe})",
            )
            return self._status

    def enviar(self, imagem: np.ndarray) -> bool:
        """Envia um frame RGB (altura x largura x 3 uint8). ``False`` se inativa/falhou."""
        cam = self._camera
        if cam is None:
            return False
        try:
            cam.send(imagem)
            return True
        except Exception as e:  # noqa: BLE001 - driver pode sumir em execução
            self._falhas_envio += 1
            if self._falhas_envio >= 3:
                log.warning("Webcam virtual falhou ao enviar frames: %s", e)
                with self._trava:
                    self._fechar_sem_trava()
                    self._status = StatusWebcam(
                        EstadoWebcam.INDISPONIVEL, mensagem=f"Webcam virtual interrompida: {e}"
                    )
            return False

    def reconfigurar(self, largura: int, altura: int, fps: int) -> StatusWebcam:
        """Recria a câmera se a saída mudou; mantém se igual ou se estiver indisponível."""
        if self._dims == (largura, altura, fps) and self._status.estado != EstadoWebcam.PARADA:
            return self._status
        return self.iniciar(largura, altura, fps)

    def parar(self) -> None:
        with self._trava:
            self._fechar_sem_trava()
            self._status = StatusWebcam()

    def _fechar_sem_trava(self) -> None:
        cam, self._camera = self._camera, None
        if cam is not None:
            try:
                cam.close()
            except Exception:  # noqa: BLE001
                pass
