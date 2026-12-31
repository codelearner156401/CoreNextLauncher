# -*- mode: python ; coding: utf-8 -*-
"""Linux onedir build for CoreNextLauncher 2.1.14 (pure desktop launcher).

Build on a Linux host from the repository root after compiling the C++ core:
    cmake -S . -B build-linux -G Ninja -DCMAKE_BUILD_TYPE=Release
    cmake --build build-linux -j
    python -m PyInstaller packaging/linux/CoreNextLauncher.spec --noconfirm --clean \
        --workpath build/linux-2.1.14-work --distpath build/linux-2.1.14-dist

Windows-only EasyTier binaries are intentionally not bundled. The kernel binary
is placed at the same ``build/mc_core`` relative path used by the Windows build.
"""

import os
import sys
from pathlib import Path

_root = Path(SPECPATH).resolve().parents[1]
sys.path.insert(0, str(_root / "packaging"))

from qt_filters import EXCLUDED_MODULES  # noqa: E402


def _entries(relative, destination):
    target = _root / relative
    if not target.exists():
        return []
    return [(str(target), destination)]


_core = Path(os.environ.get("CNL_CORE_BINARY", str(_root / "build-linux" / "mc_core")))
if not _core.is_file():
    raise SystemExit(f"missing Linux core binary: {_core}")

_datas = [(str(_root / "launcher" / "resources"), "launcher/resources")]
_datas += _entries("licenses", "licenses")
_datas += _entries("THIRD_PARTY_NOTICES.md", ".")
_datas += _entries("DISCLAIMER.md", ".")
_datas += _entries("LICENSE", ".")

a = Analysis(
    [str(_root / "main.py")],
    pathex=[str(_root)],
    binaries=[(str(_core), "build")],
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
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="CoreNextLauncher",
)
