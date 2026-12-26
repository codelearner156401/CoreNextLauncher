"""Small OS-specific runtime helpers used by paths/core client."""

from __future__ import annotations

import os
import stat
from pathlib import Path


def kernel_binary_name() -> str:
    """Name of the C++ core executable for this OS."""
    return "mc_core.exe" if os.name == "nt" else "mc_core"


def ensure_executable(path: str | Path) -> bool:
    """Set owner/group/other execute bits on POSIX; no-op on Windows.

    Returns True when *path* is an existing file (and executable on POSIX).
    Never raises: callers surface the resulting availability through logs.
    """
    target = Path(path)
    if not target.is_file():
        return False
    if os.name == "nt":
        return True
    try:
        mode = target.stat().st_mode
        target.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return os.access(target, os.X_OK)
    except OSError:
        return False


def harden_private_file(path: str | Path) -> None:
    """Best-effort chmod 0600 for local credential files on POSIX.

    Windows files are protected by DPAPI in this project. On Linux/macOS the
    DPAPI helpers are a pass-through, so we at least restrict the file to the
    current user. Failure is deliberately non-fatal: the caller still reports
    sanitized settings and the file never enters launcher_config.json.
    """
    if os.name == "nt":
        return
    try:
        Path(path).chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
