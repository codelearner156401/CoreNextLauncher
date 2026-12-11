"""Modrinth integration: update detection by SHA1 and version downloads.

Hashing local JARs is more reliable than guessing from file names, and it also
identifies mods that were renamed by the user.  The update endpoint filters by
game version and loader, so a 1.20.1 Fabric pack never gets a 1.21 NeoForge
build.
"""

from __future__ import annotations

import json as _json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..constants import MODRINTH_API
from . import net
from .util import human_size

ProgressCallback = Callable[[int, int], None]


def _download_with_fallback(
    url: str,
    target: Path,
    *,
    expected_sha1: str | None,
    expected_size: int | None,
    progress: ProgressCallback | None,
    cancel: Callable[[], bool] | None,
    timeout: float,
) -> Path:
    """下载 Modrinth 文件；超时/失败后用 ghproxy 类加速站重试。

    顺序：原始 URL（timeout 秒）→ 每个 ghproxy 前缀各一次。任一成功即止；
    全部失败时抛出最后一个错误，UI 据此显示网络异常提示。
    """
    candidates = [url] + [_ghproxy_url(url, prefix) for prefix in GHPROXY_PREFIXES]
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            return net.download(
                candidate,
                target,
                expected_sha1=expected_sha1,
                expected_size=expected_size,
                progress=progress,
                cancel=cancel,
                timeout=timeout,
            )
        except net.NetworkError as exc:
            last_error = exc
    assert last_error is not None
    raise net.NetworkError(
        f"网络异常：Modrinth 直连与 ghproxy 加速站均下载失败（{last_error}）"
    ) from last_error

# v2.0.11: Modrinth API 全链路 10s 超时，避免弱网/被墙时 GUI 长时间无响应。
MODRINTH_TIMEOUT = 10.0
# 超时后重试的 ghproxy 类加速前缀（顺序尝试）。首选项 ghproxy.com，
# 其后是常见社区镜像；全部失败时把最后一个错误原样抛给 UI。
GHPROXY_PREFIXES: tuple[str, ...] = (
    "https://ghproxy.com/",
    "https://mirror.ghproxy.com/",
    "https://ghfast.top/",
)


def _ghproxy_url(url: str, prefix: str) -> str:
    """Wrap *url* behind one ghproxy-style accelerating prefix."""
    return prefix.rstrip("/") + "/" + url


@dataclass
class ModUpdate:
    jar: Path
    project_id: str
    project_title: str
    current_version: str
    latest_version: str
    download_url: str
    filename: str
    sha1: str = ""
    size: int = 0
    game_versions: list[str] = field(default_factory=list)
    loaders: list[str] = field(default_factory=list)

    @property
    def project_url(self) -> str:
        return f"https://modrinth.com/mod/{self.project_id}"


def _primary_file(version: dict) -> dict:
    files = version.get("files") or []
    for item in files:
        if isinstance(item, dict) and item.get("primary"):
            return item
    return files[0] if files else {}


def lookup_files(hashes: list[str]) -> dict[str, dict]:
    """Map SHA1 → Modrinth version object (unknown hashes are absent)."""
    result: dict[str, dict] = {}
    for start in range(0, len(hashes), 100):
        chunk = hashes[start : start + 100]
        payload = net.post_json(
            f"{MODRINTH_API}/version_files",
            {"hashes": chunk, "algorithm": "sha1"},
            timeout=MODRINTH_TIMEOUT,
        )
        if isinstance(payload, dict):
            result.update(payload)
    return result


def fetch_projects(project_ids: list[str]) -> dict[str, dict]:
    unique = [pid for pid in dict.fromkeys(project_ids) if pid]
    if not unique:
        return {}
    import json as _json

    query = net.query({"ids": _json.dumps(unique)})
    data = net.get_json(f"{MODRINTH_API}/projects?{query}", timeout=MODRINTH_TIMEOUT)
    projects: dict[str, dict] = {}
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("id"):
                projects[str(item["id"])] = item
    return projects


