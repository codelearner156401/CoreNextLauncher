"""Pre-launch Mod conflict report.

Extracted from ``main_window``: ``mods_service`` already knows how to detect
duplicate ids, missing dependencies, disabled prerequisites and declared
incompatibilities.  All that was left in the window was turning that report
into human-readable lines, which is pure data shaping and belongs here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import mods as mods_service

_LIMIT_OWNER = 25
_LIMIT_DEP = 15


@dataclass
class ModPreflight:
    """Outcome of a pre-launch Mod scan."""

    mod_count: int
    healthy: bool
    message: str

    @property
    def needs_confirmation(self) -> bool:
        """Only an unhealthy scan with a readable report must be confirmed."""
        return not self.healthy and bool(self.message)


def _dep_lines(entries, limit: int) -> list[str]:
    return [f"  · {owner} → {dep}（{jar}）" for owner, dep, jar in entries[:limit]]


def describe(report, mod_count: int) -> str:
    """Render a ``mods_service`` conflict report as a dialog body."""
    lines = [f"启动前扫描到 {mod_count} 个 Mod，存在以下问题：", ""]
    if report.duplicates:
        lines.append("重复 Mod ID：")
        for mod_id, names in sorted(report.duplicates.items()):
            lines.append(f"  · {mod_id}：{', '.join(sorted(names))}")
    if report.duplicate_files:
        lines.append("同名 jar 文件：")
        for _name, names in sorted(report.duplicate_files.items()):
            lines.append(f"  · {', '.join(sorted(names))}")
    if report.missing:
        lines.append("缺失前置：")
        for owner, dep, jar in report.missing[:_LIMIT_OWNER]:
            lines.append(f"  · {owner} 需要 {dep}（{jar}）")
    if report.disabled_deps:
        lines.append("前置已安装但被禁用：")
        for owner, dep, jar in report.disabled_deps[:_LIMIT_DEP]:
            lines.append(f"  · {owner} 需要 {dep}（{jar}）")
    if report.version_mismatch:
        lines.append(f"依赖版本区间不满足（{len(report.version_mismatch)} 条）：")
        lines.extend(_dep_lines(report.version_mismatch, _LIMIT_DEP))
    if report.conflicts:
        lines.append(f"声明的不兼容（{len(report.conflicts)} 条）：")
        lines.extend(_dep_lines(report.conflicts, _LIMIT_DEP))
    lines.append("")
    lines.append("仍要继续启动吗？")
    return "\n".join(lines)


def scan(game_dir: Path) -> ModPreflight:
    """Scan the Mod folder and decide whether launching needs a confirmation.

    Any failure (missing folder, unreadable jar) counts as "healthy": a broken
    scanner must never block a launch.
    """
    try:
        mod_list, _folder = mods_service.load_mods(game_dir)
    except Exception:  # noqa: BLE001 - a scan failure must not block launching
        return ModPreflight(0, healthy=True, message="")
    if not mod_list:
        return ModPreflight(0, healthy=True, message="")
    try:
        report = mods_service.scan_conflicts(mod_list)
    except Exception:  # noqa: BLE001 - same reason
        return ModPreflight(len(mod_list), healthy=True, message="")
    if report.healthy:
        return ModPreflight(
            len(mod_list),
            healthy=True,
            message=f"启动前 Mod 预扫描：{len(mod_list)} 个 Mod，未发现冲突。",
        )
    return ModPreflight(
        len(mod_list), healthy=False, message=describe(report, len(mod_list))
    )
