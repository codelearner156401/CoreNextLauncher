"""v2.0.11 游戏运行时冻结/解冻后台进程 (纯 ctypes, 零第三方依赖)。

用 ntdll 的 NtSuspendProcess/NtResumeProcess 挂起用户勾选的高占用程序,
游戏退出时解冻。所有入口都吞掉异常: 冻结失败只影响体验, 绝不能影响启动。
"""

from __future__ import annotations

import ctypes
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


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def list_processes() -> list[tuple[int, str]]:
    """[(pid, exe_name)] snapshot; empty list on any failure."""
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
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
    """'chrome.exe, QQ, WeChat' -> ['chrome.exe', 'qq.exe', 'wechat.exe']."""
    names: list[str] = []
    for chunk in str(text or "").replace(";", ",").replace("，", ",").split(","):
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
    if lowered in _NEVER_SUSPEND or lowered in own:
        return False
    return True


def suspend_targets(targets: list[str]) -> list[int]:
    """Suspend every process whose name is in *targets*; return suspended PIDs.

    Any failure (open/suspend/枚举) is logged by the caller; here it is
    swallowed so the launch flow can never be interrupted.
    """
    wanted = {name.lower() for name in targets if name}
    if not wanted:
        return []
    own = _own_names()
    suspended: list[int] = []
    try:
        processes = list_processes()
    except Exception:
        return []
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
                continue
            try:
                if _suspend(handle) >= 0:
                    suspended.append(pid)
            finally:
                _kernel32.CloseHandle(handle)
        except Exception:
            continue
    return suspended


def resume_pids(pids: list[int]) -> int:
    """Resume previously suspended PIDs; returns the count actually resumed."""
    resumed = 0
    for pid in dict.fromkeys(pids):
        try:
            handle = _open_for_suspend(pid)
            if handle is None:
                continue
            try:
                if _resume(handle) >= 0:
                    resumed += 1
            finally:
                _kernel32.CloseHandle(handle)
        except Exception:
            continue
    return resumed


def names_for(pids: list[int]) -> list[str]:
    """Resolve PIDs back to names for the log line (best effort)."""
    try:
        table = {pid: name for pid, name in list_processes()}
    except Exception:
        return [str(pid) for pid in pids]
    return [table.get(pid, str(pid)) for pid in pids]
