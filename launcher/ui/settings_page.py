"""设置 page: game, JVM, account, appearance, automation, AI and dev options."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import anim, theme
from ..constants import APP_NAME, APP_VERSION
from ..dev_state import DeveloperState
from ..platform import capabilities as platform_caps
from ..services import ai_diag, java_scan, jvm
from ..services import sentinel as sentinel_service
from . import palette
from ._common import (
    _card,
    _field,
    _memory_text,
    _normalize_memory_pair,
    _repolish,
    total_physical_memory_mb,
)
from .dialog_page import run_in_window
from .tasks import start_task
from .widgets import ClickableLabel

try:  # launcher/config.py is owned elsewhere: degrade instead of failing to import.
    from .. import config as _config_module
except ImportError:  # pragma: no cover - config.py always ships
    _config_module = None

_NORMALIZE_DIRECTORY = (
    getattr(_config_module, "normalize_directory", None) if _config_module else None
)


def _normalize_directory(value: str) -> str:
    """Absolute directory from *value*, or "" when it cannot be one."""
    if _NORMALIZE_DIRECTORY is not None:
        try:
            return str(_NORMALIZE_DIRECTORY(value) or "")
        except (OSError, TypeError, ValueError):
            return ""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        candidate = Path(os.path.expanduser(text))
        return str(candidate.resolve()) if candidate.is_absolute() else ""
    except OSError:
        return ""


def _normalize_image_path(value: str) -> str:
    """expanduser + resolve, keeping the real absolute drive (D:/, E:/ …)."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return str(Path(text).expanduser().resolve())
    except OSError:
        return text


