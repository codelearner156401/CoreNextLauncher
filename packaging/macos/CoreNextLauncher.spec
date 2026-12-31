# -*- mode: python ; coding: utf-8 -*-
"""macOS app build for CoreNextLauncher 2.1.14 (pure desktop launcher).

Build on a macOS host after compiling the C++ core:
    cmake -S . -B build-macos -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_PREFIX_PATH="$(brew --prefix openssl@3);$(brew --prefix curl)"
    cmake --build build-macos -j
    python -m PyInstaller packaging/macos/CoreNextLauncher.spec --noconfirm --clean \
        --workpath build/macos-2.1.14-work --distpath build/macos-2.1.14-dist

Windows-only EasyTier binaries are intentionally not bundled. The app bundle
contains build/mc_core and keeps the same Python data layout as other builds.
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


_core = Path(os.environ.get("CNL_CORE_BINARY", str(_root / "build-macos" / "mc_core")))
if not _core.is_file():
    raise SystemExit(f"missing macOS core binary: {_core}")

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
app = BUNDLE(
    coll,
    name="CoreNextLauncher.app",
    icon=None,
    bundle_identifier="com.corenext.launcher",
    version="2.1.14",
    info_plist={
        "CFBundleDisplayName": "CoreNextLauncher",
        "CFBundleShortVersionString": "2.1.14",
        "CFBundleVersion": "2.1.14",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
    },
)
