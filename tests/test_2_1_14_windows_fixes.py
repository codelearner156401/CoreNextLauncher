"""Windows-stage regression tests for 2.1.14 fixes.

Run from the project root (Windows; the process-freeze test is Windows-only):

    python -B tests/test_2_1_14_windows_fixes.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="cnl-2114-fixes-"))
os.environ["CORENEXTLAUNCHER_HOME"] = str(_TMP / "home")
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


def _game(name: str) -> Path:
    game = _TMP / name
    world = game / "saves" / "world"
    world.mkdir(parents=True)
    (world / "level.dat").write_text("v1", encoding="utf-8")
    (world / "region").mkdir()
    (world / "region" / "r.0.0.mca").write_bytes(b"x" * 128)
    return game


def test_memory_policy() -> None:
    print("memory policy")
    from launcher.services.jvm import recommend_memory

    cases = {
        1024: (512, 128),
        2048: (1536, 384),
        4096: (2048, 1024),
        8192: (4096, 1024),
        16384: (6144, 1536),
        32768: (8192, 2048),
        65536: (16384, 4096),
    }
    for total, expected in cases.items():
        advice = recommend_memory(total)
        check(
            f"memory advice {total} MB = {expected}",
            (advice.max_mb, advice.min_mb) == expected,
            (advice.max_mb, advice.min_mb),
        )
        check(
            f"memory advice {total} MB leaves reserve for OS",
            advice.max_mb < total and 0 < advice.min_mb <= advice.max_mb,
            (advice.min_mb, advice.max_mb),
        )
    check("invalid memory reading stays conservative", recommend_memory(0).max_mb <= 512)


def test_time_machine_errors() -> None:
    print("time machine: atomic failure / corrupt manifest")
    from launcher.services import time_machine

    game = _game("tm-error")
    first = time_machine.snapshot(game)
    check("initial snapshot exists", first is not None and first.path.is_file())
    before = [(s.slot, s.time, s.bytes) for s in time_machine.list_snapshots(game)]

    original_write = zipfile.ZipFile.write

    def _failing_write(self, filename, arcname=None, compress_type=None, compresslevel=None):
        raise OSError("simulated save read failure")
        return original_write(self, filename, arcname, compress_type, compresslevel)

    with mock.patch.object(zipfile.ZipFile, "write", _failing_write):
        try:
            time_machine.snapshot(game, crash=True)
            raised = False
        except time_machine.TimeMachineError as exc:
            raised = True
            detail = str(exc)
    check("snapshot IO failure raises TimeMachineError", raised, locals().get("detail"))
    after = [(s.slot, s.time, s.bytes) for s in time_machine.list_snapshots(game)]
    check("failed snapshot leaves old slot/manifest intact", after == before, (before, after))
    folder = time_machine.time_machine_dir(game)
    check("failed snapshot leaves no .part temp", not list(folder.glob("*.part")), list(folder.iterdir()))
    check(
        "failed snapshot did not create extra slot",
        sorted(p.name for p in folder.glob("slot_*.zip")) == [first.slot],
        sorted(p.name for p in folder.glob("slot_*.zip")),
    )

    manifest = folder / time_machine.MANIFEST_NAME
    manifest.write_text("{not json", encoding="utf-8")
    try:
        time_machine.list_snapshots(game)
        raised = False
    except time_machine.TimeMachineError:
        raised = True
    check("corrupt manifest is reported, not treated as empty", raised)


def test_time_machine_concurrent() -> None:
    print("time machine: concurrent snapshots are serialised")
    from launcher.services import time_machine

    game = _game("tm-concurrent")
    barrier = threading.Barrier(3)
    results: list = []
    errors: list = []

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            results.append(time_machine.snapshot(game))
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    check("concurrent snapshots finish without errors", not errors, errors)
    check(
        "three concurrent snapshots use three distinct A/B/C slots",
        sorted(i.slot for i in results if i is not None)
        == sorted(time_machine.SLOT_NAMES),
        [(i.slot, i.bytes) for i in results if i is not None],
    )
    check("manifest lists all three valid archives", len(time_machine.list_snapshots(game)) == 3)
    for info in results:
        if info is None:
            continue
        with zipfile.ZipFile(info.path) as archive:
            if archive.testzip() is not None:
                errors.append(f"bad zip {info.slot}")
    check("all three concurrent archives pass zip CRC", not errors, errors)


def _fake_window(logs: _Log, game: Path, offers: list, states: dict | None = None) -> types.SimpleNamespace:
    state = states if states is not None else {"asked": False, "active": False}
    return types.SimpleNamespace(
        log_page=logs,
        _launch_game_dir=game,
        _offer_rollback=lambda reason: offers.append(("offer", reason)),
        _rollback_asked=state["asked"],
        _rollback_flow_active=state["active"],
        _report_time_machine_error=lambda message, **kwargs: logs.log("error", message),
    )


def test_death_flow_order() -> None:
    print("time machine: hard-mode death snapshot-before-offer")
    import launcher.main_window as mw
    from launcher.main_window import MainWindow
    from launcher.services import time_machine

    game = _game("tm-death")
    logs = _Log()
    offers: list = []
    state = {"asked": False, "active": False}
    fake = _fake_window(logs, game, offers, state)
    fake._force_backup_then_offer = lambda reason: offers.append(("force", reason))
    MainWindow._on_core_event(fake, {"type": "cnl_death"})
    check("cnl_death asks for forced snapshot, not direct prompt", [x[0] for x in offers] == ["force"], offers)

    # Real _force_backup_then_offer with synchronous worker and a real snapshot.
    def _sync_start(owner, function, *, on_done=None, on_failed=None, on_progress=None, busy=False):
        try:
            result = function(lambda *args: None, lambda: False)
        except Exception as exc:  # noqa: BLE001
            if on_failed is not None:
                on_failed(str(exc))
        else:
            if on_done is not None:
                on_done(result)

    offers.clear()
    logs.entries.clear()
    fake2 = _fake_window(logs, time_machine.resolve_game_dir(game), offers)
    fake2._time_machine_game_dir = lambda: time_machine.resolve_game_dir(game)
    with mock.patch.object(mw, "start_task", _sync_start):
        MainWindow._force_backup_then_offer(fake2, "单人极限模式死亡")
    check("forced snapshot is taken before the offer callback", len(offers) == 1 and offers[0][0] == "offer", offers)
    check("forced snapshot marked crash and saved", time_machine.list_snapshots(game)[0].crash is True)

    # Snapshot failure: no offer, error UI/log path invoked; state released.
    offers.clear()
    logs.entries.clear()
    state2 = {"asked": False, "active": False}
    fake3 = _fake_window(logs, time_machine.resolve_game_dir(game), offers, state2)
    fake3._time_machine_game_dir = lambda: time_machine.resolve_game_dir(game)
    with mock.patch.object(time_machine, "snapshot", side_effect=OSError("simulated disk full")), mock.patch.object(
        mw, "start_task", _sync_start
    ):
        MainWindow._force_backup_then_offer(fake3, "单人极限模式死亡")
    check("failed forced snapshot does not offer rollback", not offers, offers)
    check("failed forced snapshot logs and opens error path", bool(logs.entries), logs.entries)
    check("failed forced snapshot clears in-flight state", state2["active"] is False, state2)


def _wait_for_process_name(pid: int, name: str, timeout: float = 3.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            from launcher.services import process_guard

            if (pid, name) in process_guard.list_processes() or any(
                p == pid and n.lower() == name.lower() for p, n in process_guard.list_processes()
            ):
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


def _thread_wait_reasons(pid: int) -> str:
    command = (
        f"(Get-Process -Id {pid}).Threads | "
        "Group-Object WaitReason | ForEach-Object { $_.Name + '=' + $_.Count }"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return (result.stdout + result.stderr).strip()


def test_process_guard_real() -> None:
    print("process freeze: real suspend/resume on a harmless copied ping child")
    if os.name != "nt":
        print("  SKIP  Windows-only")
        return
    from launcher.services import process_guard

    ping = shutil.which("ping") or str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "ping.exe")
    probe_name = f"cnl_freeze_probe_{os.getpid()}_{int(time.time())}.exe"
    probe_path = _TMP / probe_name
    shutil.copy2(ping, probe_path)
    process = subprocess.Popen(
        [str(probe_path), "-n", "30", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    suspended: list[int] = []
    try:
        check("copied probe process is visible", _wait_for_process_name(process.pid, probe_name), process.pid)
        before = _thread_wait_reasons(process.pid)
        failures: list[str] = []
        suspended = process_guard.suspend_targets([probe_name], failures=failures)
        check("suspend_targets returned our probe PID", process.pid in suspended, (suspended, failures))
        time.sleep(0.35)
        during = _thread_wait_reasons(process.pid)
        check("probe threads are really Suspended", "Suspended" in during, during)
        failed_resume: list[str] = []
        resumed = process_guard.resume_pids(suspended, failures=failed_resume)
        check("resume_pids returned count", resumed == 1, (resumed, failed_resume))
        deadline = time.time() + 2.0
        after = ""
        while time.time() < deadline:
            after = _thread_wait_reasons(process.pid)
            if "Suspended" not in after:
                break
            time.sleep(0.1)
        check("probe threads are no longer Suspended", "Suspended" not in after, after)
        check("probe was not suspended before", "Suspended" not in before, before)

        # _freeze_background / _unfreeze_background integration with UI log.
        from launcher.main_window import MainWindow
        from launcher.platform.capabilities import capabilities_for

        logs = _Log()
        fake = types.SimpleNamespace(
            config=types.SimpleNamespace(freeze_background=True, freeze_targets=probe_name),
            _frozen_pids=[],
            log_page=logs,
            capabilities=capabilities_for("windows"),
        )
        MainWindow._freeze_background(fake)
        check("_freeze_background records PID", process.pid in fake._frozen_pids, fake._frozen_pids)
        MainWindow._unfreeze_background(fake)
        check("_unfreeze_background clears frozen list", fake._frozen_pids == [], fake._frozen_pids)
        check("freeze/unfreeze events logged", any("冻结" in str(e) for e in logs.entries), logs.entries)
    finally:
        if suspended:
            try:
                process_guard.resume_pids(suspended)
            except Exception:
                pass
        try:
            process.kill()
        except Exception:
            pass
        try:
            process.wait(timeout=3)
        except Exception:
            pass


class _FakeKernel:
    def __init__(self) -> None:
        self.available = True
        self.calls: list[str] = []

    def download_url(self, url, dest, **kwargs):
        self.calls.append(url)
        path = Path(dest)
        path.parent.mkdir(parents=True, exist_ok=True)
        if "mirror.invalid" in url:
            path.write_bytes(b"<!DOCTYPE html><html><body>mirror error page</body></html>")
        else:
            path.write_bytes(b"PK\x03\x04real-github-payload" + b"x" * 2048)
        return {"path": str(path), "size": path.stat().st_size}


def test_download_kernel_falls_back_to_github() -> None:
    print("GitHub download: kernel tries mirror, rejects HTML, then direct")
    from launcher.services import fast_download as fd

    target = _TMP / "downloads" / "release.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"stale destination from an earlier run")
    kernel = _FakeKernel()
    url = "https://github.com/example/repo/releases/download/v2.1.14/release.zip"
    result = fd.download_via(
        kernel,
        url,
        target,
        mirrors=["https://mirror.invalid/"],
        use_mirror=True,
        threads=2,
        timeout=3,
        progress=None,
    )
    check("kernel received mirror then original URL", len(kernel.calls) == 2 and kernel.calls[-1] == url, kernel.calls)
    check("mirror HTML was rejected and final file is real payload", target.read_bytes().startswith(b"PK\x03\x04"), target.read_bytes()[:40])
    check("result reports original URL", result.get("url") == url, result.get("url"))
    check("result reports 2 attempts", result.get("attempts") == 2, result.get("attempts"))


def test_download_python_falls_back_to_github() -> None:
    print("GitHub download: built-in downloader rejects HTML mirror page")
    from launcher.services import fast_download as fd

    payload = b"PK\x03\x04" + bytes(range(256)) * 16

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.startswith("/mirror/"):
                body = b"<!DOCTYPE html><html><body>accelerator blocked</body></html>"
                content_type = "text/html"
            else:
                body = payload
                content_type = "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        url = f"{base}/payload.bin"
        prefix = f"{base}/mirror/"
        target = _TMP / "downloads" / "python-fallback.zip"
        with mock.patch.object(fd, "is_mirrorable", return_value=True):
            result = fd.download(url, target, mirrors=[prefix], use_mirror=True, threads=2, timeout=5)
        check("built-in downloader rejects mirror HTML and uses direct URL", result.get("url") == url, result.get("url"))
        check("built-in fallback leaves correct file bytes", target.read_bytes() == payload, len(target.read_bytes()))
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    tests = (
        test_memory_policy,
        test_time_machine_errors,
        test_time_machine_concurrent,
        test_death_flow_order,
        test_process_guard_real,
        test_download_kernel_falls_back_to_github,
        test_download_python_falls_back_to_github,
    )
    try:
        for test in tests:
            test()
        print()
        if FAILURES:
            print(f"{len(FAILURES)} FAILURES:")
            for item in FAILURES:
                print("  -", item)
            return 1
        print(f"ALL {COUNT} WINDOWS 2.1.14 FIX CHECKS PASSED")
        return 0
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
