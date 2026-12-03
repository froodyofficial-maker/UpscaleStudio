# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: one-folder build -> dist/UpscaleStudio/UpscaleStudio.exe
# (the tools folder with FFmpeg + Real-ESRGAN is copied next to the exe by build.bat)

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[("assets/icon.png", "assets")],
    hiddenimports=["PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets"],
    excludes=["tkinter", "unittest", "pydoc_data", "PySide6.QtPdf", "PySide6.QtDesigner",
              "PySide6.QtSql", "PySide6.QtTest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="UpscaleStudio",
    console=False,
    icon="assets/icon.ico",
    version="build/version_info.txt",
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="UpscaleStudio", upx=False)
