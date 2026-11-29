"""Backwards-compatible import surface for the three tab pages.

The 3000-line pages.py was split into ``settings_page``, ``install_page`` and
``log_page`` (with shared helpers in ``_common``, version verification in
``version_verify`` and the catalog model in ``version_list_model``).  This
module keeps the old ``from .ui.pages import SettingsPage, InstallPage,
LogPage`` import working.
"""

from __future__ import annotations

from ._common import (  # noqa: F401
    _card,
    _field,
    _flat_panel,
    _memory_mb,
    _memory_text,
    _normalize_memory_pair,
    _progress_amount,
    _repolish,
    _tab_scroll,
    total_physical_memory_mb,
)
from .install_page import InstallPage
from .log_page import LogPage
from .settings_page import SettingsPage
from .version_list_model import (
    CATALOG_BATCH,
    CATALOG_ROW_HEIGHT,
    VersionListModel,
    _catalog_label,
    _catalog_matches,
)
from ..services.version_verify import (
    ASSET_RESOURCE_BASE,
    FABRIC_MAVEN,
    FULL_HASH_LIMIT,
    INHERIT_MAX_DEPTH,
    _asset_targets,
    _file_ok,
    _int_or_zero,
    _library_files,
    _merge_chain,
    _os_key,
    _read_version_json,
    _repair_local_files,
    _repair_targets,
    _sha1_skipped,
    _version_chain,
)

__all__ = [
    "ASSET_RESOURCE_BASE",
    "CATALOG_BATCH",
    "CATALOG_ROW_HEIGHT",
    "FABRIC_MAVEN",
    "FULL_HASH_LIMIT",
    "INHERIT_MAX_DEPTH",
    "InstallPage",
    "LogPage",
    "SettingsPage",
    "VersionListModel",
    "_asset_targets",
    "_catalog_label",
    "_catalog_matches",
    "_file_ok",
    "_int_or_zero",
    "_library_files",
    "_merge_chain",
    "_os_key",
    "_read_version_json",
    "_repair_local_files",
    "_repair_targets",
    "_sha1_skipped",
    "_version_chain",
]
