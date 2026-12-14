# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the BioInsight desktop sidecar (onedir).

Build with:
    .venv\\Scripts\\pyinstaller.exe packaging/sidecar.spec --noconfirm

The Electron shell expects the result at ``dist/bioinsight-sidecar``.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

project_root = Path(SPECPATH).resolve().parent
src_dir = project_root / "src"

datas = [
    (str(src_dir / "bioinsight" / "ui" / "desktop"), "bioinsight/ui/desktop"),
]
hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("bioinsight")
    + ["sqlalchemy.dialects.sqlite", "sqlalchemy.dialects.sqlite.pysqlite"]
)

a = Analysis(
    [str(src_dir / "bioinsight" / "desktop_server.py")],
    pathex=[str(src_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["streamlit", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="bioinsight-sidecar",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="bioinsight-sidecar",
)
