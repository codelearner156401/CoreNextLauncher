"""5 分钟滚动存档时光机：游戏运行时每 300 秒静默快照一次。

A/B/C 三槽滚动覆盖（slot_1.zip / slot_2.zip / slot_3.zip），磁盘占用恒定有上限；
崩溃时再强制快照一次（标记 crash，不作为回滚目标），随后 UI 可以用最新的非崩溃
快照回滚。所有压缩都在后台 Task 线程里执行，绝不卡 UI。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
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

# Snapshot/restore operations share a process-wide re-entrant lock.  The timer
# and the crash/hard-mode-death paths can request a snapshot at the same time;
# without serialisation both could pick the same slot and clobber each other.
_LOCK = threading.RLock()


class TimeMachineError(RuntimeError):
    """A snapshot/list/restore operation could not be completed safely."""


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
    digest = hashlib.md5(str(resolve_game_dir(game_dir)).encode("utf-8")).hexdigest()[:12]
    return workspace_root() / "time_machine" / digest


def resolve_game_dir(game_dir: str | Path) -> Path:
    """The single canonical game-directory key used by backup and lookup.

    Every caller (timer, forced snapshot, rollback lookup and restore) should
    resolve the game directory through this helper and the helpers below, so a
    relative path, a trailing slash or a differently-cased path cannot send
    the two halves to different time-machine folders.
    """
    try:
        return Path(game_dir).expanduser().resolve()
    except (OSError, RuntimeError):
        return Path(game_dir).expanduser().absolute()


def _manifest_path(game_dir: str | Path) -> Path:
    return time_machine_dir(game_dir) / MANIFEST_NAME


def _load_manifest(game_dir: str | Path) -> dict:
    path = _manifest_path(game_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"next_slot": 1, "slots": []}
    except (OSError, json.JSONDecodeError) as exc:
        raise TimeMachineError(f"时光机清单损坏，无法读取：{path}（{exc}）") from exc
    if not isinstance(raw, dict):
        raise TimeMachineError(f"时光机清单格式错误（期望 JSON 对象）：{path}")
    slots = raw.get("slots") if isinstance(raw.get("slots"), list) else []
    clean: list[dict] = []
    for entry in slots:
        if not isinstance(entry, dict) or entry.get("slot") not in SLOT_NAMES:
            raise TimeMachineError(f"时光机清单包含无效槽位：{path}")
        try:
            stamp = float(entry.get("time") or 0.0)
            size = int(entry.get("bytes") or 0)
        except (TypeError, ValueError) as exc:
            raise TimeMachineError(f"时光机清单元数据损坏：{path}") from exc
        if stamp < 0 or size < 0:
            raise TimeMachineError(f"时光机清单元数据为负数：{path}")
        clean.append(
            {"slot": entry["slot"], "time": stamp, "crash": bool(entry.get("crash")), "bytes": size}
        )
    try:
        next_slot = int(raw.get("next_slot") or 1)
    except (TypeError, ValueError) as exc:
        raise TimeMachineError(f"时光机清单 next_slot 无效：{path}") from exc
    if not 1 <= next_slot <= len(SLOT_NAMES):
        raise TimeMachineError(f"时光机清单 next_slot 越界：{path}（{next_slot}）")
    return {
        "next_slot": next_slot,
        "slots": clean,
    }


def _save_manifest(game_dir: str | Path, data: dict) -> None:
    path = _manifest_path(game_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def list_snapshots(game_dir: str | Path) -> list[SnapshotInfo]:
    with _LOCK:
        manifest = _load_manifest(game_dir)
        folder = time_machine_dir(game_dir)
        result: list[SnapshotInfo] = []
        for entry in manifest["slots"]:
            slot = str(entry["slot"])
            path = folder / slot
            if slot not in SLOT_NAMES or not path.is_file():
                continue
            try:
                actual_size = path.stat().st_size
            except OSError as exc:
                raise TimeMachineError(f"无法读取时光机快照：{path}（{exc}）") from exc
            result.append(
                SnapshotInfo(
                    slot=slot,
                    path=path,
                    time=float(entry["time"]),
                    crash=bool(entry["crash"]),
                    bytes=int(entry["bytes"]) or actual_size,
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
    nothing to snapshot (no saves folder / no worlds).  Any IO failure aborts
    the snapshot instead of silently producing a partial archive.  The lock
    serialises the timer's periodic snapshot with the hard-mode-death/crash
    forced snapshot so they cannot select/overwrite the same slot.
    """
    with _LOCK:
        game = Path(game_dir).expanduser()
        saves = game / "saves"
        if not saves.is_dir():
            return None
        try:
            worlds = [p for p in saves.iterdir() if p.is_dir() and not p.name.startswith(".")]
        except OSError as exc:
            raise TimeMachineError(f"无法读取存档目录：{saves}（{exc}）") from exc
        if not worlds:
            return None

        folder = time_machine_dir(game)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise TimeMachineError(f"无法创建时光机目录：{folder}（{exc}）") from exc
        manifest = _load_manifest(game)
        next_slot = manifest["next_slot"]
        slot_name = SLOT_NAMES[next_slot - 1]
        target = folder / slot_name
        previous = folder / (slot_name + ".previous")
        temp = folder / f".{slot_name}.{os.getpid()}.{threading.get_ident()}.part"
        try:
            temp.unlink()
        except FileNotFoundError:
            pass

        total = 0
        failures: list[str] = []
        had_previous = False
        try:
            with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
                for root, dirs, files in os.walk(saves, onerror=lambda err: failures.append(str(err))):
                    dirs.sort()
                    for name in sorted(files):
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
                        except OSError as exc:
                            failures.append(f"{relative.as_posix()}: {exc}")
            if cancel is not None and cancel():
                raise InterruptedError
            if failures:
                raise TimeMachineError("存档快照未完成，已保留原三槽：" + "；".join(failures[:5]))

            # Replace the target only after the archive is complete.  Keep the
            # previous archive under .previous until both the file swap and the
            # manifest write succeed, so a manifest write error cannot destroy
            # the last good snapshot in this slot.
            if target.is_file():
                os.replace(target, previous)
                had_previous = True
            try:
                os.replace(temp, target)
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
                manifest["next_slot"] = next_slot % len(SLOT_NAMES) + 1
                manifest["slots"] = entries[: len(SLOT_NAMES)]
                _save_manifest(game, manifest)
            except Exception:
                try:
                    if target.is_file():
                        target.unlink()
                except OSError:
                    pass
                if had_previous:
                    try:
                        os.replace(previous, target)
                    except OSError:
                        pass
                raise
            try:
                previous.unlink()
            except FileNotFoundError:
                pass
            return info
        except InterruptedError:
            raise
        except TimeMachineError:
            raise
        except OSError as exc:
            raise TimeMachineError(f"写入时光机快照失败：{exc}") from exc
        finally:
            try:
                temp.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass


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
    with _LOCK:
        game = resolve_game_dir(game_dir)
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
                    target = (game / member).resolve()
                    try:
                        target.relative_to(game)
                    except ValueError as exc:
                        raise TimeMachineError(f"快照包含非法路径：{member}") from exc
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
            # A failed extraction may have left a partial saves/ directory.
            # Move that partial tree aside and put the original saves back.
            if parked.is_dir():
                try:
                    if saves.is_dir():
                        failed = saves.with_name(
                            saves.name + ".failed_restore_" + timestamp_slug()
                        )
                        os.replace(saves, failed)
                    os.replace(parked, saves)
                except OSError:
                    pass
            raise
        return parked


def describe(info: SnapshotInfo) -> str:
    size_mb = info.bytes / (1024 * 1024)
    kind = "崩溃快照" if info.crash else "快照"
    return f"{info.slot}（{kind} · {size_mb:.1f} MB · {info.age_text}）"
