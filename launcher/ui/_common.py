"""Shared building blocks for the tab pages.

Pure helpers (memory-string parsing, formatting), the flat panel / card
factories and the polish shim used by 设置, 下载/安装 and 日志.  Nothing in
here owns widget state, so importing it is free of side effects.
"""

from __future__ import annotations

import ctypes
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .widgets import HoverCard


def _flat_panel() -> tuple[QWidget, QVBoxLayout]:
    """Border-less container: no GlassFrame, no nested "little window" look."""
    panel = QWidget()
    panel.setObjectName("FlatPanel")
    panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    # Extra breathing room between stacked cards (2.0 whitespace pass).
    layout.setSpacing(14)
    return panel, layout


def _card(title: str | None = None, subtitle: str | None = None) -> tuple[HoverCard, QVBoxLayout]:
    frame = HoverCard()
    frame.setObjectName("Card")
    layout = QVBoxLayout(frame)
    # Roomier card padding; the flat style relies on space, not borders.
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(12)
    if title:
        heading = QLabel(title)
        heading.setObjectName("SectionTitle")
        layout.addWidget(heading)
    if subtitle:
        note = QLabel(subtitle)
        note.setObjectName("Muted")
        note.setWordWrap(True)
        layout.addWidget(note)
    return frame, layout


def _field(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("FieldLabel")
    return label


def _tab_scroll(widget: QWidget, name: str, min_height: int) -> QScrollArea:
    """Wrap one tab card in its own scroll area (one per tab, never nested)."""
    area = QScrollArea()
    area.setObjectName(name)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setMinimumHeight(min_height)
    # The card has to grow with the viewport; at its default Preferred policy
    # the scroll area keeps it at the size hint and leaves a blank strip below.
    widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
    area.setWidget(widget)
    return area


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def total_physical_memory_mb() -> int:
    """Return installed physical memory in MiB (Windows GlobalMemoryStatusEx)."""
    if os.name != "nt":
        return 8192
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.ullTotalPhys // (1024 * 1024))
    except Exception:
        pass
    return 8192


def _memory_text(combo: QComboBox) -> str:
    text = combo.currentText().strip()
    if not text or text.lower().startswith("auto") or text.startswith("自动"):
        return "auto"
    text = text.upper()
    if text.isdigit():
        text += "M"
    return text


def _progress_amount(value: int) -> str:
    """Format either a byte counter or a small file counter."""
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MB"
    if value >= 1024:
        return f"{value / 1024:.0f} KB"
    return str(value)


def _memory_mb(value: str) -> int | None:
    text = str(value or "").strip().upper().replace(" ", "")
    if not text or text in {"AUTO", "自动"}:
        return None
    multiplier = 1
    if text.endswith("GB"):
        text, multiplier = text[:-2], 1024
    elif text.endswith("G"):
        text, multiplier = text[:-1], 1024
    elif text.endswith("MB"):
        text = text[:-2]
    elif text.endswith("M"):
        text = text[:-1]
    try:
        megabytes = float(text) * multiplier
    except ValueError:
        return None
    if megabytes < 1:
        return None
    return int(megabytes)


def _normalize_memory_pair(max_mem: str, min_mem: str) -> tuple[str, str, bool]:
    max_mb = _memory_mb(max_mem)
    min_mb = _memory_mb(min_mem)
    if max_mb is not None and min_mb is not None and min_mb > max_mb:
        return max_mem, max_mem, True
    return max_mem, min_mem, False
