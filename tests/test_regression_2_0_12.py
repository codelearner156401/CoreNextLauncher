"""Local regression checks for the 2.0.12 fix release (no network).

Covers: version number, download/busy UI lock, settings persistence, time
machine rolling backup/restore, and the launch exit-code handling that drives
crash rollback and sentinel auto-disable.

Run:  QT_QPA_PLATFORM=offscreen python -B tests/test_regression_2_0_12.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="cnl-regression-2-0-12-"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CORENEXTLAUNCHER_HOME"] = str(_TMP / "home")

from launcher import APP_VERSION  # noqa: E402
from launcher.config import AppConfig, load_config  # noqa: E402
from launcher.services import time_machine  # noqa: E402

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


def pump(app, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)


def build_game() -> Path:
    game = _TMP / "game"
    (game / "versions" / "fabric-loader-0.16.14-1.20.1").mkdir(parents=True, exist_ok=True)
    raw = {
        "id": "fabric-loader-0.16.14-1.20.1",
        "inheritsFrom": "1.20.1",
        "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient",
        "libraries": [{"name": "net.fabricmc:fabric-loader:0.16.14"}],
    }
    vdir = game / "versions" / "fabric-loader-0.16.14-1.20.1"
    (vdir / "fabric-loader-0.16.14-1.20.1.json").write_text(
        json.dumps(raw), encoding="utf-8"
    )
    saves = game / "saves" / "world"
    saves.mkdir(parents=True, exist_ok=True)
    (saves / "level.dat").write_text("v1", encoding="utf-8")
    (game / "mods").mkdir(parents=True, exist_ok=True)
    return game


def test_version() -> None:
    print("version")
    check("APP_VERSION is 2.0.12", APP_VERSION == "2.0.12", APP_VERSION)


def test_time_machine() -> None:
    print("time machine")
    game = _TMP / "tm-game"
    world = game / "saves" / "world"
    world.mkdir(parents=True)
    (world / "level.dat").write_text("v1", encoding="utf-8")
    (world / "region").mkdir()
    (world / "region" / "r.0.0.mca").write_bytes(b"x" * 128)
    (world / "session.lock").write_text("lock", encoding="utf-8")

    first = time_machine.snapshot(game)
    check("first snapshot created", first is not None and first.path.is_file(), first)
    with zipfile.ZipFile(first.path) as archive:
        names = archive.namelist()
    check("snapshot contains world data", "saves/world/level.dat" in names, names)
    check("snapshot excludes session.lock", all("session.lock" not in n for n in names), names)
    check("first snapshot is rollback target", time_machine.latest_rollback(game) is not None)

    (world / "level.dat").write_text("v2", encoding="utf-8")
    second = time_machine.snapshot(game)
    check("second snapshot created", second is not None and second.slot != first.slot)

    crash = time_machine.snapshot(game, crash=True)
    check("crash snapshot marked not rollbackable", crash is not None and crash.crash)
    check("latest_rollback skips crash snapshot", time_machine.latest_rollback(game).slot == second.slot)

    # The rolling ring keeps exactly three archives; a fourth reuses slot 1.
    (world / "level.dat").write_text("v3", encoding="utf-8")
    fourth = time_machine.snapshot(game)
    archives = sorted(p.name for p in time_machine.time_machine_dir(game).glob("slot_*.zip"))
    check("at most three rolling archives", len(archives) == 3, archives)
    check("ring reuses slot_1", fourth.slot == "slot_1.zip", fourth.slot)

    (world / "level.dat").write_text("broken", encoding="utf-8")
    target = time_machine.latest_rollback(game)
    parked = time_machine.restore_snapshot(game, target)
    check("restore keeps parked current saves", parked.is_dir() and (parked / "world" / "level.dat").read_text(encoding="utf-8") == "broken")
    restored = (game / "saves" / "world" / "level.dat").read_text(encoding="utf-8")
    check("restore extracted selected snapshot", restored == "v3", restored)


def test_java_helpers() -> None:
    print("java install helpers")
    import io

    from launcher.services import java_install, net

    release = java_install.JavaRelease(
        major=21,
        version="21.0.5",
        vendor="Eclipse Adoptium",
        url="https://official.invalid/jdk.zip",
        filename="jdk.zip",
        size=123,
        sha256="",
    )
    old_mirrors = java_install.ADOPTIUM_MIRRORS
    old_ready = java_install._mirror_ready
    try:
        java_install.ADOPTIUM_MIRRORS = ("https://m1.invalid", "https://m2.invalid")
        java_install._mirror_ready = lambda url: url.startswith("https://m1.invalid")
        candidates = java_install._download_candidates(release)
    finally:
        java_install.ADOPTIUM_MIRRORS = old_mirrors
        java_install._mirror_ready = old_ready
    check("mirror candidate resolves to expected URL", candidates and candidates[0] == java_install.mirror_url("https://m1.invalid", release), candidates)
    check("official URL is always the final fallback", candidates and candidates[-1] == release.url, candidates)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../game-evil/pwn.txt", "x")
    buffer.seek(0)
    target = _TMP / "extract" / "game"
    caught = False
    try:
        with zipfile.ZipFile(buffer) as archive:
            java_install._safe_extract(archive, target)
    except net.NetworkError:
        caught = True
    check("zip path outside target is rejected", caught)
    check("prefix-sibling entry really escaped old startswith check", not str((target / "../game-evil/pwn.txt").resolve()).startswith(str(target.resolve()) + os.sep))


def test_ui() -> None:
    print("ui: build window")
    from PySide6.QtWidgets import QApplication

    from launcher import theme
    from launcher.core_client import CoreClient
    from launcher.main_window import MainWindow
    from launcher.ui import tasks as task_ui

    game = build_game()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    theme.apply_theme(app, "html", "light", "#77d7d7", "#4fb5b5")
    config = AppConfig(
        game_dir=str(game),
        java_path=str(ROOT / "moddev" / "jdk21" / "jdk-21.0.13.1+2" / "bin" / "java.exe"),
        interlink_mod=True,
    )
    window = MainWindow(CoreClient(), config)
    window.show()
    pump(app, 0.8)
    check("window constructed", window.tabs.count() == 7)
    check("settings card exposes sentinel switch", hasattr(window.settings_page, "interlink_check"))

    # ------------------------------------------------------ busy lock
    print("ui: busy lock")
    started = {"v": False}

    def slow(progress, cancelled):
        progress("测试下载", 1, 2)
        started["v"] = True
        time.sleep(0.6)
        return "done"

    result = {"v": None}
    task_ui.start_task(
        window,
        slow,
        on_done=lambda value: result.__setitem__("v", value),
        busy=True,
    )
    pump(app, 0.15)
    tab_bar = window.tabs.tab_bar
    check("busy task started", started["v"])
    check("busy hook counted", task_ui.busy_tasks() == 1, task_ui.busy_tasks())
    check("tab bar locked during download", not tab_bar.isEnabled())
    check("launch button locked during download", not window.launch_button.isEnabled())
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and (task_ui.busy_tasks() > 0 or result["v"] is None):
        app.processEvents()
        time.sleep(0.03)
    pump(app, 0.2)
    check("task finished with result", result["v"] == "done", result)
    check("busy hook released", task_ui.busy_tasks() == 0, task_ui.busy_tasks())
    check("tab bar re-enabled after download", tab_bar.isEnabled())
    check("launch button restored after download", window.launch_button.isEnabled())

    # ------------------------------------------------- sentinel settings
    print("ui: settings save")
    window.tabs.setCurrentWidget(window.settings_page)
    pump(app, 0.3)
    window.settings_page.set_current_version("fabric-loader-0.16.14-1.20.1")
    pump(app, 0.2)
    status_text = window.settings_page.interlink_status.text()
    check("sentinel status mentions 1.20.1 Fabric", "1.20.1" in status_text and "Fabric" in status_text, status_text)
    window.settings_page.interlink_check.setChecked(False)
    window.settings_page.backup_keep_spin.setValue(7)
    window._save_config(silent=True)
    saved = load_config()
    check("settings saved interlink_mod False", saved.interlink_mod is False, saved.interlink_mod)
    check("settings saved backup_keep 7", saved.backup_keep == 7, saved.backup_keep)
    window.settings_page.interlink_check.setChecked(True)
    window._save_config(silent=True)
    check("settings saved interlink_mod True", load_config().interlink_mod is True)

    # ----------------------------------- launch exit-code handling
    print("ui: crash exit-code handling")
    calls: list[tuple] = []
    window._auto_disable_sentinel = lambda reason: calls.append(("disable", reason))
    window._force_backup_then_offer = lambda reason: calls.append(("rollback", reason))
    window._analyze_crash_after_failure = lambda: calls.append(("analyze", ""))
    window._launch_reported = True
    window._stop_requested = False
    window._game_exit_code = 3
    window._on_launch_finished(0)  # kernel returned 0; game really returned 3
    check("game exit code triggers sentinel auto-disable", any(c[0] == "disable" and "3" in c[1] for c in calls), calls)
    check("game exit code triggers crash backup/rollback", any(c[0] == "rollback" for c in calls), calls)
    pump(app, 0.8)
    check("game exit code schedules crash analysis", any(c[0] == "analyze" for c in calls), calls)

    calls.clear()
    window._launch_reported = True
    window._game_exit_code = 0
    window._on_launch_finished(0)
    pump(app, 0.7)
    check("normal exit triggers no crash handling", calls == [], calls)

    window.close()
    pump(app, 0.5)


if __name__ == "__main__":
    try:
        test_version()
        test_time_machine()
        test_java_helpers()
        test_ui()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    if FAILURES:
        print(f"\n{len(FAILURES)} FAILED: {', '.join(FAILURES)}")
        raise SystemExit(1)
    print(f"\nALL {COUNT} REGRESSION CHECKS PASSED")
