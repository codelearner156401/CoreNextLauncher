"""日志 page: the launcher log viewer."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ._common import _repolish
from .widgets import LogView


class LogPage(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 8, 14, 10)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        title = QLabel("运行日志")
        title.setObjectName("SectionTitle")
        toolbar.addWidget(title)
        toolbar.addStretch(1)

        self.auto_check = QCheckBox("自动滚动")
        self.auto_check.setChecked(True)
        self.auto_check.toggled.connect(self._set_auto_scroll)
        toolbar.addWidget(self.auto_check)

        copy_button = QPushButton("复制")
        copy_button.setObjectName("Ghost")
        copy_button.clicked.connect(self.copy_all)
        toolbar.addWidget(copy_button)

        clear_button = QPushButton("清空")
        clear_button.setObjectName("Ghost")
        clear_button.clicked.connect(self.clear_logs)
        toolbar.addWidget(clear_button)
        layout.addLayout(toolbar)

        self.log_view = LogView()
        layout.addWidget(self.log_view, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.state = QLabel("空闲")
        self.state.setObjectName("RunState")
        footer.addWidget(self.state)
        footer.addStretch(1)
        hint = QLabel("mc_core.exe 的 stdout 事件会实时显示在这里")
        hint.setObjectName("FooterHint")
        footer.addWidget(hint)
        layout.addLayout(footer)

    def log(self, level: str, message: str) -> None:
        self.log_view.add(level, message)

    def clear_logs(self) -> None:
        self.log_view.clear_logs()

    def copy_all(self) -> None:
        QApplication.clipboard().setText(self.log_view.toPlainText())

    def _set_auto_scroll(self, enabled: bool) -> None:
        self.log_view.auto_scroll = enabled
        if enabled:
            self.log_view.scroll_to_bottom()

    def set_running(self, running: bool) -> None:
        self.state.setText("运行中…" if running else "空闲")
        self.state.setProperty("state", "running" if running else "")
        _repolish(self.state)
