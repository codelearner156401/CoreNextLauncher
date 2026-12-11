"""Background task helper used by the 百宝箱 and settings pages."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QWidget

_ACTIVE: set[Task] = set()

# v2.0.11 并发幽灵 Bug: 下载类任务运行时，注册一个全局 lock 回调，让主窗口
# 禁用所有 Tab 切换与下载按钮，任务结束再恢复。回调由 MainWindow 注册一次，
# 用引用计数支持多个任务重叠，先完成后恢复。
_BUSY_HOOK: Callable[[bool], None] | None = None
_BUSY_COUNT = 0


def register_busy_hook(hook: Callable[[bool], None] | None) -> None:
    """Register (or clear) the single lock callback, e.g. from MainWindow."""
    global _BUSY_HOOK, _BUSY_COUNT
    _BUSY_HOOK = hook
    if hook is None:
        _BUSY_COUNT = 0


def busy_tasks() -> int:
    """How many download-locked tasks are still running (diagnostics)."""
    return _BUSY_COUNT


class Task(QThread):
    """Run a blocking function with progress callbacks off the GUI thread.

    ``function(progress, is_cancelled)`` receives a ``progress(message, done,
    total)`` callback and a cancellation predicate matching the service layer.
    """

    progressed = Signal(str, int, int)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, function: Callable[[Callable, Callable], Any], parent=None) -> None:
        super().__init__(parent)
        self._function = function
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            result = self._function(self.progressed.emit, self._cancel.is_set)
        except Exception as exc:  # surfaced through the caller's status label
            if not self._cancel.is_set():
                self.failed.emit(str(exc) or exc.__class__.__name__)
            return
        if not self._cancel.is_set():
            self.succeeded.emit(result)


def start_task(
    owner: QWidget,
    function: Callable[[Callable, Callable], Any],
    *,
    on_done: Callable[[Any], None] | None = None,
    on_failed: Callable[[str], None] | None = None,
    on_progress: Callable[[str, int, int], None] | None = None,
    busy: bool = False,
) -> Task:
    """Start *function* in a ``Task`` kept alive by *owner* until it ends.

    ``busy=True`` marks a download/install task: the registered busy hook runs
    while it is alive so the UI can block tab switches and download buttons.
    """
    task = Task(function, owner)
    if on_progress is not None:
        task.progressed.connect(on_progress)
    if on_done is not None:
        task.succeeded.connect(on_done)
    if on_failed is not None:
        task.failed.connect(on_failed)

    tasks = getattr(owner, "_tasks", None)
    if tasks is None:
        tasks = set()
        owner._tasks = tasks
    tasks.add(task)
    _ACTIVE.add(task)

    global _BUSY_COUNT
    if busy and _BUSY_HOOK is not None:
        _BUSY_COUNT += 1
        _BUSY_HOOK(True)

    def cleanup() -> None:
        nonlocal busy
        global _BUSY_COUNT
        tasks.discard(task)
        _ACTIVE.discard(task)
        if busy and _BUSY_HOOK is not None:
            _BUSY_COUNT = max(0, _BUSY_COUNT - 1)
            if _BUSY_COUNT == 0:
                _BUSY_HOOK(False)
        task.deleteLater()

    task.finished.connect(cleanup)
    task.start()
    return task


def cancel_tasks(owner: QWidget, timeout: float = 2.0) -> None:
    """Cancel this owner's tasks and wait briefly so Qt can destroy them."""
    tasks = list(getattr(owner, "_tasks", set()))
    if not tasks:
        return
    for task in tasks:
        task.cancel()
    deadline = time.monotonic() + timeout
    for task in tasks:
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        try:
            task.wait(remaining)
        except RuntimeError:
            pass


def shutdown_tasks(timeout: float = 6.0) -> None:
    """Stop every background task before the Qt application exits.

    A QThread that is still running when its QObject is destroyed aborts the
    process, so this is best-effort: cancel, wait for the shared deadline, and
    only terminate a thread that ignored cancellation.
    """
    tasks = list(_ACTIVE)
    for task in tasks:
        task.cancel()
    deadline = time.monotonic() + timeout
    for task in tasks:
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        try:
            if task.wait(remaining):
                continue
            if task.isRunning():
                task.terminate()
                task.wait(500)
        except RuntimeError:
            continue
