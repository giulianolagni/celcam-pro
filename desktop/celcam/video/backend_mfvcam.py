"""Backend ``mfvcam``: câmera virtual nativa do Windows 11 (Media Foundation).

O app escreve quadros NV12 numa memória compartilhada (``Global\\CelCamPro_MFVCam_Shm``) e a DLL
``celcam_mfvcam.dll`` (registrada via ``MFCreateVirtualCamera``) os entrega ao Frame Server.
Contrato em ``desktop/native/mfvcam/README.md``.

Tudo que toca o Windows é injetável (``abrir_buffer``, ``controle``), então a lógica (conversão
RGB->NV12, cabeçalho, seqlock) é testável sem Windows. Nada aqui derruba o app: falhas ao abrir
viram ``RuntimeError`` no construtor (o ``WebcamVirtual`` tenta o próximo backend); a ausência
temporária do buffer só descarta quadros e re-tenta a cada ~1 s sem bloquear.
"""

from __future__ import annotations

import logging
import os
import struct
import sys
import time
from pathlib import Path
from typing import Callable

import numpy as np

try:
    import av as _av
except ImportError:  # pragma: no cover - fallback NumPy quando PyAV não está disponível
    _av = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

NOME_SHM = "Global\\CelCamPro_MFVCam_Shm"
MAGIC = 0x4D564343
VERSAO = 1
FORMATO_NV12 = 0x3231564E
OFFSET_DADOS = 4096
CAPACIDADE_DADOS = 1920 * 1080 * 3 // 2  # 3.110.400
TAMANHO_SHM = OFFSET_DADOS + CAPACIDADE_DADOS  # 3.114.496
TAMANHO_CABECALHO = 64
FORMATO_CABECALHO = "<6IQqI5I"
_OFF_FRAME_SEQ = 24
_OFF_TIMESTAMP = 32
_OFF_ACTIVE = 40
_FILETIME_EPOCH = 116444736000000000
BUILD_MINIMO_WIN11 = 22000
NOME_DLL = "celcam_mfvcam.dll"
PASTA_EMBUTIDA = "mfvcam"
INTERVALO_RETENTATIVA_S = 1.0
DACL_SDDL = "D:(A;;GA;;;WD)"

assert struct.calcsize(FORMATO_CABECALHO) == TAMANHO_CABECALHO


# --------------------------------------------------------------------------- conversão


