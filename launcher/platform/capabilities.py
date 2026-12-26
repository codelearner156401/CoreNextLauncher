"""Platform capability matrix and UI/feature gates (2.1.14 stage 2).

Windows keeps the full feature set.  Linux and macOS are the pure desktop
launcher: version scan/download, Java launch, time machine, update check and
basic UI stay available; process freeze, elevation/high priority, UDP memory
monitor, CNL Sentinel injection and hard-mode-death UDP are unsupported.
Android/HarmonyOS are explicitly out of scope for this desktop release.

C++ ``mc_core capabilities`` exposes the same feature names.  ``from_core()``
can cross-check a real kernel response; UI code uses ``current()`` so it can
build the right pages even before the kernel is found.
"""

from __future__ import annotations

import platform as _stdlib_platform
import sys
from dataclasses import asdict, dataclass

UNSUPPORTED_TEXT = "当前平台暂不支持"

FEATURE_LABELS: dict[str, str] = {
    "version_scan": "版本扫描",
    "download": "下载",
    "java_launch": "Java 启动",
    "time_machine": "时光机存档备份/回滚",
    "update_check": "更新检查",
    "basic_ui": "基础界面",
    "process_freeze": "进程冻结",
    "process_priority": "游戏进程高优先级",
    "memory_monitor": "UDP 内存监控",
    "sentinel_injection": "CNL Sentinel 护航 Mod 注入",
    "hardcore_death_udp": "极限死亡 UDP 回滚",
    "easytier": "EasyTier P2P 联机",
    "dpapi": "Windows DPAPI 密钥保护",
    "java_auto_install": "Java 运行时自动托管",
}


@dataclass(frozen=True)
class PlatformCapabilities:
    """Immutable feature matrix for one OS/architecture pair."""

    os_key: str
    arch: str
    display_name: str
    version_scan: bool = False
    download: bool = False
    java_launch: bool = False
    time_machine: bool = False
    update_check: bool = False
    basic_ui: bool = False
    process_freeze: bool = False
    process_priority: bool = False
    memory_monitor: bool = False
    sentinel_injection: bool = False
    hardcore_death_udp: bool = False
    easytier: bool = False
    dpapi: bool = False
    java_auto_install: bool = False

    def supports(self, feature: str) -> bool:
        value = getattr(self, feature, None)
        return bool(value) if isinstance(value, bool) else False

    def unsupported_reason(self, feature: str) -> str:
        if self.supports(feature):
            return ""
        return f"{self.display_name} {UNSUPPORTED_TEXT}：{FEATURE_LABELS.get(feature, feature)}"

    @property
    def is_windows(self) -> bool:
        return self.os_key == "windows"

    @property
    def unsupported_features(self) -> list[str]:
        return [name for name in FEATURE_LABELS if not self.supports(name)]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class UnsupportedPlatformError(RuntimeError):
    """A Windows-only service was invoked on a platform where it is disabled."""

    def __init__(self, feature: str, capabilities: PlatformCapabilities | None = None) -> None:
        caps = capabilities or current()
        self.feature = feature
        super().__init__(caps.unsupported_reason(feature) or UNSUPPORTED_TEXT)


def _norm_arch(machine: str) -> str:
    text = (machine or "").lower().replace("amd64", "x86_64").replace("x64", "x86_64")
    if text == "64":
        return "x86_64"
    if text == "32":
        return "x86"
    return text or "unknown"


def _norm_os(system: str) -> str:
    key = (system or "").strip().lower()
    if key in ("win32", "windows", "nt"):
        return "windows"
    if key in ("darwin", "macos", "mac", "osx"):
        return "macos"
    if key.startswith("linux"):
        return "linux"
    return "unknown"


def capabilities_for(system: str | None = None, machine: str | None = None) -> PlatformCapabilities:
    """Build the matrix for an OS name without touching the host OS APIs.

    ``system`` accepts Python ``sys.platform`` / ``platform.system()`` spellings
    such as ``win32``, ``Windows``, ``linux``, ``Darwin``, ``macOS``.
    """
    raw_system = system if system is not None else sys.platform
    raw_machine = machine if machine is not None else _stdlib_platform.machine()
    key = _norm_os(raw_system)
    arch = _norm_arch(raw_machine)
    if key == "windows":
        return PlatformCapabilities(
            os_key="windows",
            arch=arch,
            display_name="Windows",
            version_scan=True,
            download=True,
            java_launch=True,
            time_machine=True,
            update_check=True,
            basic_ui=True,
            process_freeze=True,
            process_priority=True,
            memory_monitor=True,
            sentinel_injection=True,
            hardcore_death_udp=True,
            easytier=True,
            dpapi=True,
            java_auto_install=True,
        )
    if key in ("linux", "macos"):
        return PlatformCapabilities(
            os_key=key,
            arch=arch,
            display_name="Linux" if key == "linux" else "macOS",
            version_scan=True,
            download=True,
            java_launch=True,
            time_machine=True,
            update_check=True,
            basic_ui=True,
            # Stage 3 must finish platform Java runtime adapters before this is
            # enabled; the C++ capabilities command mirrors this for now.
            java_auto_install=False,
        )
    return PlatformCapabilities(os_key="unknown", arch=arch, display_name="未知平台")


_CACHE: PlatformCapabilities | None = None


def current() -> PlatformCapabilities:
    global _CACHE
    if _CACHE is None:
        _CACHE = capabilities_for()
    return _CACHE


def reset_cache() -> None:
    global _CACHE
    _CACHE = None


def unsupported_message(feature: str, capabilities: PlatformCapabilities | None = None) -> str:
    caps = capabilities or current()
    return caps.unsupported_reason(feature) or f"{FEATURE_LABELS.get(feature, feature)}可用"


def from_core(payload: dict) -> PlatformCapabilities:
    """Validate/merge a C++ ``capabilities`` done payload (for diagnostics).

    Keeps the OS/arch from the kernel but only enables features the Python
    matrix also allows for that OS (defence in depth against a wrong binary).
    """
    os_key = str(payload.get("os") or "")
    if os_key == "osx":
        os_key = "macos"
    if os_key == "macos":
        base_system = "darwin"
    elif os_key in ("windows", "linux"):
        base_system = os_key
    else:
        base_system = os_key
    local = capabilities_for(base_system, str(payload.get("arch") or ""))
    # Authoritative booleans from the kernel can only narrow, never widen.
    narrowed = {
        name: local.supports(name) and bool(payload.get(name, False))
        for name in FEATURE_LABELS
    }
    return PlatformCapabilities(
        os_key=local.os_key,
        arch=local.arch,
        display_name=local.display_name,
        **narrowed,
    )
