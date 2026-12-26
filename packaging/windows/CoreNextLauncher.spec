# -*- mode: python ; coding: utf-8 -*-
"""Windows onedir build for CoreNextLauncher 2.1.14.

Build from the repository root:
    python -m PyInstaller packaging/windows/CoreNextLauncher.spec --noconfirm --clean \
        --workpath build/win-2.1.14-work --distpath build/win-2.1.14-dist

Do NOT use dist/CoreNextLauncher as --distpath: in the developer tree that
name is an existing portable workspace with configs/instances.
"""

import sys
from pathlib import Path

_root = Path(SPECPATH).resolve().parents[1]
sys.path.insert(0, str(_root / "packaging"))

from qt_filters import EXCLUDED_MODULES, prune_toc  # noqa: E402


def _entries(relative, destination):
    """Bundle a path only when it exists, so a fresh checkout still builds."""
    target = _root / relative
    if not target.exists():
        return []
    return [(str(target), destination)]


_datas = [(str(_root / "launcher" / "resources"), "launcher/resources")]
_datas += _entries("tools/easytier", "tools/easytier")
_datas += _entries("licenses", "licenses")
_datas += _entries("THIRD_PARTY_NOTICES.md", ".")
# The 关于 page links to these, so they must exist next to the executable.
_datas += _entries("DISCLAIMER.md", ".")
_datas += _entries("LICENSE", ".")

a = Analysis(
    [str(_root / "main.py")],
    pathex=[str(_root)],
    binaries=[(str(_root / "build" / "mc_core.exe"), "build")],
    datas=_datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=list(EXCLUDED_MODULES),
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CoreNextLauncher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(_root / "assets" / "corelauncher.ico")],
)
coll = COLLECT(
    exe,
    prune_toc(a.binaries),
    prune_toc(a.datas),
    strip=False,
    upx=False,
    upx_exclude=[],
    name="CoreNextLauncher",
)
