"""Non-modal in-window loading overlay using the fixed thin-line C widget.

The overlay fades in when work starts and fades out when it stops. Hiding is
always terminal and immediate: the widget is removed from the paint stack
(WA_DontShowOnScreen) and its opacity effect is released, so a finished load can
never leave a translucent sheet floating above the list behind it.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QWidget

from .. import anim
from .loading_widget import LineCLoading

FADE_IN_MS = 180
FADE_OUT_MS = 200
TOP_LAYER = 1000


class LoadingOverlay(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setVisible(False)
        # A hidden-but-still-composited child was the source of the ghost trails,
        # so the widget is taken out of the paint stack while idle.
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.__raise_layer()
        self._text = "正在加载…"
        self.line = LineCLoading(self)
        self.label = QLabel(self._text, self)
        self.label.setObjectName("InstallStatus")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._fade.finished.connect(self._on_fade_finished)
        self._hiding = False

    def __raise_layer(self) -> None:
        """Sit above every sibling so the sheet covers the page while it shows."""
        self.setProperty("layer", "overlay")
        self.raise_()

    # ---------------------------------------------------------------- public
    def is_loading(self) -> bool:
        return self.isVisible() and not self._hiding

    def show_loading(self, text: str = "正在加载…") -> None:
        if not anim.loading_enabled():
            self._hide_now()
            return
        self._text = text
        self.label.setText(text)
        self._layout_children()
        self._hiding = False
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
        self.setVisible(True)
        self.raise_()
        if self.graphicsEffect() is not self._effect:
            # _hide_now released the effect; give the fade a fresh one.
            self._effect = QGraphicsOpacityEffect(self)
            self._fade.setTargetObject(self._effect)
            self.setGraphicsEffect(self._effect)
        self._fade.stop()
        self._effect.setOpacity(0.0)
        self._fade.setDuration(anim.ms(FADE_IN_MS))
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()

    def stop(self) -> None:
        """Idempotent: repeated calls never queue a second fade or hide."""
        if self._hiding or not self.isVisible():
            return
        self._hiding = True
        self._fade.stop()
        self._fade.setDuration(anim.ms(FADE_OUT_MS))
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.start()

    # --------------------------------------------------------------- private
    def _on_fade_finished(self) -> None:
        if self._hiding:
            self._hide_now()

    def hide_now(self) -> None:
        """Public terminal hide: no fade, effect released, pixels gone."""
        self._hide_now()

    def _hide_now(self) -> None:
        """Terminal cleanup: no animation, no effect, no painted pixels left."""
        self._hiding = False
        self._fade.stop()
        if self._effect.opacity() != 1.0:
            self._effect.setOpacity(1.0)
        # Drop the effect entirely: a lingering QGraphicsOpacityEffect keeps the
        # widget in the compositing pass and produced the ghost trails.
        self.setGraphicsEffect(None)
        self.setVisible(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.line.stop()

    def _layout_children(self) -> None:
        self.line.setFixedSize(120, 150)
        self.line.move((self.width() - 120) // 2, (self.height() - 190) // 2)
        self.label.setGeometry(0, self.height() // 2 + 56, self.width(), 26)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_children()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 55))
        painter.end()
