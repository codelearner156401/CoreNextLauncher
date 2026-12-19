"""CNL Sentinel compatibility, deployment and auto-disable (v2.0.12).

v2.0.11 copied one 1.21.1 jar into every ``mods/`` folder, whether or not the
selected version was Fabric, whether or not Fabric API was installed, and even
when the game was 1.20.1.  The mod therefore either silently did nothing
(vanilla) or crashed Fabric's resolution (missing Fabric API), and there was no
way back after a crash.

This module is the single gate for the bundled sentinel:

* one jar per supported Minecraft version (1.20.1, 1.21.1), selected by the
  launch profile's loader + game version;
* never deploy on a non-Fabric or unsupported version; stale active jars are
  disabled so they cannot break the next launch;
* Fabric API must be present before deployment; a missing one is downloaded
  for the exact Minecraft version;
* after an abnormal exit the active jar is renamed ``.jar.disabled`` and a
  marker prevents it being re-injected on the next launch, until the user
  explicitly clicks "立即安装".
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from ..paths import app_root
from . import mods as mods_service

SENTINEL_MOD_ID = "cnl_sentinel"
# Keep in sync with moddev/cnl-sentinel/build.gradle.
SENTINEL_VERSION = "1.0.1"
SENTINEL_BASENAME = f"cnl_sentinel-{SENTINEL_VERSION}"

# Minecraft version -> Java major required by that selector.  Used in the
# status text and as an extra compatibility explanation.
SUPPORTED_MC_VERSIONS: dict[str, int] = {
    "1.20.1": 17,
    "1.21.1": 21,
}
SUPPORTED_TEXT = " / ".join(SUPPORTED_MC_VERSIONS)

# Marker written after an abnormal exit.  The marker blocks automatic
# deployment until the user explicitly re-installs the sentinel.
MARKER_NAME = ".cnl_sentinel.disabled.json"
# New per-version jar name; the old 2.0.11 name is handled as a legacy variant.
JAR_TEMPLATE = SENTINEL_BASENAME + "+mc{mc}.jar"
LEGACY_JAR_NAMES = ("cnl_sentinel-1.0.0.jar",)

_MC_VERSION_RE = re.compile(r"^(?:1\.\d{1,2}(?:\.\d{1,2})?|\d{2}\.\d{1,2})$")
_TOKEN_SPLIT = re.compile(r"[-_+ ]+")


@dataclass(frozen=True)
class Compatibility:
    """What the launcher knows about the selected version."""

    version_id: str
    mc_version: str = ""
    loader: str = ""
    supported: bool = False
    reason: str = ""
    java_major: int = 0
    resource_name: str = ""

    @property
    def resource_path(self) -> Path | None:
        if not self.resource_name:
            return None
        candidate = app_root() / "launcher" / "resources" / "mods" / self.resource_name
        return candidate if candidate.is_file() else None


@dataclass
class Deployment:
    """Outcome of one deployment attempt."""

    installed: bool
    path: Path | None = None
    already_active: bool = False
    reason: str = ""
    compatibility: Compatibility | None = None


# ------------------------------------------------------------------ helpers
def jar_name(mc_version: str) -> str:
    return JAR_TEMPLATE.format(mc=mc_version)


def _read_version_json(game_dir: str | Path, version_id: str) -> dict:
    try:
        path = Path(game_dir) / "versions" / version_id / f"{version_id}.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _mc_version_fallback(version_id: str) -> str:
    """Catch year-based versions such as "26.2" that optimizer's 1.x regex
    deliberately ignores (so a loader version like 0.16.14 is never mistaken
    for a game version)."""
    for token in _TOKEN_SPLIT.split(str(version_id or "")):
        if _MC_VERSION_RE.match(token):
            return token
    return ""


def _loader_and_mc(version_id: str, raw: dict) -> tuple[str, str]:
    # Imported lazily so a missing optional optimizer dependency cannot stop
    # the launcher from listing/removing the mod.
    try:
        from . import optimizer
    except Exception:  # pragma: no cover - defensive
        optimizer = None  # type: ignore[assignment]
    if optimizer is not None:
        loader = optimizer.loader_of(version_id, raw)
        mc_version = optimizer.mc_version_of(version_id, raw)
    else:
        loader = mc_version = ""
    if not mc_version:
        mc_version = _mc_version_fallback(version_id)
    return str(loader or "").lower(), str(mc_version or "")


def compatibility(
    game_dir: str | Path,
    version_id: str,
    raw: dict | None = None,
) -> Compatibility:
    """Is the sentinel allowed to run on this launch profile?"""
    version_id = str(version_id or "").strip()
    manifest = raw if isinstance(raw, dict) and raw else _read_version_json(game_dir, version_id)
    loader, mc_version = _loader_and_mc(version_id, manifest)
    if not version_id:
        return Compatibility(version_id, loader=loader, mc_version=mc_version,
                             reason="尚未选择版本")
    if loader != "fabric":
        label = loader or "原版"
        return Compatibility(
            version_id,
            mc_version=mc_version,
            loader=loader,
            reason=f"当前版本不是 Fabric（检测到 {label}），已跳过护航 Mod 注入",
        )
    if not mc_version:
        return Compatibility(
            version_id,
            loader=loader,
            reason="无法识别该 Fabric 版本的 Minecraft 版本，已跳过护航 Mod 注入",
        )
    if mc_version not in SUPPORTED_MC_VERSIONS:
        return Compatibility(
            version_id,
            mc_version=mc_version,
            loader=loader,
            reason=f"CNL Sentinel 暂不支持 Minecraft {mc_version}，已跳过注入",
        )
    resource = jar_name(mc_version)
    if not (app_root() / "launcher" / "resources" / "mods" / resource).is_file():
        return Compatibility(
            version_id,
            mc_version=mc_version,
            loader=loader,
            resource_name=resource,
            reason=f"安装包缺少内置护航 Mod 资源（{resource}），已跳过注入",
        )
    return Compatibility(
        version_id,
        mc_version=mc_version,
        loader=loader,
        supported=True,
        java_major=SUPPORTED_MC_VERSIONS.get(mc_version, 0),
        resource_name=resource,
    )


def sentinel_paths(game_dir: str | Path) -> list[Path]:
    """Every sentinel jar in ``mods/``, active or ``.disabled``."""
    folder = mods_service.mods_path(game_dir)
    if not folder.is_dir():
        return []
    found: list[Path] = []
    try:
        for path in folder.iterdir():
            if path.is_file() and mods_service.is_sentinel_name(path.name):
                found.append(path)
    except OSError:
        return []
    return sorted(found, key=lambda p: p.name.lower())


def active_sentinel(game_dir: str | Path) -> list[Path]:
    return [
        path
        for path in sentinel_paths(game_dir)
        if not path.name.lower().endswith(mods_service.DISABLED_SUFFIX)
    ]


def _is_fabric_api_jar(path: Path) -> bool:
    """A real Fabric API jar carries the mod id ``fabric-api`` in its metadata.
    Checking the id (not just the filename) avoids a third-party mod whose
    name happens to contain "fabric-api" satisfying the prerequisite."""
    meta = mods_service.read_mod_meta(path)
    return str(meta.get("mod_id") or "").lower() == "fabric-api"


def fabric_api_jar(game_dir: str | Path) -> Path | None:
    """Active Fabric API jar, if any.  Filename candidates are tried first so a
    large modpack does not require opening every jar; metadata is the fallback
    for renamed jars."""
    folder = mods_service.mods_path(game_dir)
    if not folder.is_dir():
        return None
    try:
        candidates = sorted(
            path
            for path in folder.iterdir()
            if path.is_file()
            and path.name.lower().endswith(".jar")
            and "fabric-api" in path.name.lower()
        )
        for path in candidates:
            if _is_fabric_api_jar(path):
                return path
    except OSError:
        return None
    try:
        for path in mods_service.list_mod_files(game_dir):
            if path.name.lower().endswith(mods_service.DISABLED_SUFFIX):
                continue
            if _is_fabric_api_jar(path):
                return path
    except Exception:  # noqa: BLE001 - scanning must never block launching
        return None
    return None


def ensure_fabric_api(game_dir: str | Path, mc_version: str) -> Path | None:
    """Return the Fabric API jar, downloading the matching build when absent.

    Blocking (network) — call from a background task, never the GUI thread.
    Returns None only when the download itself could not be completed.
    """
    existing = fabric_api_jar(game_dir)
    if existing is not None:
        return existing
    mc_version = str(mc_version or "").strip()
    if not mc_version:
        return None
    from . import modrinth

    folder = mods_service.mods_path(game_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    try:
        return modrinth.install_project("fabric-api", mc_version, "fabric", folder)
    except Exception:  # noqa: BLE001 - caller decides how to degrade
        return None


# --------------------------------------------------------------- disable
def disabled_marker(game_dir: str | Path) -> dict:
    path = mods_service.mods_path(game_dir) / MARKER_NAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"reason": "自动禁用记录损坏"}
    except (OSError, ValueError):
        return {"reason": "自动禁用记录损坏"}


def disabled_reason(game_dir: str | Path) -> str:
    return str(disabled_marker(game_dir).get("reason") or "")


def _disable_file(path: Path) -> Path | None:
    """Rename one active sentinel jar to ``.jar.disabled``."""
    if path.name.lower().endswith(mods_service.DISABLED_SUFFIX):
        return None
    target = path.with_name(path.name + mods_service.DISABLED_SUFFIX)
    try:
        if target.exists():
            # A stale disabled copy already exists; drop the active one so
            # Fabric cannot load it.
            path.unlink()
        else:
            path.rename(target)
        return target
    except OSError:
        return None


def _disable_active(game_dir: str | Path, *, write_marker: bool, reason: str,
                    version_id: str = "") -> list[Path]:
    """Rename every active sentinel jar to ``.jar.disabled``."""
    changed: list[Path] = []
    for path in active_sentinel(game_dir):
        target = _disable_file(path)
        if target is not None:
            changed.append(target)
    if write_marker:
        marker = {
            "reason": str(reason or "检测到启动异常"),
            "version_id": str(version_id or ""),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        marker_path = mods_service.mods_path(game_dir) / MARKER_NAME
        try:
            marker_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = marker_path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(marker, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, marker_path)
        except OSError:
            pass
    return changed


def auto_disable(
    game_dir: str | Path,
    reason: str,
    version_id: str = "",
) -> list[Path]:
    """Crash path: disable the active jar and remember why.

    The marker makes ``ensure_sentinel`` refuse to inject again next launch.
    The user can clear it with the settings page's "立即安装到游戏目录" button.
    """
    return _disable_active(
        game_dir, write_marker=True, reason=reason, version_id=version_id
    )


def remove_sentinel(game_dir: str | Path) -> bool:
    """Delete every sentinel jar and the auto-disable marker."""
    removed = False
    for path in sentinel_paths(game_dir):
        try:
            path.unlink()
            removed = True
        except OSError:
            continue
    marker = mods_service.mods_path(game_dir) / MARKER_NAME
    try:
        if marker.is_file():
            marker.unlink()
            removed = True
    except OSError:
        pass
    return removed


# ------------------------------------------------------------- deployment
def _same_file(left: Path, right: Path) -> bool:
    try:
        if left.stat().st_size != right.stat().st_size:
            return False
        return left.read_bytes() == right.read_bytes()
    except OSError:
        return False


def ensure_sentinel(
    game_dir: str | Path,
    version_id: str,
    raw: dict | None = None,
    *,
    force: bool = False,
    require_fabric_api: bool = True,
) -> Deployment:
    """Deploy the matching sentinel jar for ``version_id``.

    ``force=True`` is the user's explicit "install now": it clears an
    auto-disable marker and the matching ``.disabled`` copy.  Automatic calls
    stay passive after a crash.
    """
    manifest = raw if isinstance(raw, dict) and raw else _read_version_json(game_dir, version_id)
    compat = compatibility(game_dir, version_id, manifest)
    if not compat.supported:
        # Never leave a foreign sentinel active: it would load on the next
        # launch and either do nothing or crash Fabric resolution.
        _disable_active(game_dir, write_marker=False, reason=compat.reason)
        return Deployment(False, reason=compat.reason, compatibility=compat)

    if require_fabric_api and fabric_api_jar(game_dir) is None:
        _disable_active(game_dir, write_marker=False, reason="缺少 Fabric API")
        return Deployment(
            False,
            reason=f"缺少 Fabric API（Minecraft {compat.mc_version}），已暂缓注入护航 Mod",
            compatibility=compat,
        )

    marker = disabled_marker(game_dir)
    target = mods_service.mods_path(game_dir) / compat.resource_name
    disabled_target = target.with_name(target.name + mods_service.DISABLED_SUFFIX)
    if not force:
        if marker:
            _disable_active(game_dir, write_marker=False, reason=str(marker.get("reason") or ""))
            return Deployment(
                False,
                reason="护航 Mod 已因上次异常退出自动禁用，可在设置页手动重新安装",
                compatibility=compat,
            )
        if disabled_target.exists():
            _disable_active(game_dir, write_marker=False, reason="护航 Mod 处于禁用状态")
            return Deployment(
                False,
                reason="护航 Mod 处于 .disabled 状态，可在设置页手动重新安装",
                compatibility=compat,
            )
    else:
        # Explicit re-install clears the crash latch and the matching .disabled.
        try:
            marker_path = mods_service.mods_path(game_dir) / MARKER_NAME
            if marker_path.is_file():
                marker_path.unlink()
        except OSError:
            pass
        try:
            if disabled_target.is_file():
                disabled_target.unlink()
        except OSError:
            pass

    source = compat.resource_path
    if source is None:
        _disable_active(game_dir, write_marker=False, reason=compat.reason)
        return Deployment(False, reason=compat.reason, compatibility=compat)

    # Only one sentinel variant may be active at a time, or Fabric reports a
    # duplicate mod id.  Disable every active jar that is not this target.
    for path in active_sentinel(game_dir):
        if path.name != target.name:
            _disable_file(path)

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return Deployment(False, reason=f"无法创建 mods 目录：{exc}", compatibility=compat)

    if target.is_file() and _same_file(source, target):
        return Deployment(True, target, already_active=True, compatibility=compat)
    try:
        tmp = target.with_name(target.name + ".tmp")
        shutil.copy2(source, tmp)
        os.replace(tmp, target)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        return Deployment(False, reason=f"部署护航 Mod 失败：{exc}", compatibility=compat)
    return Deployment(True, target, compatibility=compat)


# ------------------------------------------------------------------ status
def status(game_dir: str | Path, version_id: str = "", raw: dict | None = None) -> dict:
    """Everything the settings card / launch log needs to explain the state."""
    compat = compatibility(game_dir, version_id, raw) if version_id else Compatibility("")
    marker = disabled_marker(game_dir)
    return {
        "compatibility": compat,
        "fabric_api": fabric_api_jar(game_dir),
        "active": active_sentinel(game_dir),
        "disabled": [
            path
            for path in sentinel_paths(game_dir)
            if path.name.lower().endswith(mods_service.DISABLED_SUFFIX)
        ],
        "marker": marker,
        "supported_versions": SUPPORTED_MC_VERSIONS,
        "supported_text": SUPPORTED_TEXT,
    }


def describe_support() -> str:
    return (
        f"支持 Minecraft {SUPPORTED_TEXT} + Fabric + Fabric API"
        f"（1.20.1 需 Java 17+，1.21.1 需 Java 21+）"
    )
