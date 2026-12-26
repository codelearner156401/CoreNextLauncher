"""Main window: version sidebar, tabbed pages and the launch bar."""

from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QEventLoop, QRect, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME, APP_VERSION, anim, dev_state
from .account import clear_account, load_account, save_account
from .config import AppConfig, save_config
from .constants import DEFAULT_MS_CLIENT_ID, UPDATE_FEED_URL
from .core_client import CoreClient
from .java import normalize_java_path
from .paths import ensure_workspace, logs_dir, workspace_root, workspace_writable
from .platform import capabilities as platform_caps
from .services import (
    account_refresh,
    isolation,
    java_install,
    java_resolve,
    mod_preflight,
    process_guard,
    time_machine,
    update_feed,
)
from .services import backup as backup_service
from .services import crash as crash_service
from .services import mods as mods_service
from .services import sentinel as sentinel_service
from .theme import apply_acrylic, apply_theme, apply_window_effects
from .ui.account_dialog import AccountDialog
from .ui.crash_dialog import CrashDialog
from .ui.dialog_page import DialogPage, run_in_window
from .ui.glass import BackgroundWidget, GlassFrame
from .ui.instance_page import InstancePage
from .ui.inwindow import install as install_inwindow_hooks
from .ui.inwindow import (
    install_color_hooks,
    install_file_hooks,
    install_input_hooks,
    run_message_box,
)
from .ui.inwindow import set_host as set_inwindow_host
from .ui.loading_overlay import LoadingOverlay
from .ui.mod_detail_page import ModDetailPage
from .ui.multiplayer_page import MultiplayerPage
from .ui.pages import InstallPage, LogPage, SettingsPage
from .ui.skin_page import SkinPage
from .ui.start_page import StartPage
from .ui.tasks import cancel_tasks, register_busy_hook, start_task
from .ui.toolbox import ModpackImportDialog, ToolboxPage
from .ui.update_dialog import UpdateDialog
from .ui.version_browser import VersionBrowserPage
from .ui.widgets import (
    TYPE_LABELS,
    AnimatedLaunchButton,
    AnimatedTabView,
    VersionList,
    natural_key,
)
from .workers import InstallWorker, LaunchWorker, ScanWorker


