"""Cross-platform facade for game-time background process freezing.

Only Windows has an implementation (``launcher.platform.win32_process``).
Importing this facade on Linux/macOS is safe: no Win32 APIs are touched and
every operation reports the platform as unsupported via ``failures``.
"""

from __future__ import annotations

import os
import re

_WINDOWS = os.name == "nt"

if _WINDOWS:
    from ..platform import win32_process as _win

    # Re-exported for existing callers/diagnostics that inspect the ctypes
    # prototypes on Windows.
    _kernel32 = _win._kernel32
    _ntdll = _win._ntdll
    PROCESSENTRY32W = _win.PROCESSENTRY32W
    INVALID_HANDLE_VALUE = _win.INVALID_HANDLE_VALUE
else:  # pragma: no cover - exercised on Linux/macOS CI
    _win = None
    _kernel32 = None
    _ntdll = None
    PROCESSENTRY32W = None
    INVALID_HANDLE_VALUE = None


def _unsupported(failures: list[str] | None) -> None:
    if failures is not None:
        failures.append("当前平台暂不支持进程冻结（仅 Windows）")


def list_processes() -> list[tuple[int, str]]:
    if _win is None:
        return []
    return _win.list_processes()


def parse_targets(text: str) -> list[str]:
    """'chrome.exe, QQ, WeChat' -> ['chrome.exe', 'qq.exe', 'wechat.exe'].

    Commas, Chinese commas, semicolons and newlines are accepted. Spaces alone
    are not split so an executable whose name contains a space still works.
    """
    names: list[str] = []
    for chunk in re.split(r"[,;，；\r\n]+", str(text or "")):
        name = chunk.strip().lower()
        if not name:
            continue
        if "." not in name:
            name += ".exe"
        names.append(name)
    return list(dict.fromkeys(names))


def suspend_targets(targets: list[str], failures: list[str] | None = None) -> list[int]:
    if _win is None:
        _unsupported(failures)
        return []
    return _win.suspend_targets(targets, failures)


def resume_pids(pids: list[int], failures: list[str] | None = None) -> int:
    if _win is None:
        _unsupported(failures)
        return 0
    return _win.resume_pids(pids, failures)


def names_for(pids: list[int]) -> list[str]:
    if _win is None or not pids:
        return [str(pid) for pid in pids]
    return _win.names_for(pids)
