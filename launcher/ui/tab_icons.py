"""Thin line icons for the main tab bar (HTML flat theme only).

Everything is a 24x24 Lucide/Feather-style path drawn with a 1.7px stroke and
round caps, rendered through QSvgRenderer so the glyphs stay crisp on HiDPI
displays without shipping bitmap assets.

The icons are deliberately monochrome grey: they are wayfinding, not decoration,
and the glass themes keep their original text-only tab strip.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# Icon colour tracks the muted text colour of the flat theme.
ICON_COLOR = "#8a919b"
ICON_SIZE = 15

_PATHS: dict[str, str] = {
    # 启动 — play triangle
    "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
    # 实例 — stacked layers
    "layers": (
        '<polygon points="12 2 2 7 12 12 22 7 12 2"/>'
        '<polyline points="2 17 12 22 22 17"/>'
        '<polyline points="2 12 12 17 22 12"/>'
    ),
    # 下载 / 安装 — arrow into a tray
    "download": (
        '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>'
        '<polyline points="7 10 12 15 17 10"/>'
        '<line x1="12" y1="15" x2="12" y2="3"/>'
    ),
    # 百宝箱 — briefcase
    "toolbox": (
        '<rect x="2" y="7" width="20" height="14" rx="2"/>'
        '<path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/>'
    ),
    # 联机 — two users
    "users": (
        '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/>'
        '<circle cx="9" cy="7" r="4"/>'
        '<path d="M22 21v-2a4 4 0 0 0-3-3.87"/>'
        '<path d="M16 3.13a4 4 0 0 1 0 7.75"/>'
    ),
    # 日志 — terminal prompt
    "terminal": (
        '<polyline points="4 17 10 11 4 5"/>'
        '<line x1="12" y1="19" x2="20" y2="19"/>'
    ),
    # 设置 — sliders
    "settings": (
        '<line x1="4" y1="21" x2="4" y2="14"/>'
        '<line x1="4" y1="10" x2="4" y2="3"/>'
        '<line x1="12" y1="21" x2="12" y2="12"/>'
        '<line x1="12" y1="8" x2="12" y2="3"/>'
        '<line x1="20" y1="21" x2="20" y2="16"/>'
        '<line x1="20" y1="12" x2="20" y2="3"/>'
        '<line x1="1" y1="14" x2="7" y2="14"/>'
        '<line x1="9" y1="8" x2="15" y2="8"/>'
        '<line x1="17" y1="16" x2="23" y2="16"/>'
    ),
    # Fallback so an unknown tab still renders something sane.
    "dot": '<circle cx="12" cy="12" r="3"/>',
}

# Tab label -> icon key. Labels are the ones main_window passes to addTab().
LABEL_ICONS: dict[str, str] = {
    "启动": "play",
    "实例": "layers",
    "下载 / 安装": "download",
    "百宝箱": "toolbox",
    "联机": "users",
    "日志": "terminal",
    "设置": "settings",
}


def svg_markup(key: str, color: str = ICON_COLOR) -> str:
    body = _PATHS.get(key, _PATHS["dot"])
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        'viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.7" stroke-linecap="round" '
        f'stroke-linejoin="round">{body}</svg>'
    )


def icon_for(key: str, size: int = ICON_SIZE, color: str = ICON_COLOR) -> QIcon:
    """Render one line icon into a QIcon sized for a tab bar."""
    renderer = QSvgRenderer(QByteArray(svg_markup(key, color).encode("utf-8")))
    # Draw at 2x and tag the ratio so the stroke stays hairline-crisp on HiDPI.
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(float(scale))
    return QIcon(pixmap)


def icon_for_label(label: str, size: int = ICON_SIZE) -> QIcon:
    return icon_for(LABEL_ICONS.get(label, "dot"), size=size)


def empty_icon() -> QIcon:
    return QIcon()


def icon_size() -> QSize:
    return QSize(ICON_SIZE, ICON_SIZE)
