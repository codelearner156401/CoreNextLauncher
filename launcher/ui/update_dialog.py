"""Update dialog: show the changelog and send the user to the download page.

The launcher no longer swaps its own executable; the manifest points at a
published build and the dialog simply hands that URL to the browser.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from ..constants import APP_VERSION
from ..services.update_feed import UpdateRelease


class UpdateDialog(QDialog):
    """Changelog + download hand-off for a newer release."""

    def __init__(self, parent, release: UpdateRelease, on_log=None) -> None:
        super().__init__(parent)
        self.release = release
        self.on_log = on_log
        self.setObjectName("ToolboxDialog")
        self.setWindowTitle("发现新版本")
        self.resize(680, 520)
        self.setMinimumSize(520, 380)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        title = QLabel(f"发现新版本 v{release.version}")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        meta_bits = [f"当前版本 v{APP_VERSION}"]
        if release.published_at:
            meta_bits.append(f"发布时间 {release.published_at[:10]}")
        meta = QLabel(" · ".join(meta_bits))
        meta.setObjectName("Hint")
        meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(meta)

        self.notes = QTextBrowser()
        self.notes.setObjectName("CrashView")
        self.notes.setOpenExternalLinks(True)
        self.notes.setHtml(self._render_notes(release.changelog))
        layout.addWidget(self.notes, 1)

        if release.mandatory:
            warn = QLabel("此版本为必须更新：旧版本将不再获得支持。")
            warn.setObjectName("Hint")
            layout.addWidget(warn)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.later_button = QPushButton("稍后")
        self.later_button.setObjectName("Ghost")
        self.later_button.clicked.connect(self.reject)
        buttons.addWidget(self.later_button)

        self.download_button = QPushButton("前往下载")
        self.download_button.setObjectName("Primary")
        self.download_button.setEnabled(bool(release.target_url))
        self.download_button.clicked.connect(self.open_download)
        buttons.addWidget(self.download_button)
        layout.addLayout(buttons)

    @staticmethod
    def _render_notes(changelog: str) -> str:
        text = (changelog or "").strip()
        if not text:
            return "<p>此版本没有附带更新说明。</p>"
        # Accept either plain text or ready-made HTML from the manifest.
        if "<" in text and ">" in text:
            return text
        escaped = (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\n", "<br>")
        )
        return f'<div style="line-height:1.7">{escaped}</div>'

    def open_download(self) -> None:
        target = self.release.target_url
        if not target:
            return
        QDesktopServices.openUrl(QUrl(target))
        if self.on_log is not None:
            self.on_log("info", f"已打开下载页面：{target}")
        self.accept()