def check_updates(
    jars: list[Path],
    game_version: str = "",
    loader: str = "",
    progress: Callable[[str], None] | None = None,
) -> list[ModUpdate]:
    """Return one entry per mod that has a newer compatible Modrinth version."""
    jars = [Path(jar) for jar in jars if Path(jar).is_file()]
    if not jars:
        return []
    if progress:
        progress("正在计算 Mod 指纹…")
    hashes: dict[str, Path] = {}
    for jar in jars:
        try:
            hashes[net.file_sha1(jar)] = jar
        except OSError:
            continue
    if not hashes:
        return []

    if progress:
        progress("正在查询 Modrinth…")
    current = lookup_files(list(hashes))

    filters: dict[str, object] = {"hashes": list(hashes), "algorithm": "sha1"}
    if loader:
        filters["loaders"] = [loader]
    if game_version:
        filters["game_versions"] = [game_version]
    latest = net.post_json(
        f"{MODRINTH_API}/version_files/update", filters, timeout=MODRINTH_TIMEOUT
    )
    if not isinstance(latest, dict):
        return []

    project_ids = {
        str(item.get("project_id"))
        for item in latest.values()
        if isinstance(item, dict) and item.get("project_id")
    }
    projects = fetch_projects(list(project_ids)) if project_ids else {}

    updates: list[ModUpdate] = []
    for sha, version in latest.items():
        if not isinstance(version, dict):
            continue
        current_version = current.get(sha)
        if isinstance(current_version, dict) and current_version.get("id") == version.get("id"):
            continue
        jar = hashes.get(sha)
        if jar is None:
            continue
        file_info = _primary_file(version)
        if not file_info.get("url"):
            continue
        project_id = str(version.get("project_id") or "")
        title = str((projects.get(project_id) or {}).get("title") or project_id or jar.stem)
        updates.append(
            ModUpdate(
                jar=jar,
                project_id=project_id,
                project_title=title,
                current_version=str(
                    (current_version or {}).get("version_number")
                    or (current_version or {}).get("name")
                    or "未知版本"
                ),
                latest_version=str(version.get("version_number") or version.get("name") or ""),
                download_url=str(file_info.get("url")),
                filename=str(file_info.get("filename") or f"{jar.stem}.jar"),
                sha1=str((file_info.get("hashes") or {}).get("sha1") or ""),
                size=int(file_info.get("size") or 0),
                game_versions=[str(v) for v in version.get("game_versions") or []],
                loaders=[str(v) for v in version.get("loaders") or []],
            )
        )
    updates.sort(key=lambda item: item.project_title.lower())
    return updates


