"""First-launch EULA gate.

A modal dialog shown before the main window is usable.  It renders the project's
own DISCLAIMER.md and THIRD_PARTY_NOTICES.md so the text the user agrees to is
exactly the text shipped in the repository (and bundled into the executable).

Declining exits the process; accepting stores ``eula_accepted`` in
launcher_config.json so the gate does not appear again.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

# One-line summary shown above the full text.  These four points are the core
# of what the user is agreeing to; keeping them here (rather than only in the
# markdown) guarantees they are visible even if a file is missing.
KEY_POINTS = (
    "本项目与 Mojang 无关联，未获 Mojang Studios / Microsoft 授权或认可。",
    "不提供盗版、不分发任何受版权保护的 Minecraft 游戏文件，请支持正版。",
    "本项目的代码为 AI 辅助生成，仅供学习与交流使用。",
    "按现状提供，不承担连带责任：开发者不对账号封禁、存档丢失等后果负责。",
)


def project_root() -> Path:
    """Folder holding the bundled legal documents.

    Frozen builds put them next to the executable (PyInstaller onefile extracts
    to ``sys._MEIPASS``), source runs read them from the repository root.
    """
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle)
    return Path(__file__).resolve().parents[2]


def _read_document(name: str) -> str:
    path = project_root() / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return f"（未能找到 {name}，请查阅程序目录中的该文件。）"


def _markdown_to_html(text: str) -> str:
    """Very small Markdown → HTML conversion for the document headings.

    The legal files only use headings, lists, bold and paragraphs, so a full
    parser would be overkill — but rendering them raw in a QTextBrowser looks
    like a wall of '#'.  Anything already-looking like HTML is passed through.
    """

    def inline(line: str) -> str:
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        line = re.sub(r"`(.+?)`", r"<code>\1</code>", line)
        line = re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', line)
        return line

    out: list[str] = []
    in_list = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if re.match(r"^\s*[-*+]\s+", line):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(re.sub(r'^\\s*[-*+]\\s+', '', line))}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if not line.strip():
            continue
        if line.startswith("### "):
            out.append(f"<h3>{inline(line[4:])}</h3>")
        elif line.startswith("## "):
            out.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.startswith(">"):
            out.append(f"<blockquote>{inline(line.lstrip('> '))}</blockquote>")
        elif line.strip() == "---":
            out.append("<hr>")
        elif line.startswith("|"):
            # Tables are not worth rendering here; show the row as plain text.
            cells = [c.strip() for c in line.strip("|").split("|")]
            if any(set(c) <= {"-", ":", " "} and c for c in cells):
                continue
            out.append("<p>" + " · ".join(inline(c) for c in cells) + "</p>")
        else:
            out.append(f"<p>{inline(line)}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def build_document_html() -> str:
    """Combined disclaimer + third-party notices as styled HTML."""
    disclaimer = _markdown_to_html(_read_document("DISCLAIMER.md"))
    notices = _markdown_to_html(_read_document("THIRD_PARTY_NOTICES.md"))
    points = "".join(f"<li>{point}</li>" for point in KEY_POINTS)
    return f"""
<html><head><style>
  body {{ font-family: "Microsoft YaHei UI", "PingFang SC", sans-serif;
          color: #1d1d1f; font-size: 13px; line-height: 1.75; }}
  h1 {{ font-size: 17px; margin: 18px 0 8px; }}
  h2 {{ font-size: 15px; margin: 16px 0 6px; }}
  h3 {{ font-size: 14px; margin: 14px 0 6px; }}
  p  {{ margin: 6px 0; }}
  ul {{ margin: 6px 0 6px 18px; }}
  li {{ margin: 3px 0; }}
  blockquote {{ margin: 10px 0; padding: 10px 14px;
                background: #eef9f9; border-left: 3px solid #77D7D7; }}
  hr {{ border: none; border-top: 1px solid #e5e5e7; margin: 14px 0; }}
  a  {{ color: #4fb5b5; }}
  code {{ background: #f4f4f6; padding: 1px 4px; }}
  .key {{ background: #f4fcfc; border: 1px solid #cfecec;
          border-radius: 8px; padding: 12px 16px; margin: 4px 0 16px; }}
  .key b {{ color: #1d1d1f; }}
</style></head><body>
  <div class="key">
    <b>同意即表示您已阅读并接受以下全部条款：</b>
    <ul>{points}</ul>
  </div>
  {disclaimer}
  <hr>
  {notices}
</body></html>
"""


class EulaDialog(QDialog):
    """Modal first-run agreement gate."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("EulaDialog")
        self.setWindowTitle("用户许可协议与免责声明")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setModal(True)
        self.resize(820, 640)
        self.setMinimumSize(560, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 22)
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(12)
        mark = QLabel("C")
        mark.setObjectName("EulaMark")
        mark.setFixedSize(40, 40)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(mark)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("用户许可协议与免责声明")
        title.setObjectName("PageTitle")
        titles.addWidget(title)
        subtitle = QLabel("首次启动需要确认；确认后会写入配置，以后不再询问。")
        subtitle.setObjectName("Hint")
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)
        layout.addLayout(header)

        self.view = QTextBrowser()
        self.view.setObjectName("EulaView")
        self.view.setOpenExternalLinks(True)
        self.view.setHtml(build_document_html())
        layout.addWidget(self.view, 1)

        self.accept_check = QCheckBox(
            "我已阅读并同意《用户许可协议与免责声明》与《第三方组件声明》"
        )
        layout.addWidget(self.accept_check)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)

        self.decline_button = QPushButton("拒绝并退出")
        self.decline_button.setObjectName("Ghost")
        self.decline_button.clicked.connect(self.reject)
        buttons.addWidget(self.decline_button)

        self.accept_button = QPushButton("同意并继续")
        self.accept_button.setObjectName("Primary")
        self.accept_button.setEnabled(False)
        self.accept_button.clicked.connect(self.accept)
        buttons.addWidget(self.accept_button)
        layout.addLayout(buttons)

        self.accept_check.toggled.connect(self.accept_button.setEnabled)

    def accept(self) -> None:  # noqa: N802 - Qt naming
        if not self.accept_check.isChecked():
            return
        super().accept()

    def reject(self) -> None:  # noqa: N802 - Qt naming
        super().reject()


def show_legal_gate(app, config) -> None:
    """Show the gate before the main window when consent is not yet recorded.

    ``config`` is the already-loaded AppConfig, so accepting writes straight
    back to the same object the main window will use.  Declining exits.
    """
    if getattr(config, "eula_accepted", False) is True:
        return

    dialog = EulaDialog(None)
    dialog.raise_()
    dialog.activateWindow()
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    if not accepted:
        sys.exit(0)

    config.eula_accepted = True
    from ..config import save_config

    try:
        save_config(config)
    except OSError:
        # The gate simply reappears next launch; never block startup on IO.
        pass


def ensure_accepted(parent=None) -> bool:
    """Show the gate when needed; return True when the user has accepted.

    Declining exits the process outright, as required for the legal gate: the
    launcher must not continue in a half-accepted state.
    """
    from ..config import load_config, save_config

    config = load_config()
    if getattr(config, "eula_accepted", False) is True:
        return True

    dialog = EulaDialog(parent)
    app = QApplication.instance()
    if app is not None:
        # Keep the dialog above everything else while it is the only real UI.
        dialog.raise_()
        dialog.activateWindow()
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    if not accepted:
        sys.exit(0)

    config.eula_accepted = True
    try:
        save_config(config)
    except OSError:
        # Never block the app because the file could not be written; the gate
        # simply appears again next launch.
        pass
    return True
