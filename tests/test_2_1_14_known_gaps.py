"""Stage-0 RED tests for CoreNextLauncher 2.1.14.

These checks intentionally describe the *target* behaviour.  Run against the
2.0.12 baseline (45b0cd4) they must fail; stage 1/2/4 should make them pass.
They are kept separate from selftest.py so the existing regression suite stays
green while the failing list is reviewed.

Run from the project root:

    python -B tests/test_2_1_14_known_gaps.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FAILURES: list[str] = []
COUNT = 0


def check(name: str, condition: bool, detail: object = "") -> None:
    global COUNT
    COUNT += 1
    if condition:
        print("  PASS ", name)
    else:
        print("  FAIL ", name, "->", detail)
        FAILURES.append(name)


class _Log:
    def __init__(self) -> None:
        self.entries: list[tuple] = []

    def log(self, *args) -> None:
        self.entries.append(args)


def test_version() -> None:
    print("version")
    from launcher import APP_VERSION

    check("global version is 2.1.14", APP_VERSION == "2.1.14", APP_VERSION)


def test_onedir_packaging() -> None:
    print("packaging")
    specs = [
        p
        for p in ROOT.rglob("*.spec")
        if "pyinstaller-build" not in p.parts and "dist" not in p.parts
    ]
    onedir = any(
        "COLLECT(" in p.read_text(encoding="utf-8", errors="replace")
        and "exclude_binaries=True" in p.read_text(encoding="utf-8", errors="replace")
        for p in specs
    )
    check("PyInstaller spec uses onedir (COLLECT + exclude_binaries)", onedir, [str(p) for p in specs])


def test_legal_texts() -> None:
    print("legal")
    for name in ("LGPL-3.0.txt", "GPL-3.0.txt", "Apache-2.0.txt"):
        check(f"canonical license text licenses/{name}", (ROOT / "licenses" / name).is_file())
    # NOTE: whether the project LICENSE itself changes from MIT to LGPL-3.0 is
    # a maintainer decision (open question); it is intentionally not asserted
    # here.  The full license texts are required either way.


def test_memory_reserve() -> None:
    print("memory")
    from launcher.services import jvm

    advice = jvm.recommend_memory(2048)
    check(
        "recommend_memory(2048) reserves memory for the OS (Xmx < 2048)",
        advice.max_mb < 2048,
        f"Xmx={advice.max_mb} Xms={advice.min_mb}",
    )
    low = jvm.recommend_memory(1024)
    check(
        "1 GiB machine is not recommended a 2 GiB heap",
        low.max_mb < 1024,
        f"Xmx={low.max_mb} Xms={low.min_mb}",
    )


def test_death_orders_backup_before_offer() -> None:
    print("time machine: hard-mode death ordering")
    from launcher.main_window import MainWindow

    calls: list[tuple] = []
    fake = types.SimpleNamespace(
        log_page=_Log(),
        _offer_rollback=lambda reason: calls.append(("offer", reason)),
        _force_backup_then_offer=lambda reason: calls.append(("force", reason)),
    )
    MainWindow._on_core_event(fake, {"type": "cnl_death"})
    check(
        "cnl_death requests a forced snapshot instead of prompting immediately",
        [c[0] for c in calls] == ["force"],
        calls,
    )


def test_failed_forced_snapshot_does_not_auto_offer() -> None:
    print("time machine: failure path")
    import launcher.main_window as mw
    from launcher.main_window import MainWindow
    from launcher.services import time_machine

    tmp = tempfile.TemporaryDirectory(prefix="cnl-gap-tm-")
    game = Path(tmp.name)
    logs = _Log()
    calls: list[tuple] = []
    fake = types.SimpleNamespace(
        log_page=logs,
        _launch_game_dir=game,
        _offer_rollback=lambda reason: calls.append(("offer", reason)),
        _rollback_asked=False,
        _rollback_flow_active=False,
        _time_machine_game_dir=lambda: time_machine.resolve_game_dir(game),
        _report_time_machine_error=lambda message, **kwargs: logs.log("error", message),
    )

    def _sync_start(owner, function, *, on_done=None, on_failed=None, on_progress=None, busy=False):
        try:
            result = function(lambda *args: None, lambda: False)
        except Exception as exc:  # noqa: BLE001 - mirrors Task's failure signal
            if on_failed is not None:
                on_failed(str(exc))
        else:
            if on_done is not None:
                on_done(result)

    with mock.patch.object(time_machine, "snapshot", side_effect=OSError("simulated disk full")), mock.patch.object(
        mw, "start_task", _sync_start
    ):
        MainWindow._force_backup_then_offer(fake, "单人极限模式死亡")
    check("failed forced snapshot still writes a log entry", bool(logs.entries), logs.entries)
    check(
        "failed forced snapshot does NOT automatically offer rollback",
        not calls,
        calls,
    )
    tmp.cleanup()


def test_freeze_ctypes_prototypes() -> None:
    print("process freeze: ctypes ABI")
    if os.name != "nt":
        print("  SKIP  Windows-only ctypes check")
        return
    from ctypes import wintypes

    from launcher.services import process_guard as pg

    open_process = pg._kernel32.OpenProcess
    restype = getattr(open_process, "restype", None)
    check(
        "OpenProcess.restype is a pointer-sized HANDLE (not default c_long)",
        restype in (wintypes.HANDLE, __import__("ctypes").c_void_p),
        restype,
    )
    check(
        "OpenProcess declares argtypes",
        bool(getattr(open_process, "argtypes", None)),
        getattr(open_process, "argtypes", None),
    )
    snapshot = pg._kernel32.CreateToolhelp32Snapshot
    check(
        "CreateToolhelp32Snapshot.restype is a HANDLE",
        getattr(snapshot, "restype", None) in (wintypes.HANDLE, __import__("ctypes").c_void_p),
        getattr(snapshot, "restype", None),
    )


def main() -> int:
    tests = (
        test_version,
        test_onedir_packaging,
        test_legal_texts,
        test_memory_reserve,
        test_death_orders_backup_before_offer,
        test_failed_forced_snapshot_does_not_auto_offer,
        test_freeze_ctypes_prototypes,
    )
    for test in tests:
        test()
    print()
    if FAILURES:
        print(f"RED BASELINE: {len(FAILURES)}/{COUNT} checks failing (expected on 2.0.12):")
        for name in FAILURES:
            print("  -", name)
        return 1
    print(f"ALL {COUNT} 2.1.14 KNOWN-GAP CHECKS PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
