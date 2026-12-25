"""Webcam virtual via ``pyvirtualcam`` com fallback gracioso.

Backends tentados, em ordem:
- Windows 11 (build >= 22000) com a DLL disponível: ``mfvcam`` (Media Foundation, nativo) primeiro;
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
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable

import numpy as np

from .placeholder import gerar_frame_sem_sinal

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


BACKEND_MFVCAM = "mfvcam"


def backends_candidatos(
    plataforma: str | None = None,
    *,
    build_windows: int | None = None,
    mfvcam_disponivel: bool | None = None,
) -> list[str]:
    """Ordem de backends para a plataforma (função pura quando os parâmetros são informados).

    No Windows 11 (build >= 22000) com a DLL ``mfvcam`` disponível, ela vem primeiro. Sem
    ``plataforma`` explícita, build e disponibilidade são detectados no sistema.
    """
    plat = plataforma or sys.platform
    if plat.startswith("win"):
        if plataforma is None:
            from . import backend_mfvcam

            if build_windows is None:
                build_windows = backend_mfvcam.build_windows()
            if mfvcam_disponivel is None:
                mfvcam_disponivel = backend_mfvcam.mfvcam_disponivel()
        if (build_windows or 0) >= 22000 and mfvcam_disponivel:
            return [BACKEND_MFVCAM, "unitycapture", "obs"]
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

    def __init__(
        self,
        backends: list[str] | None = None,
        *,
        placeholder: bool = True,
        timeout_sem_sinal_s: float = 1.5,
        intervalo_placeholder_s: float = 0.5,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self._backends = backends if backends is not None else backends_candidatos()
        self._placeholder_ativo = placeholder
        self._timeout_sem_sinal_s = timeout_sem_sinal_s
        self._intervalo_placeholder_s = intervalo_placeholder_s
        self._relogio = relogio
        self._ultimo_real: float | None = None
        self._placeholder: np.ndarray | None = None
        self._quadro_ocioso: np.ndarray | None = None
        self._trava_envio = threading.Lock()
        self._evento_placeholder: threading.Event | None = None
        self._thread_placeholder: threading.Thread | None = None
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
                pyvirtualcam = None
                erro_pyvirtualcam = f"pyvirtualcam indisponível: {e}"

            erros: list[str] = []
            for backend in self._backends:
                try:
                    if backend == BACKEND_MFVCAM:
                        from .backend_mfvcam import CameraMFVCam

                        cam = CameraMFVCam(largura, altura, max(1, fps))
                    elif pyvirtualcam is None:
                        raise RuntimeError(erro_pyvirtualcam)
                    else:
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
                self._ultimo_real = None
                self._placeholder = None
                self._iniciar_thread_placeholder()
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
        """Envia um frame RGB real (altura x largura x 3 uint8). ``False`` se inativa/falhou.

        Registra o instante do frame: enquanto chegarem frames reais, o placeholder
        "sem sinal" fica quieto.
        """
        self._ultimo_real = self._relogio()
        return self._enviar_bruto(imagem)

    def definir_quadro_ocioso(self, imagem: np.ndarray | None) -> None:
        """Substitui o "sem sinal" enquanto ocioso (ex.: frame de pausa). ``None`` restaura."""
        self._quadro_ocioso = imagem

    def enviar_placeholder_se_ocioso(self) -> bool:
        """Envia o frame "sem sinal" se não há frame real há ``timeout_sem_sinal_s``.

        Chamado periodicamente (1–2 FPS) pela thread do placeholder; também útil em
        testes. Retorna ``True`` se um placeholder foi enviado.
        """
        if self._camera is None or self._dims is None:
            return False
        ultimo = self._ultimo_real
        if ultimo is not None and self._relogio() - ultimo < self._timeout_sem_sinal_s:
            return False
        largura, altura, _ = self._dims
        ocioso = self._quadro_ocioso
        if ocioso is not None and ocioso.shape[:2] == (altura, largura):
            return self._enviar_bruto(ocioso)
        if self._placeholder is None or self._placeholder.shape[:2] != (altura, largura):
            self._placeholder = gerar_frame_sem_sinal(largura, altura)
        return self._enviar_bruto(self._placeholder)

    def _laco_placeholder(self, parar: threading.Event) -> None:
        while not parar.wait(self._intervalo_placeholder_s):
            try:
                self.enviar_placeholder_se_ocioso()
            except Exception:  # noqa: BLE001 - nunca derruba a thread
                log.exception("Falha ao enviar placeholder da webcam virtual")

    def _iniciar_thread_placeholder(self) -> None:
        self._parar_thread_placeholder()
        if not self._placeholder_ativo:
            return
        evento = threading.Event()
        t = threading.Thread(
            target=self._laco_placeholder, args=(evento,), name="webcam-placeholder", daemon=True
        )
        self._evento_placeholder, self._thread_placeholder = evento, t
        t.start()

    def _parar_thread_placeholder(self) -> None:
        evento, self._evento_placeholder = self._evento_placeholder, None
        t, self._thread_placeholder = self._thread_placeholder, None
        if evento is not None:
            evento.set()
        if t is not None and t is not threading.current_thread():
            t.join(timeout=1.0)

    def _enviar_bruto(self, imagem: np.ndarray) -> bool:
        try:
            with self._trava_envio:
                cam = self._camera  # lido com a trava: nunca envia para uma câmera já fechada
                if cam is None:
                    return False
                cam.send(imagem)
            self._falhas_envio = 0  # só falhas seguidas derrubam a webcam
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
        """Recria a câmera se a resolução mudou; mantém se igual ou se estiver indisponível.

        Com a câmera ativa, mudar só o FPS (proteção térmica, ABR) **não** a recria: fechá-la faz o
        programa que a consome (OBS, Zoom, Meet) perder o dispositivo e congelar a imagem.
        """
        if self._status.ativa and self._dims is not None and self._dims[:2] == (largura, altura):
            self._dims = (largura, altura, fps)
            return self._status
        if self._dims == (largura, altura, fps) and self._status.estado != EstadoWebcam.PARADA:
            return self._status
        return self.iniciar(largura, altura, fps)

    def parar(self) -> None:
        with self._trava:
            self._fechar_sem_trava()
            self._status = StatusWebcam()

    def _fechar_sem_trava(self) -> None:
        self._parar_thread_placeholder()
        cam, self._camera = self._camera, None
        if cam is not None:
            with self._trava_envio:  # espera o envio em curso: fechar desmapeia o buffer
                try:
                    cam.close()
                except Exception:  # noqa: BLE001
                    pass
