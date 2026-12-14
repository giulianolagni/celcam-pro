# -*- mode: python ; coding: utf-8 -*-
"""Especificação PyInstaller do CelCam Pro Desktop (Windows, --onedir, sem console).

Uso (a partir de ``desktop/``):
    pyinstaller celcam.spec --noconfirm --clean
Saída: ``desktop/dist/CelCamPro/CelCamPro.exe``.
"""

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas, binaries, hiddenimports = [], [], []

# av (PyAV) traz as DLLs do FFmpeg; pyvirtualcam, zeroconf e numpy têm extensões nativas.
for pacote in ("av", "pyvirtualcam", "zeroconf", "numpy"):
    d, b, h = collect_all(pacote)
    datas += d
    binaries += b
    hiddenimports += h

binaries += collect_dynamic_libs("av")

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
