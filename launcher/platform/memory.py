"""Physical memory detection without third-party dependencies.

The JVM heap advisor only needs the installed RAM size in MiB.  Windows uses
GlobalMemoryStatusEx, Linux sysconf/procfs, macOS sysctlbyname; an unknown
platform returns a conservative 8192 rather than an exception.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from pathlib import Path

_FALLBACK_MB = 8192


def _windows_memory_mb() -> int:
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullTotalPhys // (1024 * 1024))
    except Exception:
        pass
    return 0


def _linux_memory_mb() -> int:
    try:
        pages = int(os.sysconf("SC_PHYS_PAGES"))
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        if pages > 0 and page_size > 0:
            return pages * page_size // (1024 * 1024)
    except (ValueError, OSError, AttributeError):
        pass
    try:
        # Fallback when sysconf is unavailable (some containers).
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                kib = int(line.split()[1])
                return kib // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _darwin_memory_mb() -> int:
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "/usr/lib/libSystem.B.dylib")
        value = ctypes.c_uint64(0)
        size = ctypes.c_size_t(ctypes.sizeof(value))
        fn = libc.sysctlbyname
        fn.argtypes = [
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.c_void_p,
            ctypes.c_size_t,
        ]
        fn.restype = ctypes.c_int
        if fn(b"hw.memsize", ctypes.byref(value), ctypes.byref(size), None, 0) == 0:
            return int(value.value // (1024 * 1024))
    except Exception:
        pass
    return 0


def total_physical_memory_mb() -> int:
    """Return installed physical memory in MiB (conservative fallback 8192)."""
    if os.name == "nt":
        value = _windows_memory_mb()
    elif sys.platform == "darwin":
        value = _darwin_memory_mb()
    elif sys.platform.startswith("linux"):
        value = _linux_memory_mb()
    else:
        value = 0
    return value if value > 0 else _FALLBACK_MB
