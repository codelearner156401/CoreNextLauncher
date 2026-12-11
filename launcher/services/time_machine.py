"""5 分钟滚动存档时光机：游戏运行时每 300 秒静默快照一次。

A/B/C 三槽滚动覆盖（slot_1.zip / slot_2.zip / slot_3.zip），磁盘占用恒定有上限；
崩溃时再强制快照一次（标记 crash，不作为回滚目标），随后 UI 可以用最新的非崩溃
快照回滚。所有压缩都在后台 Task 线程里执行，绝不卡 UI。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..paths import workspace_root
from .util import timestamp_slug

INTERVAL_SECONDS = 300
SLOT_NAMES: tuple[str, str, str] = ("slot_1.zip", "slot_2.zip", "slot_3.zip")
MANIFEST_NAME = "manifest.json"
ROLLBACK_SUFFIX = ".pre_rollback"

CancelCallback = Callable[[], bool]


@dataclass
class SnapshotInfo:
    slot: str
    path: Path
    time: float
    crash: bool = False
    bytes: int = 0

    @property
    def age_minutes(self) -> float:
        return max(0.0, (time.time() - self.time) / 60.0)

    @property
    def age_text(self) -> str:
        minutes = int(round(self.age_minutes))
        return f"约 {max(1, minutes)} 分钟前"


def time_machine_dir(game_dir: str | Path) -> Path:
    """One machine per instance (stable hash of the resolved path)."""
    digest = hashlib.md5(str(Path(game_dir).resolve()).encode("utf-8")).hexdigest()[:12]
    return workspace_root() / "time_machine" / digest


def _manifest_path(game_dir: str | Path) -> Path:
    return time_machine_dir(game_dir) / MANIFEST_NAME


def _load_manifest(game_dir: str | Path) -> dict:
    try:
        raw = json.loads(_manifest_path(game_dir).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"next_slot": 1, "slots": []}
    if not isinstance(raw, dict):
        return {"next_slot": 1, "slots": []}
    slots = raw.get("slots") if isinstance(raw.get("slots"), list) else []
    clean = [s for s in slots if isinstance(s, dict) and s.get("slot") in SLOT_NAMES]
    try:
        next_slot = int(raw.get("next_slot") or 1)
    except (TypeError, ValueError):
        next_slot = 1
    return {
        "next_slot": next_slot if 1 <= next_slot <= len(SLOT_NAMES) else 1,
        "slots": clean,
    }


def _save_manifest(game_dir: str | Path, data: dict) -> None:
    path = _manifest_path(game_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def list_snapshots(game_dir: str | Path) -> list[SnapshotInfo]:
    manifest = _load_manifest(game_dir)
    result: list[SnapshotInfo] = []
    for entry in manifest["slots"]:
        path = time_machine_dir(game_dir) / str(entry.get("slot") or "")
        if not path.is_file():
            continue
        result.append(
            SnapshotInfo(
                slot=str(entry["slot"]),
                path=path,
                time=float(entry.get("time") or 0.0),
                crash=bool(entry.get("crash")),
                bytes=int(entry.get("bytes") or path.stat().st_size),
            )
        )
    return sorted(result, key=lambda item: item.time, reverse=True)


def has_snapshots(game_dir: str | Path) -> bool:
    return any(not item.crash for item in list_snapshots(game_dir))


def latest_rollback(game_dir: str | Path) -> SnapshotInfo | None:
    """Newest non-crash snapshot — the "5 分钟前" rollback target."""
    for item in list_snapshots(game_dir):
        if not item.crash:
            return item
    return None


def snapshot(
    game_dir: str | Path,
    *,
    crash: bool = False,
    cancel: CancelCallback | None = None,
) -> SnapshotInfo | None:
    """Zip saves/ into the next rolling slot (A->B->C->A...).

    Never keeps more than three archives on disk. Returns None when there is
    nothing to snapshot (no saves folder / no worlds).
    """
    game = Path(game_dir)
    saves = game / "saves"
    if not saves.is_dir():
        return None
    try:
        worlds = [p for p in saves.iterdir() if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return None
    if not worlds:
        return None

    folder = time_machine_dir(game)
    folder.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(game)
    slot_name = SLOT_NAMES[manifest["next_slot"] - 1]
    manifest["next_slot"] = manifest["next_slot"] % len(SLOT_NAMES) + 1
    target = folder / slot_name
    temp = folder / (slot_name + ".part")
    try:
        temp.unlink()
    except OSError:
        pass

    total = 0
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for root, _dirs, files in os.walk(saves):
                for name in files:
                    if name == "session.lock":
                        continue
                    path = Path(root) / name
                    relative = path.relative_to(saves.parent)
                    # 启动器自带的 per-launch 备份在 saves/backups 下，把它卷进
                    # 快照只会让磁盘占用翻倍。
                    parts = relative.parts
                    if parts and parts[0] == "saves" and "backups" in parts[1:]:
                        continue
                    if cancel is not None and cancel():
                        raise InterruptedError
                    try:
                        archive.write(path, relative.as_posix())
                        total += path.stat().st_size
                    except OSError:
                        continue
        os.replace(temp, target)
    except InterruptedError:
        try:
            temp.unlink()
        except OSError:
            pass
        raise
    except Exception:
        try:
            temp.unlink()
        except OSError:
            pass
        raise

    info = SnapshotInfo(
        slot=slot_name,
        path=target,
        time=time.time(),
        crash=crash,
        bytes=total,
    )
    entries = [entry for entry in manifest["slots"] if entry.get("slot") != slot_name]
    entries.append(
        {"slot": info.slot, "time": info.time, "crash": info.crash, "bytes": info.bytes}
    )
    entries.sort(key=lambda item: float(item.get("time") or 0), reverse=True)
    manifest["slots"] = entries[: len(SLOT_NAMES)]
    _save_manifest(game, manifest)
    return info


def restore_snapshot(
    game_dir: str | Path,
    info: SnapshotInfo,
    *,
    cancel: CancelCallback | None = None,
) -> Path:
    """Swap in a snapshot: current saves are parked, snapshot extracted back.

    The parked folder (saves.pre_rollback_<ts>) is never deleted, so a
    mistaken rollback is always reversible by hand.
    """
    game = Path(game_dir)
    saves = game / "saves"
    if not info.path.is_file():
        raise FileNotFoundError(f"快照不存在：{info.path}")
    parked = saves.with_name(saves.name + ROLLBACK_SUFFIX + "_" + timestamp_slug())
    if saves.is_dir():
        os.replace(saves, parked)
    try:
        with zipfile.ZipFile(info.path) as archive:
            for member in archive.namelist():
                if cancel is not None and cancel():
                    raise InterruptedError
                target = game / member
                if member.endswith("/"):
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, open(target, "wb") as dest:
                    while True:
                        block = source.read(256 * 1024)
                        if not block:
                            break
                        dest.write(block)
    except Exception:
        if parked.is_dir() and not saves.is_dir():
            try:
                os.replace(parked, saves)
            except OSError:
                pass
        raise
    return parked


def describe(info: SnapshotInfo) -> str:
    size_mb = info.bytes / (1024 * 1024)
    kind = "崩溃快照" if info.crash else "快照"
    return f"{info.slot}（{kind} · {size_mb:.1f} MB · {info.age_text}）"