class SettingsPage(QWidget):
    theme_changed = Signal(str)
    settings_saved = Signal(dict)
    kernel_recheck = Signal()
    account_login_requested = Signal()
    account_logout_requested = Signal()
    developer_unlocked = Signal()
    developer_state_changed = Signal()
    appearance_changed = Signal()
    animation_speed_changed = Signal(float)
    skin_requested = Signal()
    multiplayer_requested = Signal()
    check_update_requested = Signal()
    java_install_requested = Signal(int)
    log_requested = Signal(str, str)

    def __init__(self, config, parent=None, capabilities=None) -> None:
        super().__init__(parent)
        self._config = config
        self.capabilities = capabilities or platform_caps.current()
        self._loading_settings = False
        self._offline_ack = False
        self._dev_unlocked = False
        self._version_clicks = 0
        self._background_path = ""
        self._splash_path = ""
        self._theme_profiles: dict = {}
        self._active_style = "liquid"
        self.animation_speed = 1.0
        self._primary_color = "#4f8cff"
        self._accent_color = "#7b5cff"
        self._memory_adjusted = False
        # Decoding a wallpaper costs far more than the blur/dim tick, so both the
        # decoded image and the cropped preview are cached by (path, mtime).
        self._image_cache: dict[tuple, QPixmap] = {}
        self._preview_cache: dict[tuple, QPixmap] = {}
        self._image_stats = {"decode": 0, "scale": 0}
        # v2.0.12: the version the sentinel status should describe (set by
        # MainWindow whenever the version list selection changes).
        self._current_version = ""
        self._warned_game_dir = ""
        self._build()
        self.apply_platform_capabilities(self.capabilities)
        self.apply_config(config)
        QTimer.singleShot(300, lambda: self.scan_java(silent=True))

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll = scroll
        outer.addWidget(scroll)

        inner = QWidget()
        inner.setObjectName("PageInner")
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(2, 8, 14, 10)
        layout.setSpacing(12)
        scroll.setWidget(inner)

        layout.addWidget(self._build_game_card())
        layout.addWidget(self._build_jvm_card())
        layout.addWidget(self._build_account_card())
        layout.addWidget(self._build_appearance_card())
        self.automation_card = self._build_automation_card()
        layout.addWidget(self.automation_card)
        self.ai_card = self._build_ai_card()
        layout.addWidget(self.ai_card)
        self.interlink_card = self._build_interlink_card()
        layout.addWidget(self.interlink_card)
        self.dev_card = self._build_developer_card()
        self.dev_card.hide()
        layout.addWidget(self.dev_card)
        layout.addWidget(self._build_kernel_card())
        layout.addWidget(self._build_about_card())

        save_row = QHBoxLayout()
        save_row.setSpacing(10)
        self.save_state = QLabel("")
        self.save_state.setObjectName("SaveState")
        save_row.addWidget(self.save_state)
        save_row.addStretch(1)
        self.save_button = QPushButton("保存设置")
        self.save_button.setObjectName("Primary")
        self.save_button.clicked.connect(lambda: self.settings_saved.emit(self.values()))
        save_row.addWidget(self.save_button)
        layout.addLayout(save_row)
        layout.addStretch(1)

        # A fixed footer keeps the version easter egg visible even while the
        # settings content is scrolled.
        footer = QHBoxLayout()
        footer.setContentsMargins(4, 2, 4, 2)
        footer.setSpacing(10)
        self.version_label = ClickableLabel(f"CoreNextLauncher v{APP_VERSION}")
        self.version_label.setObjectName("VersionLabel")
        self.version_label.setToolTip("连续点击 7 次解锁开发者选项")
        self.version_label.clicked.connect(self._on_version_clicked)
        version_column = QVBoxLayout()
        version_column.setContentsMargins(0, 0, 0, 0)
        version_column.setSpacing(2)
        version_column.addWidget(self.version_label)
        self.third_party_label = QLabel()
        self.third_party_label.setObjectName("Hint")
        self.third_party_label.setTextFormat(Qt.TextFormat.RichText)
        self.third_party_label.setText(
            '<a href="third-party">Powered by PySide6 (LGPLv3) &amp; EasyTier (Apache-2.0)</a>'
        )
        self.third_party_label.setOpenExternalLinks(False)
        self.third_party_label.linkActivated.connect(self._open_third_party_notices)
        version_column.addWidget(self.third_party_label)
        footer.addLayout(version_column)
        self.dev_hint = QLabel("")
        self.dev_hint.setObjectName("Hint")
        self.dev_hint.setVisible(False)
        footer.addWidget(self.dev_hint)
        footer.addStretch(1)
        outer.addLayout(footer)

    def _make_memory_combo(self) -> QComboBox:
        combo = QComboBox()
        combo.setEditable(True)
        combo.addItems(["自动", "2G", "4G", "6G", "8G", "12G", "16G"])
        combo.setCurrentText("自动")
        if combo.lineEdit() is not None:
            combo.lineEdit().setPlaceholderText("如 4G / 4096M")
        return combo

    def _build_game_card(self) -> QFrame:
        card, layout = _card("游戏与 Java", "指定 .minecraft 目录、Java 可执行文件与内存参数。")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(9)

        self.game_dir_edit = QLineEdit()
        self.game_dir_edit.setPlaceholderText("例如 文档\\CoreNextLauncher\\instances\\default")
        form.addRow(_field("游戏目录"), self._path_row(self.game_dir_edit, "浏览…", self._browse_game_dir))

        self.java_combo = QComboBox()
        self.java_combo.setEditable(True)
        self.java_combo.setMinimumWidth(300)
        java_name = "java.exe" if self.capabilities.is_windows else "java"
        self.java_combo.setToolTip(
            "可以填写 JDK 根目录、bin 目录或 Java 可执行文件；\n"
            f"当前平台的可执行文件名为 {java_name}，启动时会自动补全，兼容新版本 JDK。\n"
            "下拉列表来自本机自动扫描，选择后立即生效。"
        )
        if self.java_combo.lineEdit() is not None:
            self.java_combo.lineEdit().setPlaceholderText(f"JDK 根目录、bin 目录或 {java_name} 均可")
        java_row = QWidget()
        java_layout = QHBoxLayout(java_row)
        java_layout.setContentsMargins(0, 0, 0, 0)
        java_layout.setSpacing(8)
        java_layout.addWidget(self.java_combo, 1)
        self.java_scan_button = QPushButton("自动扫描")
        self.java_scan_button.setObjectName("Ghost")
        self.java_scan_button.setToolTip(
            "扫描注册表、安装目录、PATH 与 Minecraft 自带运行时"
            if self.capabilities.is_windows
            else "扫描 /usr/lib/jvm、SDKMAN、JavaVirtualMachines、PATH 与 Minecraft 自带运行时"
        )
        self.java_scan_button.clicked.connect(lambda: self.scan_java())
        java_layout.addWidget(self.java_scan_button)
        java_browse = QPushButton("浏览…")
        java_browse.clicked.connect(self._browse_java)
        java_layout.addWidget(java_browse)
        java_home = QPushButton("JDK 目录")
        java_home.setObjectName("Ghost")
        java_home.setToolTip("直接选择 JDK 根目录，启动时自动补全 Java 可执行文件")
        java_home.clicked.connect(self._browse_java_home)
        java_layout.addWidget(java_home)
        form.addRow(_field("Java 路径"), java_row)

        self.java_status = QLabel("正在扫描本机 Java…")
        self.java_status.setObjectName("Hint")
        self.java_status.setWordWrap(True)
        layout.addWidget(self.java_status)

        # One-click runtime: download Temurin from Adoptium into kernel/runtime.
        java_auto = QHBoxLayout()
        java_auto.setSpacing(8)
        java_auto.addWidget(_field("自动配置"))
        self.java_major_combo = QComboBox()
        for major in (8, 17, 21, 25):
            self.java_major_combo.addItem(f"Java {major}", major)
        self.java_major_combo.setCurrentIndex(self.java_major_combo.findData(21))
        self.java_major_combo.setFixedWidth(110)
        self.java_major_combo.setToolTip("选择要安装的 Temurin 主版本")
        java_auto.addWidget(self.java_major_combo)

        self.java_install_button = QPushButton("一键安装 Java")
        self.java_install_button.setObjectName("Primary")
        self.java_install_button.setToolTip(
            "从 Adoptium 下载 Temurin 运行时，解压到启动器的 runtime 目录并自动填入 Java 路径"
        )
        self.java_install_button.clicked.connect(
            lambda: self.java_install_requested.emit(
                int(self.java_major_combo.currentData() or 21)
            )
        )
        java_auto.addWidget(self.java_install_button)
        java_auto.addStretch(1)
        java_auto_hint = QLabel("从 Adoptium 下载并解压到 runtime，无需自备 JDK")
        java_auto_hint.setObjectName("Hint")
        java_auto.addWidget(java_auto_hint)
        layout.addLayout(java_auto)

        self.max_mem_combo = self._make_memory_combo()
        form.addRow(_field("最大内存 (Xmx)"), self.max_mem_combo)

        self.min_mem_combo = self._make_memory_combo()
        form.addRow(_field("最小内存 (Xms)"), self.min_mem_combo)

        self.player_edit = QLineEdit()
        self.player_edit.setPlaceholderText("离线模式下的玩家名")
        form.addRow(_field("玩家名"), self.player_edit)

        layout.addLayout(form)

        optimize_row = QHBoxLayout()
        optimize_row.setSpacing(10)
        self.mem_optimize = QPushButton("一键智能内存优化")
        self.mem_optimize.clicked.connect(self._optimize_memory)
        optimize_row.addWidget(self.mem_optimize)
        self.memory_hint = QLabel("根据物理内存自动推荐 Xmx / Xms，并预留系统占用")
        self.memory_hint.setObjectName("Hint")
        self.memory_hint.setWordWrap(True)
        optimize_row.addWidget(self.memory_hint, 1)
        layout.addLayout(optimize_row)
        return card

    def _build_jvm_card(self) -> QFrame:
        card, layout = _card(
            "JVM 参数 · 可视化",
            "内存与垃圾回收参数会随启动传给 C++ 内核；不确定时保持“自动（内核默认）”。",
        )
        preset_row = QHBoxLayout()
        preset_row.setSpacing(10)
        preset_row.addWidget(_field("预设"))
        self.jvm_preset_combo = QComboBox()
        for key in jvm.PRESET_ORDER:
            self.jvm_preset_combo.addItem(jvm.PRESET_LABELS[key], key)
        self.jvm_preset_combo.setMinimumWidth(240)
        self.jvm_preset_combo.currentIndexChanged.connect(self._on_jvm_preset_changed)
        preset_row.addWidget(self.jvm_preset_combo)
        self.jvm_recommend_button = QPushButton("按硬件推荐")
        self.jvm_recommend_button.setObjectName("Primary")
        self.jvm_recommend_button.clicked.connect(self._recommend_jvm)
        preset_row.addWidget(self.jvm_recommend_button)
        preset_row.addStretch(1)
        layout.addLayout(preset_row)

        flags = QHBoxLayout()
        flags.setSpacing(12)
        self.jvm_g1_check = QCheckBox("G1GC（通用）")
        self.jvm_zgc_check = QCheckBox("ZGC（低延迟，Java 17+）")
        self.jvm_pretouch_check = QCheckBox("预触碰堆内存")
        self.jvm_parallel_check = QCheckBox("并行引用处理")
        self.jvm_utf8_check = QCheckBox("强制 UTF-8")
        self.jvm_utf8_check.setChecked(True)
        for widget in (
            self.jvm_g1_check,
            self.jvm_zgc_check,
            self.jvm_pretouch_check,
            self.jvm_parallel_check,
            self.jvm_utf8_check,
        ):
            widget.toggled.connect(self._on_jvm_flag_toggled)
            flags.addWidget(widget)
        flags.addStretch(1)
        layout.addLayout(flags)

        args_row = QHBoxLayout()
        args_row.setSpacing(8)
        self.jvm_args_list = QListWidget()
        self.jvm_args_list.setObjectName("JvmArgsList")
        self.jvm_args_list.setMaximumHeight(120)
        args_row.addWidget(self.jvm_args_list, 1)

        side = QVBoxLayout()
        side.setSpacing(6)
        self.jvm_arg_edit = QLineEdit()
        self.jvm_arg_edit.setPlaceholderText("追加参数，例如 -XX:+UseCompactObjectHeaders")
        self.jvm_arg_edit.returnPressed.connect(self._add_jvm_arg)
        side.addWidget(self.jvm_arg_edit)
        arg_buttons = QHBoxLayout()
        arg_buttons.setSpacing(6)
        add_arg = QPushButton("添加参数")
        add_arg.setObjectName("Ghost")
        add_arg.clicked.connect(self._add_jvm_arg)
        arg_buttons.addWidget(add_arg)
        remove_arg = QPushButton("删除选中")
        remove_arg.setObjectName("Ghost")
        remove_arg.clicked.connect(self._remove_jvm_arg)
        arg_buttons.addWidget(remove_arg)
        arg_buttons.addStretch(1)
        side.addLayout(arg_buttons)
        args_row.addLayout(side)
        layout.addLayout(args_row)

        self.jvm_hint = QLabel("")
        self.jvm_hint.setObjectName("Hint")
        self.jvm_hint.setWordWrap(True)
        layout.addWidget(self.jvm_hint)

        self._jvm_loading = False
        self._custom_jvm_args: list[str] = []
        self._sync_jvm_display()
        return card

    # ------------------------------------------------------------- JVM editor
    def _effective_jvm_args(self) -> list[str]:
        return jvm.arguments_from_flags(
            g1=self.jvm_g1_check.isChecked(),
            zgc=self.jvm_zgc_check.isChecked(),
            pretouch=self.jvm_pretouch_check.isChecked(),
            parallel_ref=self.jvm_parallel_check.isChecked(),
            utf8=self.jvm_utf8_check.isChecked(),
            extra=self._custom_jvm_args,
        )

    def _sync_jvm_display(self) -> None:
        args = self._effective_jvm_args()
        self.jvm_args_list.clear()
        if args:
            for arg in args:
                self.jvm_args_list.addItem(arg)
            self.jvm_hint.setText(
                f"当前 {len(args)} 个参数，将追加到启动命令；留空表示使用内核默认（G1GC）。"
            )
        else:
            item = QListWidgetItem("（使用内核默认 JVM 参数）")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.jvm_args_list.addItem(item)
            self.jvm_hint.setText("留空表示使用内核默认（G1GC）。")

    def _on_jvm_preset_changed(self, _index: int = -1) -> None:
        if self._jvm_loading:
            return
        key = str(self.jvm_preset_combo.currentData() or "auto")
        if key == "custom":
            return
        self._jvm_loading = True
        try:
            self.jvm_g1_check.setChecked(key in {"g1", "performance"})
            self.jvm_zgc_check.setChecked(key == "zgc")
            self.jvm_pretouch_check.setChecked(key == "performance")
            self.jvm_parallel_check.setChecked(key in {"g1", "performance"})
            self.jvm_utf8_check.setChecked(key != "auto")
            self._custom_jvm_args = []
        finally:
            self._jvm_loading = False
        self._sync_jvm_display()

    def _on_jvm_flag_toggled(self, checked: bool) -> None:
        if self._jvm_loading:
            return
        sender = self.sender()
        self._jvm_loading = True
        try:
            if sender is self.jvm_g1_check and checked:
                self.jvm_zgc_check.setChecked(False)
            elif sender is self.jvm_zgc_check and checked:
                self.jvm_g1_check.setChecked(False)
                self.jvm_parallel_check.setChecked(False)
        finally:
            self._jvm_loading = False
        args = self._effective_jvm_args()
        detected = jvm.preset_for_args(args)
        self.jvm_preset_combo.blockSignals(True)
        index = self.jvm_preset_combo.findData(detected)
        if index < 0:
            index = self.jvm_preset_combo.findData("custom")
        self.jvm_preset_combo.setCurrentIndex(max(0, index))
        self.jvm_preset_combo.blockSignals(False)
        self._sync_jvm_display()

    def _add_jvm_arg(self) -> None:
        text = self.jvm_arg_edit.text().strip()
        cleaned = jvm.sanitize_args([text])
        if not cleaned:
            QMessageBox.information(self, "参数无效", "请输入一个有效的 JVM 参数（不含换行）。")
            return
        value = cleaned[0]
        if value in self._effective_jvm_args():
            QMessageBox.information(self, "参数已存在", f"{value} 已经在参数列表中。")
            return
        self._custom_jvm_args.append(value)
        self.jvm_arg_edit.clear()
        self.jvm_preset_combo.blockSignals(True)
        index = self.jvm_preset_combo.findData("custom")
        if index >= 0:
            self.jvm_preset_combo.setCurrentIndex(index)
        self.jvm_preset_combo.blockSignals(False)
        self._sync_jvm_display()

    def _remove_jvm_arg(self) -> None:
        item = self.jvm_args_list.currentItem()
        if item is None or not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return
        text = item.text()
        known = {
            "-XX:+UseG1GC",
            "-XX:MaxGCPauseMillis=200",
            "-XX:+UseZGC",
            "-XX:+AlwaysPreTouch",
            "-XX:+ParallelRefProcEnabled",
            "-Dfile.encoding=UTF-8",
        }
        self._jvm_loading = True
        try:
            if text == "-XX:+UseG1GC" or text == "-XX:MaxGCPauseMillis=200":
                self.jvm_g1_check.setChecked(False)
            elif text == "-XX:+UseZGC":
                self.jvm_zgc_check.setChecked(False)
            elif text == "-XX:+AlwaysPreTouch":
                self.jvm_pretouch_check.setChecked(False)
            elif text == "-XX:+ParallelRefProcEnabled":
                self.jvm_parallel_check.setChecked(False)
            elif text == "-Dfile.encoding=UTF-8":
                self.jvm_utf8_check.setChecked(False)
            elif text in self._custom_jvm_args:
                self._custom_jvm_args.remove(text)
            elif text not in known:
                self._custom_jvm_args = [
                    value for value in self._custom_jvm_args if value != text
                ]
        finally:
            self._jvm_loading = False
        self.jvm_preset_combo.blockSignals(True)
        index = self.jvm_preset_combo.findData("custom")
        if index >= 0:
            self.jvm_preset_combo.setCurrentIndex(index)
        self.jvm_preset_combo.blockSignals(False)
        self._sync_jvm_display()

    def _recommend_jvm(self) -> None:
        total = total_physical_memory_mb()
        advice = jvm.recommend_memory(total)
        self.max_mem_combo.setCurrentText(advice.max_text)
        self.min_mem_combo.setCurrentText(advice.min_text)
        self.memory_hint.setText(advice.reason)
        index = self.jvm_preset_combo.findData("auto")
        if index >= 0:
            self.jvm_preset_combo.setCurrentIndex(index)
        self._on_jvm_preset_changed()
        self.jvm_hint.setText(
            "已按物理内存推荐 Xmx/Xms；JVM 参数保持自动，由内核选择 G1GC。"
        )

    def _load_jvm_config(self, config) -> None:
        raw_args = jvm.sanitize_args(getattr(config, "jvm_args", []) or [])
        preset = str(getattr(config, "jvm_preset", "auto") or "auto")
        if preset not in jvm.PRESET_LABELS:
            preset = jvm.preset_for_args(raw_args)
        known = set(jvm.G1_ARGS) | set(jvm.ZGC_ARGS) | {
            "-XX:+AlwaysPreTouch",
            "-Dfile.encoding=UTF-8",
        }
        args = set(raw_args)
        self._jvm_loading = True
        try:
            self.jvm_g1_check.setChecked("-XX:+UseG1GC" in args)
            self.jvm_zgc_check.setChecked("-XX:+UseZGC" in args)
            self.jvm_pretouch_check.setChecked("-XX:+AlwaysPreTouch" in args)
            self.jvm_parallel_check.setChecked("-XX:+ParallelRefProcEnabled" in args)
            self.jvm_utf8_check.setChecked("-Dfile.encoding=UTF-8" in args)
            self._custom_jvm_args = [arg for arg in raw_args if arg not in known]
            index = self.jvm_preset_combo.findData(preset)
            if index < 0:
                index = self.jvm_preset_combo.findData(jvm.preset_for_args(raw_args))
            self.jvm_preset_combo.setCurrentIndex(max(0, index))
        finally:
            self._jvm_loading = False
        self._sync_jvm_display()

    # ------------------------------------------------------------- java scan
    def java_path(self) -> str:
        data = self.java_combo.currentData()
        if isinstance(data, str) and data:
            return data
        return self.java_combo.currentText().strip() or "java"

    def set_java_path(self, path: str) -> None:
        text = str(path or "").strip()
        self.java_combo.blockSignals(True)
        index = self.java_combo.findData(text) if text else -1
        if index >= 0:
            self.java_combo.setCurrentIndex(index)
        elif text:
            self.java_combo.insertItem(0, text, text)
            self.java_combo.setCurrentIndex(0)
        else:
            self.java_combo.setCurrentIndex(-1)
            self.java_combo.setEditText("")
        self.java_combo.blockSignals(False)

    def set_game_dir(self, path: str) -> None:
        """Update the game directory field (used by the instance page)."""
        self.game_dir_edit.setText(str(path or ""))

    def set_current_version(self, version_id: str) -> None:
        """Refresh the sentinel card for the currently selected version."""
        self._current_version = str(version_id or "")
        self._refresh_interlink_status()

    def refresh_sentinel_status(self) -> None:
        self._refresh_interlink_status()

    def scan_java(self, silent: bool = False) -> None:
        if getattr(self, "_java_scanning", False):
            return
        self._java_scanning = True
        self.java_scan_button.setEnabled(False)
        self.java_status.setText("正在扫描本机 Java…")
        game_dir = self.game_dir_edit.text().strip()
        configured = str(getattr(self._config, "java_path", "") or "")
        self._java_configured = configured

        def work(progress, cancelled):
            return java_scan.scan_java(
                game_dir or None,
                on_progress=lambda done, total, text: progress(text, done, total),
            )

        start_task(self, work, on_done=self._on_java_scanned, on_failed=self._on_java_scan_failed)

    def _on_java_scanned(self, installs: list[java_scan.JavaInstall]) -> None:
        self._java_scanning = False
        self.java_scan_button.setEnabled(True)
        configured = getattr(self, "_java_configured", "") or ""
        keep_custom = configured not in ("", "java") and Path(configured).exists()
        self.java_combo.blockSignals(True)
        self.java_combo.clear()
        for install in installs:
            self.java_combo.addItem(install.label, install.path)
            self.java_combo.setItemData(
                self.java_combo.count() - 1, install.path, Qt.ItemDataRole.ToolTipRole
            )
        self.java_combo.blockSignals(False)

        if keep_custom:
            self.set_java_path(configured)
        else:
            best = java_scan.best_install(installs)
            if best is not None:
                self.set_java_path(best.path)

        if not installs:
            self.java_status.setText(
                "没有检测到本机 Java。可点击上方「一键安装 Java」下载 Temurin 到 runtime 目录。"
            )
        else:
            best = java_scan.best_install(installs)
            suffix = ""
            if not keep_custom and best is not None:
                suffix = f"；已自动选择 {best.label}"
            self.java_status.setText(f"已检测到 {len(installs)} 个 Java{suffix}")

    def _on_java_scan_failed(self, message: str) -> None:
        self._java_scanning = False
        self.java_scan_button.setEnabled(True)
        self.java_status.setText(f"Java 扫描失败：{message}")

    def _build_account_card(self) -> QFrame:
        card, layout = _card(
            "正版账号",
            "默认启动方式：Microsoft 正版登录。离线模式仅可在“开发者选项”中开启。",
        )
        row = QHBoxLayout()
        row.setSpacing(10)
        self.account_state = QLabel("● 未登录")
        self.account_state.setObjectName("AccountState")
        row.addWidget(self.account_state)
        row.addStretch(1)
        self.account_login_button = QPushButton("登录 / 切换账号")
        self.account_login_button.setObjectName("Primary")
        self.account_login_button.clicked.connect(self.account_login_requested.emit)
        row.addWidget(self.account_login_button)
        self.account_logout_button = QPushButton("退出登录")
        self.account_logout_button.setObjectName("Ghost")
        self.account_logout_button.setEnabled(False)
        self.account_logout_button.clicked.connect(self.account_logout_requested.emit)
        row.addWidget(self.account_logout_button)
        layout.addLayout(row)

        self.account_detail = QLabel("登录后可联机、使用正版皮肤与正版服务器。")
        self.account_detail.setObjectName("Muted")
        self.account_detail.setWordWrap(True)
        layout.addWidget(self.account_detail)
        return card

    def set_account(self, account) -> None:
        if account is None:
            self.account_state.setText("● 未登录")
            self.account_state.setProperty("state", "bad")
            self.account_detail.setText("启动游戏前需要完成 Microsoft 正版登录。")
            self.account_login_button.setText("登录 / 切换账号")
            self.account_logout_button.setEnabled(False)
        else:
            self.account_state.setText(f"● 已登录：{account.name}")
            self.account_state.setProperty("state", "ok")
            self.account_detail.setText(f"UUID：{account.uuid} · Microsoft 正版登录")
            self.account_login_button.setText("切换账号")
            self.account_logout_button.setEnabled(True)
        _repolish(self.account_state)

    def _build_appearance_card(self) -> QFrame:
        card, layout = _card(
            "主题 · 界面风格",
            "三套界面独立保存配色、毛玻璃开关、模糊强度与启动图；切换立即生效。",
        )

        style_row = QHBoxLayout()
        style_row.setSpacing(12)
        style_row.addWidget(_field("界面风格"))
        self.style_combo = QComboBox()
        for key in theme.STYLE_ORDER:
            self.style_combo.addItem(theme.STYLE_LABELS[key], key)
        self.style_combo.setFixedWidth(160)
        self.style_combo.currentIndexChanged.connect(self._on_style_changed)
        style_row.addWidget(self.style_combo)
        style_row.addStretch(1)
        style_hint = QLabel("液态玻璃 / 毛玻璃 / HTML 界面，各自独立记忆设置")
        style_hint.setObjectName("Hint")
        style_row.addWidget(style_hint)
        layout.addLayout(style_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(10)
        color_row.addWidget(_field("配色"))
        self.color_preset = QComboBox()
        for key in theme.COLOR_PRESETS:
            self.color_preset.addItem(theme.PRESET_LABELS.get(key, key), key)
        self.color_preset.setFixedWidth(120)
        self.color_preset.currentIndexChanged.connect(self._on_preset_changed)
        color_row.addWidget(self.color_preset)
        self.primary_button = QPushButton("#4f8cff")
        self.primary_button.setObjectName("ColorSwatch")
        self.primary_button.setFixedWidth(110)
        self.primary_button.setToolTip("自定义主色调")
        self.primary_button.clicked.connect(self._pick_primary)
        color_row.addWidget(self.primary_button)
        self.accent_button = QPushButton("#7b5cff")
        self.accent_button.setObjectName("ColorSwatch")
        self.accent_button.setFixedWidth(110)
        self.accent_button.setToolTip("自定义辅助色")
        self.accent_button.clicked.connect(self._pick_accent)
        color_row.addWidget(self.accent_button)
        color_row.addStretch(1)
        layout.addLayout(color_row)

        # ------------------------------------------------ 主题调色盘 (HTML only)
        # The flat HTML style exposes a single-colour palette: the user picks
        # one main colour, everything else is derived (see ui/palette.py).
        self.palette_row = QWidget()
        palette_layout = QVBoxLayout(self.palette_row)
        palette_layout.setContentsMargins(0, 0, 0, 0)
        palette_layout.setSpacing(8)

        palette_title = QLabel("主题调色盘")
        palette_title.setObjectName("SectionTitle")
        palette_layout.addWidget(palette_title)
        palette_hint = QLabel(
            "HTML 界面专用：选一个主色调，辅助色与悬停/按下状态会自动推导，"
            "选择结果写入 config.json 的 theme_profiles.html.primary。"
        )
        palette_hint.setObjectName("Hint")
        palette_hint.setWordWrap(True)
        palette_layout.addWidget(palette_hint)

        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(6)
        swatch_row.addWidget(_field("预设"))
        self.palette_buttons: list[QPushButton] = []
        for _key, label, hex_value in palette.HTML_PRESETS:
            button = QPushButton()
            button.setObjectName("PaletteSwatch")
            button.setFixedSize(26, 26)
            button.setToolTip(f"{label} {hex_value}")
            button.setStyleSheet(
                f"QPushButton#PaletteSwatch {{ background: {hex_value}; "
                f"border: 1px solid {theme.colors('light')['border']}; "
                f"border-radius: 2px; }}"
            )
            button.clicked.connect(
                lambda _checked=False, value=hex_value: self._apply_palette(value)
            )
            self.palette_buttons.append(button)
            swatch_row.addWidget(button)

        self.palette_button = QPushButton(theme.HTML_DEFAULT_PRIMARY.upper())
        self.palette_button.setObjectName("ColorSwatch")
        self.palette_button.setFixedWidth(110)
        self.palette_button.setToolTip("打开颜色选择器，自定义 HTML 界面主色调")
        self.palette_button.clicked.connect(self._pick_palette_color)
        swatch_row.addSpacing(8)
        swatch_row.addWidget(self.palette_button)
        swatch_row.addStretch(1)
        palette_layout.addLayout(swatch_row)

        # Live preview of the derived palette: main / secondary / text colour.
        self.palette_preview = QWidget()
        self.palette_preview.setFixedHeight(34)
        self.palette_preview.setObjectName("PalettePreview")
        self._palette_preview_layout = QHBoxLayout(self.palette_preview)
        self._palette_preview_layout.setContentsMargins(0, 0, 0, 0)
        self._palette_preview_layout.setSpacing(2)
        self.palette_blocks: list[QLabel] = []
        for _index in range(4):
            block = QLabel()
            block.setFixedHeight(34)
            block.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._palette_preview_layout.addWidget(block, 1)
            self.palette_blocks.append(block)
        palette_layout.addWidget(self.palette_preview)

        self.palette_hex = QLabel("")
        self.palette_hex.setObjectName("Hint")
        palette_layout.addWidget(self.palette_hex)

        layout.addWidget(self.palette_row)

        glass_row = QHBoxLayout()
        glass_row.setSpacing(14)
        self.glass_check = QCheckBox("面板毛玻璃")
        self.glass_check.setChecked(True)
        self.glass_check.toggled.connect(self._on_glass_toggled)
        glass_row.addWidget(self.glass_check)
        self.system_blur_check = QCheckBox("全局背景模糊（系统级）")
        self.system_blur_check.setChecked(True)
        self.system_blur_check.toggled.connect(self._on_glass_toggled)
        glass_row.addWidget(self.system_blur_check)
        self.loading_check = QCheckBox("启用启动加载动画")
        self.loading_check.setChecked(True)
        self.loading_check.toggled.connect(self._on_loading_toggled)
        glass_row.addWidget(self.loading_check)
        glass_row.addStretch(1)
        layout.addLayout(glass_row)

        self.blur_slider, self.blur_value = self._slider_row(
            layout, "玻璃模糊", 0, 48, 26, "px"
        )
        self.dim_slider, self.dim_value = self._slider_row(
            layout, "背景遮罩", 0, 80, 42, "%"
        )
        self.blur_slider.valueChanged.connect(self._on_blur_changed)
        self.dim_slider.valueChanged.connect(self._on_dim_changed)

        background_row = QHBoxLayout()
        background_row.setSpacing(14)
        self.background_preview = QLabel()
        self.background_preview.setObjectName("BackgroundPreview")
        self.background_preview.setFixedSize(156, 88)
        self.background_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.background_preview.setToolTip("当前背景预览")
        background_row.addWidget(self.background_preview)

        background_text = QVBoxLayout()
        background_text.setSpacing(4)
        self.background_label = QLabel("内置氛围背景")
        self.background_label.setObjectName("SectionTitle")
        background_text.addWidget(self.background_label)
        self.background_meta = QLabel("JPG / PNG / WebP / GIF · 建议 1920×1080 以上")
        self.background_meta.setObjectName("Hint")
        self.background_meta.setWordWrap(True)
        background_text.addWidget(self.background_meta)
        background_buttons = QHBoxLayout()
        background_buttons.setSpacing(8)
        self.background_button = QPushButton("选择背景…")
        self.background_button.setObjectName("Primary")
        self.background_button.clicked.connect(self._browse_background)
        background_buttons.addWidget(self.background_button)
        self.background_clear = QPushButton("清除背景")
        self.background_clear.setObjectName("Ghost")
        self.background_clear.clicked.connect(self._clear_background)
        background_buttons.addWidget(self.background_clear)
        background_buttons.addStretch(1)
        background_text.addLayout(background_buttons)
        background_row.addLayout(background_text, 1)
        layout.addLayout(background_row)

        splash_row = QHBoxLayout()
        splash_row.setSpacing(14)
        self.splash_preview = QLabel()
        self.splash_preview.setObjectName("BackgroundPreview")
        self.splash_preview.setFixedSize(156, 88)
        self.splash_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.splash_preview.setToolTip("启动画面预览")
        splash_row.addWidget(self.splash_preview)
        splash_text = QVBoxLayout()
        splash_text.setSpacing(4)
        self.splash_label = QLabel("默认加载动画")
        self.splash_label.setObjectName("SectionTitle")
        splash_text.addWidget(self.splash_label)
        splash_meta = QLabel("启动时展示自定义图片；未设置时显示旋转 C 图标加载动画")
        splash_meta.setObjectName("Hint")
        splash_meta.setWordWrap(True)
        splash_text.addWidget(splash_meta)
        splash_buttons = QHBoxLayout()
        splash_buttons.setSpacing(8)
        self.splash_button = QPushButton("选择启动图…")
        self.splash_button.setObjectName("Primary")
        self.splash_button.clicked.connect(self._browse_splash)
        splash_buttons.addWidget(self.splash_button)
        self.splash_clear = QPushButton("恢复默认")
        self.splash_clear.setObjectName("Ghost")
        self.splash_clear.clicked.connect(self._clear_splash)
        splash_buttons.addWidget(self.splash_clear)
        splash_buttons.addStretch(1)
        splash_text.addLayout(splash_buttons)
        splash_row.addLayout(splash_text, 1)
        layout.addLayout(splash_row)

        skin_row = QHBoxLayout()
        skin_row.setSpacing(8)
        self.skin_button = QPushButton("皮肤预览")
        self.skin_button.setObjectName("Ghost")
        self.skin_button.setToolTip("打开皮肤管理页面，查看 2D 纸娃娃皮肤预览")
        self.skin_button.clicked.connect(self.skin_requested.emit)
        skin_row.addWidget(self.skin_button)
        skin_hint = QLabel("随时打开皮肤管理，切换 Steve / Alex 与本地皮肤")
        skin_hint.setObjectName("Hint")
        skin_row.addWidget(skin_hint)
        skin_row.addStretch(1)
        layout.addLayout(skin_row)

        note = QLabel(
            "无自定义背景时默认开启系统级背景模糊；上传背景图后可自行选择是否保留模糊。"
            "所有主题参数按风格独立保存，关闭程序后仍会保留。"
        )
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        self._sync_appearance_widgets()
        return card

    def _slider_row(
        self,
        layout: QVBoxLayout,
        title: str,
        low: int,
        high: int,
        value: int,
        suffix: str,
    ) -> tuple[QSlider, QLabel]:
        row = QHBoxLayout()
        row.setSpacing(12)
        label = _field(title)
        label.setFixedWidth(64)
        row.addWidget(label)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setValue(value)
        slider.setMinimumWidth(180)
        slider.setMaximumWidth(340)
        row.addWidget(slider, 1)
        value_label = QLabel(f"{value}{suffix}")
        value_label.setObjectName("SliderValue")
        value_label.setFixedWidth(56)
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(value_label)
        layout.addLayout(row)
        return slider, value_label

    # --------------------------------------------------------- theme model
    def _profile_defaults(self, style: str) -> dict:
        base = theme.STYLE_BASE.get(style, "dark")
        primary, accent = theme.COLOR_PRESETS[theme.DEFAULT_COLOR_KEY]
        color_key = theme.DEFAULT_COLOR_KEY
        if style == "frosted":
            primary, accent = "#2563eb", "#7c3aed"
        elif style == "html":
            # 2.0 Beta ships 蒂芙尼蓝 as the flat theme's default accent.
            primary, accent = theme.HTML_DEFAULT_PRIMARY, theme.HTML_DEFAULT_ACCENT
            color_key = "tiffany"
        return {
            "color": color_key,
            "primary": primary,
            "accent": accent,
            "base": base,
            "glass": style != "html",
            "system_blur": True,
            "blur": 26 if style == "liquid" else (34 if style == "frosted" else 0),
            "dim": 42 if style == "liquid" else (30 if style == "frosted" else 0),
            "background": "",
            "splash": "",
        }

    def _profile(self) -> dict:
        style = self._active_style
        profile = self._theme_profiles.get(style)
        if not isinstance(profile, dict):
            profile = self._profile_defaults(style)
            self._theme_profiles[style] = profile
        return profile

    def _save_profile(self) -> None:
        if not hasattr(self, "glass_check"):
            return
        style = self._active_style
        profile = self._profile()
        profile.update(
            {
                "color": str(self.color_preset.currentData() or "custom"),
                "primary": self._primary_color,
                "accent": self._accent_color,
                "base": theme.STYLE_BASE.get(style, "dark"),
                "glass": self.glass_check.isChecked(),
                "system_blur": self.system_blur_check.isChecked(),
                "blur": self.blur_slider.value(),
                "dim": self.dim_slider.value(),
                "background": self._background_path,
                "splash": self._splash_path,
            }
        )

    def _apply_profile(self) -> None:
        profile = self._profile()
        self._loading_settings = True
        try:
            index = self.style_combo.findData(self._active_style)
            self.style_combo.blockSignals(True)
            self.style_combo.setCurrentIndex(max(0, index))
            self.style_combo.blockSignals(False)
            self._primary_color = str(profile.get("primary") or "#4f8cff")
            self._accent_color = str(profile.get("accent") or "#7b5cff")
            self._set_color_button(self.primary_button, self._primary_color)
            self._set_color_button(self.accent_button, self._accent_color)
            color = str(profile.get("color") or "custom")
            ci = self.color_preset.findData(color)
            self.color_preset.blockSignals(True)
            if ci < 0:
                self.color_preset.addItem("自定义", "custom")
                ci = self.color_preset.findData("custom")
            self.color_preset.setCurrentIndex(max(0, ci))
            self.color_preset.blockSignals(False)
            self.glass_check.blockSignals(True)
            self.glass_check.setChecked(bool(profile.get("glass", True)))
            self.glass_check.blockSignals(False)
            self.system_blur_check.blockSignals(True)
            self.system_blur_check.setChecked(bool(profile.get("system_blur", True)))
            self.system_blur_check.blockSignals(False)
            self.blur_slider.blockSignals(True)
            self.blur_slider.setValue(int(profile.get("blur", 26) or 0))
            self.blur_slider.blockSignals(False)
            self.dim_slider.blockSignals(True)
            self.dim_slider.setValue(int(profile.get("dim", 42) or 0))
            self.dim_slider.blockSignals(False)
            self._background_path = _normalize_image_path(str(profile.get("background") or ""))
            self._splash_path = _normalize_image_path(str(profile.get("splash") or ""))
            self._update_background_preview()
            self._update_splash_preview()
            self._sync_appearance_widgets()
        finally:
            self._loading_settings = False

    def _set_color_button(self, button: QPushButton, color: str) -> None:
        value = QColor(color)
        text = "#ffffff" if value.lightness() < 150 else "#0f172a"
        button.setText(color.upper())
        button.setStyleSheet(
            f"QPushButton#ColorSwatch {{ background-color: {color}; color: {text}; "
            f"border: 1px solid rgba(255,255,255,0.25); border-radius: 8px; "
            f"padding: 6px 10px; font-weight: 600; }}"
        )

    def _on_style_changed(self, _index: int) -> None:
        if self._loading_settings:
            return
        style = str(self.style_combo.currentData() or "liquid")
        if style == self._active_style:
            return
        self._save_profile()
        self._active_style = style
        self._apply_profile()
        self.appearance_changed.emit()

    def _on_preset_changed(self, _index: int) -> None:
        if self._loading_settings:
            return
        key = str(self.color_preset.currentData() or "custom")
        if key == "custom":
            return
        base = theme.STYLE_BASE.get(self._active_style, "dark")
        self._primary_color, self._accent_color = theme.preset_colors(key, base)
        self._set_color_button(self.primary_button, self._primary_color)
        self._set_color_button(self.accent_button, self._accent_color)
        if self._is_html_style():
            self._refresh_palette_preview()
        self._save_profile()
        self.appearance_changed.emit()

    def _pick_color(self, which: str) -> None:
        current = self._primary_color if which == "primary" else self._accent_color
        color = QColorDialog.getColor(QColor(current), self, "选择颜色")
        if not color.isValid():
            return
        if which == "primary":
            self._primary_color = color.name()
            self._set_color_button(self.primary_button, self._primary_color)
        else:
            self._accent_color = color.name()
            self._set_color_button(self.accent_button, self._accent_color)
        self.color_preset.blockSignals(True)
        ci = self.color_preset.findData("custom")
        if ci < 0:
            self.color_preset.addItem("自定义", "custom")
            ci = self.color_preset.findData("custom")
        self.color_preset.setCurrentIndex(max(0, ci))
        self.color_preset.blockSignals(False)
        if self._is_html_style():
            self._refresh_palette_preview()
        self._save_profile()
        self.appearance_changed.emit()

    def _pick_primary(self) -> None:
        self._pick_color("primary")

    def _pick_accent(self) -> None:
        self._pick_color("accent")

    # ------------------------------------------------------- 主题调色盘 (HTML)
    def _is_html_style(self) -> bool:
        return self._active_style == "html"

    def _html_primary(self) -> str:
        return palette.normalize_hex(self._primary_color, theme.HTML_DEFAULT_PRIMARY)

    def _apply_palette(self, value: str, *, emit: bool = True) -> None:
        """Store *value* as the HTML main colour and refresh the preview."""
        self._primary_color = palette.normalize_hex(value, theme.HTML_DEFAULT_PRIMARY)
        # The flat style derives its secondary shade from the main colour, so
        # keep the stored accent in sync instead of leaving a stale value.
        self._accent_color = palette.palette_for(self._primary_color, "light")["accent"]
        self._mark_palette_custom()
        self._set_color_button(self.primary_button, self._primary_color)
        self._set_color_button(self.accent_button, self._accent_color)
        self._refresh_palette_preview()
        self._save_profile()
        if emit:
            self.appearance_changed.emit()

    def _mark_palette_custom(self) -> None:
        index = self.color_preset.findData("custom")
        if index < 0:
            self.color_preset.addItem("自定义", "custom")
            index = self.color_preset.findData("custom")
        self.color_preset.blockSignals(True)
        self.color_preset.setCurrentIndex(index)
        self.color_preset.blockSignals(False)

    def _pick_palette_color(self) -> None:
        """Open the colour picker: the main colour drives the whole flat theme."""
        chosen = QColorDialog.getColor(
            QColor(self._html_primary()), self, "选择主题主色调"
        )
        if not chosen.isValid():
            return
        self._apply_palette(chosen.name())

    def _refresh_palette_preview(self) -> None:
        if not hasattr(self, "palette_blocks"):
            return
        shades = palette.palette_for(self._html_primary(), "light")
        blocks = (
            (shades["primary"], shades["on_primary"], "主色"),
            (shades["primary_hover"], shades["on_primary"], "悬停"),
            (shades["accent"], shades["on_accent"], "辅助"),
            (shades["tint"], palette.readable_text(shades["tint"]), "选中"),
        )
        for block, (background, foreground, label) in zip(
            self.palette_blocks, blocks, strict=True
        ):
            block.setText(label)
            block.setStyleSheet(
                f"background: {background}; color: {foreground}; "
                f"border: none; border-radius: 2px; font-size: 12px;"
            )
        self.palette_button.setText(shades["primary"].upper())
        self._set_color_button(self.palette_button, shades["primary"])
        self.palette_hex.setText(
            f"已保存：{shades['primary']} · 辅助色 {shades['accent']} · "
            f"文字 {shades['on_primary']}"
        )

    def _sync_palette_visibility(self) -> None:
        """The 主题调色盘 belongs to the HTML style only."""
        if not hasattr(self, "palette_row"):
            return
        visible = self._is_html_style()
        self.palette_row.setVisible(visible)
        # The two-swatch "配色" row only drives the glass styles.
        for widget in ("primary_button", "accent_button"):
            button = getattr(self, widget, None)
            if button is not None:
                button.setVisible(not visible)
        if hasattr(self, "color_preset"):
            self.color_preset.setEnabled(not visible)
        if visible:
            self._refresh_palette_preview()

    def _on_loading_toggled(self, _checked: bool) -> None:
        if not self._loading_settings:
            self.appearance_changed.emit()

    def _sync_appearance_widgets(self) -> None:
        enabled = self.glass_check.isChecked() or self.system_blur_check.isChecked()
        self.blur_slider.setEnabled(enabled)
        self.dim_slider.setEnabled(enabled)
        self.blur_value.setText(f"{self.blur_slider.value()}px")
        self.dim_value.setText(f"{self.dim_slider.value()}%")
        self._sync_palette_visibility()

    def _on_glass_toggled(self, _checked: bool) -> None:
        self._sync_appearance_widgets()
        if not self._loading_settings:
            self._save_profile()
            self.appearance_changed.emit()

    def _on_blur_changed(self, value: int) -> None:
        self.blur_value.setText(f"{value}px")
        if not self._loading_settings:
            self._save_profile()
            self.appearance_changed.emit()

    def _on_dim_changed(self, value: int) -> None:
        self.dim_value.setText(f"{value}%")
        if not self._loading_settings:
            self._save_profile()
            self.appearance_changed.emit()

    def _browse_background(self) -> None:
        start = self._background_path or str(Path.home() / "Pictures")
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "选择启动器背景图片",
            start,
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*)",
        )
        if not chosen:
            return
        # Keep the real absolute path (D:/, E:/ ...); never let a path be
        # rebased against the C: working directory.
        path = _normalize_image_path(chosen)
        # Probe through the cache: the preview below then reuses this decode (U-03).
        probe = self._decode_image(path)
        if probe.isNull():
            QMessageBox.warning(
                self,
                "无法读取图片",
                "这个文件不是受支持的图片，或文件已经损坏。\n支持 JPG / PNG / WebP / BMP / GIF。",
            )
            return
        self._background_path = path
        self._update_background_preview()
        if not self.glass_check.isChecked() and not self.system_blur_check.isChecked():
            answer = QMessageBox.question(
                self,
                "启用毛玻璃模糊",
                "已设置自定义背景图。是否同时开启毛玻璃 / 系统背景模糊？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.glass_check.setChecked(True)
                self.system_blur_check.setChecked(True)
        self._save_profile()
        if not self._loading_settings:
            self.appearance_changed.emit()

    def _clear_background(self) -> None:
        if not self._background_path:
            return
        self._background_path = ""
        self._update_background_preview()
        self._save_profile()
        if not self._loading_settings:
            self.appearance_changed.emit()

    def _image_mtime(self, path: str) -> int:
        try:
            return int(os.stat(path).st_mtime_ns)
        except OSError:
            return 0

    def _decode_image(self, path: str) -> QPixmap:
        """Decode *path* once per (path, mtime); every preview reuses it."""
        if not path:
            return QPixmap()
        key = (path, self._image_mtime(path))
        cached = self._image_cache.get(key)
        if cached is not None:
            return cached
        pixmap = QPixmap(path)
        self._image_stats["decode"] += 1
        if len(self._image_cache) >= 8:
            self._image_cache.clear()
        self._image_cache[key] = pixmap
        return pixmap

    @staticmethod
    def _device_size(label: QLabel) -> tuple[QSize, float]:
        """Label size in device pixels plus the ratio that produced it."""
        size = label.size()
        ratio = float(label.devicePixelRatioF()) or 1.0
        return (
            QSize(
                max(1, int(round(size.width() * ratio))),
                max(1, int(round(size.height() * ratio))),
            ),
            ratio,
        )

    def _preview_pixmap(self, path: str, label: QLabel) -> QPixmap:
        """Centre-cropped preview rendered at the label's device pixel size.

        Scaling to logical pixels and letting Qt upscale the result made every
        preview soft on a 2x display (R-06), so the pixmap is built at
        size * devicePixelRatio and tagged with that ratio.
        """
        target, ratio = self._device_size(label)
        source = self._decode_image(path)
        if source.isNull():
            return QPixmap()
        key = (path, self._image_mtime(path), target.width(), target.height())
        cached = self._preview_cache.get(key)
        if cached is not None:
            return cached
        scaled = source.scaled(
            target,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - target.width()) // 2)
        y = max(0, (scaled.height() - target.height()) // 2)
        preview = scaled.copy(x, y, target.width(), target.height())
        preview.setDevicePixelRatio(ratio)
        self._image_stats["scale"] += 1
        if len(self._preview_cache) >= 8:
            self._preview_cache.clear()
        self._preview_cache[key] = preview
        return preview

    def _update_background_preview(self) -> None:
        path = self._background_path
        pixmap = self._decode_image(path) if path else QPixmap()
        preview = self._preview_pixmap(path, self.background_preview)
        if not pixmap.isNull() and not preview.isNull():
            self.background_preview.setPixmap(preview)
            self.background_label.setText(Path(path).name)
            self.background_label.setToolTip(path)
            self.background_meta.setText(
                f"{pixmap.width()}×{pixmap.height()} · 已应用，点击“选择背景…”可更换"
            )
            self.background_clear.setEnabled(True)
            return

        dark = theme.current_theme() != "light"
        target, ratio = self._device_size(self.background_preview)
        rect = self.background_preview.rect()
        thumb = QPixmap(target)
        thumb.fill(Qt.GlobalColor.transparent)
        thumb.setDevicePixelRatio(ratio)
        painter = QPainter(thumb)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(ratio, ratio)
        gradient = QLinearGradient(0, 0, rect.width(), rect.height())
        if dark:
            gradient.setColorAt(0.0, QColor("#12203c"))
            gradient.setColorAt(1.0, QColor("#2a1745"))
            text_colour = QColor(220, 232, 255, 170)
        else:
            gradient.setColorAt(0.0, QColor("#dce7ff"))
            gradient.setColorAt(1.0, QColor("#f3e8ff"))
            text_colour = QColor(51, 65, 85, 190)
        painter.fillRect(rect, gradient)
        painter.setPen(QPen(text_colour))
        font = painter.font()
        font.setPointSize(9)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "内置氛围背景")
        painter.end()
        self.background_preview.setPixmap(thumb)
        self.background_label.setText("内置氛围背景")
        self.background_label.setToolTip("")
        self.background_meta.setText("未选择图片 · 支持 JPG / PNG / WebP / GIF")
        self.background_clear.setEnabled(False)

    def _browse_splash(self) -> None:
        start = self._splash_path or str(Path.home() / "Pictures")
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "选择启动画面图片",
            start,
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*)",
        )
        if not chosen:
            return
        path = _normalize_image_path(chosen)
        if self._decode_image(path).isNull():
            QMessageBox.warning(self, "无法读取图片", "这个文件不是受支持的图片。")
            return
        self._splash_path = path
        self._update_splash_preview()
        self._save_profile()
        if not self._loading_settings:
            self.appearance_changed.emit()

    def _clear_splash(self) -> None:
        self._splash_path = ""
        self._update_splash_preview()
        self._save_profile()
        if not self._loading_settings:
            self.appearance_changed.emit()

    def _update_splash_preview(self) -> None:
        path = self._splash_path
        preview = self._preview_pixmap(path, self.splash_preview)
        if not preview.isNull():
            self.splash_preview.setPixmap(preview)
            self.splash_label.setText(Path(path).name)
            self.splash_clear.setEnabled(True)
            return
        target, ratio = self._device_size(self.splash_preview)
        rect = self.splash_preview.rect()
        thumb = QPixmap(target)
        thumb.fill(Qt.GlobalColor.transparent)
        thumb.setDevicePixelRatio(ratio)
        painter = QPainter(thumb)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(ratio, ratio)
        gradient = QLinearGradient(0, 0, rect.width(), rect.height())
        gradient.setColorAt(0.0, QColor(self._primary_color))
        gradient.setColorAt(1.0, QColor(self._accent_color))
        painter.fillRect(rect, gradient)
        painter.setPen(QColor("#ffffff"))
        font = painter.font()
        font.setPointSize(18)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "C")
        painter.end()
        self.splash_preview.setPixmap(thumb)
        self.splash_label.setText("默认加载动画")
        self.splash_clear.setEnabled(False)

    def refresh_appearance_theme(self) -> None:
        self._update_background_preview()
        self._update_splash_preview()
        self._sync_palette_visibility()
        if self._is_html_style():
            self._refresh_palette_preview()

    def apply_platform_capabilities(self, capabilities=None) -> None:
        """Hide/disable Windows-only controls on Linux/macOS with a clear hint.

        Nothing here touches Win32 APIs; it only renders the Python capability
        matrix (same feature names as C++ ``capabilities``).
        """
        caps = capabilities or getattr(self, "capabilities", None) or platform_caps.current()
        self.capabilities = caps
        freeze_ok = caps.supports("process_freeze")
        if hasattr(self, "freeze_box"):
            self.freeze_box.setVisible(freeze_ok)
            self.freeze_unavailable_label.setVisible(not freeze_ok)
            self.freeze_check.setEnabled(freeze_ok)
            self.freeze_targets_edit.setEnabled(freeze_ok)
            if not freeze_ok:
                message = caps.unsupported_reason("process_freeze") or platform_caps.UNSUPPORTED_TEXT
                self.freeze_unavailable_label.setText(message)
                self.freeze_check.setToolTip(message)
                self.freeze_targets_edit.setToolTip(message)

        sentinel_ok = caps.supports("sentinel_injection")
        if hasattr(self, "interlink_card"):
            for name in ("interlink_check", "interlink_install_button", "interlink_remove_button"):
                widget = getattr(self, name, None)
                if widget is not None:
                    widget.setEnabled(sentinel_ok)
            if not sentinel_ok:
                message = caps.unsupported_reason("sentinel_injection") or platform_caps.UNSUPPORTED_TEXT
                self.interlink_status.setText(message)
                self.interlink_card.setToolTip(message)

        # The AI key card previously claimed Windows DPAPI unconditionally.
        # Keep that truthful on platforms where dpapi is unavailable.
        ai_card = getattr(self, "ai_card", None)
        if ai_card is not None:
            if caps.supports("dpapi"):
                note = "密钥使用 Windows DPAPI 加密保存，不写入 launcher_config.json。"
            else:
                note = "当前平台暂不支持 Windows DPAPI；密钥仅保存在本地用户文件中（权限 600），不写入 launcher_config.json。"
            if hasattr(self, "ai_storage_note"):
                self.ai_storage_note.setText(note)
            ai_card.setToolTip("" if caps.supports("dpapi") else note)

    def _build_automation_card(self) -> QFrame:
        card, layout = _card(
            "自动化",
            "启动前静默备份存档；启动器更新已移到「关于」页面手动检查。",
        )
        backup_row = QHBoxLayout()
        backup_row.setSpacing(10)
        self.auto_backup_check = QCheckBox("每次启动前静默备份存档")
        self.auto_backup_check.setChecked(True)
        self.auto_backup_check.setToolTip("只备份存档，不打包 Mod；只有存档变化时才会重新压缩")
        backup_row.addWidget(self.auto_backup_check)
        backup_row.addWidget(_field("每个存档保留"))
        self.backup_keep_spin = QSpinBox()
        self.backup_keep_spin.setRange(1, 30)
        self.backup_keep_spin.setValue(5)
        self.backup_keep_spin.setSuffix(" 份")
        backup_row.addWidget(self.backup_keep_spin)
        backup_row.addStretch(1)
        layout.addLayout(backup_row)

        hint = QLabel(
            "更新检查已改到「关于」页面：请求项目更新服务器比对版本号，"
            "有新版本时展示更新日志并跳转到下载页。"
        )
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # v2.0.11: 游戏运行时冻结用户指定的高占用后台程序, 退出时解冻。
        self.freeze_box = QWidget()
        freeze_row = QHBoxLayout(self.freeze_box)
        freeze_row.setContentsMargins(0, 0, 0, 0)
        freeze_row.setSpacing(10)
        self.freeze_check = QCheckBox("游戏运行时冻结高占用后台程序")
        self.freeze_check.setChecked(False)
        self.freeze_check.setToolTip(
            "游戏启动时挂起列表中的进程，游戏退出后自动解冻；\n"
            "系统关键进程与启动器自身永远不会被冻结。"
        )
        freeze_row.addWidget(self.freeze_check)
        self.freeze_targets_edit = QLineEdit()
        self.freeze_targets_edit.setPlaceholderText(
            "进程名，逗号分隔，例如 chrome.exe, QQ.exe, WeChat.exe"
        )
        self.freeze_targets_edit.setToolTip(
            "填写进程名（可省略 .exe）；留空表示不冻结任何进程。"
        )
        freeze_row.addWidget(self.freeze_targets_edit, 1)
        layout.addWidget(self.freeze_box)
        self.freeze_unavailable_label = QLabel("进程冻结：当前平台暂不支持（仅 Windows）")
        self.freeze_unavailable_label.setObjectName("Hint")
        self.freeze_unavailable_label.setWordWrap(True)
        self.freeze_unavailable_label.hide()
        layout.addWidget(self.freeze_unavailable_label)
        return card

    def _build_ai_card(self) -> QFrame:
        card, layout = _card(
            "AI 诊断 · DeepSeek",
            "填入 DeepSeek API Key 后，可在「百宝箱 → 崩溃诊断」让 AI 结合完整日志分析。"
            "密钥不写入 launcher_config.json。",
        )
        row = QHBoxLayout()
        row.setSpacing(8)
        self.ai_key_edit = QLineEdit()
        self.ai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_key_edit.setPlaceholderText("sk-…")
        row.addWidget(self.ai_key_edit, 1)

        self.ai_model_combo = QComboBox()
        self.ai_model_combo.setEditable(True)
        self.ai_model_combo.addItems(["deepseek-chat", "deepseek-reasoner"])
        self.ai_model_combo.setMinimumWidth(170)
        row.addWidget(self.ai_model_combo)

        self.ai_save_button = QPushButton("保存密钥")
        self.ai_save_button.setObjectName("Primary")
        self.ai_save_button.clicked.connect(self.save_ai_key)
        row.addWidget(self.ai_save_button)

        self.ai_test_button = QPushButton("测试连接")
        self.ai_test_button.setObjectName("Ghost")
        self.ai_test_button.clicked.connect(self.test_ai_key)
        row.addWidget(self.ai_test_button)
        layout.addLayout(row)

        self.ai_status = QLabel("")
        self.ai_status.setObjectName("AuthStatus")
        self.ai_status.setWordWrap(True)
        layout.addWidget(self.ai_status)

        self.ai_storage_note = QLabel("密钥使用 Windows DPAPI 加密保存，不写入 launcher_config.json。")
        self.ai_storage_note.setObjectName("Hint")
        self.ai_storage_note.setWordWrap(True)
        layout.addWidget(self.ai_storage_note)

        note = QLabel(
            "调用时会把 latest.log、崩溃报告、Mod 列表与 Java/内存设置发送到 api.deepseek.com；"
            "日志里可能包含本机路径。"
        )
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        return card

    # ------------------------------------------------- 互联 Mod (CNL Sentinel)
    def _build_interlink_card(self) -> QFrame:
        card, layout = _card(
            "互联 Mod · CNL Sentinel",
            "内置 Fabric 守护 Mod：接收内核内存优化指令、上报单人极限模式死亡。",
        )
        row = QHBoxLayout()
        row.setSpacing(10)
        self.interlink_check = QCheckBox("启用互联 Mod（启动时按版本自动检测并部署）")
        self.interlink_check.setChecked(False)
        self.interlink_check.setToolTip(
            "仅对 Fabric 版本的 1.20.1 / 1.21.1 自动部署对应版本的护航 Mod；\n"
            "缺失 Fabric API 会自动补装，非 Fabric 或其它版本会跳过而不会强行注入。\n"
            "游戏异常退出后会把它改名为 .jar.disabled，下次不再自动注入。\n"
            "关闭后启动游戏会自动移除 CNL Sentinel；纯净/模组一键切换不会影响它。"
        )
        row.addWidget(self.interlink_check)
        row.addStretch(1)
        layout.addLayout(row)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.interlink_install_button = QPushButton("立即安装到游戏目录")
        self.interlink_install_button.setObjectName("Primary")
        self.interlink_install_button.clicked.connect(self._install_interlink)
        actions.addWidget(self.interlink_install_button)
        self.interlink_remove_button = QPushButton("从游戏目录移除")
        self.interlink_remove_button.setObjectName("Ghost")
        self.interlink_remove_button.clicked.connect(self._remove_interlink)
        actions.addWidget(self.interlink_remove_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.interlink_status = QLabel("")
        self.interlink_status.setObjectName("Hint")
        self.interlink_status.setWordWrap(True)
        layout.addWidget(self.interlink_status)

        note = QLabel(
            sentinel_service.describe_support()
            + "。Mod 的两套版本资源已内置于安装包，启动时按版本选择，不需要额外下载。"
        )
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        self._refresh_interlink_status()
        return card

    def _refresh_interlink_status(self) -> None:
        if not hasattr(self, "interlink_status"):
            return
        caps = getattr(self, "capabilities", None) or platform_caps.current()
        if not caps.supports("sentinel_injection"):
            self.interlink_status.setText(
                caps.unsupported_reason("sentinel_injection") or platform_caps.UNSUPPORTED_TEXT
            )
            return
        game_dir = self._game_directory()
        version_id = self._current_version or str(
            getattr(self._config, "last_version", "") or ""
        )
        parts: list[str] = []
        if game_dir:
            info = sentinel_service.status(game_dir, version_id)
            compat = info["compatibility"]
            if compat.supported:
                parts.append(
                    f"当前版本 {compat.version_id}：Fabric + Minecraft {compat.mc_version}，支持"
                )
            elif version_id:
                parts.append(compat.reason or "当前版本不受支持")
            else:
                parts.append("尚未选择 Minecraft 版本")
            api = info["fabric_api"]
            parts.append(
                f"Fabric API：{api.name if api else '缺失（启动时自动补装）'}"
            )
            active = info["active"]
            if active:
                parts.append("mods/ 已激活：" + "、".join(p.name for p in active))
            elif info["disabled"]:
                parts.append(
                    "mods/ 已禁用：" + "、".join(p.name for p in info["disabled"])
                )
            else:
                parts.append("mods/ 中未部署")
            if info["marker"]:
                reason = str(info["marker"].get("reason") or "上次异常退出")
                parts.append(f"自动禁用记录：{reason}（点“立即安装”可解除）")
        else:
            parts.append("请先设置游戏目录")
        self.interlink_status.setText("；".join(parts))

    def _install_interlink(self) -> None:
        caps = getattr(self, "capabilities", None) or platform_caps.current()
        if not caps.supports("sentinel_injection"):
            self.interlink_status.setText(
                caps.unsupported_reason("sentinel_injection") or platform_caps.UNSUPPORTED_TEXT
            )
            return
        game_dir = self._game_directory()
        version_id = self._current_version or str(
            getattr(self._config, "last_version", "") or ""
        )
        if not game_dir:
            self.interlink_status.setText("请先设置游戏目录，再安装互联 Mod。")
            return
        if not version_id:
            self.interlink_status.setText("请先在版本库选择一个本版本，再安装互联 Mod。")
            return
        # Explicit click: force clears a crash marker, but still refuses an
        # unsupported/non-Fabric version.  Fabric API is auto-fetched at launch.
        result = sentinel_service.ensure_sentinel(
            game_dir, version_id, force=True, require_fabric_api=False
        )
        if not result.installed:
            self.interlink_check.setChecked(False)
            self.interlink_status.setText(f"安装失败：{result.reason}")
            return
        self.interlink_check.setChecked(True)
        api_missing = sentinel_service.fabric_api_jar(game_dir) is None
        extra = "；首次启动会自动补装 Fabric API" if api_missing else ""
        self.interlink_status.setText(f"已安装到 {result.path}{extra}")
        try:
            self._config.interlink_mod = True
        except Exception:
            pass

    def _remove_interlink(self) -> None:
        caps = getattr(self, "capabilities", None) or platform_caps.current()
        if not caps.supports("sentinel_injection"):
            self.interlink_status.setText(
                caps.unsupported_reason("sentinel_injection") or platform_caps.UNSUPPORTED_TEXT
            )
            return
        game_dir = self._game_directory()
        if not game_dir:
            self.interlink_status.setText("请先设置游戏目录，再移除互联 Mod。")
            return
        removed = sentinel_service.remove_sentinel(game_dir)
        self.interlink_check.setChecked(False)
        self.interlink_status.setText(
            "已从游戏目录移除。" if removed else "游戏目录中没有互联 Mod。"
        )

    def save_ai_key(self) -> None:
        key = self.ai_key_edit.text().strip()
        try:
            ai_diag.save_api_key(key)
        except OSError as exc:
            self.ai_status.setProperty("level", "error")
            self.ai_status.setText(f"保存失败：{exc}")
            _repolish(self.ai_status)
            return
        if key:
            self.ai_status.setProperty("level", "success")
            self.ai_status.setText("● 密钥已加密保存，可以到「百宝箱 → 崩溃诊断」使用 AI 分析")
        else:
            self.ai_status.setProperty("level", "muted")
            self.ai_status.setText("已清除 DeepSeek API Key")
        _repolish(self.ai_status)

    def test_ai_key(self) -> None:
        key = self.ai_key_edit.text().strip() or ai_diag.load_api_key()
        if not key:
            self.ai_status.setProperty("level", "error")
            self.ai_status.setText("请先填写 API Key")
            _repolish(self.ai_status)
            return
        model = self.ai_model_combo.currentText().strip() or "deepseek-chat"
        self.ai_test_button.setEnabled(False)
        self.ai_status.setProperty("level", "running")
        self.ai_status.setText("正在连接 DeepSeek…")
        _repolish(self.ai_status)

        def work(progress, cancelled):
            return ai_diag.test_key(key, model)

        start_task(
            self,
            work,
            on_done=self._on_ai_test_done,
            on_failed=self._on_ai_test_failed,
        )

    def _on_ai_test_failed(self, message: str) -> None:
        self.ai_test_button.setEnabled(True)
        self.ai_status.setProperty("level", "error")
        self.ai_status.setText(f"● 连接失败：{message}")
        _repolish(self.ai_status)

    def _on_ai_test_done(self, reply: str) -> None:
        self.ai_test_button.setEnabled(True)
        self.ai_status.setProperty("level", "success")
        self.ai_status.setText(f"● 连接成功：{reply[:60]}")
        _repolish(self.ai_status)

    def _build_developer_card(self) -> QFrame:
        card, layout = _card()
        self.dev_toggle = QToolButton()
        self.dev_toggle.setObjectName("DevToggle")
        self.dev_toggle.setText("开发者选项")
        self.dev_toggle.setCheckable(True)
        self.dev_toggle.setChecked(False)
        self.dev_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.dev_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.dev_toggle.clicked.connect(self._toggle_developer)
        layout.addWidget(self.dev_toggle)

        self.dev_panel = QFrame()
        self.dev_panel.setObjectName("DevPanel")
        panel = QVBoxLayout(self.dev_panel)
        panel.setContentsMargins(12, 10, 12, 10)
        panel.setSpacing(8)
        speed_row = QHBoxLayout()
        speed_row.setSpacing(10)
        speed_row.addWidget(_field("动画速度"))
        self.animation_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.animation_speed_slider.setRange(20, 250)
        self.animation_speed_slider.setValue(100)
        self.animation_speed_slider.setMinimumWidth(200)
        self.animation_speed_slider.valueChanged.connect(self._on_animation_speed_changed)
        speed_row.addWidget(self.animation_speed_slider, 1)
        self.animation_speed_label = QLabel("1.0x")
        self.animation_speed_label.setObjectName("SliderValue")
        self.animation_speed_label.setFixedWidth(54)
        speed_row.addWidget(self.animation_speed_label)
        panel.addLayout(speed_row)
        speed_hint = QLabel("范围 0.2x–2.5x；过快可能导致界面卡顿，过慢会影响操作。")
        speed_hint.setObjectName("Hint")
        speed_hint.setWordWrap(True)
        panel.addWidget(speed_hint)

        self.cached_login_check = QCheckBox(
            "断网时允许使用 30 天本地登录缓存（默认关闭，仅本次运行有效）"
        )
        self.cached_login_check.setChecked(False)
        self.cached_login_check.setToolTip(
            "关闭时，正版服务器不可达将无法启动；开启后才允许读取本地加密凭证。"
        )
        panel.addWidget(self.cached_login_check)
        cached_hint = QLabel(
            "安全提示：缓存登录仅用于断网单人调试；联网后仍会优先校验正版。"
        )
        cached_hint.setObjectName("Hint")
        cached_hint.setWordWrap(True)
        panel.addWidget(cached_hint)

        self.offline_check = QCheckBox("启用离线模式（不进行正版登录）")
        self.offline_check.setChecked(False)
        self.offline_check.toggled.connect(self._on_offline_toggled)
        panel.addWidget(self.offline_check)
        warning = QLabel(
            "离线模式违反 Minecraft EULA，仅限本地测试与单机使用；启用前会再次弹出确认。"
            "开发者模式与离线模式仅在本次运行有效，关闭启动器后自动关闭。"
        )
        warning.setObjectName("Hint")
        warning.setWordWrap(True)
        panel.addWidget(warning)
        self.dev_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )
        card.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        self.dev_panel.hide()
        layout.addWidget(self.dev_panel)
        return card

    def _build_about_card(self) -> QFrame:
        card, layout = _card("关于")
        row = QHBoxLayout()
        row.setSpacing(10)
        name = QLabel(APP_NAME)
        name.setObjectName("SectionTitle")
        row.addWidget(name)

        version_badge = QLabel(f"v{APP_VERSION}")
        version_badge.setObjectName("Badge")
        row.addWidget(version_badge)
        row.addStretch(1)

        self.check_update_button = QPushButton("检查更新")
        self.check_update_button.setObjectName("Primary")
        self.check_update_button.setToolTip("请求更新服务器，比对当前版本号")
        self.check_update_button.clicked.connect(self.check_update_requested.emit)
        row.addWidget(self.check_update_button)
        layout.addLayout(row)

        description = QLabel(f"v{APP_VERSION} 正式版 · Microsoft 正版登录 · C++ 内核驱动")
        description.setObjectName("Muted")
        description.setWordWrap(True)
        layout.addWidget(description)

        self.update_status = QLabel("")
        self.update_status.setObjectName("Hint")
        self.update_status.setWordWrap(True)
        self.update_status.setVisible(False)
        layout.addWidget(self.update_status)

        legal = QLabel()
        legal.setObjectName("Hint")
        legal.setTextFormat(Qt.TextFormat.RichText)
        legal.setWordWrap(True)
        legal.setText(
            '本项目与 Mojang Studios / Microsoft 无关联，不分发游戏本体。'
            '<a href="disclaimer">免责声明</a> · '
            '<a href="third-party">第三方许可</a>'
        )
        legal.setOpenExternalLinks(False)
        legal.linkActivated.connect(self._open_legal_document)
        layout.addWidget(legal)
        return card

    def set_update_status(self, text: str, *, level: str = "hint") -> None:
        """Show the outcome of a manual update check under the About card."""
        if not hasattr(self, "update_status"):
            return
        self.update_status.setText(text)
        self.update_status.setProperty("level", level)
        self.update_status.setVisible(bool(text))
        _repolish(self.update_status)

    def _open_legal_document(self, link: str) -> None:
        root = Path(__file__).resolve().parents[2]
        name = "DISCLAIMER.md" if link == "disclaimer" else "THIRD_PARTY_NOTICES.md"
        target = root / name
        if not target.is_file():
            self.log_requested.emit("warn", f"未找到 {name}：{target}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _on_version_clicked(self) -> None:
        if self._dev_unlocked:
            return
        self._version_clicks += 1
        remaining = 7 - self._version_clicks
        self.dev_hint.setVisible(True)
        if remaining > 0:
            self.dev_hint.setText(f"再点 {remaining} 次进入开发者模式")
        else:
            self._unlock_developer()

    def _open_third_party_notices(self, _link: str = "") -> None:
        notice = Path(__file__).resolve().parents[2] / "THIRD_PARTY_NOTICES.md"
        if not notice.is_file():
            self.log_requested.emit("warn", f"未找到第三方许可说明文件：{notice}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(notice)))

    def _unlock_developer(self) -> None:
        self._dev_unlocked = True
        self.dev_hint.setVisible(True)
        self.dev_hint.setText("开发者模式已解锁（仅本次运行有效）")
        self._apply_developer_state(True)
        self.developer_unlocked.emit()
        self.developer_state_changed.emit()
        QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(self.dev_card))

    def _apply_developer_state(self, unlocked: bool) -> None:
        self._dev_unlocked = unlocked
        self.dev_card.setVisible(unlocked)
        if unlocked:
            self.dev_toggle.setChecked(True)
            self.dev_panel.setVisible(True)
            self.dev_toggle.setArrowType(Qt.ArrowType.DownArrow)
            self.dev_hint.setVisible(True)
            self.dev_hint.setText("开发者模式已解锁（仅本次运行有效）")
        else:
            self.dev_toggle.setChecked(False)
            self.dev_panel.hide()
            self.dev_toggle.setArrowType(Qt.ArrowType.RightArrow)
            self.dev_hint.hide()
            self.dev_hint.setText("")

    def cached_login_enabled(self) -> bool:
        """Session-only developer switch; default off on every launch."""
        if not self._dev_unlocked:
            return False
        return bool(getattr(self, "cached_login_check", None) and self.cached_login_check.isChecked())

    def developer_state(self) -> DeveloperState:
        """Current session-only developer/offline switches."""
        offline = self.offline_check.isChecked() and self._offline_ack
        return DeveloperState(
            developer_unlocked=bool(self._dev_unlocked),
            offline=bool(offline),
            offline_ack=bool(offline),
        ).normalized()

    def apply_developer_state(self, state: DeveloperState) -> None:
        """Apply a session state (normally the all-disabled state at startup)."""
        self._loading_settings = True
        try:
            active = bool(state.offline and state.offline_ack)
            self.offline_check.blockSignals(True)
            self.offline_check.setChecked(active)
            self.offline_check.blockSignals(False)
            self._offline_ack = active
            self._version_clicks = 0
            self._apply_developer_state(bool(state.developer_unlocked) or active)
        finally:
            self._loading_settings = False

    def _build_kernel_card(self) -> QFrame:
        card, layout = _card("C++ 内核", "图形界面通过 JSON 管道调用 build/mc_core.exe。")
        row = QHBoxLayout()
        row.setSpacing(10)
        self.kernel_state = QLabel("检测中…")
        self.kernel_state.setObjectName("KernelState")
        row.addWidget(self.kernel_state)
        row.addStretch(1)
        recheck = QPushButton("重新检测")
        recheck.setObjectName("Ghost")
        recheck.clicked.connect(self.kernel_recheck.emit)
        row.addWidget(recheck)
        layout.addLayout(row)

        self.kernel_path = QLabel("")
        self.kernel_path.setObjectName("Hint")
        self.kernel_path.setWordWrap(True)
        self.kernel_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.kernel_path)
        return card

    def _path_row(self, edit: QLineEdit, button_text: str, callback) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(edit, 1)
        button = QPushButton(button_text)
        button.clicked.connect(callback)
        row.addWidget(button)
        return container

    # ------------------------------------------------------------- behaviour
    def _browse_game_dir(self) -> None:
        start = self.game_dir_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "选择 .minecraft 目录", start)
        if chosen:
            self.game_dir_edit.setText(chosen)
            self.settings_saved.emit(self.values())

    def _browse_java(self) -> None:
        if self.capabilities.is_windows:
            start = self.java_combo.currentText().strip() or "C:/Program Files/Java"
            file_filter = "可执行文件 (*.exe);;所有文件 (*)"
        else:
            start = self.java_combo.currentText().strip() or str(Path.home())
            file_filter = "所有文件 (*)"
        chosen, _ = QFileDialog.getOpenFileName(
            self, "选择 Java 可执行文件", start, file_filter
        )
        if chosen:
            self.set_java_path(chosen)

    def _browse_java_home(self) -> None:
        start = self.java_combo.currentText().strip()
        if not start or not Path(start).is_dir():
            if self.capabilities.is_windows:
                start = "C:/Program Files/Java"
            elif self.capabilities.os_key == "macos" and Path("/Library/Java/JavaVirtualMachines").is_dir():
                start = "/Library/Java/JavaVirtualMachines"
            elif self.capabilities.os_key == "linux" and Path("/usr/lib/jvm").is_dir():
                start = "/usr/lib/jvm"
            else:
                start = str(Path.home())
        chosen = QFileDialog.getExistingDirectory(
            self, "选择 JDK 根目录（或 bin 目录）", start
        )
        if chosen:
            self.set_java_path(chosen)

    def _optimize_memory(self) -> None:
        advice = jvm.recommend_memory(total_physical_memory_mb())
        self.max_mem_combo.setCurrentText(advice.max_text)
        self.min_mem_combo.setCurrentText(advice.min_text)
        self.memory_hint.setText(advice.reason)

    def _on_animation_speed_changed(self, value: int) -> None:
        self.animation_speed = anim.set_speed(value / 100.0)
        self._update_animation_speed_label()
        if not self._loading_settings:
            self.animation_speed_changed.emit(self.animation_speed)

    def _update_animation_speed_label(self) -> None:
        if hasattr(self, "animation_speed_label"):
            self.animation_speed_label.setText(f"{self.animation_speed:.2f}x")

    def _toggle_developer(self, checked: bool) -> None:
        self.dev_panel.setVisible(checked)
        self.dev_toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        if checked:
            self.dev_panel.adjustSize()
            self.dev_card.adjustSize()
            QTimer.singleShot(0, self.dev_card.adjustSize)
            QTimer.singleShot(0, lambda: self.scroll.widget().adjustSize())

    def _on_offline_toggled(self, checked: bool) -> None:
        if self._loading_settings:
            return
        if not checked:
            self._offline_ack = False
            self.developer_state_changed.emit()
            return

        box = QMessageBox(self)
        box.setWindowTitle("高风险警告：启用离线模式")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("离线模式违反 Minecraft 最终用户许可协议（EULA）。")
        box.setInformativeText(
            "此选项仅可用于本地开发、测试，或你已合法购买并仅自己游玩的单人环境。\n\n"
            "启用后启动器不会验证正版账号，请勿用于联机服务器、分发或商业用途。\n"
            "由此产生的账号风险、法律风险与安全风险由你自行承担。\n\n"
            "该设置仅在本次运行有效，关闭启动器后会自动关闭。\n\n"
            "确定要启用离线模式吗？"
        )
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if run_in_window(self, box, "离线模式警告") != QMessageBox.StandardButton.Yes:
            self.offline_check.blockSignals(True)
            self.offline_check.setChecked(False)
            self.offline_check.blockSignals(False)
            self._offline_ack = False
        else:
            self._offline_ack = True
        self.developer_state_changed.emit()

    def set_theme_key(self, key: str) -> None:
        """Legacy API: map old dark/light keys onto the liquid style."""
        style = key if key in theme.STYLE_ORDER else "liquid"
        if style == self._active_style:
            return
        self._save_profile()
        self._active_style = style
        self._apply_profile()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(0))

    def flash_saved(self, text: str = "已保存 ✓") -> None:
        self.save_state.setText(text)
        QTimer.singleShot(2200, lambda: self.save_state.setText(""))

    # -------------------------------------------------------------- data API
    def values(self) -> dict:
        max_mem = _memory_text(self.max_mem_combo)
        min_mem = _memory_text(self.min_mem_combo)
        max_mem, min_mem, adjusted = _normalize_memory_pair(max_mem, min_mem)
        self._memory_adjusted = adjusted
        if adjusted:
            self.min_mem_combo.blockSignals(True)
            self.min_mem_combo.setCurrentText(max_mem)
            self.min_mem_combo.blockSignals(False)
        self._save_profile()
        active = self._profile()
        return {
            "game_dir": self._game_directory(),
            "java_path": self.java_path(),
            "max_mem": max_mem,
            "min_mem": min_mem,
            "player_name": self.player_edit.text().strip() or "Steve",
            "theme": str(active.get("base") or "dark"),
            "background_image": str(active.get("background") or ""),
            "glass_enabled": bool(active.get("glass", True)),
            "glass_blur": int(active.get("blur", 26) or 0),
            "background_dim": int(active.get("dim", 42) or 0),
            "ui_style": self._active_style,
            "theme_profiles": {k: dict(v) for k, v in self._theme_profiles.items()},
            "loading_animation": self.loading_check.isChecked(),
            "animation_speed": float(
                getattr(self, "animation_speed", 1.0)
            ),
            "auto_backup": self.auto_backup_check.isChecked(),
            "backup_keep": self.backup_keep_spin.value(),
            "freeze_background": self.freeze_check.isChecked(),
            "freeze_targets": self.freeze_targets_edit.text().strip(),
            "interlink_mod": self.interlink_check.isChecked(),
            "ai_model": self.ai_model_combo.currentText().strip() or "deepseek-chat",
            "jvm_preset": self.jvm_preset_combo.currentData() or "auto",
            "jvm_args": self._effective_jvm_args(),
        }

    def _game_directory(self) -> str:
        """Absolute game dir; an unusable path is warned about, never dropped."""
        raw = self.game_dir_edit.text().strip()
        if not raw:
            return ""
        normalized = _normalize_directory(raw)
        if normalized:
            return normalized
        if raw != self._warned_game_dir:
            self._warned_game_dir = raw
            self.flash_saved("游戏目录需要绝对路径，已保留原值")
            self.game_dir_edit.setToolTip(
                f"无法解析为绝对路径：{raw}\n请填写例如 D:/Minecraft 或 C:/Users/<你>/AppData/Roaming/.minecraft"
            )
            self.game_dir_edit.setText(raw)
        return raw

    def memory_adjusted(self) -> bool:
        return self._memory_adjusted

    def apply_config(self, config) -> None:
        self._loading_settings = True
        try:
            self.game_dir_edit.setText(config.game_dir)
            self.set_java_path(config.java_path)
            self._set_memory(self.max_mem_combo, config.max_mem)
            self._set_memory(self.min_mem_combo, getattr(config, "min_mem", "auto"))
            self.player_edit.setText(config.player_name)
            profiles = getattr(config, "theme_profiles", {})
            self._theme_profiles = {
                key: dict(value) for key, value in profiles.items() if isinstance(value, dict)
            } if isinstance(profiles, dict) else {}
            style = str(getattr(config, "ui_style", "liquid") or "liquid")
            if style not in theme.STYLE_ORDER:
                style = "liquid"
            self._active_style = style
            self._apply_profile()
            self.loading_check.blockSignals(True)
            self.loading_check.setChecked(bool(getattr(config, "loading_animation", True)))
            self.loading_check.blockSignals(False)
            self.animation_speed = anim.clamp(getattr(config, "animation_speed", 1.0))
            if hasattr(self, "animation_speed_slider"):
                self.animation_speed_slider.blockSignals(True)
                self.animation_speed_slider.setValue(int(round(self.animation_speed * 100)))
                self.animation_speed_slider.blockSignals(False)
                self._update_animation_speed_label()
            self.auto_backup_check.setChecked(bool(getattr(config, "auto_backup", True)))
            self.backup_keep_spin.setValue(int(getattr(config, "backup_keep", 5) or 5))
            self.freeze_check.setChecked(
                bool(getattr(config, "freeze_background", False))
            )
            self.freeze_targets_edit.setText(
                str(getattr(config, "freeze_targets", "") or "")
            )
            self.interlink_check.setChecked(
                bool(getattr(config, "interlink_mod", False))
            )
            self._refresh_interlink_status()
            model = str(getattr(config, "ai_model", "deepseek-chat") or "deepseek-chat")
            index = self.ai_model_combo.findText(model)
            if index < 0:
                self.ai_model_combo.addItem(model)
                index = self.ai_model_combo.findText(model)
            self.ai_model_combo.setCurrentIndex(max(0, index))
            key = ai_diag.load_api_key()
            self.ai_key_edit.setText(key)
            self.ai_status.setProperty("level", "success" if key else "muted")
            self.ai_status.setText(
                "● 密钥已配置，可在百宝箱中使用 AI 诊断"
                if key
                else "尚未配置 DeepSeek API Key（可留空，不影响其他功能）"
            )
            _repolish(self.ai_status)
            self._load_jvm_config(config)

        finally:
            self._loading_settings = False

    @staticmethod
    def _set_memory(combo: QComboBox, value: str) -> None:
        combo.blockSignals(True)
        combo.setCurrentText("自动" if not value or value == "auto" else str(value))
        combo.blockSignals(False)

    def set_kernel(self, ok: bool, path: str, size: int) -> None:
        self.kernel_state.setText("● 已就绪" if ok else "● 未找到")
        self.kernel_state.setProperty("state", "ok" if ok else "bad")
        _repolish(self.kernel_state)
        if ok:
            self.kernel_path.setText(f"{path}\n{size / (1024 * 1024):.1f} MB · 支持 scan / launch / install")
        else:
            self.kernel_path.setText(f"{path}\n请先编译 mc_core.exe，然后点击“重新检测”。")
