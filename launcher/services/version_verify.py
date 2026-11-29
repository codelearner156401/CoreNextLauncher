"""File verification for an installed Minecraft version.

The download page's 校验 / 修复 command needs to know which version files,
libraries, assets and natives are missing or corrupt before it can repair
them.  Everything here is pure filesystem work: no network, no Qt widgets.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import fabric_install, net

# Fabric keeps the maven host on each entry's url; this is only the fallback for
# libraries whose JSON carries neither an artifact nor a url of its own.
FABRIC_MAVEN = "https://maven.fabricmc.net/"
ASSET_RESOURCE_BASE = "https://resources.download.minecraft.net"
INHERIT_MAX_DEPTH = 5
FULL_HASH_LIMIT = 64 * 1024 * 1024


def _int_or_zero(value: object) -> int:
    try:
        return int(value or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _os_key() -> str:
    return {"win32": "windows", "darwin": "osx"}.get(sys.platform, "linux")


def _file_ok(path: Path, size: int = 0, sha1: str = "") -> bool:
    """Is path the complete file its metadata describes?

    A zero-byte or truncated jar is never "present"; the sha1 is only compared up
    to FULL_HASH_LIMIT so a repair cannot end up hashing gigabytes of libraries.
    """
    try:
        actual = path.stat().st_size
    except OSError:
        return False
    if actual <= 0:
        return False
    if size and actual != size:
        return False
    if sha1 and actual <= FULL_HASH_LIMIT:
        try:
            return net.file_sha1(path).lower() == sha1.lower()
        except OSError:
            return False
    return True


def _sha1_skipped(size: int, sha1: str) -> bool:
    """True when a declared sha1 was skipped because the file is very large."""
    return bool(sha1) and size > FULL_HASH_LIMIT


def _library_files(libraries) -> list[dict]:
    """Resolve library entries to the files they stand for under libraries/.

    Fabric-style entries only carry name/url, so the Maven path is derived from
    the coordinates; natives entries also contribute their classifier file.  The
    checks panel and the repair plan share this resolver, so both always agree
    with what actually lands in libraries/.
    """
    files: list[dict] = []
    seen: set[str] = set()
    os_name = _os_key()
    for library in libraries or []:
        if not isinstance(library, dict):
            continue
        name = str(library.get("name") or "")
        downloads = library.get("downloads") if isinstance(library.get("downloads"), dict) else {}
        artifact = downloads.get("artifact") if isinstance(downloads.get("artifact"), dict) else {}
        candidates: list[tuple[str, int, str, str]] = []
        if artifact.get("path"):
            candidates.append(
                (
                    str(artifact["path"]),
                    _int_or_zero(artifact.get("size")),
                    str(artifact.get("sha1") or ""),
                    str(artifact.get("url") or ""),
                )
            )
        natives = library.get("natives") if isinstance(library.get("natives"), dict) else {}
        classifier = str(natives.get(os_name) or "").replace("${arch}", "64")
        if classifier:
            classifiers = (
                downloads.get("classifiers")
                if isinstance(downloads.get("classifiers"), dict)
                else {}
            )
            entry = (
                classifiers.get(classifier)
                if isinstance(classifiers.get(classifier), dict)
                else {}
            )
            rel = str(entry.get("path") or "") or fabric_install.maven_path(
                f"{name}:{classifier}"
            )
            if rel:
                candidates.append(
                    (
                        rel,
                        _int_or_zero(entry.get("size")),
                        str(entry.get("sha1") or ""),
                        str(entry.get("url") or ""),
                    )
                )
        if not candidates and name:
            rel = fabric_install.maven_path(name)
            if rel:
                candidates.append((rel, 0, "", ""))
        for rel, size, sha1, url in candidates:
            if rel in seen:
                continue
            seen.add(rel)
            files.append(
                {
                    "rel": rel,
                    "size": size,
                    "sha1": sha1,
                    "url": url,
                    "base": str(library.get("url") or ""),
                }
            )
    return files


def _read_version_json(versions_dir: Path, version_id: str) -> dict:
    path = versions_dir / version_id / f"{version_id}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FileNotFoundError(f"缺少版本 JSON：{path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"版本 JSON 无法解析：{path}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"版本 JSON 结构异常：{path}")
    return raw


def _version_chain(versions_dir: Path, version_id: str, own_raw: dict | None = None) -> list[dict]:
    """[child, parent, …] version JSONs, child first, at most INHERIT_MAX_DEPTH parents."""
    chain: list[dict] = []
    seen: set[str] = set()
    current = version_id
    while current and current not in seen and len(chain) <= INHERIT_MAX_DEPTH:
        seen.add(current)
        raw = own_raw if (not chain and own_raw) else _read_version_json(versions_dir, current)
        raw = dict(raw)
        raw.setdefault("id", current)
        chain.append(raw)
        current = str(raw.get("inheritsFrom") or "")
    return chain


def _merge_chain(chain: list[dict]) -> dict:
    """Child-wins merge of the chain; libraries keep child-to-parent order."""
    merged: dict = {}
    libraries: list = []
    seen_libs: set[str] = set()
    for raw in chain:
        for library in raw.get("libraries") or []:
            if not isinstance(library, dict):
                continue
            key = str(library.get("name") or json.dumps(library, sort_keys=True))
            if key in seen_libs:
                continue
            seen_libs.add(key)
            libraries.append(library)
        for key, value in raw.items():
            if key in ("id", "inheritsFrom", "libraries"):
                continue
            if key not in merged and value:
                merged[key] = value
    merged["libraries"] = libraries
    return merged


def _asset_targets(mc_dir: Path, index_file: Path) -> list[dict]:
    """Asset objects declared by an asset index already on disk."""
    try:
        data = json.loads(index_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    objects = data.get("objects") if isinstance(data, dict) else None
    if not isinstance(objects, dict):
        return []
    targets: list[dict] = []
    for entry in objects.values():
        if not isinstance(entry, dict):
            continue
        digest = str(entry.get("hash") or "")
        if len(digest) < 2:
            continue
        targets.append(
            {
                "dest": mc_dir / "assets" / "objects" / digest[:2] / digest,
                "url": f"{ASSET_RESOURCE_BASE}/{digest[:2]}/{digest}",
                "size": _int_or_zero(entry.get("size")),
                "sha1": digest,
                "label": f"assets/{digest[:2]}/{digest}",
            }
        )
    return targets


def _repair_targets(mc_dir: Path, versions_dir: Path, chain: list[dict]) -> tuple[list[dict], Path]:
    """Every file a complete install needs, plus the asset index path."""
    targets: list[dict] = []
    for raw in chain:
        downloads = raw.get("downloads") if isinstance(raw.get("downloads"), dict) else {}
        client = downloads.get("client") if isinstance(downloads.get("client"), dict) else {}
        url = str(client.get("url") or "")
        if not url:
            continue
        owner = str(raw.get("id") or "")
        targets.append(
            {
                "dest": versions_dir / owner / f"{owner}.jar",
                "url": url,
                "size": _int_or_zero(client.get("size")),
                "sha1": str(client.get("sha1") or ""),
                "label": f"versions/{owner}/{owner}.jar",
            }
        )
        break

    merged = _merge_chain(chain)
    index = merged.get("assetIndex") if isinstance(merged.get("assetIndex"), dict) else {}
    index_id = str(index.get("id") or "")
    index_file = mc_dir / "assets" / "indexes" / f"{index_id}.json"
    if index_id and index.get("url"):
        targets.append(
            {
                "dest": index_file,
                "url": str(index["url"]),
                "size": _int_or_zero(index.get("size")),
                "sha1": str(index.get("sha1") or ""),
                "label": f"assets/indexes/{index_id}.json",
            }
        )
    for item in _library_files(merged.get("libraries") or []):
        url = item["url"]
        if not url and item["base"]:
            url = item["base"].rstrip("/") + "/" + item["rel"]
        if not url:
            url = FABRIC_MAVEN + item["rel"]
        targets.append(
            {
                "dest": mc_dir / "libraries" / item["rel"],
                "url": url,
                "size": item["size"],
                "sha1": item["sha1"],
                "label": f"libraries/{item['rel']}",
            }
        )
    return targets, index_file


def _repair_local_files(
    mc_dir: Path,
    versions_dir: Path,
    version_id: str,
    own_raw: dict | None,
    progress,
    cancel,
) -> dict:
    """Fetch whatever a (possibly inherited) version is missing, locally.

    The kernel only installs ids from the Mojang manifest and refuses profiles
    with inheritsFrom, so Fabric-style profiles are completed here: the child and
    every parent JSON are merged and the missing files are downloaded one by one,
    skipping anything already valid on disk.
    """
    chain = _version_chain(versions_dir, version_id, own_raw)
    targets, index_file = _repair_targets(mc_dir, versions_dir, chain)
    downloaded = 0
    skipped = 0
    failed = 0
    notes: list[str] = []
    assets_expanded = False

    def expand_assets() -> None:
        nonlocal assets_expanded
        if assets_expanded:
            return
        assets_expanded = True
        targets.extend(_asset_targets(mc_dir, index_file))

    if index_file.is_file():
        expand_assets()

    processed = 0
    while targets:
        task = targets.pop(0)
        processed += 1
        if cancel is not None and cancel():
            raise RuntimeError("已取消补全")
        if progress is not None:
            progress(f"检查 {task['label']}", processed, processed + len(targets))
        if _file_ok(task["dest"], task["size"], task["sha1"]):
            skipped += 1
            continue
        if not task["url"]:
            failed += 1
            notes.append(f"{task['label']}：缺少下载地址")
            continue
        try:
            net.download(
                task["url"],
                task["dest"],
                expected_sha1=task["sha1"] or None,
                expected_size=task["size"] or None,
            )
        except Exception as exc:  # noqa: BLE001 - one bad file must not abort the rest
            failed += 1
            notes.append(f"{task['label']}：{exc}")
            continue
        downloaded += 1
        if task["dest"] == index_file:
            expand_assets()
    return {
        "downloaded": downloaded,
        "skipped": skipped,
        "failed": failed,
        "notes": notes,
    }
