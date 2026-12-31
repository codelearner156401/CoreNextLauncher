"""OS/architecture helpers for Java discovery and Adoptium downloads.

Adoptium uses ``os=mac`` while the rest of the launcher calls it ``macos``;
Linux and macOS also use an executable named ``java`` without ``.exe``.
Kept dependency-free so both the installer and scanner can import it on every
platform (including in offline unit tests on Windows).
"""

from __future__ import annotations

import os
import platform as _stdlib_platform
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class JavaTarget:
    os_key: str  # windows | linux | macos
    adoptium_os: str  # windows | linux | mac
    arch: str  # Adoptium architecture token (x64, aarch64, ...)

    @property
    def executable_name(self) -> str:
        return "java.exe" if self.os_key == "windows" else "java"

    @property
    def display(self) -> str:
        return f"{self.os_key}/{self.arch}"


def _normalized_os(system: str) -> str:
    key = (system or "").strip().lower()
    if key.startswith("win") or key in ("nt", "windows"):
        return "windows"
    if key in ("darwin", "mac", "macos", "osx"):
        return "macos"
    if key.startswith("linux"):
        return "linux"
    return key


def _normalized_arch(machine: str, os_key: str) -> str:
    text = (machine or "").strip().lower()
    if text in ("x86_64", "amd64", "x64", "64"):
        return "x64"
    if text in ("aarch64", "arm64") or text.startswith("armv8"):
        if os_key == "windows":
            # Existing Windows support resolves to the x64 Temurin archive;
            # keep that proven path instead of changing Windows downloads.
            return "x64"
        return "aarch64"
    if text.startswith("armv7") or text.startswith("armv6"):
        return "arm"
    if text in ("i386", "i686", "x86", "32"):
        return "x86"
    if text.startswith("ppc64le"):
        return "ppc64le"
    return text or "x64"


def target_for(system: str | None = None, machine: str | None = None) -> JavaTarget:
    """Return the Adoptium target for a Python sys.platform/platform.machine pair."""
    os_key = _normalized_os(system or sys.platform)
    arch = _normalized_arch(machine or _stdlib_platform.machine(), os_key)
    adoptium_os = {"macos": "mac"}.get(os_key, os_key)
    return JavaTarget(os_key=os_key, adoptium_os=adoptium_os, arch=arch)


def current_target() -> JavaTarget:
    return target_for()


def java_executable_name(os_key: str | None = None) -> str:
    key = os_key or ("windows" if os.name == "nt" else _normalized_os(sys.platform))
    return "java.exe" if key == "windows" else "java"


def java_executable_names(os_key: str | None = None) -> tuple[str, ...]:
    return ("javaw.exe", "java.exe") if java_executable_name(os_key) == "java.exe" else ("java",)
