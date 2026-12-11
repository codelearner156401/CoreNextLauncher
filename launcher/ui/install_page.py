"""下载/安装 page: version catalog, install progress and integrity checks."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..services import catalog
from ..services.version_verify import (
    INHERIT_MAX_DEPTH,
    _file_ok,
    _int_or_zero,
    _library_files,
    _merge_chain,
    _read_version_json,
    _repair_local_files,
    _sha1_skipped,
    _version_chain,
)
from ._common import (
    _card,
    _field,
    _flat_panel,
    _progress_amount,
    _repolish,
    _tab_scroll,
)
from .dialog_page import run_in_window
from .loading_overlay import LoadingOverlay
from .tasks import start_task
from .version_card import VersionCardDelegate
from .version_list_model import (
    CATALOG_ROW_HEIGHT,
    VersionListModel,
)
from .widgets import TYPE_LABELS, ShimmerProgressBar


class InstallPage(QWidget):
    log_requested = Signal(str, str)
    install_requested = Signal(str)
    browse_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.mc_dir: Path | None = None
        self.info: dict | None = None
        self.version_dir: Path | None = None
        self._catalog_entries: list = []
        self._selected_entry_id = ""
        self._backfilled_id = ""
        self._tools_available = False
        self._installing = False
        self._repairing = False
        self._build()
        self.stack.setCurrentWidget(self.empty_page)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(2, 4, 14, 8)
        outer.setSpacing(4)

        header = QVBoxLayout()
        header.setSpacing(3)
        title = QLabel("下载 / 安装")
        title.setObjectName("PageTitle")
        header.addWidget(title)
        subtitle = QLabel("仅从 Mojang 官方源下载（piston-meta / 官方资源 CDN），不使用任何第三方镜像。")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        header.addWidget(subtitle)
        outer.addLayout(header)

        # No in-card heading: the tab bar already names this section, and the
        # duplicate title stole a whole row of vertical space.
        catalog_card, catalog_layout = _flat_panel()
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self.catalog_filter = QComboBox()
        self.catalog_filter.addItem("全部版本", "all")
        self.catalog_filter.addItem("正式版", "release")
        self.catalog_filter.addItem("快照", "snapshot")
        self.catalog_filter.addItem("旧版", "old")
        self.catalog_filter.setFixedWidth(120)
        self.catalog_filter.currentIndexChanged.connect(self._fill_catalog)
        filter_row.addWidget(self.catalog_filter)
        self.catalog_search = QLineEdit()
        self.catalog_search.setPlaceholderText("搜索版本号…")
        self.catalog_search.textChanged.connect(self._fill_catalog)
        filter_row.addWidget(self.catalog_search, 1)
        catalog_layout.addLayout(filter_row)

        # Two rows instead of one: a single row of three buttons hard-codes a
        # minimum width the column cannot shrink below.
        catalog_actions = QHBoxLayout()
        catalog_actions.setSpacing(8)
        self.catalog_refresh = QPushButton("刷新列表")
        self.catalog_refresh.setObjectName("Ghost")
        self.catalog_refresh.clicked.connect(self.load_catalog)
        catalog_actions.addWidget(self.catalog_refresh)
        self.catalog_browse = QPushButton("全屏浏览")
        self.catalog_browse.setObjectName("Ghost")
        self.catalog_browse.clicked.connect(self.browse_requested.emit)
        catalog_actions.addWidget(self.catalog_browse)
        catalog_actions.addStretch(1)
        catalog_layout.addLayout(catalog_actions)

        install_actions = QHBoxLayout()
        install_actions.setSpacing(8)
        self.catalog_install = QPushButton("安装选中版本")
        self.catalog_install.setObjectName("Primary")
        self.catalog_install.setEnabled(False)
        self.catalog_install.clicked.connect(self._install_catalog_selection)
        install_actions.addWidget(self.catalog_install)
        install_actions.addStretch(1)
        catalog_layout.addLayout(install_actions)

        # A model/view pair instead of stacked items: the model owns all entries
        # and reveals them batch by batch, so thousands of versions never become
        # thousands of widgets.
        self.catalog_model = VersionListModel(self)
        self.catalog_list = QListView()
        self.catalog_list.setObjectName("CatalogList")
        # The list scrolls its own contents; keep the minimum small so column 1
        # never forces the window-level layout to grow.
        # A hard minimum pinned the list at ~4 rows and left a blank strip below;
        # the Expanding policy plus the layout stretch lets it fill the tab.
        self.catalog_list.setMinimumHeight(120)
        self.catalog_list.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.catalog_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.catalog_list.setSpacing(1)
        self.catalog_list.setUniformItemSizes(True)
        self.catalog_list.setMouseTracking(True)
        self.catalog_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.catalog_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.catalog_list.setModel(self.catalog_model)
        self.catalog_list.setItemDelegate(VersionCardDelegate(self.catalog_list))
        self.catalog_list.selectionModel().selectionChanged.connect(
            self._on_catalog_selected
        )
        self.catalog_list.activated.connect(
            lambda _index: self._install_catalog_selection()
        )
        self.catalog_list.verticalScrollBar().valueChanged.connect(
            self._maybe_load_more
        )
        catalog_layout.addWidget(self.catalog_list, 1)
        self.catalog_status = QLabel("打开此页后自动加载 Mojang 官方版本清单")
        self.catalog_status.setObjectName("Hint")
        self.catalog_status.setWordWrap(True)
        catalog_layout.addWidget(self.catalog_status)

        install_card, install_layout = _card()
        row = QHBoxLayout()
        row.setSpacing(8)
        self.install_version_edit = QLineEdit()
        self.install_version_edit.setPlaceholderText("输入官方版本号，如 1.20.1、26.2 或 latest-release")
        self.install_version_edit.returnPressed.connect(self._emit_install)
        row.addWidget(self.install_version_edit, 1)
        self.install_button = QPushButton("开始下载")
        self.install_button.setObjectName("Primary")
        self.install_button.clicked.connect(self._emit_install)
        row.addWidget(self.install_button)
        install_layout.addLayout(row)

        self.install_progress = ShimmerProgressBar()
        self.install_progress.setObjectName("InstallProgress")
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        self.install_progress.setTextVisible(True)
        self.install_progress.setFormat("等待开始")
        install_layout.addWidget(self.install_progress)

        self.install_status = QLabel("输入版本号后开始下载；已存在的文件会自动跳过。")
        self.install_status.setObjectName("InstallStatus")
        self.install_status.setWordWrap(True)
        install_layout.addWidget(self.install_status)

        self.install_skip_note = QLabel(
            "本地已存在文件会自动跳过：版本 JSON、依赖库、资源文件与客户端 JAR "
            "只要磁盘上已完整存在就不会重复下载；中断后再次点击「开始下载」即可续传。"
        )
        self.install_skip_note.setObjectName("Hint")
        self.install_skip_note.setWordWrap(True)
        install_layout.addWidget(self.install_skip_note)
        install_layout.addStretch(1)

        self.stack = QStackedWidget()
        # Minimum vertical policy keeps the stack at its size hint height, so the
        # column scroll area scrolls it instead of clipping the validation list.
        self.stack.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )

        self.empty_page = QWidget()
        empty_layout = QVBoxLayout(self.empty_page)
        empty_layout.setContentsMargins(0, 12, 0, 0)
        empty = QLabel("在版本列表中选择一个已安装版本，可查看本地文件校验结果")
        empty.setObjectName("EmptyHint")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setWordWrap(True)
        empty_layout.addWidget(empty)
        empty_layout.addStretch(1)
        self.stack.addWidget(self.empty_page)

        self.content_page = QWidget()
        content = QVBoxLayout(self.content_page)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(10)

        summary, summary_layout = _card()
        self.version_name = QLabel("—")
        self.version_name.setObjectName("PageTitle")
        self.version_name.setWordWrap(True)
        summary_layout.addWidget(self.version_name)
        self.version_meta = QLabel("")
        self.version_meta.setObjectName("Muted")
        self.version_meta.setWordWrap(True)
        # Both must wrap instead of dictating a hard minimum width for the column.
        for label in (self.version_name, self.version_meta):
            label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
        summary_layout.addWidget(self.version_meta)
        self.detail_labels: dict[str, QWidget] = {}
        detail_form = QFormLayout()
        detail_form.setHorizontalSpacing(18)
        detail_form.setVerticalSpacing(5)
        for key, label in (("type", "版本类型"), ("main_class", "主类"), ("path", "版本目录")):
            if key == "main_class":
                # A class name is one long token with no break opportunity, so a
                # wrapping label would truncate it. A frameless read-only field
                # keeps the whole value selectable/scrollable and stays tiny.
                value = QLineEdit("—")
                value.setReadOnly(True)
                value.setFrame(False)
                value.setStyleSheet("background: transparent; border: none; padding: 0;")
            else:
                value = QLabel("—")
                value.setWordWrap(True)
                # Long paths must wrap inside the card instead of dictating a
                # hard minimum width for this column.
                value.setSizePolicy(
                    QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
                )
                value.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
            detail_form.addRow(_field(label), value)
            self.detail_labels[key] = value
        summary_layout.addLayout(detail_form)
        content.addWidget(summary)

        checks_card, checks_layout = _card("本地文件校验", "校验结果来自磁盘上的真实文件，不会修改任何内容。")
        self.checks_host = QWidget()
        self.checks_layout = QVBoxLayout(self.checks_host)
        self.checks_layout.setContentsMargins(0, 0, 0, 0)
        self.checks_layout.setSpacing(7)
        checks_layout.addWidget(self.checks_host)

        note = QLabel("安装完成后建议重新校验")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        checks_layout.addWidget(note)
        content.addWidget(checks_card)
        content.addStretch(1)
        self.stack.addWidget(self.content_page)

        tools_card, tools_layout = _card()
        tool_row = QHBoxLayout()
        tool_row.setSpacing(8)
        self.tool_validate = QPushButton("校验版本文件")
        self.tool_validate.setObjectName("Ghost")
        self.tool_validate.setEnabled(False)
        self.tool_validate.clicked.connect(self.validate)
        tool_row.addWidget(self.tool_validate)
        self.tool_repair = QPushButton("补全缺失文件")
        self.tool_repair.setObjectName("Primary")
        self.tool_repair.setEnabled(False)
        self.tool_repair.clicked.connect(self._repair_version)
        tool_row.addWidget(self.tool_repair)
        tool_row.addStretch(1)
        tools_layout.addLayout(tool_row)

        tool_open_row = QHBoxLayout()
        tool_open_row.setSpacing(8)
        self.tool_open = QPushButton("打开版本目录")
        self.tool_open.setObjectName("Ghost")
        self.tool_open.setEnabled(False)
        self.tool_open.clicked.connect(self.open_version_dir)
        tool_open_row.addWidget(self.tool_open)
        tool_open_row.addStretch(1)
        tools_layout.addLayout(tool_open_row)

        self.tool_status = QLabel("未选择版本：请先在「浏览官方版本」列表中选择一个已安装版本")
        self.tool_status.setObjectName("Hint")
        self.tool_status.setWordWrap(True)
        tools_layout.addWidget(self.tool_status)
        tools_layout.addWidget(self.stack, 1)

        # Exactly one scroll area per tab and no card wrapped twice: the tab card
        # scrolls on its own, and no two scroll areas are ever nested.
        # The catalog tab is flat: the QListView scrolls itself, so an outer
        # QScrollArea only added another frame around an already scrolling list.
        self.catalog_page = catalog_card
        self.install_scroll = _tab_scroll(install_card, "InstallScroll", 260)
        self.tools_scroll = _tab_scroll(tools_card, "InstallContentScroll", 260)

        # The same plain QTabWidget the 百宝箱 uses: every card look comes from the
        # global QSS, so no local styling is added and nothing can drift.
        self.tabs = QTabWidget()
        self.tabs.setObjectName("ToolTabs")
        tab_bar = self.tabs.tabBar()
        # A pill bar must hug its labels: expanding stretches each tab across the
        # whole row, scroll buttons add arrows, and the base line draws under the
        # selected pill.
        tab_bar.setExpanding(False)
        tab_bar.setUsesScrollButtons(False)
        tab_bar.setDrawBase(False)
        # The global QSS pulls the pane up by 1px, which made the pills visibly
        # overlap the content area; push it back down for this tab widget only.
        self.tabs.setStyleSheet("QTabWidget::pane { top: 6px; }")
        for page, label in (
            (self.catalog_page, "浏览官方版本"),
            (self.install_scroll, "官方源安装"),
            (self.tools_scroll, "版本辅助工具"),
        ):
            self.tabs.addTab(page, label)
        outer.addWidget(self.tabs, 1)
        self.loading = LoadingOverlay(self)
        # Apply the tool-button state once, so validation is clickable (and can
        # answer with a prompt) even before a version is ever selected.
        self._sync_tools_enabled()

    # -------------------------------------------------------------- install UI
    def _set_tools_enabled(self, available: bool) -> None:
        self._tools_available = bool(available)
        self._sync_tools_enabled()

    def _idle_tools_text(self) -> str:
        """Neutral tool-card line for the current selection."""
        if not getattr(self, "_tools_available", False):
            return "未选择版本：请先在「浏览官方版本」列表中选择一个已安装版本"
        version_id = str((self.info or {}).get("id") or "—")
        return f"当前版本 {version_id}：可校验文件完整性或补全缺失文件"

    def _sync_tools_enabled(self) -> None:
        """One place decides the three tool buttons: version present and idle.

        A download or a repair disables them on top of the "no version selected"
        dimension, so neither state can re-enable a button the other disabled.
        """
        available = bool(getattr(self, "_tools_available", False))
        busy = bool(getattr(self, "_installing", False)) or bool(
            getattr(self, "_repairing", False)
        )
        # Validation stays clickable without a selected version so a click can
        # answer with a prompt instead of doing nothing at all.
        self.tool_validate.setEnabled(not busy)
        for button in (self.tool_repair, self.tool_open):
            button.setEnabled(available and not busy)
        if busy:
            self.tool_status.setText("正在下载 / 补全…校验、补全与打开目录暂时不可用")
        else:
            self.tool_status.setText(self._idle_tools_text())

    def cancel_pending_operation(self, text: str = "") -> None:
        """Return the tool card to a neutral state (public, idempotent).

        main_window calls this when an install request is refused, so a stale
        "正在补全 …" line and a running/indeterminate progress bar never outlive
        the request that produced them.  An installation that is still running
        keeps the buttons disabled; set_installing(False) finishes that off.
        """
        self._repairing = False
        bar = self.install_progress
        unsettled = (
            bar.maximum() != 100
            or bar.value() != 0
            or bool(getattr(bar, "_shimmer", False))
        )
        if unsettled:
            bar.set_shimmer(False)
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFormat("%p%")
        self._sync_tools_enabled()
        self.tool_status.setText(text or self._idle_tools_text())

    def _own_raw(self) -> dict:
        """The version JSON this page was handed, read from disk when missing."""
        raw = self.info.get("raw") if isinstance(self.info, dict) else None
        if isinstance(raw, dict) and raw:
            return raw
        if not self.mc_dir or not self.info:
            return {}
        version_id = str(self.info.get("id") or "")
        if not version_id:
            return {}
        try:
            return _read_version_json(self.mc_dir / "versions", version_id)
        except (OSError, ValueError):
            return {}

    def _repair_version(self) -> None:
        if not self.info:
            self.tool_status.setText("请先在「浏览官方版本」列表中选择一个已安装版本")
            return
        version_id = str(self.info.get("id") or "")
        if not version_id or self._repairing:
            return
        self.log_requested.emit("info", f"[辅助工具] 请求补全版本文件：{version_id}")
        own_raw = self._own_raw()
        if not str(own_raw.get("inheritsFrom") or ""):
            # A plain official version: the kernel install chain already covers it.
            self.tool_status.setText(f"正在补全 {version_id} 的缺失文件…")
            self.install_requested.emit(version_id)
            return
        if not self.mc_dir:
            self.tool_status.setText("缺少游戏目录，无法本地补全版本文件")
            return
        mc_dir = Path(self.mc_dir)
        versions_dir = mc_dir / "versions"
        self._repairing = True
        self._sync_tools_enabled()
        self.tool_status.setText(f"正在补全 {version_id} 的缺失文件…")
        self.install_progress.set_shimmer(True)
        self.install_progress.setRange(0, 0)
        self.install_progress.setFormat("补全中…")
        self.log_requested.emit(
            "info", f"[辅助工具] 本地补全 {version_id}：合并继承版本的依赖后逐个补齐缺失文件"
        )
        start_task(
            self,
            lambda progress, cancel: _repair_local_files(
                mc_dir, versions_dir, version_id, own_raw, progress, cancel
            ),
            on_done=self._on_repair_done,
            on_failed=self._on_repair_failed,
            on_progress=self._on_repair_progress,
            busy=True,
        )

    def _on_repair_progress(self, message: str, done: int, total: int) -> None:
        self.install_progress.set_shimmer(True)
        if total > 0:
            value = max(0, min(done, total))
            self.install_progress.setRange(0, total)
            self.install_progress.setValue(value)
            self.install_progress.setFormat(f"{value} / {total}")
        else:
            self.install_progress.setRange(0, 0)
            self.install_progress.setFormat("补全中…")
        self.tool_status.setText(message)

    def _reset_repair_state(self) -> None:
        """Always leave 正在补全 behind, whatever the task outcome was."""
        self._repairing = False
        self.install_progress.set_shimmer(False)
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        self.install_progress.setFormat("%p%")
        self._sync_tools_enabled()

    def _on_repair_done(self, result) -> None:
        self._reset_repair_state()
        data = result if isinstance(result, dict) else {}
        downloaded = _int_or_zero(data.get("downloaded"))
        skipped = _int_or_zero(data.get("skipped"))
        failed = _int_or_zero(data.get("failed"))
        summary = f"补全完成：下载 {downloaded} 项 · 已存在跳过 {skipped} 项"
        if failed:
            summary += f" · 失败 {failed} 项"
        self.tool_status.setText(summary)
        self.log_requested.emit("warn" if failed else "success", summary)
        for note in (data.get("notes") or [])[:5]:
            self.log_requested.emit("warn", f"[辅助工具] {note}")
        self.run_checks()

    def _on_repair_failed(self, message: str) -> None:
        self._reset_repair_state()
        self.tool_status.setText(f"补全失败：{message}")
        self.log_requested.emit("error", f"[辅助工具] 本地补全失败：{message}")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        loading = getattr(self, "loading", None)
        if loading is not None:
            loading.setGeometry(self.rect())
        if getattr(self, "catalog_model", None) is not None:
            # A taller viewport shows more rows, so it needs more loaded batches.
            QTimer.singleShot(0, self._maybe_load_more)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not getattr(self, "_catalog_entries", None) and not getattr(
            self, "_catalog_loading", False
        ):
            QTimer.singleShot(50, self.load_catalog)

    def _finish_catalog_load(self) -> None:
        """Terminal overlay cleanup: runs on success, failure and cancellation.

        The fade is force-ended instead of animated, so no translucent sheet can
        survive the request and float above the list (the "ghost" trails).
        """
        self._catalog_loading = False
        loading = getattr(self, "loading", None)
        if loading is not None:
            try:
                loading.hide_now()
            except AttributeError:
                loading.stop()
        if hasattr(self, "catalog_refresh"):
            self.catalog_refresh.setEnabled(True)

    def load_catalog(self) -> None:
        # Debounce: a second click while the request is in flight used to start a
        # parallel fetch and stack two overlays on top of each other.
        if getattr(self, "_catalog_loading", False):
            return
        self._catalog_loading = True
        self.catalog_refresh.setEnabled(False)
        self.loading.show_loading("正在加载官方版本 JSON…")
        self.catalog_status.setText("正在获取 Mojang 官方版本清单…")
        try:
            start_task(
                self,
                lambda progress, cancel: catalog.fetch_versions(),
                on_done=self._on_catalog_loaded,
                on_failed=self._on_catalog_failed,
            )
        except Exception as exc:  # noqa: BLE001 - the overlay must never be left up
            self._finish_catalog_load()
            self.catalog_status.setText(f"获取版本清单失败：{exc}")
            self.log_requested.emit("warn", f"获取 Mojang 版本清单失败：{exc}")

    def _on_catalog_loaded(self, entries) -> None:
        try:
            self._catalog_entries = list(entries or [])
            self._fill_catalog()
            self.catalog_status.setText(f"已加载 {len(self._catalog_entries)} 个官方版本")
        finally:
            self._finish_catalog_load()

    def _on_catalog_failed(self, message: str) -> None:
        try:
            self.catalog_status.setText(f"获取版本清单失败：{message}")
            self.log_requested.emit("warn", f"获取 Mojang 版本清单失败：{message}")
        finally:
            self._finish_catalog_load()

    def _fill_catalog(self) -> None:
        entries = getattr(self, "_catalog_entries", [])
        mode = str(self.catalog_filter.currentData() or "all")
        query = self.catalog_search.text().strip().lower()
        previous = getattr(self, "_selected_entry_id", "")
        selection = self.catalog_list.selectionModel()
        # Rebuilding the model drops the selection transiently; silencing it keeps
        # the restored selection from flickering through an empty state.
        selection.blockSignals(True)
        try:
            self.catalog_model.reset_entries(entries, mode, query)
        finally:
            selection.blockSignals(False)
        # A rebuilt filter is a new list: start the reader at its first batch.
        self.catalog_list.scrollToTop()
        self.catalog_install.setEnabled(False)
        # Selection and the backfilled version id must stay one-way consistent: a
        # filter that hides the selected version must not leave its id behind in
        # the install field, or 开始下载 would install a version nobody can see (C3).
        restored = bool(previous) and self._restore_selection(previous)
        if not restored:
            self._drop_stale_selection()
        if entries and not restored:
            self.catalog_status.setText(
                f"显示 {self.catalog_model.total_count()} / {len(entries)} 个版本"
            )
        QTimer.singleShot(0, self._maybe_load_more)

    def _catalog_capacity(self) -> int:
        """How many rows the viewport can show, plus one as the scroll-ahead."""
        viewport = self.catalog_list.viewport()
        height = viewport.height() if viewport is not None else 0
        return max(1, int(height) // CATALOG_ROW_HEIGHT) + 1

    def _maybe_load_more(self) -> None:
        """Top up the model: fill the viewport, then one batch per scroll to the end."""
        model = getattr(self, "catalog_model", None)
        if model is None:
            return
        capacity = self._catalog_capacity()
        if model.loaded_count() < capacity:
            guard = 0
            while (
                model.has_more()
                and model.loaded_count() < capacity
                and guard < 64
            ):
                model.load_more()
                guard += 1
            return
        bar = self.catalog_list.verticalScrollBar()
        if (
            model.has_more()
            and bar.maximum() > 0
            and bar.value() >= bar.maximum() - CATALOG_ROW_HEIGHT
        ):
            model.load_more()

    def _restore_selection(self, entry_id: str) -> bool:
        """Re-select entry_id after a refill; False when it is no longer listed."""
        row = self.catalog_model.row_of(entry_id)
        if row < 0:
            return False
        self.catalog_model.ensure_loaded(row)
        index = self.catalog_model.index(row, 0)
        if not index.isValid():
            return False
        self.catalog_list.setCurrentIndex(index)
        return True

    def _drop_stale_selection(self) -> None:
        """Forget a version id the list cannot show any more (never a ghost id)."""
        text = self.install_version_edit.text().strip()
        if self._backfilled_id and text == self._backfilled_id:
            self.install_version_edit.setText("")
        self._backfilled_id = ""

    def _on_catalog_selected(self, *_args) -> None:
        indexes = self.catalog_list.selectionModel().selectedIndexes()
        if not indexes:
            self._selected_entry_id = ""
            self.catalog_install.setEnabled(False)
            return
        entry = self.catalog_model.entry_at(indexes[0].row())
        if entry is None:
            return
        self._selected_entry_id = str(entry.id)
        self._backfilled_id = str(entry.id)
        self.install_version_edit.setText(entry.id)
        self.catalog_install.setEnabled(True)
        self.catalog_status.setText(f"已选择 {entry.id} · {entry.release_time[:10]}")

    def _install_catalog_selection(self) -> None:
        indexes = self.catalog_list.selectionModel().selectedIndexes()
        if not indexes:
            return
        entry = self.catalog_model.entry_at(indexes[0].row())
        if entry is None:
            return
        self.install_version_edit.setText(entry.id)
        self.install_requested.emit(entry.id)

    def _emit_install(self) -> None:
        version_id = self.install_version_edit.text().strip()
        if not version_id:
            QMessageBox.information(self, "缺少版本号", "请输入 Mojang 官方版本号，例如 1.20.1。")
            return
        self.install_requested.emit(version_id)

    def set_installing(self, running: bool, version: str = "") -> None:
        self._installing = bool(running)
        self.install_button.setEnabled(not running)
        self.install_button.setText("下载中…" if running else "开始下载")
        self.install_version_edit.setEnabled(not running)
        if running:
            self.install_progress.setRange(0, 0)
            self.install_progress.setValue(0)
            self.install_progress.setFormat("下载中…")
            self.install_progress.set_shimmer(True)
            self.install_status.setProperty("level", "running")
            self.install_status.setText(f"正在从 Mojang 官方源下载 {version} …")
        else:
            self.install_progress.set_shimmer(False)
            # Zero the bar explicitly: leaving the last 100% behind made a finished
            # download look like it was still running (C2).
            self.install_progress.setRange(0, 100)
            self.install_progress.setValue(0)
            self.install_progress.setFormat("%p%")
        # The tool buttons follow the download: repairing/validating a version that
        # is being written would race the installer (C2).
        self._sync_tools_enabled()
        _repolish(self.install_status)

    def set_install_progress(self, done: int, total: int, current: str) -> None:
        self.install_progress.set_shimmer(True)
        if total <= 0:
            self.install_progress.setRange(0, 0)
            self.install_progress.setFormat("下载中…")
        else:
            self.install_progress.setRange(0, total)
            value = min(done, total)
            # Progress events arrive from several download threads; never move
            # the bar backwards even if they are emitted slightly out of order.
            value = max(value, self.install_progress.value())
            value = min(value, total)
            self.install_progress.setValue(value)
            if total >= 1_000_000:
                # The C++ core reports aggregate bytes for libraries/assets and
                # the client JAR; show a readable MB/KB counter.
                label = f"{_progress_amount(value)} / {_progress_amount(total)}"
            else:
                # Small totals (including the final file count) are counts.
                label = f"{value} / {total}"
            self.install_progress.setFormat(label)
        if current:
            self.install_status.setText(f"正在下载：{current}")

    def set_install_status(self, text: str, level: str = "muted") -> None:
        self.install_status.setText(text)
        self.install_status.setProperty("level", level)
        _repolish(self.install_status)

    # -------------------------------------------------------------- data API
    def set_version(self, mc_dir: str, info: dict | None) -> None:
        if not info:
            # Keep the directory and drop the stale version path with it (C4).
            self.mc_dir = Path(mc_dir) if mc_dir else None
            self.info = None
            self.version_dir = None
            self.stack.setCurrentWidget(self.empty_page)
            self._set_tools_enabled(False)
            return
        self.mc_dir = Path(mc_dir)
        self.info = info
        version_id = str(info.get("id", "—"))
        self.version_dir = self.mc_dir / "versions" / version_id
        raw = info.get("raw") if isinstance(info.get("raw"), dict) else {}
        vtype = str(raw.get("type") or info.get("type") or "release")

        self.version_name.setText(version_id)
        self.version_meta.setText("Minecraft 版本 · " + TYPE_LABELS.get(vtype, vtype))
        detail_values = {
            "type": TYPE_LABELS.get(vtype, vtype),
            "main_class": str(raw.get("mainClass") or "—"),
            "path": str(self.version_dir),
        }
        for key, text in detail_values.items():
            self.detail_labels[key].setText(text)
            self.detail_labels[key].setToolTip(text)
        self.stack.setCurrentWidget(self.content_page)
        bar = self.tools_scroll.verticalScrollBar()
        if bar is not None:
            bar.setValue(0)
        self._set_tools_enabled(True)
        self.run_checks()

    # ----------------------------------------------------------------- checks
    def _raw_for(self, versions_dir: Path, version_id: str) -> dict:
        try:
            return _read_version_json(versions_dir, version_id)
        except (OSError, ValueError):
            return {}

    def _version_libraries(self, versions_dir: Path, version_id: str, raw: dict) -> list:
        """Libraries the version really needs: its own plus every inherited parent."""
        own = raw.get("libraries") if isinstance(raw.get("libraries"), list) else []
        if not raw:
            return own
        try:
            chain = _version_chain(versions_dir, version_id, raw)
        except (OSError, ValueError):
            return own
        if len(chain) == 1:
            return own
        return _merge_chain(chain).get("libraries") or own

    def _client_jar_check(self, versions_dir: Path, version_id: str, raw: dict) -> dict:
        """Client JAR check that follows inheritsFrom like the kernel does (B3)."""
        current = version_id
        seen: set[str] = set()
        for _ in range(INHERIT_MAX_DEPTH + 1):
            if not current or current in seen:
                break
            seen.add(current)
            jar = versions_dir / current / f"{current}.jar"
            if jar.is_file():
                owner_raw = raw if current == version_id else self._raw_for(versions_dir, current)
                downloads = (
                    owner_raw.get("downloads")
                    if isinstance(owner_raw.get("downloads"), dict)
                    else {}
                )
                client = (
                    downloads.get("client")
                    if isinstance(downloads.get("client"), dict)
                    else {}
                )
                # A zero-byte or truncated jar is present but not usable (B4).
                ok = _file_ok(
                    jar,
                    _int_or_zero(client.get("size")),
                    str(client.get("sha1") or ""),
                )
                detail = jar.name
                if current != version_id:
                    detail = f"{jar.name} · 回退父版本 {current}"
                return {"title": "客户端 JAR", "detail": detail, "state": "ok" if ok else "bad"}
            parent = raw if current == version_id else self._raw_for(versions_dir, current)
            current = str(parent.get("inheritsFrom") or "")
        return {"title": "客户端 JAR", "detail": f"{version_id}.jar", "state": "bad"}

    def _library_check(self, libraries: list) -> dict:
        """Library count that matches what lands in libraries/ (B2)."""
        files = _library_files(libraries)
        expected = len(files)
        if expected == 0:
            return {"title": "依赖库", "detail": "版本 JSON 未声明依赖库", "state": "warn"}
        present = 0
        broken = 0
        large_only = False
        for item in files:
            path = self.mc_dir / "libraries" / item["rel"]
            if _sha1_skipped(item["size"], item["sha1"]):
                large_only = True
            if _file_ok(path, item["size"], item["sha1"]):
                present += 1
            elif path.is_file():
                # Present but empty/truncated/hash-mismatched: not "already there".
                broken += 1
        detail = f"{present} / {expected} 已存在"
        if broken:
            detail += f" · {broken} 个损坏或截断"
        if large_only:
            detail += " · 超大文件仅比对大小"
        return {
            "title": "依赖库",
            "detail": detail,
            "state": "ok" if present == expected else "bad",
        }

    def _collect_checks(self) -> list[dict]:
        checks: list[dict] = []
        if not self.version_dir or not self.mc_dir or not self.info:
            return checks
        version_id = str(self.info.get("id", ""))
        versions_dir = self.mc_dir / "versions"
        manifest = self.version_dir / f"{version_id}.json"
        raw = self.info.get("raw") if isinstance(self.info.get("raw"), dict) else {}
        if not raw:
            raw = self._raw_for(versions_dir, version_id)
        libraries = self._version_libraries(versions_dir, version_id, raw)

        checks.append(
            {
                "title": "版本清单",
                "detail": manifest.name,
                "state": "ok" if manifest.is_file() else "bad",
            }
        )
        checks.append(self._client_jar_check(versions_dir, version_id, raw))
        checks.append(self._library_check(libraries))
        natives = self.version_dir / "natives"
        checks.append(
            {
                "title": "Natives 目录",
                "detail": natives.name,
                "state": "ok" if natives.is_dir() else "warn",
            }
        )
        return checks

    def run_checks(self) -> list[dict]:
        try:
            checks = self._collect_checks()
        except Exception as exc:  # noqa: BLE001 - reported to the user below
            self.log_requested.emit("error", f"校验本地文件时出错：{exc}")
            checks = [
                {
                    "title": "校验失败",
                    "detail": f"{type(exc).__name__}: {exc}",
                    "state": "bad",
                }
            ]
        while self.checks_layout.count():
            item = self.checks_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        symbols = {"ok": "✓", "bad": "✗", "warn": "!"}
        for check in checks:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(10)
            symbol = QLabel(symbols.get(check["state"], "?"))
            symbol.setObjectName("CheckState")
            symbol.setProperty("state", check["state"])
            line.addWidget(symbol)
            title = QLabel(check["title"])
            title.setMinimumWidth(90)
            line.addWidget(title)
            detail = QLabel(check["detail"])
            detail.setObjectName("Muted")
            detail.setWordWrap(True)
            detail.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            detail.setToolTip(check["detail"])
            line.addWidget(detail, 1)
            self.checks_layout.addWidget(row)
        return checks

    def validate(self) -> None:
        """Check the local files and always answer with something visible."""
        if not self.info:
            message = "请先在「浏览官方版本」列表中选择一个已安装版本，然后再校验文件。"
            self.log_requested.emit("warn", "校验文件被跳过：当前没有选中版本。")
            self._show_result("无法校验", message, "")
            return
        version_id = str(self.info.get("id") or "?")
        self.log_requested.emit("info", f"开始校验版本 {version_id} 的本地文件…")
        try:
            checks = self.run_checks()
        except Exception as exc:  # noqa: BLE001 - must never disappear silently
            detail = f"{type(exc).__name__}: {exc}"
            self.log_requested.emit("error", f"校验版本 {version_id} 失败：{detail}")
            self._show_result("校验失败", f"校验 {version_id} 时发生错误：", detail)
            return
        problems: list[str] = []
        for check in checks:
            state = str(check.get("state") or "warn")
            level = {"ok": "success", "warn": "warn", "bad": "error"}.get(state, "warn")
            mark = {"ok": "✓", "warn": "!", "bad": "✗"}.get(state, "?")
            line = f"{mark} {check['title']}：{check['detail']}"
            self.log_requested.emit(level, line)
            if state != "ok":
                problems.append(line)
        ok = not problems
        self.log_requested.emit(
            "success" if ok else "warn",
            "校验完成：文件完整" if ok else "校验完成：存在缺失或未确认的文件",
        )
        if ok:
            self._show_result(
                "文件完整",
                f"版本 {version_id} 校验完毕：{len(checks)} 项检查全部正常。",
                "",
            )
        else:
            self._show_result(
                "发现缺失或异常文件",
                f"版本 {version_id} 共 {len(checks)} 项检查，其中 {len(problems)} 项需要处理：",
                "\n".join(problems),
            )

    def _show_result(self, title: str, message: str, detail: str) -> None:
        """Show a validation result in the in-window dialog style."""
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(
            QMessageBox.Icon.Information if not detail else QMessageBox.Icon.Warning
        )
        box.setText(message)
        if detail:
            box.setDetailedText(detail)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        try:
            run_in_window(self, box, title)
        except Exception as exc:  # noqa: BLE001 - a dialog must never raise
            self.log_requested.emit("warn", f"无法显示校验结果对话框：{exc}")

    def open_version_dir(self) -> None:
        if not self.version_dir or not self.version_dir.is_dir():
            self.log_requested.emit("warn", "版本目录不存在，无法打开。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.version_dir)))
