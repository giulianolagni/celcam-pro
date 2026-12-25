# -*- mode: python ; coding: utf-8 -*-
"""Especificação PyInstaller do CelCam Pro Desktop (Windows/Linux, --onedir, sem console).

Uso (a partir de ``desktop/``):
    pyinstaller celcam.spec --noconfirm --clean
Saída: ``desktop/dist/CelCamPro/CelCamPro`` (``.exe`` no Windows).
"""

import glob
import importlib.util
import os
import sys

LINUX = sys.platform.startswith("linux")

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas, binaries, hiddenimports = [], [], []

# av (PyAV) traz as DLLs do FFmpeg; pyvirtualcam, zeroconf, numpy e sounddevice (PortAudio) têm extensões nativas.
for pacote in ("av", "pyvirtualcam", "zeroconf", "numpy", "sounddevice", "_sounddevice_data"):
    d, b, h = collect_all(pacote)
    datas += d
    binaries += b
    hiddenimports += h

binaries += collect_dynamic_libs("av")
binaries += collect_dynamic_libs("sounddevice")  # PortAudio (ignorado se ausente no sistema)

# onnxruntime é importado por importlib (ia_modelos.py): a análise estática do PyInstaller não o enxerga.
if importlib.util.find_spec("onnxruntime") is not None:
    binaries += collect_dynamic_libs("onnxruntime")
    hiddenimports += ["onnxruntime", "onnxruntime.capi.onnxruntime_pybind11_state"]
else:
    print("AVISO: onnxruntime ausente; os efeitos de IA não estarão disponíveis no pacote.")

# Modelos de IA embutidos (cache preenchido pelo scripts/build_release.ps1); sem eles o app baixa sob demanda.
_MODELOS = sorted(glob.glob(os.path.join(SPECPATH, "vendor", "modelos", "*.onnx")))
datas += [(_caminho, "modelos") for _caminho in _MODELOS]
if not _MODELOS:
    print("AVISO: nenhum modelo .onnx em vendor/modelos; o app baixará sob demanda.")

if LINUX:
    # Linux: instalador da webcam virtual (v4l2loopback) vai junto no pacote.
    _INSTALADOR = os.path.join(SPECPATH, "..", "scripts", "instalar_webcam_linux.sh")
    if os.path.isfile(_INSTALADOR):
        datas.append((_INSTALADOR, "."))
    else:
        print(f"AVISO: {_INSTALADOR} ausente.")
else:
    # UnityCapture (DirectShow, licença MIT): DLLs 64/32 bits embutidas para a ativação da webcam virtual
    # em 1 clique (celcam/video/ativacao_webcam.py). O cache em desktop/vendor/unitycapture é preenchido
    # pelo scripts/build_release.ps1 (baixa do GitHub se ausente).
    _UNITYCAPTURE = os.path.join(SPECPATH, "vendor", "unitycapture")
    for _nome in ("UnityCaptureFilter64.dll", "UnityCaptureFilter32.dll", "LICENSE-UnityCapture.txt"):
        _caminho = os.path.join(_UNITYCAPTURE, _nome)
        if os.path.isfile(_caminho):
            datas.append((_caminho, "unitycapture"))
        else:
            print(f"AVISO: {_caminho} ausente; a webcam virtual 1-clique não estará embutida.")

    # Câmera nativa Media Foundation (Windows 11): celcam_mfvcam.dll (scripts/build_mfvcam.ps1 -> vendor/mfvcam).
    _MFVCAM = os.path.join(SPECPATH, "vendor", "mfvcam", "celcam_mfvcam.dll")
    if os.path.isfile(_MFVCAM):
        datas.append((_MFVCAM, "mfvcam"))
    else:
        print(f"AVISO: {_MFVCAM} ausente; a câmera nativa Win11 não estará embutida (UnityCapture segue como fallback).")

# PySide6: os hooks do PyInstaller coletam plugins/DLLs dos módulos efetivamente importados.
hiddenimports += [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "zeroconf._utils.ipaddress",
    "zeroconf._handlers.answers",
]

# Módulos Qt/stdlib que o app não usa e que inflam muito o pacote (ex.: QtWebEngine).
excludes = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtDesigner",
    "PySide6.Qt3DCore",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "tkinter",
    "pytest",
    "jsonschema",
]

a = Analysis(
    ["celcam_entrada.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CelCamPro",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="CelCamPro",
)