def download_update(
    update: ModUpdate,
    mods_dir: str | Path,
    progress: ProgressCallback | None = None,
    cancel: Callable[[], bool] | None = None,
) -> Path:
    """Download the new JAR and park the old one as ``*.old`` (never loaded)."""
    folder = Path(mods_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / update.filename
    counter = 1
    while target.exists() and target.resolve() != update.jar.resolve():
        target = folder / f"{Path(update.filename).stem}_{counter}{Path(update.filename).suffix}"
        counter += 1
    _download_with_fallback(
        update.download_url,
        target,
        expected_sha1=update.sha1 or None,
        expected_size=update.size or None,
        progress=progress,
        cancel=cancel,
        timeout=MODRINTH_TIMEOUT,
    )
    if update.jar.is_file() and update.jar.resolve() != target.resolve():
        backup = update.jar.with_name(update.jar.name + ".old")
        try:
            if backup.exists():
                backup.unlink()
            update.jar.rename(backup)
        except OSError:
            pass
    return target


@dataclass
class SearchHit:
    """One row of a Modrinth search result."""

    project_id: str
    slug: str
    title: str
    description: str
    author: str
    downloads: int
    follows: int
    icon_url: str
    categories: list[str] = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"https://modrinth.com/mod/{self.slug or self.project_id}"


def search(
    query: str = "",
    game_version: str = "",
    loader: str = "",
    *,
    limit: int = 20,
    offset: int = 0,
    sort: str = "relevance",
) -> tuple[list[SearchHit], int]:
    """Search Modrinth mods filtered by Minecraft version and mod loader.

    Returns ``(hits, total)``; ``total`` is Modrinth's match count so the UI can
    tell "no results" apart from "this is all of them".
    """
    facets: list[list[str]] = [["project_type:mod"]]
    if game_version:
        facets.append([f"versions:{game_version}"])
    if loader:
        facets.append([f"categories:{loader.lower()}"])

    query_string = net.query(
        {
            "query": query.strip(),
            "limit": max(1, min(100, int(limit))),
            "offset": max(0, int(offset)),
            "index": sort,
            "facets": _json.dumps(facets, ensure_ascii=False),
        }
    )
    payload = net.get_json(f"{MODRINTH_API}/search?{query_string}", timeout=MODRINTH_TIMEOUT)
    if not isinstance(payload, dict):
        return [], 0

    hits: list[SearchHit] = []
    for item in payload.get("hits") or []:
        if not isinstance(item, dict):
            continue
        project_id = str(item.get("project_id") or "")
        slug = str(item.get("slug") or "")
        if not (project_id or slug):
            continue
        hits.append(
            SearchHit(
                project_id=project_id,
                slug=slug,
                title=str(item.get("title") or slug or project_id),
                description=str(item.get("description") or ""),
                author=str(item.get("author") or ""),
                downloads=int(item.get("downloads") or 0),
                follows=int(item.get("follows") or 0),
                icon_url=str(item.get("icon_url") or ""),
                categories=[str(c) for c in (item.get("categories") or [])],
            )
        )
    total = int(payload.get("total_hits") or len(hits))
    return hits, total


def version_for_project(
    slug_or_id: str,
    game_version: str,
    loader: str,
    allow_prerelease: bool = False,
) -> dict | None:
    """Latest compatible version object for a Modrinth project slug/id."""
    import json as _json

    query = net.query(
        {
            "loaders": _json.dumps([loader]) if loader else None,
            "game_versions": _json.dumps([game_version]) if game_version else None,
        }
    )
    data = net.get_json(
        f"{MODRINTH_API}/project/{slug_or_id}/version?{query}",
        timeout=MODRINTH_TIMEOUT,
    )
    if not isinstance(data, list):
        return None
    for version in data:
        if not isinstance(version, dict):
            continue
        if not allow_prerelease and version.get("version_type") not in (None, "release"):
            continue
        if _primary_file(version).get("url"):
            return version
    for version in data:
        if isinstance(version, dict) and _primary_file(version).get("url"):
            return version
    return None


def install_project(
    slug_or_id: str,
    game_version: str,
    loader: str,
    mods_dir: str | Path,
    progress: ProgressCallback | None = None,
) -> Path:
    """Download the newest compatible build of a project into ``mods/``."""
    version = version_for_project(slug_or_id, game_version, loader)
    if version is None:
        raise net.NetworkError(
            f"Modrinth 上没有找到 {slug_or_id} 支持 Minecraft {game_version} / {loader} 的版本"
        )
    file_info = _primary_file(version)
    target = Path(mods_dir) / str(file_info.get("filename") or f"{slug_or_id}.jar")
    _download_with_fallback(
        str(file_info["url"]),
        target,
        expected_sha1=str((file_info.get("hashes") or {}).get("sha1") or "") or None,
        expected_size=int(file_info.get("size") or 0) or None,
        progress=progress,
        cancel=None,
        timeout=MODRINTH_TIMEOUT,
    )
    return target


def describe(update: ModUpdate) -> str:
    size = f"（{human_size(update.size)}）" if update.size else ""
    return (
        f"{update.project_title}: {update.current_version} → {update.latest_version}{size}"
    )
