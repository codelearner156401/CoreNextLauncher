"""Stage-2 platform capability / gating tests for CoreNextLauncher 2.1.14.

Run from the project root:

    python -B tests/test_2_1_14_platform_layer.py

Covers pure Python capability matrices, C++ ``mc_core capabilities`` on this
Windows host, runtime executable naming, SettingsPage hiding/disabling on a
simulated Linux capability matrix, and MainWindow._freeze_background no-op on
non-Windows. C++ POSIX compile/run needs a real Linux/macOS host (not available
on this Windows-only machine; see docs/RELEASE_2.1.14.md).
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="cnl-2114-platform-"))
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


def test_capability_matrix() -> None:
    print("pure capability matrix")
    from launcher.platform.capabilities import capabilities_for, unsupported_message

    win = capabilities_for("win32", "AMD64")
    check("Windows platform recognized", win.is_windows and win.os_key == "windows", win)
    for feature in (
        "process_freeze",
        "process_priority",
        "memory_monitor",
        "sentinel_injection",
        "hardcore_death_udp",
        "easytier",
        "dpapi",
        "java_auto_install",
        "java_launch",
        "time_machine",
    ):
        check(f"Windows supports {feature}", win.supports(feature))

    linux = capabilities_for("linux", "x86_64")
    check("Linux os key", linux.os_key == "linux" and not linux.is_windows, linux)
    for feature in (
        "version_scan",
        "download",
        "java_launch",
        "time_machine",
        "update_check",
        "basic_ui",
        "java_auto_install",
    ):
        check(f"Linux keeps {feature}", linux.supports(feature))
    for feature in (
        "process_freeze",
        "process_priority",
        "memory_monitor",
        "sentinel_injection",
        "hardcore_death_udp",
        "easytier",
        "dpapi",
    ):
        check(f"Linux disables {feature}", not linux.supports(feature), feature)
    check("Linux unsupported reason has required wording", "当前平台暂不支持" in unsupported_message("process_freeze", linux))
    check("supported feature reason is empty", linux.unsupported_reason("java_launch") == "")

    mac = capabilities_for("Darwin", "arm64")
    check("macOS os key", mac.os_key == "macos" and mac.display_name == "macOS", mac)
    check("macOS keeps core launcher features", mac.supports("java_launch") and mac.supports("time_machine"))
    check("macOS enables managed Java runtime", mac.supports("java_auto_install"))
    check("macOS disables Windows-only features", not mac.supports("process_freeze") and not mac.supports("sentinel_injection"))
    check("macOS arch normalized", mac.arch == "arm64", mac.arch)

    unknown = capabilities_for("plan9", "mips")
    check("unknown platform gets no core feature claims", not unknown.supports("java_launch") and not unknown.supports("download"))


def test_from_core_narrows() -> None:
    print("C++ capability payload validation")
    from launcher.platform.capabilities import from_core

    fake_linux = from_core(
        {
            "os": "linux",
            "arch": "64",
            "version_scan": True,
            "download": True,
            "java_launch": True,
            "time_machine": True,
            "update_check": True,
            "basic_ui": True,
            "process_freeze": True,  # malicious/buggy kernel cannot widen this
            "memory_monitor": True,
            "sentinel_injection": True,
            "easytier": True,
            "dpapi": True,
        }
    )
    check("Linux payload remains Linux", fake_linux.os_key == "linux")
    check("kernel cannot widen Linux process_freeze", not fake_linux.supports("process_freeze"))
    check("kernel cannot widen Linux sentinel", not fake_linux.supports("sentinel_injection"))
    check("64 kernel arch maps to x86_64", fake_linux.arch == "x86_64", fake_linux.arch)
    check("Linux java_launch from kernel", fake_linux.supports("java_launch"))

    mac = from_core({"os": "osx", "arch": "arm64", "java_launch": True, "process_freeze": False})
    check("osx kernel key maps to macOS", mac.os_key == "macos" and mac.arch == "arm64", mac)


def test_windows_core_capabilities_command() -> None:
    print("C++ core capabilities command")
    from launcher.core_client import CoreClient

    client = CoreClient()
    check("kernel is available in build/ or released workspace", client.available, client.exe_path)
    payload = client.capabilities()
    check("core reports Windows on this host", payload.get("os") == "windows", payload)
    check("core version is 2.1.14", payload.get("core_version") == "2.1.14", payload.get("core_version"))
    for feature in ("version_scan", "download", "java_launch", "time_machine", "basic_ui", "process_freeze", "memory_monitor", "sentinel_injection", "hardcore_death_udp"):
        check(f"Windows core reports {feature}", payload.get(feature) is True, payload.get(feature))
    check("core launcher runs via platform spawn layer", payload.get("arch") in ("64", "arm64", "32"), payload.get("arch"))


def test_runtime_names() -> None:
    print("runtime executable naming")
    from launcher.platform.runtime import ensure_executable, kernel_binary_name

    name = kernel_binary_name()
    check("kernel binary name follows OS", name == ("mc_core.exe" if os.name == "nt" else "mc_core"), name)
    existing = ROOT / "build" / name
    check("build kernel exists", existing.is_file(), existing)
    check("ensure_executable accepts existing file", ensure_executable(existing))
    check("ensure_executable rejects missing file", not ensure_executable(ROOT / "build" / "does-not-exist-cnl"))


def test_settings_gating() -> None:
    print("SettingsPage capability gating")
    from PySide6.QtWidgets import QApplication

    from launcher.config import AppConfig
    from launcher.platform.capabilities import capabilities_for
    from launcher.ui.settings_page import SettingsPage

    app = QApplication.instance() or QApplication(sys.argv[:1])
    linux = capabilities_for("linux", "x86_64")
    page = SettingsPage(AppConfig(), capabilities=linux)
    check("Linux freeze controls disabled", not page.freeze_check.isEnabled() and not page.freeze_targets_edit.isEnabled())
    check("Linux freeze group hidden", page.freeze_box.isHidden())
    check("Linux freeze hint visible", not page.freeze_unavailable_label.isHidden() and "当前平台暂不支持" in page.freeze_unavailable_label.text(), page.freeze_unavailable_label.text())
    check("Linux Sentinel controls disabled", not page.interlink_check.isEnabled() and not page.interlink_install_button.isEnabled() and not page.interlink_remove_button.isEnabled())
    check("Linux Sentinel status says unsupported", "当前平台暂不支持" in page.interlink_status.text(), page.interlink_status.text())
    check("Linux DPAPI note is truthful", "600" in page.ai_storage_note.text() and "DPAPI" in page.ai_storage_note.text(), page.ai_storage_note.text())
    page._install_interlink()
    check("Linux direct install call refuses", "当前平台暂不支持" in page.interlink_status.text())
    page._remove_interlink()
    check("Linux direct remove call refuses", "当前平台暂不支持" in page.interlink_status.text())

    win = capabilities_for("win32", "AMD64")
    page.apply_platform_capabilities(win)
    check("Windows freeze controls re-enabled", page.freeze_check.isEnabled() and not page.freeze_box.isHidden())
    check("Windows freeze hint hidden", page.freeze_unavailable_label.isHidden())
    check("Windows Sentinel controls re-enabled", page.interlink_check.isEnabled() and page.interlink_install_button.isEnabled())
    check("Windows DPAPI note restored", "Windows DPAPI" in page.ai_storage_note.text())
    page.close()
    app.processEvents()


def test_mainwindow_freeze_unsupported_noop() -> None:
    print("MainWindow freeze gate on simulated Linux")
    from launcher.main_window import MainWindow
    from launcher.platform.capabilities import capabilities_for
    from launcher.services import process_guard

    class _Log:
        def __init__(self):
            self.entries = []

        def log(self, *args):
            self.entries.append(args)

    logs = _Log()
    fake = types.SimpleNamespace(
        capabilities=capabilities_for("linux", "x86_64"),
        config=types.SimpleNamespace(freeze_background=True, freeze_targets="chrome.exe"),
        log_page=logs,
        _frozen_pids=[],
    )
    with mock.patch.object(process_guard, "suspend_targets", side_effect=AssertionError("must not be called on Linux")):
        MainWindow._freeze_background(fake)
    check("Linux freeze does not call Win32 implementation", fake._frozen_pids == [])
    check("Linux freeze logs unsupported reason", any("当前平台暂不支持" in " ".join(map(str, e)) for e in logs.entries), logs.entries)


def test_cross_platform_facade_no_winapi() -> None:
    print("process_guard facade")
    from launcher.services import process_guard

    failures: list[str] = []
    if os.name == "nt":
        check("Windows facade exposes ctypes kernel handle", process_guard._kernel32 is not None)
    else:
        check("non-Windows facade has no Win32 kernel handle", process_guard._kernel32 is None)
        check("non-Windows suspend returns unsupported with no PID", process_guard.suspend_targets(["x"], failures) == [])
        check("non-Windows suspend reports unsupported", any("当前平台暂不支持" in f for f in failures), failures)
    check("parse_targets independent of Windows APIs", process_guard.parse_targets("chrome,QQ\nWeChat") == ["chrome.exe", "qq.exe", "wechat.exe"])


def main() -> int:
    tests = (
        test_capability_matrix,
        test_from_core_narrows,
        test_windows_core_capabilities_command,
        test_runtime_names,
        test_settings_gating,
        test_mainwindow_freeze_unsupported_noop,
        test_cross_platform_facade_no_winapi,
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
        print(f"ALL {COUNT} PLATFORM-LAYER CHECKS PASSED")
        return 0
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
