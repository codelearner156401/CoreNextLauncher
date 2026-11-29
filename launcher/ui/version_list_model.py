"""Model and filtering helpers for the version catalog list."""

from __future__ import annotations

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt

CATALOG_BATCH = 20
CATALOG_ROW_HEIGHT = 66


def _catalog_label(entry) -> str:
    label = entry.id
    if entry.type == "snapshot":
        label += "  · 快照"
    elif entry.type in ("old_beta", "old_alpha"):
        label += "  · 旧版"
    return label


def _catalog_matches(entry, mode: str, query: str) -> bool:
    if mode == "old":
        if entry.type not in ("old_beta", "old_alpha"):
            return False
    elif mode != "all" and entry.type != mode:
        return False
    # A blank query matches everything; otherwise the id must contain the text.
    return not (query and query not in entry.id.lower())


class VersionListModel(QAbstractListModel):
    """Every catalog entry, filtered up front and revealed one batch at a time."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._all: list = []
        self._rows: list = []
        self._loaded = 0
        self._mode = "all"
        self._query = ""

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return min(self._loaded, len(self._rows))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid() or index.row() >= self.rowCount():
            return None
        entry = self._rows[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return entry
        if role == Qt.ItemDataRole.DisplayRole:
            return _catalog_label(entry)
        return None

    def reset_entries(self, entries, mode: str, query: str) -> None:
        self.beginResetModel()
        self._all = list(entries or [])
        self._mode = str(mode or "all")
        self._query = str(query or "").strip().lower()
        self._rows = [
            entry
            for entry in self._all
            if _catalog_matches(entry, self._mode, self._query)
        ]
        self._loaded = min(CATALOG_BATCH, len(self._rows))
        self.endResetModel()

    def load_more(self) -> int:
        if not self.has_more():
            return self.loaded_count()
        start = self._loaded
        end = min(self._loaded + CATALOG_BATCH, len(self._rows))
        self.beginInsertRows(QModelIndex(), start, end - 1)
        self._loaded = end
        self.endInsertRows()
        return self._loaded

    def has_more(self) -> bool:
        return self._loaded < len(self._rows)

    def loaded_count(self) -> int:
        return min(self._loaded, len(self._rows))

    def total_count(self) -> int:
        return len(self._rows)

    def entry_at(self, row: int):
        if 0 <= row < self.rowCount():
            return self._rows[row]
        return None

    def row_of(self, entry_id: str) -> int:
        target = str(entry_id or "")
        if not target:
            return -1
        for row, entry in enumerate(self._rows):
            if str(getattr(entry, "id", "") or "") == target:
                return row
        return -1

    def ensure_loaded(self, row: int) -> None:
        while self._loaded <= row and self.has_more():
            self.load_more()
