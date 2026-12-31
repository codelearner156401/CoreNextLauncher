"""Java runtime selection for a version launch.

Extracted from ``main_window``: this is pure decision logic that answers "which
java.exe should this version start with?"  It probes the configured runtime,
walks the inherited-version manifest for the required major, repairs a
``java-runtime-*`` swap when the profile pins a component, and falls back to a
scan of locally installed JDKs.  No widget is touched; progress and problems go
through the ``log`` callable.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..platform.java import java_executable_name
from . import java_install, java_scan

_LOG = Callable[[str, str], None]


@dataclass
class JavaPlan:
    """The decision returned to the caller.

    ``path`` is the runtime to launch with ("" means "the caller must abort, a
    setup dialog was requested").  ``offer_install_major`` is non-zero when no
    matching runtime exists and the caller should offer to download one.
    """

    path: str
    required_major: int = 0
    current_major: int = 0
    offer_install_major: int = 0
    notes: list[tuple[str, str]] = field(default_factory=list)


def required_java_major(version_data: dict, version_id: str) -> int:
    """The Java major a version manifest declares, else inferred from its id."""
    manifest = version_data.get("raw")
    if isinstance(manifest, dict):
        meta = manifest.get("javaVersion")
        if isinstance(meta, dict):
            try:
                major = int(meta.get("majorVersion") or 0)
            except (TypeError, ValueError):
                major = 0
            if major:
                return major
    match = re.search(r"(1\.\d+(?:\.\d+)?)", version_id or "")
    if not match:
        match = re.match(r"(\d+\.\d+(?:\.\d+)?)", version_id or "")
    if match:
        return java_install.suggested_major(match.group(1))
    return 0


def java_compatible(required: int, actual: int) -> bool:
    """Is ``actual`` a runtime that satisfies ``required``?"""
    if not required or not actual:
        return True
    if required <= 8:
        return actual == required
    if required == 16:
        return actual in (16, 17)
    # Java 17+ runtimes can usually run versions that only require 17.
    return actual >= required


def _component_runtime(path: Path, component: str, major: int) -> Path | None:
    """The ``java-runtime-<component>`` exe beside the configured runtime.

    A profile that pins ``javaVersion.component`` expects a specific bundled
    runtime; when the user points at another *java-runtime-* install of the same
    launcher-provided directory tree, the sibling component is the better pick.
    """
    try:
        if not component or path.parent.name.lower() != "bin":
            return None
        parts = path.parts
        # Normal: .../java-runtime-delta/bin/java[.exe]
        # macOS:  .../java-runtime-delta/Contents/Home/bin/java
        component_index = len(parts) - 3
        if (
            component_index >= 2
            and parts[component_index].lower() == "home"
            and parts[component_index - 1].lower() == "contents"
        ):
            component_index -= 2
        if component_index < 1 or not parts[component_index].startswith("java-runtime-"):
            return None
        runtime_root = Path(*parts[:component_index])
        exe_name = java_executable_name()
        if os.name == "nt":
            exe_name = "javaw.exe" if path.name.lower() == "javaw.exe" else "java.exe"
        for suffix in (("bin", exe_name), ("Contents", "Home", "bin", exe_name)):
            candidate = runtime_root / component / Path(*suffix)
            if candidate.is_file() and candidate.resolve() != path.resolve():
                return candidate
    except OSError:
        return None
    return None


def resolve_java(
    version_data: dict,
    configured: str,
    *,
    game_dir: str = "",
    log: _LOG | None = None,
    scan: Callable[[str | None], list[Any]] | None = None,
    probe: Callable[[Path], Any] | None = None,
    find_by_major: Callable[[list[Any], int], Any] | None = None,
    wait_cursor: Callable[[bool], None] | None = None,
) -> JavaPlan:
    """Pick the runtime a version should launch with.

    ``configured`` is returned untouched whenever it is usable.  The keyword
    hooks exist so tests can drive the logic without touching the real JDK.
    """
    say = log or (lambda _level, _text: None)
    scan = scan or (lambda extra: java_scan.scan_java(extra))
    probe = probe or (lambda path: java_scan.probe_java(path))
    find_by_major = find_by_major or java_scan.find_by_major

    plan = JavaPlan(path=str(configured))

    manifest = version_data.get("raw")
    meta = manifest.get("javaVersion") if isinstance(manifest, dict) else None
    component = ""
    major = 0
    if isinstance(meta, dict):
        component = str(meta.get("component") or "")
        try:
            major = int(meta.get("majorVersion") or 0)
        except (TypeError, ValueError):
            major = 0

    path = Path(configured)
    candidate = _component_runtime(path, component, major) if component else None
    if candidate is not None:
        plan.notes.append(
            (
                "info",
                f"版本要求 Java {major or ''}（{component}），已自动切换运行时：{candidate}",
            )
        )
        plan.path = str(candidate)
        path = candidate

    required = required_java_major(version_data, str(version_data.get("id", "")))
    plan.required_major = required
    if not required or not path.is_file():
        for note in plan.notes:
            say(*note)
        return plan

    install = probe(path)
    if install is None or not install.major:
        for note in plan.notes:
            say(*note)
        return plan
    plan.current_major = int(install.major)
    if java_compatible(required, install.major):
        # Nothing needed to change: the configured runtime is fine.
        plan.notes.clear()
        return plan

    for note in plan.notes:
        say(*note)
    say(
        "warn",
        f"该版本需要 Java {required}，当前为 Java {install.major}，正在查找本机运行时…",
    )
    if wait_cursor is not None:
        wait_cursor(True)
    try:
        installs = scan(game_dir or None)
    finally:
        if wait_cursor is not None:
            wait_cursor(False)
    match = find_by_major(installs, required)
    if match is not None:
        say("info", f"已自动切换 Java：{match.path}（Java {match.major}）")
        plan.path = match.path
        return plan

    say("warn", f"没有找到 Java {required}。")
    plan.offer_install_major = required
    return plan
