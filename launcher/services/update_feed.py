"""Online update check against the project's own release manifest.

The launcher asks a single JSON endpoint for the newest published build and
compares it with :data:`launcher.constants.APP_VERSION`.  When a newer version
exists the caller shows the changelog and sends the user to the download page;
nothing is downloaded or replaced in-process (the old in-place exe swap is gone).

The manifest writer is free to use any of the usual field names — releases do
not always agree on spelling, and a launcher that refuses to update because a
key is called ``notes`` instead of ``changelog`` is worse than useless — so the
parser accepts a small set of aliases for every field.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..constants import UPDATE_FEED_URL
from . import net

_VERSION_RE = re.compile(r"v?(\d+(?:\.\d+)*)", re.IGNORECASE)

# The release manifest served by the project's Cloudflare Worker uses exactly
# these four keys:
#   {"latest_version": "2.0.10", "download_url": "...",
#    "changelog": "...", "force_update": false}
# They are tried first; the extra aliases below keep older/other deployments
# working without changing the primary contract.
_VERSION_KEYS = ("latest_version", "version", "latest", "new_version", "tag_name", "tag")
_CHANGELOG_KEYS = ("changelog", "changes", "release_notes", "notes", "body", "description")
_DOWNLOAD_KEYS = ("download_url", "download", "exe_url", "file_url", "url", "link")
_PAGE_KEYS = ("page_url", "release_url", "html_url", "homepage", "site")
_PUBLISHED_KEYS = ("published_at", "release_date", "date", "time", "updated_at")
_MANDATORY_KEYS = ("force_update", "mandatory", "force", "required")


class UpdateFeedError(RuntimeError):
    """The manifest could not be fetched, parsed or understood."""


@dataclass
class UpdateRelease:
    """One entry of the release manifest, normalised."""

    version: str
    changelog: str = ""
    download_url: str = ""
    page_url: str = ""
    published_at: str = ""
    mandatory: bool = False
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def has_download(self) -> bool:
        return bool(self.download_url)

    @property
    def target_url(self) -> str:
        """Where the 前往下载 button goes: direct file first, page as fallback."""
        return self.download_url or self.page_url


def parse_version(text: object) -> tuple[int, ...]:
    match = _VERSION_RE.search(str(text or ""))
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(remote: object, local: object) -> bool:
    """True when *remote* is a strictly higher version than *local*.

    A leading ``v``/``V`` is presentation only: ``v2.0.10`` and ``2.0.10`` are
    the same release, so they compare equal.  Trailing zeros are padded so
    ``2.0`` and ``2.0.0`` also compare equal.
    """
    remote_parts = parse_version(remote)
    local_parts = parse_version(local)
    if not remote_parts:
        return False
    length = max(len(remote_parts), len(local_parts))
    remote_padded = remote_parts + (0,) * (length - len(remote_parts))
    local_padded = local_parts + (0,) * (length - len(local_parts))
    return remote_padded > local_padded


def same_version(first: object, second: object) -> bool:
    """``v2.0.10`` / ``2.0.10`` / ``2.0.10.0`` all describe the same build."""
    first_parts = parse_version(first)
    second_parts = parse_version(second)
    if not first_parts or not second_parts:
        return False
    return not is_newer(first, second) and not is_newer(second, first)


def _first_string(source: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = source.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _unwrap(payload: Any) -> dict[str, Any]:
    """Accept ``{...}``, ``{"data": {...}}``, ``{"release": {...}}`` or ``[{...}]``."""
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                return item
        raise UpdateFeedError("更新清单为空")
    if not isinstance(payload, dict):
        raise UpdateFeedError("更新清单格式不正确（期望 JSON 对象）")
    for key in ("data", "release", "latest", "update", "result"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            merged = dict(nested)
            # Keep sibling keys of the wrapper as a fallback source.
            for k, v in payload.items():
                merged.setdefault(k, v)
            return merged
    return payload


def parse_manifest(payload: Any) -> UpdateRelease:
    """Normalise a manifest payload into :class:`UpdateRelease`."""
    source = _unwrap(payload)
    version = _first_string(source, _VERSION_KEYS)
    if not version:
        raise UpdateFeedError("更新清单缺少版本号字段（version / tag_name）")

    download = _first_string(source, _DOWNLOAD_KEYS)
    page = _first_string(source, _PAGE_KEYS)

    # Some manifests only list assets; take the first usable one.
    assets = source.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            url = str(
                asset.get("browser_download_url")
                or asset.get("download_url")
                or asset.get("url")
                or ""
            ).strip()
            if url:
                download = download or url
                break

    changelog = _first_string(source, _CHANGELOG_KEYS)

    # Normalise the display form but never lose the comparison semantics:
    # "v2.0.10" and "2.0.10" are stored identically as "2.0.10".
    return UpdateRelease(
        version=version.strip().lstrip("vV"),
        changelog=changelog,
        download_url=download,
        page_url=page,
        published_at=_first_string(source, _PUBLISHED_KEYS),
        mandatory=any(_as_bool(source.get(key)) for key in _MANDATORY_KEYS),
        raw=source,
    )


def fetch_manifest(timeout: float = 15.0, retries: int = 2) -> UpdateRelease:
    """Download and parse the release manifest."""
    try:
        payload = net.get_json(UPDATE_FEED_URL, timeout=timeout, retries=retries)
    except net.NetworkError as exc:
        raise UpdateFeedError(f"无法连接更新服务器：{exc}") from exc
    except Exception as exc:  # noqa: BLE001 - malformed JSON, TLS, etc.
        raise UpdateFeedError(f"更新服务器返回异常：{exc}") from exc
    return parse_manifest(payload)


def check(current_version: str, timeout: float = 15.0) -> UpdateRelease | None:
    """Return the release when it is newer than *current_version*, else ``None``."""
    release = fetch_manifest(timeout=timeout)
    if not is_newer(release.version, current_version):
        return None
    return release
