"""Stage-0 metrics for the 2.1.14 baseline (2.0.12 code, 45b0cd4).

Read-only with respect to the real workspace: a temporary CORENEXTLAUNCHER_HOME
and a tiny temporary game directory are used for the GUI construction probe.
Run from the repository root:

    python -B tools/dev/baseline_2_1_14.py
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="cnl-baseline-2.1.14-"))
os.environ["CORENEXTLAUNCHER_HOME"] = str(TMP / "home")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(ROOT))


def file_info(path: Path) -> dict:
    if not path.is_file():
        return {"exists": False}
    raw = path.read_bytes()
    return {
        "exists": True,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def source_stats() -> dict:
    files = list((ROOT / "launcher").rglob("*.py")) + [ROOT / "main.py"] + list((ROOT / "src").glob("*"))
    files = [p for p in files if p.is_file() and "__pycache__" not in p.parts]
    total_lines = 0
    for path in files:
        try:
            total_lines += len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            continue
    return {"files": len(files), "lines": total_lines}


def process_memory_mb() -> float | None:
    if os.name != "nt":
        return None

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), ctypes.c_ulong]
    psapi.GetProcessMemoryInfo.restype = ctypes.c_int
    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return None
    return round(counters.WorkingSetSize / (1024 * 1024), 1)


def git_head() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10
        ).stdout.strip()
    except Exception:
        return ""


def make_game() -> Path:
    game = TMP / "game"
    version = "1.20.1"
    vdir = game / "versions" / version
    vdir.mkdir(parents=True)
    (vdir / f"{version}.json").write_text(
        json.dumps({"id": version, "type": "release", "mainClass": "net.minecraft.client.main.Main"}),
        encoding="utf-8",
    )
    (game / "saves" / "world").mkdir(parents=True)
    (game / "saves" / "world" / "level.dat").write_bytes(b"x")
    (game / "mods").mkdir()
    return game


def measure_gui() -> dict:
    from PySide6 import __version__ as pyside_version
    from PySide6.QtWidgets import QApplication

    from launcher import APP_VERSION, theme
    from launcher.config import AppConfig
    from launcher.core_client import CoreClient

    game = make_game()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply_theme(app, "html", "light", "#77d7d7", "#4fb5b5")
    config = AppConfig(game_dir=str(game), ui_style="html", theme="light")

    # Import is deliberately outside the construction timer but inside the
    # working-set reading: by this point all Qt/Python modules are resident.
    from launcher.main_window import MainWindow

    gc.collect()
    rss_before = process_memory_mb()
    started = time.perf_counter()
    window = MainWindow(CoreClient(), config)
    window.show()
    for _ in range(8):
        app.processEvents()
        time.sleep(0.03)
    construct_seconds = round(time.perf_counter() - started, 3)
    # Wait for the asynchronous version scan so the idle reading includes the
    # real version list (a zero count would not be a useful baseline).
    scan_deadline = time.perf_counter() + 8.0
    while time.perf_counter() < scan_deadline and window.version_list.count() == 0:
        app.processEvents()
        time.sleep(0.03)
    settle_deadline = time.perf_counter() + 0.8
    while time.perf_counter() < settle_deadline:
        app.processEvents()
        time.sleep(0.03)
    gc.collect()
    rss_after = process_memory_mb()
    tabs = window.tabs.count()
    version_count = window.version_list.count()
    scan_ready = time.perf_counter() - started
    window.close()
    for _ in range(6):
        app.processEvents()
        time.sleep(0.02)
    return {
        "app_version": APP_VERSION,
        "pyside6": pyside_version,
        "ui_style": "html (tiffany)",
        "platform": "offscreen",
        "construct_seconds": construct_seconds,
        "scan_ready_seconds": round(scan_ready, 3),
        "rss_before_mb": rss_before,
        "rss_after_mb": rss_after,
        "tabs": tabs,
        "versions_loaded": version_count,
    }


def main() -> int:
    try:
        import PyInstaller
        from PySide6 import __version__ as pyside_version

        report = {
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "git_head": git_head(),
            "python": sys.version.split()[0],
            "pyside6": pyside_version,
            "pyinstaller": getattr(PyInstaller, "__version__", ""),
            "platform": platform.platform(),
            "source": source_stats(),
            "artifacts": {
                "dist/CoreNextLauncher.exe": file_info(ROOT / "dist" / "CoreNextLauncher.exe"),
                "dist/CoreNextLauncher_2.0.12_Fix.zip": file_info(ROOT / "dist" / "CoreNextLauncher_2.0.12_Fix.zip"),
                "dist/CoreNextLauncher/_internal": {"exists": (ROOT / "dist" / "CoreNextLauncher" / "_internal").is_dir()},
            },
            "licenses": {
                "root_LICENSE": (ROOT / "LICENSE").read_text(encoding="utf-8", errors="replace").splitlines()[0],
                "canonical_LGPL": (ROOT / "licenses" / "LGPL-3.0.txt").is_file(),
                "canonical_GPL": (ROOT / "licenses" / "GPL-3.0.txt").is_file(),
                "canonical_Apache": (ROOT / "licenses" / "Apache-2.0.txt").is_file(),
                "existing": sorted(str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "licenses").rglob("*") if p.is_file()),
            },
            "gui": measure_gui(),
        }
        out = ROOT / "docs" / "baseline_2_1_14.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
