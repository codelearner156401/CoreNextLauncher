"""模组中心: search Modrinth and install a build straight into ``mods/``.

Search is filtered server-side by Minecraft version and mod loader, so a 1.20.1
Fabric profile never offers a 1.21 NeoForge jar.  Downloads reuse the same
``modrinth.install_project`` path as the update checker.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...services import modrinth
from ...services.util import human_size
from ..tasks import start_task
from .common import card

LOADERS = (
    ("", "全部加载器"),
    ("fabric", "Fabric"),
    ("forge", "Forge"),
    ("neoforge", "NeoForge"),
    ("quilt", "Quilt"),
)

COMMON_VERSIONS = ("1.21.4", "1.21.1", "1.20.1", "1.19.2", "1.18.2", "1.16.5")

COLUMNS = ("模组", "作者", "下载量", "简介")


class ModrinthTab(QWidget):
    log_requested = Signal(str, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.game_dir = ""
        self._hits: list[modrinth.SearchHit] = []
        self._installing = False
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        frame, box = card(
            "模组中心",
            "搜索 Modrinth，按 Minecraft 版本与加载器过滤，一键下载到当前实例的 mods 目录。",
        )
        layout.addWidget(frame)

        query_row = QHBoxLayout()
        query_row.setSpacing(8)

        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("搜索模组名称，例如 sodium / lithium")
        self.query_edit.returnPressed.connect(self.search)
        query_row.addWidget(self.query_edit, 1)

        self.version_combo = QComboBox()
        self.version_combo.setEditable(True)
        for version in COMMON_VERSIONS:
            self.version_combo.addItem(version)
        if self.version_combo.lineEdit() is not None:
            self.version_combo.lineEdit().setPlaceholderText("游戏版本")
        self.version_combo.setFixedWidth(120)
        self.version_combo.setToolTip("按 Minecraft 版本过滤；可直接输入其他版本号")
        query_row.addWidget(self.version_combo)

        self.loader_combo = QComboBox()
        for key, label in LOADERS:
            self.loader_combo.addItem(label, key)
        self.loader_combo.setFixedWidth(130)
        query_row.addWidget(self.loader_combo)

        self.search_button = QPushButton("搜索")
        self.search_button.setObjectName("Primary")
        self.search_button.clicked.connect(self.search)
        query_row.addWidget(self.search_button)
        box.addLayout(query_row)

        self.status = QLabel("输入关键字后点击搜索，或直接搜索热门模组。")
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        box.addWidget(self.status)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("ModTable")
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.itemDoubleClicked.connect(lambda _item: self.open_page())
        box.addWidget(self.table, 1)

        self.progress = QProgressBar()
        self.progress.setObjectName("InstallProgress")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat("%p%")
        self.progress.hide()
        box.addWidget(self.progress)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.install_button = QPushButton("下载到 mods")
        self.install_button.setObjectName("Primary")
        self.install_button.clicked.connect(self.install_selected)
        actions.addWidget(self.install_button)

        self.page_button = QPushButton("打开项目页")
        self.page_button.setObjectName("Ghost")
        self.page_button.clicked.connect(self.open_page)
        actions.addWidget(self.page_button)
        actions.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("Hint")
        actions.addWidget(self.count_label)
        box.addLayout(actions)

        layout.addStretch(1)

    # --------------------------------------------------------------- state
    def set_game_dir(self, game_dir: str) -> None:
        self.game_dir = game_dir or ""

    def _mods_dir(self) -> Path | None:
        if not self.game_dir:
            return None
        return Path(self.game_dir) / "mods"

    def selected_hit(self) -> modrinth.SearchHit | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._hits):
            return self._hits[row]
        return None

    # -------------------------------------------------------------- search
    def search(self) -> None:
        if not self.game_dir:
            self.status.setText("请先选择游戏目录后再搜索。")
            return
        query = self.query_edit.text().strip()
        version = self.version_combo.currentText().strip()
        loader = str(self.loader_combo.currentData() or "")
        self.search_button.setEnabled(False)
        self.status.setText("正在搜索 Modrinth…")

        def work(progress, cancelled):
            return modrinth.search(query, version, loader, limit=30)

        start_task(
            self,
            work,
            on_done=self._on_results,
            on_failed=self._on_search_failed,
        )

    def _on_results(self, payload) -> None:
        self.search_button.setEnabled(True)
        hits, total = payload
        self._hits = hits
        self.table.setRowCount(0)
        for hit in hits:
            row = self.table.rowCount()
            self.table.insertRow(row)
            title = QTableWidgetItem(hit.title)
            title.setToolTip(hit.description)
            self.table.setItem(row, 0, title)
            self.table.setItem(row, 1, QTableWidgetItem(hit.author))
            downloads = QTableWidgetItem(f"{hit.downloads:,}")
            downloads.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.table.setItem(row, 2, downloads)
            self.table.setItem(row, 3, QTableWidgetItem(hit.description))
        if hits:
            self.table.selectRow(0)
            self.status.setText(f"找到 {total:,} 个结果，显示前 {len(hits)} 个。")
        else:
            self.status.setText("没有匹配的模组，试试更换版本或加载器。")
        self.count_label.setText(f"{len(hits)} / {total:,}")
        self.log_requested.emit("info", f"Modrinth 搜索完成：{len(hits)} 个结果")

    def _on_search_failed(self, message: str) -> None:
        self.search_button.setEnabled(True)
        self.status.setText(f"搜索失败：{message}")
        self.log_requested.emit("warn", f"Modrinth 搜索失败：{message}")

    # ------------------------------------------------------------ install
    def install_selected(self) -> None:
        if self._installing:
            return
        hit = self.selected_hit()
        if hit is None:
            QMessageBox.information(self, "未选择模组", "请先在列表中选择一个模组。")
            return
        mods_dir = self._mods_dir()
        if mods_dir is None:
            QMessageBox.warning(self, "未设置游戏目录", "请先选择 .minecraft 目录。")
            return
        version = self.version_combo.currentText().strip()
        loader = str(self.loader_combo.currentData() or "")
        if not version or not loader:
            QMessageBox.information(
                self,
                "需要指定版本与加载器",
                "Modrinth 需要明确的 Minecraft 版本和加载器才能挑选正确的构建。",
            )
            return

        try:
            mods_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "无法创建 mods 目录", str(exc))
            return

        self._installing = True
        self.install_button.setEnabled(False)
        self.progress.setValue(0)
        self.progress.show()
        self.status.setText(f"正在下载 {hit.title}…")
        self.log_requested.emit("info", f"开始下载 Modrinth 模组：{hit.title}")

        def work(progress, cancelled):
            return modrinth.install_project(
                hit.slug or hit.project_id,
                version,
                loader,
                mods_dir,
                progress=lambda done, total: progress("", done, total),
            )

        start_task(
            self,
            work,
            on_done=self._on_installed,
            on_failed=self._on_install_failed,
            on_progress=self._on_progress,
            busy=True,
        )

    def _on_progress(self, _message: str, done: int, total: int) -> None:
        if total > 0:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(done * 100 / total))
            self.progress.setFormat(f"{human_size(done)} / {human_size(total)}")
        else:
            self.progress.setRange(0, 0)

    def _on_installed(self, target: Path) -> None:
        self._installing = False
        self.install_button.setEnabled(True)
        self.progress.hide()
        self.progress.setRange(0, 100)
        self.status.setText(f"已下载到 {target}")
        self.log_requested.emit("success", f"模组已安装：{target}")
        QMessageBox.information(self, "下载完成", f"已保存到：\n{target}")

    def _on_install_failed(self, message: str) -> None:
        self._installing = False
        self.install_button.setEnabled(True)
        self.progress.hide()
        # 网络类错误给出可操作的提示，而不是只甩一行异常文本。
        network_hint = ""
        lowered = str(message).lower()
        if any(key in lowered for key in ("网络", "连接", "超时", "timeout", "ghproxy", "下载失败")):
            network_hint = (
                "已尝试直连与 ghproxy 加速站。请检查网络连接，或在设置中更换网络后重试；"
                "多次失败可稍后再试或使用代理。"
            )
        self.status.setText(f"下载失败：{message}")
        if network_hint:
            self.status.setToolTip(network_hint)
        self.log_requested.emit("error", f"模组下载失败：{message}")
        if network_hint:
            self.log_requested.emit("warn", network_hint)

    def open_page(self) -> None:
        hit = self.selected_hit()
        if hit is None:
            return
        QDesktopServices.openUrl(hit.url)
