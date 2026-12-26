"""v2.0.11 游戏运行时冻结/解冻后台进程 (纯 ctypes, 零第三方依赖)。

用 ntdll 的 NtSuspendProcess/NtResumeProcess 挂起用户勾选的高占用程序,
游戏退出时解冻。任何单进程失败只影响该目标、绝不能影响游戏启动, 但失败
原因会通过 failures 参数交给调用方写入 UI 日志, 不再静默。
"""

from __future__ import annotations

import ctypes
import re
import sys
from ctypes import wintypes
from pathlib import Path

PROCESS_SUSPEND_RESUME = 0x0800
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

# 永远不冻结: 系统关键进程 + 启动器自己的三个可执行文件。
_NEVER_SUSPEND = {
    "system",
    "system idle process",
    "registry",
    "memory compression",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "dwm.exe",
    "audiodg.exe",
    "conhost.exe",
}

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_ntdll = ctypes.WinDLL("ntdll", use_last_error=True)


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        # ULONG_PTR is pointer-sized.  ctypes.c_ulong is only 32-bit on
        # Windows even in a 64-bit process, which shifts every following field.
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


# Keep the old public spelling for any importer that checks the struct.
PROCESSENTRY32W = _PROCESSENTRY32W

# On 64-bit Windows a HANDLE is pointer-sized.  Without explicit prototypes
# ctypes returns the default c_long (32-bit) and truncates real handles;
# Process32FirstW/NextW also need the correct pointer argument type.  These
# declarations are the supported API contract, not optional hints.
_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def list_processes() -> list[tuple[int, str]]:
    """[(pid, exe_name)] snapshot; empty list on any failure."""
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        return []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    result: list[tuple[int, str]] = []
    try:
        if not _kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            result.append((int(entry.th32ProcessID), str(entry.szExeFile)))
            if not _kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        _kernel32.CloseHandle(snapshot)
    return result


def _own_names() -> set[str]:
    names = {Path(sys.executable).name.lower()}
    for candidate in ("mc_core.exe", "javaw.exe", "java.exe", "CoreNextLauncher.exe"):
        names.add(candidate)
    try:
        import __main__

        main_file = getattr(__main__, "__file__", "")
        if main_file:
            names.add(Path(main_file).name.lower())
    except Exception:
        pass
    return names


def parse_targets(text: str) -> list[str]:
    """'chrome.exe, QQ, WeChat' -> ['chrome.exe', 'qq.exe', 'wechat.exe'].

    Commas, Chinese commas, semicolons and newlines are all accepted.  Spaces
    alone are not split so an executable whose name contains a space still
    works (users can paste one target per line).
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


def _open_for_suspend(pid: int):
    handle = _kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
    if not handle:
        return None
    return handle


def _nt_status(name: str):
    func = getattr(_ntdll, name)
    func.restype = ctypes.c_long
    func.argtypes = [wintypes.HANDLE]
    return func


_suspend = _nt_status("NtSuspendProcess")
_resume = _nt_status("NtResumeProcess")


def _can_suspend(name: str, own: set[str]) -> bool:
    lowered = name.lower()
    return not (lowered in _NEVER_SUSPEND or lowered in own)


def suspend_targets(targets: list[str], failures: list[str] | None = None) -> list[int]:
    """Suspend every process whose name is in *targets*; return suspended PIDs.

    *failures*, when supplied, receives human-readable failure details so the
    caller can put them in the UI log.  A single unopenable process never
    interrupts the launch flow.
    """
    wanted = {name.lower() for name in targets if name}
    if not wanted:
        return []
    own = _own_names()
    suspended: list[int] = []
    try:
        processes = list_processes()
    except Exception as exc:  # noqa: BLE001 - never kill the launch flow
        if failures is not None:
            failures.append(f"枚举进程失败：{exc}")
        return []
    if not processes and failures is not None:
        failures.append("无法枚举进程列表（可能是权限或系统 API 失败）")
    for pid, name in processes:
        if name.lower() not in wanted:
            continue
        if not _can_suspend(name, own):
            continue
        if pid in (0, 4):
            continue
        try:
            handle = _open_for_suspend(pid)
            if handle is None:
                if failures is not None:
                    failures.append(f"打开进程失败：{name}（PID {pid}，错误 {ctypes.get_last_error()}）")
                continue
            try:
                if _suspend(handle) >= 0:
                    suspended.append(pid)
                elif failures is not None:
                    failures.append(f"挂起进程失败：{name}（PID {pid}）")
            finally:
                _kernel32.CloseHandle(handle)
        except Exception as exc:  # noqa: BLE001
            if failures is not None:
                failures.append(f"挂起进程异常：{name}（PID {pid}）：{exc}")
            continue
    return suspended


def resume_pids(pids: list[int], failures: list[str] | None = None) -> int:
    """Resume previously suspended PIDs; returns the count actually resumed."""
    resumed = 0
    for pid in dict.fromkeys(pids):
        try:
            handle = _open_for_suspend(pid)
            if handle is None:
                if failures is not None:
                    failures.append(f"打开进程失败，可能已退出（PID {pid}）")
                continue
            try:
                if _resume(handle) >= 0:
                    resumed += 1
                elif failures is not None:
                    failures.append(f"恢复进程失败（PID {pid}）")
            finally:
                _kernel32.CloseHandle(handle)
        except Exception as exc:  # noqa: BLE001
            if failures is not None:
                failures.append(f"恢复进程异常（PID {pid}）：{exc}")
            continue
    return resumed


def names_for(pids: list[int]) -> list[str]:
    """Resolve PIDs back to names for the log line (best effort)."""
    try:
        table = dict(list_processes())
    except Exception:
        return [str(pid) for pid in pids]
    return [table.get(pid, str(pid)) for pid in pids]