class DragHeader(QFrame):
    """Frameless title area: drag to move, double-click to maximise."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._drag = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
            self._drag = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            window = self.window()
            if window.isMaximized():
                window.showNormal()
            else:
                window.showMaximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def theme_colors_bg(base: str) -> str:
    from . import theme as _theme

    return _theme.colors(base)["bg"]


class MainWindow(QMainWindow):
    def __init__(self, client: CoreClient, config: AppConfig) -> None:
        super().__init__()
        self.client = client
        self.config = config
        self.capabilities = platform_caps.current()
        set_inwindow_host(self)
        install_inwindow_hooks()
        install_input_hooks()
        install_file_hooks()
        install_color_hooks()
        anim.set_speed(getattr(config, "animation_speed", 1.0))
        anim.set_loading_enabled(getattr(config, "loading_animation", True))
        self.workspace = ensure_workspace()
        # Developer mode and offline login are session-only: wipe them before
        # any UI exists, so a stale state file or a killed process cannot
        # re-enable them on the next start.
        self.dev_state = dev_state.reset_session_state()
        self.account = load_account()
        self._scan_worker: ScanWorker | None = None
        self._launch_worker: LaunchWorker | None = None
        self._install_worker: InstallWorker | None = None
        self._scan_game_dir: str = ""
        self._scan_pending = False
        # Game directory used by the launch that is running / last ran. Version
        # isolation writes crash reports and logs under versions/<id>/, so the
        # crash analysis must read this instead of the settings value.
        self._launch_game_dir: Path | None = None
        self._account_refresh_pending = False
        self._account_decision = None
        self._pending_launch = None
        self._launch_reported = False
        self._install_reported = False
        self._last_install_percent = -1
        self._install_completed_version = ""
        self._last_background_path = ""
        self._launch_started_at = 0.0
        self._preparing = False
        self._pending_select = ""
        self._appearance_save_timer = QTimer(self)
        self._appearance_save_timer.setSingleShot(True)
        self._appearance_save_timer.setInterval(450)
        self._appearance_save_timer.timeout.connect(lambda: self._save_config(silent=True))
        # v2.0.11 模块四：5 分钟滚动存档时光机（游戏运行期间每 300 秒静默快照）。
        self._time_machine_timer = QTimer(self)
        self._time_machine_timer.setInterval(int(time_machine.INTERVAL_SECONDS * 1000))
        self._time_machine_timer.timeout.connect(self._time_machine_tick)
        self._time_machine_busy = False
        self._stop_requested = False
        self._rollback_asked = False
        self._rollback_flow_active = False
        self._frozen_pids = []
        # v2.0.12: per-session guesses that already failed, so a broken network
        # cannot make launch retry Fabric API forever.
        self._fabric_api_failed: set[str] = set()
        self._last_launch_version = ""
        self._game_exit_code: int | None = None

        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(f"{APP_NAME} · Minecraft")
        self.resize(1240, 820)
        self.setMinimumSize(1000, 680)
        self.setAcceptDrops(True)

        self.backdrop = BackgroundWidget()
        root = self.backdrop
        self.setCentralWidget(root)
        self._size_grip = QSizeGrip(self)
        self._size_grip.setFixedSize(18, 18)
        self._size_grip.show()
        self._place_size_grip()

        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 16, 22, 18)
        outer.setSpacing(14)
        outer.addWidget(self._build_header())

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addWidget(self._build_sidebar(), 0)

        right = QVBoxLayout()
        right.setSpacing(14)
        self.tabs = AnimatedTabView()
        self.start_page = StartPage()
        self.settings_page = SettingsPage(config, capabilities=self.capabilities)
        self.settings_page.apply_developer_state(self.dev_state)
        self.instance_page = InstancePage()
        self.instance_page.set_active_dir(config.game_dir)
        self.install_page = InstallPage()
        self.toolbox_page = ToolboxPage(self, config.game_dir)
        self.multiplayer_page = MultiplayerPage()
        self.multiplayer_page.set_game_dir(config.game_dir)
        self.log_page = LogPage()
        self.tabs.addTab(self.start_page, "启动")
        self.tabs.addTab(self.instance_page, "实例")
        self.tabs.addTab(self.install_page, "下载 / 安装")
        self.tabs.addTab(self.toolbox_page, "百宝箱")
        if self.capabilities.supports("easytier"):
            self.tabs.addTab(self.multiplayer_page, "联机")
        self.tabs.addTab(self.log_page, "日志")
        self.tabs.addTab(self.settings_page, "设置")
        self.tabs.setCurrentIndex(0)
        right.addWidget(self.tabs, 1)
        body.addLayout(right, 1)
        outer.addLayout(body, 1)
        outer.addWidget(self._build_launch_bar())

        self._connect_signals()
        self._install_shortcuts()
        self.backdrop.image_error.connect(
            lambda message: self.log_page.log("warn", message)
        )
        self._apply_appearance()
        self.loading_overlay = LoadingOverlay(self)
        self.loading_overlay.setGeometry(self.rect())
        # v2.0.11 并发幽灵 Bug: 注册全局下载 busy 锁，下载任务期间禁用
        # Tab 切换与下载按钮，任务结束恢复。
        register_busy_hook(self._set_task_busy)
        self._task_busy_saved: dict[int, tuple[int, bool]] = {}
        _values = self.settings_page.values()
        self.start_page.set_environment(
            str(_values.get("java_path", "") or ""),
            f"{_values.get('max_mem', '自动')} / {_values.get('min_mem', '自动')}",
        )
        self.start_page.set_mods_state(False, 0, available=False)
        if self.settings_page.memory_adjusted():
            corrected_min = self.settings_page.values().get("min_mem", "")
            self.log_page.log(
                "warn",
                f"内存参数已修正：Xms 不能大于 Xmx，已将最小内存调整为 {corrected_min}。",
            )
        self._last_background_path = str(
            self.settings_page.values().get("background_image", "")
        )
        self._refresh_account_ui()
        self._refresh_kernel(log=True)
        self.log_page.log("info", "CoreNextLauncher UI 已启动")
        self.log_page.log("muted", f"版本 {APP_VERSION} · PySide6 + 液态/毛玻璃/HTML 三套界面")
        self.log_page.log("muted", f"工作区：{workspace_root()}")
        self.log_page.log(
            "muted", "开发者模式与离线登录已在本次启动时重置为关闭（仅本次运行可临时开启）"
        )
        if not workspace_writable():
            self.log_page.log("warn", "工作区不可写，配置、实例与下载可能无法保存。")
            QMessageBox.warning(
                self,
                "工作区不可写",
                "CoreNextLauncher 工作区没有写入权限。\n"
                "请把程序放到可写目录，或检查文件夹安全权限；否则配置、实例和下载会失败。",
            )
        QTimer.singleShot(150, self.refresh_versions)

    # ------------------------------------------------------------------ UI
    def _build_header(self) -> QFrame:
        header = DragHeader()
        header.setObjectName("Header")
        row = QHBoxLayout(header)
        row.setContentsMargins(2, 0, 2, 0)
        row.setSpacing(12)

        logo = QLabel("C")
        logo.setObjectName("Logo")
        logo.setFixedSize(42, 42)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(logo)

        text = QVBoxLayout()
        text.setSpacing(0)
        title = QLabel(APP_NAME)
        title.setObjectName("AppTitle")
        subtitle = QLabel("Minecraft 启动器 · C++ 内核驱动")
        subtitle.setObjectName("AppSubtitle")
        text.addWidget(title)
        text.addWidget(subtitle)
        row.addLayout(text)
        row.addStretch(1)

        self.account_button = QPushButton("未登录")
        self.account_button.setObjectName("Ghost")
        self.account_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account_button.setToolTip("Microsoft 正版登录")
        self.account_button.clicked.connect(self.open_account)
        row.addWidget(self.account_button)
        row.addSpacing(4)

        self.kernel_chip = QLabel("● 内核检测中")
        self.kernel_chip.setObjectName("KernelChip")
        row.addWidget(self.kernel_chip)
        row.addSpacing(10)

        self.min_button = QPushButton("—")
        self.min_button.setObjectName("WindowButton")
        self.min_button.setToolTip("最小化")
        self.min_button.setFixedSize(32, 30)
        self.min_button.clicked.connect(self.showMinimized)
        row.addWidget(self.min_button)
        self.max_button = QPushButton("□")
        self.max_button.setObjectName("WindowButton")
        self.max_button.setToolTip("最大化 / 还原")
        self.max_button.setFixedSize(32, 30)
        self.max_button.clicked.connect(self._toggle_maximized)
        row.addWidget(self.max_button)
        self.close_button = QPushButton("✕")
        self.close_button.setObjectName("WindowCloseButton")
        self.close_button.setToolTip("关闭")
        self.close_button.setFixedSize(32, 30)
        self.close_button.clicked.connect(self.close)
        row.addWidget(self.close_button)
        return header

    def _build_sidebar(self) -> QFrame:
        frame = GlassFrame(radius=14.0)
        frame.setObjectName("Sidebar")
        frame.setFixedWidth(302)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("版本库")
        title.setObjectName("SectionTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.setObjectName("Ghost")
        self.refresh_button.clicked.connect(self.refresh_versions)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        self.search_box = QLineEdit()
        self.search_box.setObjectName("SearchBox")
        self.search_box.setPlaceholderText("搜索版本…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._filter_versions)
        layout.addWidget(self.search_box)

        self.version_list = VersionList()
        self.version_list.currentItemChanged.connect(self._on_version_changed)
        layout.addWidget(self.version_list, 1)

        self.empty_hint = QLabel("未找到版本\n请检查“游戏目录”设置")
        self.empty_hint.setObjectName("EmptyHint")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.hide()
        layout.addWidget(self.empty_hint)

        self.footer = QLabel("共 0 个版本")
        self.footer.setObjectName("FooterHint")
        layout.addWidget(self.footer)
        return frame

    def _build_launch_bar(self) -> QFrame:
        bar = GlassFrame(radius=14.0, tint_alpha=188)
        bar.setObjectName("LaunchBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(18, 12, 18, 12)
        row.setSpacing(14)

        text = QVBoxLayout()
        text.setSpacing(1)
        self.launch_title = QLabel("请选择版本")
        self.launch_title.setObjectName("LaunchTitle")
        self.launch_sub = QLabel("从左侧版本库选择一个版本后启动")
        self.launch_sub.setObjectName("SelectedPath")
        text.addWidget(self.launch_title)
        text.addWidget(self.launch_sub)
        row.addLayout(text, 1)

        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("DangerGhost")
        self.stop_button.hide()
        self.stop_button.clicked.connect(self.stop_launch)
        row.addWidget(self.stop_button)

        self.launch_wrapper = QWidget()
        self.launch_wrapper.setFixedSize(330, 120)
        self.launch_button = AnimatedLaunchButton(self.launch_wrapper)
        self.launch_button.setObjectName("LaunchButton")
        self.launch_button.setText("▶   启动游戏")
        self.launch_button.set_rest_geometry(QRect(45, 34, 240, 52))
        self.launch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.launch_button.setEnabled(False)
        self.launch_button.clicked.connect(self.start_launch)
        row.addWidget(self.launch_wrapper)
        return bar

    def _connect_signals(self) -> None:
        self.settings_page.theme_changed.connect(self._on_theme_changed)
        self.settings_page.settings_saved.connect(self._on_settings_saved)
        self.settings_page.appearance_changed.connect(self._on_appearance_changed)
        self.settings_page.animation_speed_changed.connect(self._on_animation_speed_changed)
        self.settings_page.skin_requested.connect(self.open_skin_page)
        self.settings_page.kernel_recheck.connect(lambda: self._refresh_kernel(log=True))
        self.settings_page.check_update_requested.connect(lambda: self.check_updates())
        self.settings_page.java_install_requested.connect(self._on_java_install_requested)
        self.install_page.log_requested.connect(self.log_page.log)
        self.install_page.install_requested.connect(self.start_install)
        self.toolbox_page.log_requested.connect(self.log_page.log)
        self.multiplayer_page.log_requested.connect(self.log_page.log)
        log_signal = getattr(self.settings_page, "log_requested", None)
        if log_signal is not None:
            log_signal.connect(self.log_page.log)
        self.toolbox_page.join_requested.connect(self._join_server)
        self.toolbox_page.install_version_requested.connect(self._install_from_toolbox)
        self.toolbox_page.versions_changed.connect(self.refresh_versions)
        self.toolbox_page.profile_installed.connect(self._on_profile_installed)
        self.toolbox_page.java_selected.connect(self._on_java_selected)
        self.toolbox_page.settings_requested.connect(
            lambda: self.tabs.setCurrentWidget(self.settings_page)
        )
        self.settings_page.account_login_requested.connect(self.open_account)
        self.settings_page.account_logout_requested.connect(self.logout_account)
        self.settings_page.developer_unlocked.connect(self._on_developer_unlocked)
        self.settings_page.developer_state_changed.connect(
            self._on_developer_state_changed
        )
        self.instance_page.log_requested.connect(self.log_page.log)
        self.instance_page.instance_changed.connect(self._on_instance_changed)
        self.start_page.skin_requested.connect(self.open_skin_page)
        self.start_page.launch_requested.connect(self.start_launch)
        self.start_page.mods_toggle_requested.connect(self._on_mods_toggle_requested)
        self.start_page.open_folder_requested.connect(self._open_game_folder)
        self.start_page.open_logs_requested.connect(
            lambda: self.tabs.setCurrentWidget(self.log_page)
        )
        self.start_page.log_requested.connect(self.log_page.log)
        self.install_page.browse_requested.connect(self.open_version_browser)
        self.toolbox_page.mods_tab.detail_requested.connect(self.open_mod_detail)

    def run_dialog(self, dialog, title: str = "") -> int:
        if isinstance(dialog, QMessageBox):
            return int(run_message_box(self, dialog, title))
        page = DialogPage(dialog, title or getattr(dialog, "windowTitle", lambda: "对话")())
        loop = QEventLoop()
        dialog.finished.connect(lambda _result: loop.quit())
        self.tabs.push_page(page)
        loop.exec()
        self.tabs.pop_page()
        return int(dialog.result())

    def push_subpage(self, page) -> None:
        page.back_requested.connect(self.tabs.pop_page)
        self.tabs.push_page(page)

    def open_version_browser(self) -> None:
        page = VersionBrowserPage()
        page.install_requested.connect(self.start_install)
        page.install_requested.connect(lambda _version: self.tabs.pop_page())
        self.push_subpage(page)

    def open_skin_page(self) -> None:
        page = SkinPage()
        page.set_account(self.account)
        page.log_requested.connect(self.log_page.log)
        self.push_subpage(page)


    def open_mod_detail(self, mod) -> None:
        page = ModDetailPage()
        page.set_mod(mod)
        self.push_subpage(page)

    def _open_game_folder(self) -> None:
        game_dir = str(self.settings_page.values().get("game_dir", "") or "")
        if not game_dir:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(game_dir))

    def _install_shortcuts(self) -> None:
        refresh = QAction(self)
        refresh.setShortcut(QKeySequence("F5"))
        refresh.triggered.connect(self.refresh_versions)
        self.addAction(refresh)

        launch = QAction(self)
        launch.setShortcut(QKeySequence("Ctrl+Return"))
        launch.triggered.connect(self.start_launch)
        self.addAction(launch)

    def _repolish(self, widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)

    # ------------------------------------------------------------- kernel
    def _toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange and hasattr(self, "max_button"):
            self.max_button.setText("❐" if self.isMaximized() else "□")

    def _place_size_grip(self) -> None:
        """Keep the resize grip in the bottom-right corner of the frame."""
        grip = getattr(self, "_size_grip", None)
        if grip is None:
            return
        grip.move(self.width() - grip.width() - 2, self.height() - grip.height() - 2)
        grip.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_size_grip()
        overlay = getattr(self, "loading_overlay", None)
        if overlay is not None:
            overlay.setGeometry(self.rect())

    def _refresh_kernel(self, log: bool = False) -> None:
        ok = self.client.available
        self.kernel_chip.setText("● 内核就绪" if ok else "● 内核缺失")
        self.kernel_chip.setProperty("state", "ok" if ok else "bad")
        self._repolish(self.kernel_chip)
        self.settings_page.set_kernel(ok, str(self.client.exe_path), self.client.kernel_size())
        if log:
            if ok:
                size = self.client.kernel_size() / (1024 * 1024)
                self.log_page.log("success", f"C++ 内核已就绪：{self.client.exe_path}（{size:.1f} MB）")
            else:
                self.log_page.log("error", f"未找到 C++ 内核：{self.client.exe_path}")
                self.log_page.log("muted", "请先编译 mc_core.exe，或使用 --exe 指定路径。")

    # -------------------------------------------------------------- game dir
    def _selected_version_id(self) -> str:
        data = self.version_list.current_data()
        if data:
            return str(data.get("id", "") or "")
        return str(self.config.last_version or "")

    def _resolve_game_dir(self, instance: str | None = None) -> Path | None:
        """Return the directory the selected version really reads and writes.

        Version isolation keeps mods/logs/crash-reports under versions/<id>/,
        so every consumer has to use this resolved path.
        """
        if instance is None:
            instance = str(self.settings_page.values().get("game_dir", "") or "")
        if not instance:
            return None
        version_id = self._selected_version_id()
        if not version_id:
            return Path(instance)
        return isolation.game_dir(instance, version_id)

    # -------------------------------------------------------------- scanning
    def refresh_versions(self) -> None:
        if self._scan_worker is not None and self._scan_worker.isRunning():
            # The settings may already point at a new directory; rescan once
            # the running scan is done instead of dropping the request.
            self._scan_pending = True
            self.log_page.log("muted", "扫描进行中：当前扫描结束后会按新目录再扫描一次。")
            return
        game_dir = self.settings_page.values()["game_dir"]
        self._scan_game_dir = game_dir
        if not game_dir or not Path(game_dir).is_dir():
            self.version_list.clear()
            self.footer.setText("目录不存在")
            self.empty_hint.show()
            self.log_page.log("warn", f"游戏目录不存在：{game_dir or '(空)'}")
            return

        self.refresh_button.setEnabled(False)
        self.footer.setText("扫描中…")
        self.log_page.log("info", f"扫描版本目录：{game_dir}")
        self.toolbox_page.set_game_dir(str(self._resolve_game_dir(game_dir) or ""))
        self.toolbox_page.set_current_version(self._selected_version_id())
        worker = ScanWorker(self.client, game_dir, self)
        worker.succeeded.connect(self._on_versions)
        worker.failed.connect(self._on_scan_failed)
        worker.finished.connect(lambda: self._scan_finished(worker))
        self._scan_worker = worker
        if hasattr(self, "loading_overlay"):
            self.loading_overlay.show_loading("正在扫描版本文件…")
        worker.start()

    def _scan_finished(self, worker: ScanWorker) -> None:
        if hasattr(self, "loading_overlay"):
            self.loading_overlay.stop()
        self.refresh_button.setEnabled(True)
        if self._scan_worker is worker:
            self._scan_worker = None
        worker.deleteLater()
        if self._scan_pending:
            self._scan_pending = False
            QTimer.singleShot(0, self.refresh_versions)

    def _on_scan_failed(self, message: str) -> None:
        if hasattr(self, "loading_overlay"):
            self.loading_overlay.stop()
        self.footer.setText("扫描失败")
        self.empty_hint.setText(f"版本扫描失败：{message}")
        self.empty_hint.show()
        self.log_page.log("error", f"版本扫描失败：{message}")

    def _on_versions(self, entries: list) -> None:
        game_dir = Path(self._scan_game_dir)
        enriched: list[dict] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            version_id = str(entry.get("id") or "")
            if not version_id:
                continue
            version_type = str(entry.get("type") or "release")
            version_path = game_dir / "versions" / version_id
            raw = None
            manifest = version_path / f"{version_id}.json"
            try:
                raw = json.loads(manifest.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("type"):
                    version_type = str(raw["type"])
            except (OSError, json.JSONDecodeError):
                raw = None
            enriched.append(
                {
                    "id": version_id,
                    "type": version_type,
                    "dir": str(version_path),
                    "raw": raw,
                }
            )

        enriched.sort(key=lambda item: natural_key(item["id"]), reverse=True)
        self.version_list.clear()
        for item in enriched:
            self.version_list.add_version(item)

        self.footer.setText(f"共 {len(enriched)} 个版本")
        self.empty_hint.setVisible(not enriched)
        self.log_page.log(
            "success" if enriched else "warn",
            f"扫描完成：找到 {len(enriched)} 个版本" if enriched else "扫描完成：没有已安装版本",
        )

        if enriched:
            preferred = self._pending_select or self.config.last_version
            row = next((i for i, item in enumerate(enriched) if item["id"] == preferred), 0)
            self.version_list.setCurrentRow(row)
            if self._pending_select:
                self.log_page.log("success", f"已切换到新安装的版本：{self._pending_select}")
                self._pending_select = ""
        else:
            self._on_version_changed(None, None)

    def _filter_versions(self, text: str) -> None:
        visible = self.version_list.filter_items(text)
        if text:
            self.footer.setText(f"显示 {visible} / {self.version_list.count()} 个版本")
            self.empty_hint.setText("没有匹配的版本")
            self.empty_hint.setVisible(visible == 0)
        else:
            self.footer.setText(f"共 {self.version_list.count()} 个版本")
            self.empty_hint.setText("未找到版本\n请检查“游戏目录”设置")
            self.empty_hint.setVisible(self.version_list.count() == 0)

    def _on_version_changed(self, current, _previous) -> None:
        data = self.version_list.current_data() if current is not None else None
        if not data:
            self.launch_title.setText("请选择版本")
            self.launch_sub.setText("从左侧版本库选择一个版本后启动")
            self.install_page.set_version(self._scan_game_dir, None)
            self.launch_button.setEnabled(False)
            self.start_page.set_version("")
            self.start_page.set_mods_state(False, 0, available=False)
            return
        version_id = str(data.get("id", ""))
        version_type = str(data.get("type", "release"))
        label = TYPE_LABELS.get(version_type, version_type)
        self.launch_title.setText(version_id)
        self.launch_sub.setText(f"{label} · 已安装")
        self.launch_sub.setToolTip(str(data.get("dir", "")))
        self.start_page.set_version(version_id, label)
        self.settings_page.set_current_version(version_id)
        self.multiplayer_page.current_version = version_id
        resolved_dir = str(self._resolve_game_dir() or "")
        self.toolbox_page.set_game_dir(resolved_dir)
        self.toolbox_page.set_current_version(version_id)
        self.multiplayer_page.set_game_dir(resolved_dir)
        self.install_page.set_version(self._scan_game_dir, data)
        self._sync_mods_switch(resolved_dir)
        self.config.last_version = version_id
        if not (self._launch_worker is not None and self._launch_worker.isRunning()):
            self.launch_button.setEnabled(True)

    # --------------------------------------------------------------- launch
    def start_launch(self, *_args, server=None) -> None:
        if self._preparing:
            return
        if self._launch_worker is not None and self._launch_worker.isRunning():
            return
        if self._install_worker is not None and self._install_worker.isRunning():
            self.tabs.setCurrentWidget(self.install_page)
            self.log_page.log("warn", "正在安装版本，请等待安装完成后再启动游戏。")
            return
        data = self.version_list.current_data()
        if not data:
            self.log_page.log("warn", "尚未选择版本，无法启动。")
            QMessageBox.information(self, "未选择版本", "请先在左侧版本库中选择一个版本。")
            return

        values = self.settings_page.values()
        if self.settings_page.memory_adjusted():
            self.log_page.log(
                "warn",
                f"最小内存大于最大内存，已自动将 Xms 调整为 {values['min_mem']}。",
            )
        version_id = str(data.get("id", ""))
        game_dir = Path(values["game_dir"])
        if not (game_dir / "versions" / version_id).is_dir():
            self.log_page.log("error", f"版本目录不存在：{game_dir / 'versions' / version_id}")
            QMessageBox.warning(self, "版本目录不存在", "请检查“游戏目录”设置后重新扫描。")
            return

        configured_java = values["java_path"]
        java_path = normalize_java_path(configured_java)
        if java_path != configured_java:
            self.log_page.log(
                "muted", f"Java 路径已自动补全：{configured_java} → {java_path}"
            )
        java_path = self._resolve_java(data, java_path)
        if not java_path:
            return
        if not Path(java_path).is_file():
            self.log_page.log("warn", f"Java 路径不存在：{java_path}")
            if self._offer_java_install(java_path, data, version_id):
                return

        # Keep the last used settings even when the user launches without
        # pressing the explicit "保存设置" button.
        self._save_config(silent=True)

        offline = self.settings_page.developer_state().offline_active
        if offline:
            self.log_page.log(
                "warn",
                "离线模式已启用（仅本次运行有效）：本次启动不会验证 Microsoft 账号。",
            )
        if offline:
            account_payload = {
                "name": values["player_name"],
                "uuid": "00000000-0000-0000-0000-000000000000",
                "access_token": "0",
                "user_type": "legacy",
            }
        else:
            online = self._ensure_account()
            if online is None:
                if self._account_refresh_pending:
                    # The token refresh runs in a background task; the launch
                    # continues from _finish_account_refresh when it settles.
                    self._preparing = True
                    self._pending_launch = lambda: self.start_launch(server=server)
                    self.log_page.log(
                        "muted", "正在后台刷新登录凭证，完成后自动继续启动。"
                    )
                    return
                self.tabs.setCurrentWidget(self.log_page)
                self.log_page.log("warn", "未登录正版账号，已取消启动。")
                return
            account_payload = online.launch_account()

        launch_game_dir = isolation.game_dir(game_dir, version_id)
        self._launch_game_dir = launch_game_dir
        if launch_game_dir != game_dir:
            self.log_page.log("info", f"版本隔离已启用：{launch_game_dir}")
        # v2.0.12: 护航 Mod 必须在版本检测 + Fabric API 检查之后才部署。
        raw = data.get("raw") if isinstance(data.get("raw"), dict) else {}
        sentinel_supported = self.capabilities.supports("sentinel_injection")
        if sentinel_supported and getattr(self.config, "interlink_mod", False):
            compat = sentinel_service.compatibility(game_dir, version_id, raw)
            if compat.supported and sentinel_service.fabric_api_jar(launch_game_dir) is None:
                key = f"{launch_game_dir}|{compat.mc_version}"
                if key not in self._fabric_api_failed:
                    self._preparing = True
                    self.log_page.log(
                        "muted",
                        f"检测到 Minecraft {compat.mc_version} + Fabric，"
                        "缺少 Fabric API，正在自动补装对应版本…",
                    )

                    def work(progress, cancelled):
                        return sentinel_service.ensure_fabric_api(
                            launch_game_dir, compat.mc_version
                        )

                    def on_done(path) -> None:
                        self._preparing = False
                        if path is None:
                            self._fabric_api_failed.add(key)
                            self.log_page.log(
                                "warn",
                                f"Fabric API（Minecraft {compat.mc_version}）自动补装失败，"
                                "本次跳过护航 Mod 注入。",
                            )
                        else:
                            self.log_page.log("success", f"Fabric API 已就绪：{path.name}")

                    def on_failed(message: str) -> None:
                        self._preparing = False
                        self._fabric_api_failed.add(key)
                        self.log_page.log(
                            "warn", f"Fabric API 自动补装失败，本次跳过护航 Mod：{message}"
                        )

                    api_task = start_task(
                        self,
                        work,
                        on_done=on_done,
                        on_failed=on_failed,
                        on_progress=lambda message, done, total: self.log_page.log(
                            "muted", f"[Fabric API] {message}"
                        ),
                        busy=True,
                    )

                    def resume_launch() -> None:
                        # Runs after Task's own cleanup (busy lock released),
                        # otherwise the just-started launch's overlay/buttons
                        # would be reset by the download task's cleanup.
                        if not self._preparing:
                            self.start_launch(server=server)

                    api_task.finished.connect(resume_launch)
                    return
                self.log_page.log(
                    "warn",
                    f"Fabric API（Minecraft {compat.mc_version}）仍缺失，本次跳过护航 Mod 注入。",
                )
            deployment = sentinel_service.ensure_sentinel(
                launch_game_dir, version_id, raw
            )
            if deployment.installed:
                self.log_page.log(
                    "muted",
                    f"CNL Sentinel 已就绪：{deployment.path.name if deployment.path else ''}"
                    f"（Minecraft {deployment.compatibility.mc_version if deployment.compatibility else '?'}）",
                )
            else:
                self.log_page.log("warn", f"护航 Mod 未注入：{deployment.reason}")
        elif sentinel_supported:
            if sentinel_service.remove_sentinel(launch_game_dir):
                self.log_page.log("muted", "已按设置移除 CNL Sentinel 互联 Mod")
        elif getattr(self.config, "interlink_mod", False):
            self.log_page.log(
                "muted", "当前平台暂不支持 CNL Sentinel 互联 Mod，已跳过护航 Mod 注入。"
            )
        if not self._preflight_mods(launch_game_dir):
            return
        # Startup hook, in this fixed order: optimize prompt → save backup →
        # launch.  It returns a status string for the log and never blocks.
        self._offer_optimizer(launch_game_dir, version_id, data.get("raw") or {})

        payload = {
            "mc_dir": str(game_dir),
            "game_dir": str(launch_game_dir),
            "version_id": version_id,
            "account": account_payload,
            "java_path": java_path,
            "max_mem": values["max_mem"],
            "min_mem": values["min_mem"],
            "offline_mode": offline,
            "jvm_args": values.get("jvm_args", []),
        }
        if server is not None:
            payload["extra_game_args"] = [
                "--server",
                str(server.address),
                "--port",
                str(server.port),
            ]

        self.tabs.setCurrentWidget(self.log_page)
        self.log_page.log("info", "────────────  启动会话  ────────────")
        self.log_page.log("info", f"版本：{version_id} · {TYPE_LABELS.get(str(data.get('type')), '版本')}")
        mode_text = "离线模式" if offline else f"正版账号 {account_payload.get('name', '')}"
        self.log_page.log("muted", f"Java：{java_path} · 内存：{values['max_mem']} · {mode_text}")
        if server is not None:
            self.log_page.log("info", f"一键进服：{server.address}:{server.port}")

        self._launch_payload = payload
        if self.config.auto_backup:
            self._backup_then_launch(payload)
        else:
            self._launch_now(payload)

    def _offer_optimizer(self, game_dir: Path, version_id: str, raw: dict) -> str:
        """Offer the recommended client mods before launching.

        Returns "not-modded" / "skipped" / "installed" / "failed" /
        "unavailable"; every path returns so a broken optimizer can never stop
        the game from starting.  The modules are imported lazily and every
        attribute is read through getattr, because they are optional.
        """
        try:
            from .services import optimizer as optimizer_service
            from .ui import optimize_prompt as optimize_ui
        except Exception as exc:  # optional dependency, not a launch blocker
            self.log_page.log("muted", f"启动前优化模块不可用，已跳过：{exc}")
            return "unavailable"
        plan_for_launch = getattr(optimizer_service, "plan_for_launch", None)
        dialog_class = getattr(optimize_ui, "OptimizePromptDialog", None)
        if not callable(plan_for_launch) or dialog_class is None:
            self.log_page.log("muted", "启动前优化组件缺失，已跳过。")
            return "unavailable"
        try:
            plan = plan_for_launch(game_dir, version_id, raw)
        except Exception as exc:
            self.log_page.log("warn", f"启动前优化检测失败，已跳过：{exc}")
            return "failed"
        if plan is None:
            return "not-modded"
        try:
            dialog = dialog_class(self, plan)
            log_signal = getattr(dialog, "log_requested", None)
            if log_signal is not None:
                log_signal.connect(self.log_page.log)
            code = run_in_window(self, dialog, "启动前智能优化")
            summary = str(getattr(dialog, "result_summary", "") or "")
        except Exception as exc:
            self.log_page.log("warn", f"启动前优化弹窗出错，直接继续启动：{exc}")
            return "failed"
        from PySide6.QtWidgets import QDialog

        if int(code) == int(QDialog.DialogCode.Accepted):
            self.log_page.log("info", "启动前优化：已确认推荐 Mod，进入存档备份与启动。")
            if summary:
                self.log_page.log("success", summary)
            return "installed"
        if summary:
            self.log_page.log("muted", summary)
        return "skipped"

    def _preflight_mods(self, game_dir: Path) -> bool:
        result = mod_preflight.scan(game_dir)
        if result.healthy:
            if result.message:
                self.log_page.log("muted", result.message)
            return True
        answer = QMessageBox.question(
            self,
            "Mod 启动前预检测",
            result.message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self.log_page.log("warn", "已取消启动：Mod 预检测发现问题。")
            return False
        self.log_page.log("warn", "用户选择忽略 Mod 预检测问题，继续启动。")
        return True

    # ------------------------------------------------------- pre-launch backup
    def _backup_then_launch(self, payload: dict) -> None:
        game_dir = Path(str(payload.get("game_dir") or payload.get("mc_dir", "")))
        if not (game_dir / "saves").is_dir():
            self._launch_now(payload)
            return
        self._preparing = True
        self.launch_button.setEnabled(False)
        self.launch_button.setText("备份存档…")
        keep = int(getattr(self.config, "backup_keep", 5) or 5)
        self.log_page.log("muted", f"正在静默备份存档（每个存档保留 {keep} 份）…")

        def work(progress, cancelled):
            return backup_service.backup_saves(
                game_dir,
                keep=keep,
                only_changed=True,
                progress=lambda message, done, total: progress(message, done, total),
                cancel=cancelled,
            )

        start_task(
            self,
            work,
            on_done=self._on_launch_backup_done,
            on_failed=self._on_launch_backup_failed,
        )

    def _on_launch_backup_done(self, result: backup_service.BackupResult) -> None:
        if result.created:
            self.log_page.log("success", "存档备份完成：" + backup_service.describe(result))
        else:
            self.log_page.log("muted", "存档没有变化，已跳过备份（节省启动时间）。")
        if result.failed:
            self.log_page.log("warn", "部分存档备份失败：" + "；".join(result.failed[:3]))
        self._launch_now(self._launch_payload)

    def _on_launch_backup_failed(self, message: str) -> None:
        # A failed backup must never block the game from starting.
        self.log_page.log("warn", f"存档备份失败，继续启动：{message}")
        self._launch_now(self._launch_payload)

    def _launch_now(self, payload: dict) -> None:
        self._preparing = False
        self._last_launch_version = str(payload.get("version_id") or "")
        self._launch_started_at = time.time()
        # v2.0.12: the kernel returns 0 after emitting the real game exit code
        # in its "done" event, so remember that code for crash/rollback logic.
        self._game_exit_code: int | None = None
        self._launch_reported = False
        self._stop_requested = False
        self._rollback_asked = False
        self._rollback_flow_active = False
        self._time_machine_busy = False
        self._time_machine_timer.start()
        self._freeze_background()
        self.log_page.log("event", "已向 mc_core.exe 发送 launch 请求，等待内核事件…")
        try:
            worker = LaunchWorker(self.client, payload, self)
            worker.event.connect(self._on_core_event)
            worker.finished_with.connect(self._on_launch_finished)
            worker.failed.connect(self._on_launch_failed)
            worker.finished.connect(lambda: self._launch_worker_finished(worker))
            self._launch_worker = worker
            self._launch_overlay_active = True
            if hasattr(self, "loading_overlay"):
                self.loading_overlay.show_loading("正在启动游戏…")
            self._set_running(True)
            worker.start()
        except Exception as exc:  # noqa: BLE001 - never leave frozen apps behind
            self._time_machine_timer.stop()
            self._unfreeze_background()
            self._launch_overlay_active = False
            self._launch_worker = None
            self.log_page.log("error", f"启动游戏线程失败，已恢复后台进程：{exc}")
            self._set_running(False)

    # --------------------------------------------------------- auto java setup
    def _offer_java_install(
        self,
        java_path: str,
        version_data: dict,
        version_id: str,
        required_major: int = 0,
    ) -> bool:
        if not self.config.auto_java_install:
            return False
        manifest = version_data.get("raw") if isinstance(version_data.get("raw"), dict) else {}
        meta = manifest.get("javaVersion") if isinstance(manifest.get("javaVersion"), dict) else {}
        try:
            major = int(meta.get("majorVersion") or 0)
        except (TypeError, ValueError):
            major = 0
        major = required_major or major or java_install.suggested_major(version_id)
        answer = QMessageBox.question(
            self,
            "缺少匹配的 Java 运行时",
            f"当前 Java 不可用或版本不匹配：\n{java_path}\n\n"
            f"该版本需要 Java {major}。是否从 Adoptium 自动下载安装 "
            f"Temurin {major} 并设为启动 Java？\n"
            "（约 180 MB，需要联网，安装后自动填入设置）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return False
        self._install_java_async(major)
        return True

    def _on_java_install_requested(self, major: int) -> None:
        """Settings-page 一键安装 Java: download Temurin into runtime/."""
        if self._preparing:
            self.log_page.log("warn", "已有任务正在进行，请稍后再试。")
            return
        answer = QMessageBox.question(
            self,
            "一键安装 Java",
            f"将从 Adoptium 下载 Temurin {major} 并解压到启动器的 runtime 目录，\n"
            "安装完成后自动填入 Java 路径。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.log_page.log("info", f"开始安装 Temurin {major}…")
        self._install_java_async(major)

    def _download_trigger_widgets(self) -> list[object]:
        """Every user-facing button that starts a download/install/import.

        Collected by (page, attr) so the list is explicit and survives future
        tab layout changes; ``None`` / missing attributes are skipped.
        """
        candidates: list[tuple[object, str]] = [
            (self.launch_button if hasattr(self, "launch_button") else None, ""),
            (self.settings_page, "java_install_button"),
            (self.install_page, "catalog_install"),
            (self.install_page, "install_button"),
            (self.install_page, "tool_repair"),
            (self.multiplayer_page, "download_button"),
            (self.toolbox_page.mods_tab, "update_button"),
            (self.toolbox_page.mods_tab, "update_all_button"),
            (self.toolbox_page.modrinth_tab, "install_button"),
            (self.toolbox_page.download_tab, "start_button"),
            (self.toolbox_page.modpack_tab, "import_button"),
            (self.toolbox_page.optimize_tab, "install_java_button"),
        ]
        widgets: list[object] = []
        for owner, attr in candidates:
            widget = owner if not attr else getattr(owner, attr, None)
            if widget is not None:
                widgets.append(widget)
        return widgets

    def _set_task_busy(self, busy: bool) -> None:
        """Lock the UI while a download task runs, then restore it.

        Blocks the whole tab bar (no Tab 切换) and every download-trigger
        button; prior enabled states are remembered so page-level state
        machines (e.g. "取消"按钮) are never clobbered.
        """
        tab_bar = getattr(getattr(self, "tabs", None), "tab_bar", None)
        if tab_bar is not None:
            if busy:
                if id(tab_bar) not in self._task_busy_saved:
                    self._task_busy_saved[id(tab_bar)] = (id(tab_bar), tab_bar.isEnabled())
                tab_bar.setEnabled(False)
            else:
                saved = self._task_busy_saved.pop(id(tab_bar), None)
                if saved is not None:
                    tab_bar.setEnabled(saved[1])

        for widget in self._download_trigger_widgets():
            if busy:
                if id(widget) not in self._task_busy_saved:
                    self._task_busy_saved[id(widget)] = (id(widget), widget.isEnabled())
                widget.setEnabled(False)
            else:
                saved = self._task_busy_saved.pop(id(widget), None)
                if saved is not None:
                    widget.setEnabled(saved[1])

        if busy:
            if hasattr(self, "loading_overlay"):
                self.loading_overlay.show_loading("任务进行中，请勿切换页面…")
        else:
            if hasattr(self, "loading_overlay"):
                self.loading_overlay.stop()

    def _install_java_async(self, major: int) -> None:
        self.tabs.setCurrentWidget(self.log_page)
        self.log_page.log("info", f"开始从 Adoptium 下载 Temurin {major}…")
        self._preparing = True
        self.launch_button.setEnabled(False)
        self.launch_button.setText("安装 Java…")

        def work(progress, cancelled):
            return java_install.install_java(
                major,
                progress=lambda stage, done, total: progress(stage, done, total),
                cancel=cancelled,
            )

        start_task(
            self,
            work,
            on_done=self._on_java_installed,
            on_failed=self._on_java_install_failed,
            on_progress=lambda message, done, total: self.log_page.log(
                "muted", f"[Java] {message}"
            ),
            busy=True,
        )

    def _on_java_installed(self, java_exe: Path) -> None:
        self._preparing = False
        self._set_running(False)
        self.settings_page.set_java_path(str(java_exe))
        self._save_config(silent=True)
        self.log_page.log("success", f"Java 已安装并设为启动运行时：{java_exe}")
        QMessageBox.information(
            self,
            "Java 安装完成",
            f"已自动配置 Java：\n{java_exe}\n\n请再次点击“启动游戏”。",
        )

    def _on_java_install_failed(self, message: str) -> None:
        self._preparing = False
        self._set_running(False)
        self.log_page.log("error", f"Java 自动安装失败：{message}")
        QMessageBox.warning(
            self,
            "Java 安装失败",
            f"{message}\n\n可以手动安装 Java 21，然后在设置页选择它。",
        )

    # ------------------------------------------------------ toolbox bridges
    def _join_server(self, entry) -> None:
        if getattr(entry, "version_id", ""):
            for row in range(self.version_list.count()):
                item = self.version_list.item(row)
                data = item.data(Qt.ItemDataRole.UserRole) or {}
                if str(data.get("id")) == entry.version_id:
                    self.version_list.setCurrentRow(row)
                    break
        if self.version_list.current_data() is None:
            QMessageBox.information(
                self,
                "未选择版本",
                "请先在左侧版本库选择要用于进服的版本（或在服务器条目里指定启动版本）。",
            )
            return
        self.start_launch(server=entry)

    def _install_from_toolbox(self, version_id: str) -> None:
        self.tabs.setCurrentWidget(self.install_page)
        self.install_page.install_version_edit.setText(version_id)
        self.start_install(version_id)

    def _on_profile_installed(self, profile_id: str) -> None:
        if not profile_id:
            return
        self._pending_select = profile_id
        self.refresh_versions()

    def _on_java_selected(self, path: str) -> None:
        if not path:
            return
        self.settings_page.set_java_path(path)
        self._save_config(silent=True)
        self.log_page.log("success", f"启动 Java 已设为：{path}")

    def _on_instance_changed(self, path: str) -> None:
        if not path:
            return
        self.settings_page.set_game_dir(path)
        self._save_config(silent=True)
        self.toolbox_page.set_game_dir(path)
        self.toolbox_page.set_current_version(self._selected_version_id())
        self.multiplayer_page.set_game_dir(path)
        self.instance_page.set_active_dir(path)
        self.log_page.log("success", f"已切换实例：{path}")
        self.refresh_versions()

    # -------------------------------------------------------------- updates
    def check_updates(self, silent: bool = False) -> None:
        """Ask the release manifest whether a newer build exists."""
        button = getattr(self.settings_page, "check_update_button", None)
        if button is not None:
            button.setEnabled(False)
        self.settings_page.set_update_status("正在检查更新…")
        self.log_page.log("info", f"正在检查更新：{UPDATE_FEED_URL}")

        def work(progress, cancelled):
            return update_feed.check(APP_VERSION)

        start_task(
            self,
            work,
            on_done=lambda release: self._on_update_checked(release, silent),
            on_failed=lambda message: self._on_update_check_failed(message, silent),
        )

    def _on_update_checked(self, release, silent: bool) -> None:
        button = getattr(self.settings_page, "check_update_button", None)
        if button is not None:
            button.setEnabled(True)
        if release is None:
            self.settings_page.set_update_status(f"已是最新版本 v{APP_VERSION}", level="ok")
            self.log_page.log("success", f"已是最新版本 {APP_VERSION}")
            if not silent:
                QMessageBox.information(
                    self, "已是最新版本", f"当前版本 v{APP_VERSION} 已经是最新版。"
                )
            return
        self.settings_page.set_update_status(
            f"发现新版本 v{release.version}", level="warn"
        )
        self.log_page.log("info", f"发现新版本 {release.version}（当前 {APP_VERSION}）")
        dialog = UpdateDialog(self, release, on_log=self.log_page.log)
        self.run_dialog(dialog, "启动器更新")

    def _on_update_check_failed(self, message: str, silent: bool) -> None:
        button = getattr(self.settings_page, "check_update_button", None)
        if button is not None:
            button.setEnabled(True)
        self.settings_page.set_update_status(f"检查失败：{message}", level="error")
        self.log_page.log("warn", f"检查更新失败：{message}")
        if not silent:
            QMessageBox.warning(self, "检查更新失败", message)

    # ------------------------------------------------------------- drag/drop
    def _mrpack_paths(self, mime) -> list[str]:
        if not mime.hasUrls():
            return []
        return [
            url.toLocalFile()
            for url in mime.urls()
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".mrpack")
        ]

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if self._mrpack_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        paths = self._mrpack_paths(event.mimeData())
        if not paths:
            super().dropEvent(event)
            return
        event.acceptProposedAction()
        self._open_modpack_dialog(paths[0])

    def _open_modpack_dialog(self, path: str) -> None:
        game_dir = self.settings_page.values().get("game_dir", "")
        if not game_dir or not Path(game_dir).is_dir():
            QMessageBox.warning(
                self, "未设置游戏目录", "请先在设置页选择 .minecraft 目录，再导入整合包。"
            )
            return
        self.log_page.log("info", f"准备导入整合包：{path}")
        dialog = ModpackImportDialog(
            self,
            path,
            game_dir,
            on_log=self.log_page.log,
            on_versions_changed=self.refresh_versions,
            on_install_version=self._install_from_toolbox,
        )
        self.run_dialog(dialog, "导入整合包")

    @staticmethod
    def _required_java_major(version_data: dict, version_id: str) -> int:
        return java_resolve.required_java_major(version_data, version_id)

    @staticmethod
    def _java_compatible(required: int, actual: int) -> bool:
        return java_resolve.java_compatible(required, actual)

    def _resolve_java(self, version_data: dict, configured: str) -> str:
        """Pick a runtime that matches the Java major the version expects.

        The decision logic lives in :mod:`launcher.services.java_resolve`; this
        wrapper only supplies the GUI-side effects (log page, wait cursor).
        """
        game_dir = str(self.settings_page.values().get("game_dir", "") or "")
        plan = java_resolve.resolve_java(
            version_data,
            configured,
            game_dir=game_dir,
            log=self.log_page.log,
            wait_cursor=lambda busy: (
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                if busy
                else QApplication.restoreOverrideCursor()
            ),
        )
        if plan.offer_install_major:
            version_id = str(version_data.get("id", ""))
            if self._offer_java_install(
                plan.path, version_data, version_id, plan.offer_install_major
            ):
                return ""
        return plan.path

    # -------------------------------------------------------------- install
    def start_install(self, version_id: str) -> None:
        if self._install_worker is not None and self._install_worker.isRunning():
            self.log_page.log("warn", "已有安装任务正在进行。")
            self.install_page.set_install_status("已有任务正在运行，请稍后再试", "warn")
            reset = getattr(self.install_page, "cancel_pending_operation", None)
            if callable(reset):
                reset()
            return
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self.log_page.log("warn", "游戏启动中，暂时不能同时安装。")
            self.install_page.set_install_status("已有任务正在运行，请稍后再试", "warn")
            reset = getattr(self.install_page, "cancel_pending_operation", None)
            if callable(reset):
                reset()
            return

        values = self.settings_page.values()
        game_dir = Path(values["game_dir"])
        try:
            game_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.log_page.log("error", f"无法创建游戏目录：{exc}")
            self.install_page.set_install_status("游戏目录不可写", "error")
            return

        payload = {"mc_dir": str(game_dir), "version_id": version_id}
        self.tabs.setCurrentWidget(self.install_page)
        self.log_page.log("info", "────────────  官方源安装  ────────────")
        self.log_page.log("info", f"版本：{version_id} · 目录：{game_dir}")
        self.log_page.log("event", "仅访问 piston-meta.mojang.com 与 Mojang 官方资源 CDN")

        if hasattr(self, "loading_overlay"):
            self.loading_overlay.show_loading(f"正在下载 {version_id}…")
        self._install_reported = False
        self._last_install_percent = -1
        self._install_completed_version = ""
        worker = InstallWorker(self.client, payload, self)
        worker.event.connect(self._on_install_event)
        worker.finished_with.connect(self._on_install_finished)
        worker.failed.connect(self._on_install_failed)
        worker.finished.connect(lambda: self._install_worker_finished(worker))
        self._install_worker = worker
        self.install_page.set_installing(True, version_id)
        self._set_task_busy(True)
        worker.start()

    def _on_install_event(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        etype = str(event.get("type", "raw"))
        if etype == "status":
            text = str(event.get("text", ""))
            self.install_page.set_install_status(text, "running")
            self.log_page.log("info", f"[安装] {text}")
        elif etype == "progress":
            done = int(event.get("done", 0))
            total = int(event.get("total", 0))
            current = str(event.get("current", ""))
            self.install_page.set_install_progress(done, total, current)
            percent = int(done * 100 / total) if total > 0 else 0
            if percent >= self._last_install_percent + 10 or (total > 0 and done == total):
                self._last_install_percent = percent
                self.log_page.log("muted", f"[安装] {done}/{total} · {current}")
        elif etype == "log":
            self.log_page.log("info", f"[安装] {event.get('text', '')}")
        elif etype == "error":
            self._install_reported = True
            message = str(event.get("message", "安装失败"))
            self.install_page.set_install_status(message, "error")
            self.log_page.log("error", f"[安装] {message}")
        elif etype == "done":
            self._install_reported = True
            data = event.get("data")
            version = ""
            files = 0
            if isinstance(data, dict):
                version = str(data.get("version", ""))
                files = int(data.get("files", 0) or 0)
            self._install_completed_version = version
            if version:
                self.config.last_version = version
            self.install_page.set_install_status(
                f"安装完成：{version or '版本'}，共 {files} 个文件", "success"
            )
            self.log_page.log("success", f"[安装] 完成 {version}，共 {files} 个文件")
            QTimer.singleShot(600, self.refresh_versions)
        else:
            self.log_page.log("muted", f"[安装] {json.dumps(event, ensure_ascii=False)}")

    def _on_install_finished(self, code: int) -> None:
        self._set_task_busy(False)
        if hasattr(self, "loading_overlay"):
            self.loading_overlay.stop()
        self.install_page.set_installing(False)
        if not self._install_reported:
            self._install_reported = True
            if code == 0:
                self.install_page.set_install_status("安装进程结束", "success")
                self.log_page.log("success", "[安装] 内核进程结束（exit 0）")
            else:
                self.install_page.set_install_status(f"安装失败（exit {code}）", "error")
                self.log_page.log("error", f"[安装] 内核进程结束，退出码 {code}")
        if self._install_completed_version:
            self._save_config(silent=True)

    def _on_install_failed(self, message: str) -> None:
        self._set_task_busy(False)
        if hasattr(self, "loading_overlay"):
            self.loading_overlay.stop()
        self._install_reported = True
        self.install_page.set_installing(False)
        self.install_page.set_install_status("安装失败", "error")
        self.log_page.log("error", f"[安装] 内核调用失败：{message}")

    def _install_worker_finished(self, worker: InstallWorker) -> None:
        if self._install_worker is worker:
            self._install_worker = None
        worker.deleteLater()

    # --------------------------------------------------------------- account
    def _refresh_account_ui(self) -> None:
        if self.account is None:
            self.account_button.setText("未登录")
            self.account_button.setToolTip("点击使用 Microsoft 账号登录")
        else:
            self.account_button.setText(self.account.name)
            self.account_button.setToolTip(f"{self.account.name}\n{self.account.uuid}")
        self.settings_page.set_account(self.account)
        self.start_page.set_account(self.account)

    def open_account(self) -> None:
        dialog = AccountDialog(
            self, self.config.microsoft_client_id or DEFAULT_MS_CLIENT_ID, self.account
        )
        dialog.logged_in.connect(self._on_account_login)
        dialog.logged_out.connect(self.logout_account)
        self.run_dialog(dialog, "Microsoft 正版登录")

    def _on_account_login(self, account) -> None:
        self.account = account
        try:
            save_account(account)
        except OSError as exc:
            self.log_page.log("warn", f"保存登录信息失败：{exc}")
        self._refresh_account_ui()
        self.log_page.log("success", f"正版登录成功：{account.name}（{account.uuid}）")

    def logout_account(self) -> None:
        clear_account()
        self.account = None
        self._refresh_account_ui()
        self.log_page.log("info", "已退出 Microsoft 正版账号。")

    def _ensure_account(self):
        decision = self._account_decision
        if decision is not None:
            # A finished background refresh already decided once; reuse it so
            # the launch is not blocked a second time.
            self._account_decision = None
            return decision or None

        if self.account is None:
            self.log_page.log("info", "需要完成 Microsoft 正版登录后才能启动。")
            self.open_account()
            return self.account

        if not self.account.expired():
            return self.account

        if self._account_refresh_pending:
            return None

        self.log_page.log("info", f"正版登录即将过期，正在刷新 {self.account.name}…")
        account = self.account
        self._account_refresh_pending = True
        # The Mojang refresh is up to six HTTPS round trips with 30 s timeouts
        # each, so it must never run on the GUI thread.
        start_task(
            self,
            lambda progress, cancelled: self._refresh_account_blocking(account),
            on_done=self._on_account_refreshed,
            on_failed=self._on_account_refresh_failed,
        )
        return None

    @staticmethod
    def _refresh_account_blocking(account):
        """Run the Mojang refresh off the GUI thread, keeping the error kind.

        The HTTPS/error-classification work lives in
        :mod:`launcher.services.account_refresh` so it can be tested without a
        window; this shim keeps the worker's ``(progress, cancelled)`` contract.
        """
        return account_refresh.refresh_off_thread(account)

    def _on_account_refreshed(self, result) -> None:
        kind, payload = result
        if kind == "ok":
            account = payload
            try:
                save_account(account)
            except OSError as exc:
                self.log_page.log("warn", f"保存刷新后的登录信息失败：{exc}")
            self.account = account
            self._refresh_account_ui()
            self.log_page.log("success", f"正版登录已刷新：{account.name}")
            self._account_decision = account
        elif kind == "network":
            self._on_account_refresh_network_error(payload)
        elif kind == "auth":
            self._on_account_refresh_auth_error(payload)
        else:
            self.log_page.log("error", f"刷新正版登录失败：{payload}")
            self._account_decision = self.account if self.account is not None else False
        self._finish_account_refresh()

    def _on_account_refresh_failed(self, message: str) -> None:
        self.log_page.log("error", f"刷新正版登录失败：{message}")
        self._account_decision = self.account if self.account is not None else False
        self._finish_account_refresh()

    def _on_account_refresh_network_error(self, exc: str) -> None:
        self._account_decision = False
        if not self.settings_page.cached_login_enabled():
            self.log_page.log(
                "warn",
                f"网络不可用，且“断网缓存登录”未开启（开发者选项默认关闭）：{exc}",
            )
            self.log_page.log(
                "muted",
                "如需断网调试，请在开发者选项中手动开启缓存登录；账号信息已保留。",
            )
            return
        if self.account is not None and self.account.within_cache(30):
            self._account_decision = self.account
            self.log_page.log(
                "warn",
                f"网络不可用，使用本地缓存的正版凭证（30 天内有效）：{exc}",
            )
            self.log_page.log(
                "muted", "缓存凭证仅用于断网时的单人游戏，联网后会自动重新校验。"
            )
            QMessageBox.warning(
                self,
                "使用本地缓存登录",
                "当前无法连接 Microsoft 正版服务，正在使用 30 天内的本地加密缓存凭证。\n"
                "缓存凭证仅用于断网单人游戏；联网后请重新校验正版登录。",
            )
        else:
            self.log_page.log("error", f"网络不可用且缓存已超过 30 天：{exc}")
            clear_account()
            self.account = None
            self._refresh_account_ui()
            self.open_account()

    def _on_account_refresh_auth_error(self, exc: str) -> None:
        self.log_page.log("error", f"刷新正版登录失败：{exc}")
        clear_account()
        self.account = None
        self._refresh_account_ui()
        self.log_page.log("info", "请重新完成 Microsoft 登录。")
        self.open_account()
        self._account_decision = False

    def _finish_account_refresh(self) -> None:
        self._account_refresh_pending = False
        resume = self._pending_launch
        self._pending_launch = None
        self._preparing = False
        if resume is not None:
            resume()

    # ---------------------------------------------------- 纯净/模组一键秒切
    def _sync_mods_switch(self, game_dir: str) -> None:
        """Mirror the mods folder state onto the start-page switch."""
        if game_dir and Path(game_dir).is_dir():
            enabled = mods_service.mods_enabled(game_dir)
            self.start_page.set_mods_state(enabled, 0, available=True)
        else:
            self.start_page.set_mods_state(False, 0, available=False)

    def _on_mods_toggle_requested(self, enabled: bool) -> None:
        """Bulk rename every JAR: .jar ⇄ .jar.disabled (fast, off the GUI thread)."""
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self.log_page.log("warn", "游戏运行中，不能切换纯净/模组模式。")
            self.start_page.set_mods_state(not enabled)
            return
        if self._preparing:
            self.log_page.log("warn", "有任务正在进行，请稍后再切换纯净/模组模式。")
            self.start_page.set_mods_state(not enabled)
            return
        game_dir = self._resolve_game_dir()
        if game_dir is None or not game_dir.is_dir():
            self.start_page.set_mods_state(False, 0, available=False)
            self.log_page.log("warn", "尚未选择版本，无法切换纯净/模组模式。")
            return

        def work(progress, cancelled):
            return mods_service.set_all_mods_enabled(game_dir, enabled)

        def on_done(result) -> None:
            counts = result if isinstance(result, dict) else {}
            changed = int(counts.get("changed") or 0)
            conflicts = int(counts.get("conflicts") or 0)
            errors = int(counts.get("errors") or 0)
            bits = [f"{changed} 个 Mod 已{'启用' if enabled else '禁用'}"]
            if conflicts:
                bits.append(f"{conflicts} 个重名跳过")
            if errors:
                bits.append(f"{errors} 个失败")
            self.log_page.log("success", "[纯净/模组] " + "，".join(bits))
            self._sync_mods_switch(str(game_dir))
            self.start_page.set_mods_state(enabled, changed, available=True)
            reload = getattr(getattr(self.toolbox_page, "mods_tab", None), "reload", None)
            if callable(reload):
                try:
                    reload(silent=True)
                except Exception:  # 列表刷新失败不影响开关本身
                    pass

        def on_failed(message: str) -> None:
            self.log_page.log("error", f"切换纯净/模组失败：{message}")
            self._sync_mods_switch(str(game_dir))

        start_task(self, work, on_done=on_done, on_failed=on_failed)

    # -------------------------------------------------------------- toolbox
    def open_toolbox(self) -> None:
        self.tabs.setCurrentWidget(self.toolbox_page)

    def stop_launch(self) -> None:
        self._stop_requested = True
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self.log_page.log("warn", "正在终止内核进程…")
            self._launch_worker.stop()

    # ------------------------------------------------- 后台冻结 (4.5 补充)
    def _freeze_background(self) -> None:
        """Suspend user-selected high-occupancy programs while the game runs.

        纯兜底实现: 任何一步失败都只记 log, 绝不影响游戏启动。 但失败必须让
        用户看得见, 不再"勾了开关却静默没冻结"。
        """
        if not self.capabilities.supports("process_freeze"):
            if getattr(self.config, "freeze_background", False):
                self.log_page.log("warn", "当前平台暂不支持进程冻结，已跳过。")
            return
        try:
            enabled = bool(getattr(self.config, "freeze_background", False))
            targets = process_guard.parse_targets(
                str(getattr(self.config, "freeze_targets", "") or "")
            )
            if not enabled:
                return
            if not targets:
                self.log_page.log(
                    "warn",
                    "已勾选进程冻结，但未填写目标进程名，本次没有冻结任何程序。",
                )
                return
            if self._frozen_pids:
                self.log_page.log("warn", "已有被冻结的后台进程，跳过重复冻结。")
                return
            failures: list[str] = []
            pids = process_guard.suspend_targets(targets, failures=failures)
            self._frozen_pids = pids
            if pids:
                names = process_guard.names_for(pids)
                self.log_page.log(
                    "event",
                    f"已冻结 {len(pids)} 个后台进程：" + "、".join(names[:8]),
                )
            else:
                self.log_page.log(
                    "warn",
                    "后台进程冻结未生效：没有找到可挂起的目标进程（"
                    + "、".join(targets[:8])
                    + "）。",
                )
            if failures:
                self.log_page.log(
                    "warn", "部分进程冻结失败：" + "；".join(failures[:5])
                )
        except Exception as exc:  # noqa: BLE001 - 兜底, 绝不能打断启动
            self.log_page.log("warn", f"后台程序冻结失败（不影响启动）：{exc}")

    def _unfreeze_background(self) -> None:
        pids = list(self._frozen_pids)
        self._frozen_pids = []
        if not pids:
            return
        try:
            failures: list[str] = []
            resumed = process_guard.resume_pids(pids, failures=failures)
            if resumed:
                self.log_page.log("event", f"已解冻 {resumed} 个后台进程")
            if resumed < len(pids):
                self.log_page.log(
                    "warn",
                    f"有 {len(pids) - resumed} 个后台进程未能解冻；"
                    "若它们已退出可忽略，否则请在任务管理器检查。",
                )
            if failures:
                self.log_page.log(
                    "warn", "部分进程解冻失败：" + "；".join(failures[:5])
                )
        except Exception as exc:  # noqa: BLE001 - 解冻失败也不能抛出
            self.log_page.log("warn", f"后台程序解冻失败：{exc}")

    # ------------------------------------------------------- 5 分钟时光机
    def _time_machine_game_dir(self) -> Path | None:
        """Canonical game directory shared by snapshot, lookup and rollback."""
        game_dir = self._launch_game_dir
        if game_dir is None:
            return None
        path = Path(game_dir).expanduser()
        return time_machine.resolve_game_dir(path) if path.is_dir() else None

    def _report_time_machine_error(self, message: str, *, dialog: bool = True) -> None:
        """Never hide a time-machine failure behind a silent background thread."""
        self.log_page.log("error", message)
        if dialog:
            QMessageBox.warning(self, "存档时光机", message)

    def _time_machine_tick(self) -> None:
        """Periodic silent snapshot while the game runs (300 s)."""
        game_dir = self._time_machine_game_dir()
        if game_dir is None:
            self._time_machine_timer.stop()
            self.log_page.log("warn", "时光机：当前启动目录不可用，已停止定时快照。")
            return
        if self._time_machine_busy or self._rollback_flow_active:
            return
        self._time_machine_busy = True

        def work(progress, cancelled):
            return time_machine.snapshot(game_dir)

        start_task(
            self,
            work,
            on_done=self._on_time_machine_snapshot,
            on_failed=self._on_time_machine_failed,
        )

    def _on_time_machine_snapshot(self, info) -> None:
        self._time_machine_busy = False
        if info is None:
            self.log_page.log("muted", "时光机：没有可备份的存档（saves 为空）。")
            return
        self.log_page.log("muted", f"时光机：{time_machine.describe(info)}")

    def _on_time_machine_failed(self, message: str) -> None:
        self._time_machine_busy = False
        self._report_time_machine_error(f"时光机定时快照失败：{message}", dialog=False)

    def _force_backup_then_offer(self, reason: str) -> None:
        """Force a snapshot and only prompt for rollback after it succeeds.

        The worker is asynchronous (compress must not block the UI), but the
        order is strict: snapshot completes first, dialog comes second.  The
        service lock also waits for an already-running periodic snapshot.
        """
        if self._rollback_asked or self._rollback_flow_active:
            return
        game_dir = self._time_machine_game_dir()
        if game_dir is None:
            self._report_time_machine_error(
                f"{reason}：无法定位当前游戏的存档目录，未创建强制快照，也不会自动回滚。"
            )
            return
        self._rollback_flow_active = True

        def work(progress, cancelled):
            return time_machine.snapshot(game_dir, crash=True)

        def on_done(info) -> None:
            self._rollback_flow_active = False
            if info is None:
                self._report_time_machine_error(
                    f"{reason}：没有可备份的存档（saves 为空），未创建最新快照，"
                    "本次不会自动弹出回滚。"
                )
                return
            self.log_page.log(
                "warn", f"时光机：已强制保留崩溃现场（{time_machine.describe(info)}）"
            )
            self._offer_rollback(reason)

        def on_failed(message: str) -> None:
            self._rollback_flow_active = False
            self._report_time_machine_error(
                f"{reason}：强制快照失败，未自动弹出回滚。{message}"
            )

        start_task(self, work, on_done=on_done, on_failed=on_failed)

    def _offer_rollback(self, reason: str) -> None:
        """Ask whether to restore the newest pre-crash snapshot."""
        if self._rollback_asked:
            return
        game_dir = self._time_machine_game_dir()
        if game_dir is None:
            self._report_time_machine_error("没有可回滚的存档快照：当前启动目录不可用。")
            return
        try:
            candidate = time_machine.latest_rollback(game_dir)
        except Exception as exc:  # noqa: BLE001 - corrupt manifest must be visible
            self._report_time_machine_error(f"无法读取时光机快照：{exc}")
            return
        if candidate is None:
            self._report_time_machine_error("时光机里还没有可用的回滚快照，无法回滚。")
            return
        self._rollback_asked = True
        answer = QMessageBox.question(
            self,
            "存档时光机",
            f"{reason}。\n\n是否回滚到 {candidate.age_text} 的存档？\n"
            f"回滚目标：{time_machine.describe(candidate)}\n"
            "当前存档会先备份为 saves.pre_rollback_<时间>，可手动恢复。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self.log_page.log("info", "玩家选择不回滚，保留当前存档。")
            return
        self.log_page.log("event", f"开始回滚存档：{time_machine.describe(candidate)}")
        self._restore_when_idle(game_dir, candidate)

    def _restore_when_idle(self, game_dir, candidate, attempts: int = 0) -> None:
        """Rollback needs the game stopped: wait for the worker to settle."""
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self.stop_launch()
            if attempts < 60:
                QTimer.singleShot(
                    250,
                    lambda: self._restore_when_idle(game_dir, candidate, attempts + 1),
                )
            else:
                self.log_page.log("error", "等待游戏退出超时，已取消回滚。")
            return

        def work(progress, cancelled):
            return time_machine.restore_snapshot(game_dir, candidate)

        def on_done(parked) -> None:
            self.log_page.log(
                "success",
                f"存档已回滚到 {candidate.age_text}；原存档保留在 {parked}",
            )
            QMessageBox.information(
                self,
                "回滚完成",
                f"已回滚到 {candidate.age_text} 的存档。\n原存档保留在：\n{parked}",
            )

        def on_failed(message: str) -> None:
            self.log_page.log("error", f"存档回滚失败：{message}")
            QMessageBox.warning(self, "回滚失败", message)

        start_task(self, work, on_done=on_done, on_failed=on_failed)

    def _on_core_event(self, event: dict) -> None:
        if getattr(self, "_launch_overlay_active", False) and hasattr(self, "loading_overlay"):
            self._launch_overlay_active = False
            QTimer.singleShot(650, self.loading_overlay.stop)
        if not isinstance(event, dict):
            return
        etype = str(event.get("type", "raw"))
        if etype == "status" or etype == "log":
            self.log_page.log("info", f"[内核] {event.get('text', '')}")
        elif etype == "progress":
            self.log_page.log(
                "event",
                f"[内核] {event.get('done', 0)}/{event.get('total', 0)} {event.get('current', '')}",
            )
        elif etype == "error":
            self._launch_reported = True
            self.log_page.log("error", f"[内核] {event.get('message', '未知错误')}")
        elif etype == "cnl_guard":
            self.log_page.log(
                "muted",
                f"[CNL] UDP 守护已启用：优化端口 {event.get('optimize_port', '?')} · "
                f"死亡监听 {event.get('death_port', '?')} · "
                f"内存上限 {event.get('mem_limit_mb', '?')} MB",
            )
        elif etype == "cnl_optimize":
            self.log_page.log(
                "warn",
                f"[CNL] 内存超标（{event.get('memory_mb', '?')} MB / "
                f"上限 {event.get('limit_mb', '?')} MB），已通过 UDP 下发 optimize 指令",
            )
        elif etype == "cnl_death":
            self.log_page.log("error", "[CNL] 单人极限模式死亡，守护 Mod 已上报。")
            self._force_backup_then_offer("单人极限模式死亡")
        elif etype == "raw":
            # Java inherits mc_core's stdout; show game console output as plain
            # text instead of dumping a JSON wrapper for every line.
            text = str(event.get("text", "")).rstrip()
            if text:
                self.log_page.log("muted", text)
        elif etype == "done":
            self._launch_reported = True
            data = event.get("data")
            if isinstance(data, dict) and "exit_code" in data:
                code = int(data.get("exit_code", 0))
                self._game_exit_code = code
                if code == 0:
                    self.log_page.log("success", "游戏进程已正常退出（exit 0）")
                elif code == -1:
                    self.log_page.log("error", "启动失败（exit -1）：无法创建游戏进程，请检查 Java 路径。")
                else:
                    self.log_page.log("error", f"游戏进程退出码：{code}")
            else:
                self.log_page.log("success", f"内核返回：{json.dumps(data, ensure_ascii=False)}")
        else:
            self.log_page.log("muted", f"[内核] {json.dumps(event, ensure_ascii=False)}")

    def _on_launch_finished(self, code: int) -> None:
        self._launch_overlay_active = False
        self._time_machine_timer.stop()
        self._unfreeze_background()
        if hasattr(self, "loading_overlay"):
            self.loading_overlay.stop()
        if not self._launch_reported:
            if code == 0:
                self.log_page.log("success", "内核进程结束（exit 0）")
            else:
                self.log_page.log("error", f"内核进程结束，退出码 {code}")
        self._set_running(False)
        # v2.0.12: `code` is the kernel's own return code (always 0 after a
        # launch), while the game's real exit code arrives in the done event.
        # Using the kernel code meant a game crash never reached this branch:
        # no crash analysis, no rollback prompt, no sentinel auto-disable.
        exit_code = self._game_exit_code if self._game_exit_code is not None else code
        if exit_code != 0:
            if not self._stop_requested and exit_code != -1:
                # 注入后异常退出 -> 自动把护航 Mod 改名为 .disabled，
                # 并用 marker 阻止下次自动注入。用户手动"立即安装"才会解除。
                self._auto_disable_sentinel(f"游戏异常退出（exit {exit_code}）")
            QTimer.singleShot(600, self._analyze_crash_after_failure)
            if not self._stop_requested:
                self._force_backup_then_offer("游戏异常退出")

    def _auto_disable_sentinel(self, reason: str) -> None:
        game_dir = self._current_game_dir()
        if game_dir is None:
            return
        if not sentinel_service.active_sentinel(game_dir):
            return
        changed = sentinel_service.auto_disable(
            game_dir, reason, version_id=self._last_launch_version
        )
        if not changed:
            return
        self.log_page.log(
            "warn",
            "检测到护航 Mod 注入后的异常退出，已自动将其改名为 .jar.disabled，"
            "下次启动不再自动注入（可在 设置 → 互联 Mod 手动重新安装）。",
        )
        try:
            self.settings_page.refresh_sentinel_status()
        except Exception:
            pass

    def _current_game_dir(self) -> Path | None:
        """Directory of the launch being diagnosed (isolation aware)."""
        launch_dir = self._launch_game_dir
        if launch_dir is not None and Path(launch_dir).is_dir():
            return Path(launch_dir)
        resolved = self._resolve_game_dir()
        if resolved is not None and resolved.is_dir():
            return resolved
        return None

    def _analyze_crash_after_failure(self) -> None:
        game_dir = self._current_game_dir()
        if game_dir is None:
            return
        analysis = crash_service.analyze_since(game_dir, self._launch_started_at)
        if analysis is None:
            self.log_page.log(
                "muted",
                "没有找到本次启动产生的崩溃报告；可到「百宝箱 → 崩溃诊断」分析 latest.log。",
            )
            return
        self.log_page.log("warn", f"检测到崩溃：{analysis.title}")
        if analysis.suspect_mods:
            self.log_page.log(
                "muted", "可疑 Mod：" + "、".join(analysis.suspect_mods)
            )
        # If the kernel still exited 0 despite a fresh crash report, the report
        # itself is enough evidence that the injected mod must be disabled.
        if not self._stop_requested:
            self._auto_disable_sentinel(f"检测到崩溃报告：{analysis.title}")
        dialog = CrashDialog(self, analysis, game_dir)
        self.run_dialog(dialog, "崩溃诊断")

    def _on_launch_failed(self, message: str) -> None:
        self._launch_overlay_active = False
        self._time_machine_timer.stop()
        self._unfreeze_background()
        if hasattr(self, "loading_overlay"):
            self.loading_overlay.stop()
        self._launch_reported = True
        self.log_page.log("error", f"内核调用失败：{message}")
        self._set_running(False)
        QTimer.singleShot(600, self._analyze_crash_after_failure)

    def _launch_worker_finished(self, worker: LaunchWorker) -> None:
        if self._launch_worker is worker:
            self._launch_worker = None
        worker.deleteLater()

    def _set_running(self, running: bool) -> None:
        has_version = self.version_list.current_data() is not None
        self.launch_button.setEnabled(not running and has_version)
        self.launch_button.setText("启动中…" if running else "▶   启动游戏")
        self.start_page.set_running(running)
        self.stop_button.setVisible(running)
        self.log_page.set_running(running)

    # --------------------------------------------------------------- theme
    def _on_theme_changed(self, key: str) -> None:
        """Legacy theme signal kept for compatibility with older widgets."""
        style = key if key in ("liquid", "frosted", "html") else "liquid"
        self.settings_page.set_theme_key(style)
        self._apply_appearance()
        self._save_config(silent=True)

    def _debug_status(self, text: str) -> None:
        label = getattr(self.settings_page, "debug_status", None)
        if label is not None:
            label.setText(text)

    def _export_log_records(self) -> None:
        """Save every launcher log record to a user-chosen file."""
        view = self.log_page.log_view
        stamp = time.strftime("%Y%m%d-%H%M%S")
        chosen, _filters = QFileDialog.getSaveFileName(
            self,
            "导出日志",
            str(logs_dir() / f"launcher-log-{stamp}.txt"),
            "文本文件 (*.txt);;所有文件 (*)",
        )
        if not chosen:
            self.log_page.log("muted", "[调试] 已取消导出日志。")
            self._debug_status("已取消导出日志")
            return
        target = Path(chosen)
        count = view.record_count()
        header = (
            f"{APP_NAME} {APP_VERSION} 启动器日志导出\n"
            f"导出时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"记录范围：启动器日志全部 {count} 条（不含游戏 latest.log）\n"
            f"{'-' * 60}\n"
        )
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(header + view.export_text() + "\n", encoding="utf-8")
            self.log_page.log("success", f"[调试] 日志已导出（{count} 条）：{target}")
            self._debug_status(f"日志已导出：{target.name}")
        except OSError as exc:
            self.log_page.log("error", f"[调试] 导出日志失败：{exc}")
            self._debug_status(f"导出失败：{exc}")

    def _on_animation_speed_changed(self, speed: float) -> None:
        self.config.animation_speed = anim.set_speed(speed)
        self._save_config(silent=True)
        self.log_page.log("muted", f"动画速度已调整为 {self.config.animation_speed:.2f}x")

    # ----------------------------------------------------------- appearance
    def _apply_appearance(self) -> None:
        values = self.settings_page.values()
        style = str(values.get("ui_style") or "liquid")
        profiles = values.get("theme_profiles") or {}
        profile = profiles.get(style) if isinstance(profiles, dict) else None
        if not isinstance(profile, dict):
            profile = {}
        base = str(profile.get("base") or ("light" if style in ("frosted", "html") else "dark"))
        primary = str(profile.get("primary") or "#4f8cff")
        accent = str(profile.get("accent") or "#7b5cff")
        anim.set_loading_enabled(bool(values.get("loading_animation", True)))
        glass = bool(profile.get("glass", True))
        system_blur = bool(profile.get("system_blur", True))
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, style, base, primary, accent)
        self.backdrop.set_theme(base)
        apply_window_effects(self, base)
        blur_value = int(profile.get("blur", 26) or 0)
        # Liquid glass leans on a much deeper blur than the slider's raw value
        # so it reads as iOS/macOS vibrancy rather than a light frost.
        effective_blur = blur_value
        if style == "liquid" and glass:
            effective_blur = int(round(blur_value * 1.8))
        acrylic_ok = apply_acrylic(
            self,
            system_blur,
            tint=theme_colors_bg(base),
            alpha=min(185, 55 + blur_value) if glass else 45,
        )
        use_system_blur = system_blur and acrylic_ok
        if system_blur and not acrylic_ok:
            apply_acrylic(self, False)
        self.backdrop.apply_settings(
            image_path=str(profile.get("background") or ""),
            glass=glass,
            blur=effective_blur,
            dim=int(profile.get("dim", 42) or 0),
            theme_key=base,
            system_blur=use_system_blur,
        )
        for frame in self.findChildren(GlassFrame):
            frame.update()
        # Thin line icons belong to the flat HTML style only.
        self.tabs.set_tab_icons(style == "html")
        launch_button = getattr(self, "launch_button", None)
        sync_flat = getattr(launch_button, "sync_flat_style", None)
        if callable(sync_flat):
            sync_flat()
        self.tabs.tab_bar.update()
        self.tabs.stack.update()
        self.version_list.viewport().update()
        self.log_page.log_view.refresh_theme()
        self.settings_page.refresh_appearance_theme()
        self.update()

    def _on_appearance_changed(self) -> None:
        values = self.settings_page.values()
        path = str(values.get("background_image", ""))
        self._apply_appearance()
        if path != self._last_background_path:
            self._last_background_path = path
            if path:
                self.log_page.log("info", f"启动器背景已更新：{path}")
            else:
                self.log_page.log("info", "已恢复内置氛围背景。")
        # Sliders emit on every pixel; debounce the disk write.
        self._appearance_save_timer.start()

    # -------------------------------------------------------------- config
    def _collect_config(self) -> None:
        for key, value in self.settings_page.values().items():
            setattr(self.config, key, value)
        data = self.version_list.current_data()
        if data:
            self.config.last_version = str(data.get("id", ""))

    def _save_config(self, silent: bool = False) -> None:
        if self._appearance_save_timer.isActive():
            self._appearance_save_timer.stop()
        self._collect_config()
        try:
            save_config(self.config)
        except OSError as exc:
            self.log_page.log("warn", f"配置保存失败：{exc}")
            return
        if not silent:
            self.settings_page.flash_saved()

    def _on_settings_saved(self, values: dict) -> None:
        self._save_config()
        if self.settings_page.memory_adjusted():
            self.log_page.log(
                "warn",
                f"最小内存大于最大内存，已自动将 Xms 调整为 {values.get('min_mem', '')}。",
            )
        self.log_page.log("success", "设置已保存。")
        self.log_page.log("muted", f"游戏目录：{values.get('game_dir', '')}")
        resolved_dir = str(self._resolve_game_dir(str(values.get("game_dir", "") or "")) or "")
        self.toolbox_page.set_game_dir(resolved_dir)
        self.toolbox_page.set_current_version(self._selected_version_id())
        self.multiplayer_page.set_game_dir(resolved_dir)
        self.instance_page.set_active_dir(values.get("game_dir", ""))
        self.start_page.set_environment(
            str(values.get("java_path", "") or ""),
            f"{values.get('max_mem', '自动')} / {values.get('min_mem', '自动')}",
        )
        self.refresh_versions()

    def _on_developer_unlocked(self) -> None:
        self.log_page.log(
            "success", "开发者模式已解锁（仅本次运行有效，关闭启动器后自动关闭）。"
        )

    def _on_developer_state_changed(self) -> None:
        self.dev_state = self.settings_page.developer_state()
        try:
            dev_state.save_state(self.dev_state)
        except OSError as exc:
            self.log_page.log("warn", f"开发者状态保存失败：{exc}")

    # --------------------------------------------------------------- close
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._place_size_grip()
        self._apply_appearance()
        QTimer.singleShot(0, lambda: apply_window_effects(self, self.config.theme))

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        # Never leave an EasyTier child process behind after the launcher goes.
        try:
            self.multiplayer_page.shutdown()
        except Exception:  # noqa: BLE001 - shutdown must not block closing
            pass
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self._launch_worker.stop()
            self._launch_worker.wait(2000)
        if self._install_worker is not None and self._install_worker.isRunning():
            self._install_worker.stop()
            self._install_worker.wait(2000)
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_worker.wait(1500)
        cancel_tasks(self, timeout=3.0)
        self._unfreeze_background()
        self._save_config(silent=True)
        # Never leave developer mode or offline login enabled on disk.
        self.dev_state = dev_state.reset_state()
        super().closeEvent(event)