def _rgb_para_nv12_numpy(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fallback NumPy puro para RGB -> NV12 (BT.601 limitado)."""
    alt, larg = rgb.shape[:2]
    p = rgb.astype(np.int32)
    r, g, b = p[..., 0], p[..., 1], p[..., 2]
    y = ((66 * r + 129 * g + 25 * b + 128) >> 8) + 16
    # croma com média 2x2 (somas de 4 pixels, divisão arredondada)
    def media(c: np.ndarray) -> np.ndarray:
        return (c[0::2, 0::2] + c[0::2, 1::2] + c[1::2, 0::2] + c[1::2, 1::2] + 2) >> 2

    rm, gm, bm = media(r), media(g), media(b)
    u = ((-38 * rm - 74 * gm + 112 * bm + 128) >> 8) + 128
    v = ((112 * rm - 94 * gm - 18 * bm + 128) >> 8) + 128
    uv = np.empty((alt // 2, larg), dtype=np.int32)
    uv[:, 0::2] = u
    uv[:, 1::2] = v
    return (
        np.clip(y, 16, 235).astype(np.uint8),
        np.clip(uv, 16, 240).astype(np.uint8),
    )


def rgb_para_nv12(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """RGB (H x W x 3 uint8, H e W pares) -> (plano Y H x W, plano UV intercalado H/2 x W). BT.601 limitado."""
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("imagem RGB esperada (altura x largura x 3)")
    alt, larg = rgb.shape[:2]
    if alt % 2 or larg % 2 or alt < 2 or larg < 2:
        raise ValueError("largura e altura devem ser pares")
    if _av is not None:
        rgb_c = np.ascontiguousarray(rgb, dtype=np.uint8)
        frame = _av.VideoFrame.from_ndarray(rgb_c, format="rgb24").reformat(format="nv12")
        p0, p1 = frame.planes[0], frame.planes[1]
        y = np.frombuffer(p0, dtype=np.uint8).reshape(alt, p0.line_size)[:, :larg]
        uv = np.frombuffer(p1, dtype=np.uint8).reshape(alt // 2, p1.line_size)[:, :larg]
        return np.ascontiguousarray(y), np.ascontiguousarray(uv)
    return _rgb_para_nv12_numpy(rgb)


# --------------------------------------------------------------------------- cabeçalho


def montar_cabecalho(
    largura: int,
    altura: int,
    stride: int,
    *,
    frame_seq: int = 0,
    timestamp_100ns: int = 0,
    active: int = 0,
    consumer_width: int = 0,
    consumer_height: int = 0,
) -> bytes:
    return struct.pack(
        FORMATO_CABECALHO,
        MAGIC,
        VERSAO,
        largura,
        altura,
        stride,
        FORMATO_NV12,
        frame_seq,
        timestamp_100ns,
        active,
        OFFSET_DADOS,
        consumer_width,
        consumer_height,
        CAPACIDADE_DADOS,
        0,
    )


def ler_cabecalho(buf) -> dict:
    (magic, versao, largura, altura, stride, formato, seq, ts, active, off, cw, ch, cap, _res) = struct.unpack_from(
        FORMATO_CABECALHO, buf, 0
    )
    return {
        "magic": magic, "version": versao, "width": largura, "height": altura, "stride": stride,
        "format": formato, "frame_seq": seq, "timestamp_100ns": ts, "active": active,
        "data_offset": off, "consumer_width": cw, "consumer_height": ch, "data_capacity": cap,
    }


def filetime_agora() -> int:
    return time.time_ns() // 100 + _FILETIME_EPOCH


# --------------------------------------------------------------------------- Windows / DLL


def build_windows() -> int:
    try:
        return int(sys.getwindowsversion().build)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - não-Windows
        return 0


def pastas_candidatas() -> list[Path]:
    pastas: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        pastas.append(Path(meipass) / PASTA_EMBUTIDA)
    exe_dir = Path(os.path.dirname(sys.executable))
    pastas += [exe_dir / "_internal" / PASTA_EMBUTIDA, exe_dir / PASTA_EMBUTIDA]
    pastas.append(Path(__file__).resolve().parents[2] / "vendor" / PASTA_EMBUTIDA)
    return pastas


def localizar_dll(pastas: list[Path] | None = None) -> Path | None:
    for pasta in pastas if pastas is not None else pastas_candidatas():
        dll = pasta / NOME_DLL
        if dll.is_file():
            return dll
    return None


def mfvcam_disponivel(pastas: list[Path] | None = None) -> bool:
    """Windows 11 (build >= 22000) com a DLL presente. Nunca levanta."""
    try:
        return sys.platform.startswith("win") and build_windows() >= BUILD_MINIMO_WIN11 and localizar_dll(pastas) is not None
    except Exception:  # noqa: BLE001
        return False


class ControleDll:
    """Wrapper ctypes dos exports ``celcam_vcam_iniciar/parar/ativa``."""

    def __init__(self, caminho: Path | None = None) -> None:
        import ctypes

        dll = caminho or localizar_dll()
        if dll is None:
            raise RuntimeError(f"{NOME_DLL} não encontrada")
        self._dll = ctypes.CDLL(str(dll))
        self._dll.celcam_vcam_iniciar.restype = ctypes.c_int32
        self._dll.celcam_vcam_parar.restype = ctypes.c_int32
        self._dll.celcam_vcam_ativa.restype = ctypes.c_int

    def iniciar(self) -> int:
        return int(self._dll.celcam_vcam_iniciar())

    def parar(self) -> int:
        return int(self._dll.celcam_vcam_parar())

    def ativa(self) -> bool:
        return bool(self._dll.celcam_vcam_ativa())


class _BufferWin:
    """Mapeamento Global\\ aberto via ctypes (OpenFileMapping, depois CreateFileMapping com DACL)."""

    def __init__(self, nome: str = NOME_SHM, tamanho: int = TAMANHO_SHM) -> None:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenFileMappingW.restype = wintypes.HANDLE
        k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateFileMappingW.restype = wintypes.HANDLE
        k32.CreateFileMappingW.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
        ]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.LocalFree.argtypes = [ctypes.c_void_p]
        file_map_all_access = 0xF001F
        page_readwrite = 0x04

        handle = k32.OpenFileMappingW(file_map_all_access, False, nome)
        if not handle:
            handle = self._criar(k32, ctypes, wintypes, nome, tamanho, page_readwrite)
        if not handle:
            raise OSError(f"mapeamento {nome} indisponível (erro {ctypes.get_last_error()})")
        ptr = k32.MapViewOfFile(handle, file_map_all_access, 0, 0, tamanho)
        if not ptr:
            erro = ctypes.get_last_error()
            k32.CloseHandle(handle)
            raise OSError(f"MapViewOfFile falhou (erro {erro})")
        self._k32, self._handle, self._ptr = k32, handle, ptr
        self._arr = (ctypes.c_char * tamanho).from_address(ptr)
        self.buffer = memoryview(self._arr).cast("B")

    @staticmethod
    def _criar(k32, ctypes, wintypes, nome, tamanho, protecao):
        class SecurityAttributes(ctypes.Structure):
            _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]

        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ]
        sd = ctypes.c_void_p()
        if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(DACL_SDDL, 1, ctypes.byref(sd), None):
            return None
        try:
            sa = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd, False)
            return k32.CreateFileMappingW(wintypes.HANDLE(-1), ctypes.byref(sa), protecao, 0, tamanho, nome)
        finally:
            k32.LocalFree(sd)

    def fechar(self) -> None:
        try:
            self.buffer.release()
            self._arr = None
            self._k32.UnmapViewOfFile(self._ptr)
            self._k32.CloseHandle(self._handle)
        except Exception:  # noqa: BLE001
            pass


def abrir_buffer_windows():
    """Abre o buffer real; devolve ``(memoryview, fechar)``. Levanta ``OSError`` se ainda não existe."""
    b = _BufferWin()
    return b.buffer, b.fechar


# --------------------------------------------------------------------------- câmera


class CameraMFVCam:
    """Interface compatível com ``pyvirtualcam.Camera`` (``send``/``close``/``device``)."""

    device = "CelCam Pro (Media Foundation)"

    def __init__(
        self,
        largura: int,
        altura: int,
        fps: int = 30,
        *,
        abrir_buffer: Callable[[], object] | None = None,
        controle=None,
        relogio: Callable[[], float] = time.monotonic,
        iniciar_dll: bool = True,
    ) -> None:
        if largura % 2 or altura % 2 or largura < 2 or altura < 2:
            raise ValueError("largura e altura devem ser pares")
        if largura * altura * 3 // 2 > CAPACIDADE_DADOS:
            raise ValueError("resolução acima de 1920x1080 não suportada pelo backend mfvcam")
        self.largura, self.altura, self.fps = largura, altura, fps
        self._stride = largura
        self._relogio = relogio
        self._abrir_buffer = abrir_buffer or abrir_buffer_windows
        self._buf = None
        self._fechar_buf: Callable[[], None] | None = None
        self._seq = 0
        self._proxima_tentativa = 0.0
        self._controle = controle
        self._dll_iniciada = False
        if iniciar_dll:
            if self._controle is None:
                self._controle = ControleDll()
            hr = self._controle.iniciar()
            if hr < 0:
                raise RuntimeError(f"celcam_vcam_iniciar falhou (HRESULT 0x{hr & 0xFFFFFFFF:08X})")
            self._dll_iniciada = True
        self._tentar_abrir_buffer()

    @property
    def buffer_conectado(self) -> bool:
        return self._buf is not None

    def _tentar_abrir_buffer(self) -> bool:
        if self._buf is not None:
            return True
        agora = self._relogio()
        if agora < self._proxima_tentativa:
            return False
        self._proxima_tentativa = agora + INTERVALO_RETENTATIVA_S
        try:
            resultado = self._abrir_buffer()
        except Exception as e:  # noqa: BLE001 - ainda não existe: normal
            log.debug("Buffer mfvcam ainda indisponível: %s", e)
            return False
        if isinstance(resultado, tuple):
            self._buf, self._fechar_buf = resultado
        else:
            self._buf, self._fechar_buf = resultado, None
        self._seq = int(struct.unpack_from("<Q", self._buf, _OFF_FRAME_SEQ)[0]) & ~1
        self._escrever_cabecalho(active=0)
        return True

    def _escrever_cabecalho(self, *, active: int) -> None:
        cab = montar_cabecalho(
            self.largura, self.altura, self._stride, frame_seq=self._seq,
            timestamp_100ns=filetime_agora(), active=active,
        )
        # preserva consumer_width/height (48..55), escritos pela DLL
        self._buf[0:48] = cab[0:48]
        self._buf[56:64] = cab[56:64]

    def send(self, imagem: np.ndarray) -> None:
        """Escreve o quadro RGB. Sem buffer ainda: descarta o quadro (re-tenta a cada ~1 s)."""
        if imagem.shape[0] != self.altura or imagem.shape[1] != self.largura:
            raise ValueError("dimensões do frame diferem da câmera")
        if not self._tentar_abrir_buffer():
            return
        y, uv = rgb_para_nv12(imagem)
        buf = self._buf
        self._seq += 1  # ímpar: escrita em andamento
        struct.pack_into("<Q", buf, _OFF_FRAME_SEQ, self._seq)
        self._escrever_cabecalho(active=1)
        struct.pack_into("<Q", buf, _OFF_FRAME_SEQ, self._seq)  # cabeçalho reescreve frame_seq (ímpar)
        n_y = self._stride * self.altura
        buf[OFFSET_DADOS : OFFSET_DADOS + n_y] = y.tobytes()
        buf[OFFSET_DADOS + n_y : OFFSET_DADOS + n_y + n_y // 2] = uv.tobytes()
        self._seq += 1  # par: publicado
        struct.pack_into("<Q", buf, _OFF_FRAME_SEQ, self._seq)

    def close(self) -> None:
        if self._buf is not None:
            try:
                struct.pack_into("<I", self._buf, _OFF_ACTIVE, 0)
            except Exception:  # noqa: BLE001
                pass
        if self._fechar_buf is not None:
            try:
                self._fechar_buf()
            except Exception:  # noqa: BLE001
                pass
        self._buf = None
        if self._dll_iniciada and self._controle is not None:
            try:
                self._controle.parar()
            except Exception:  # noqa: BLE001
                pass
        self._dll_iniciada = False
