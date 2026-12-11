"""CoreNextLauncher desktop entry point.

Usage:
    python main.py
    python main.py --game-dir "D:/path/to/.minecraft"
    python main.py --theme light
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# High-DPI settings must be in place before QApplication is constructed.  Qt 6
# enables high-DPI scaling unconditionally, but the default rounding policy can
# round 125%/150% displays to 100%/200%, which makes a 2K/4K UI blurry.
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from launcher import APP_NAME, anim
from launcher.config import load_config, save_config
from launcher.core_client import CoreClient
from launcher.main_window import MainWindow
from launcher.paths import ensure_workspace
from launcher.services import mods as mods_service
from launcher.theme import apply_theme, make_app_icon
from launcher.ui.account_dialog import shutdown_workers
from launcher.ui.eula_dialog import show_legal_gate
from launcher.ui.splash import create_splash
from launcher.ui.tasks import shutdown_tasks


def configure_high_dpi() -> None:
    """Use fractional Windows scaling instead of snapping to 100/200%."""
    try:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    except (AttributeError, RuntimeError):
        # Older Qt builds keep their platform default.
        pass



def _ask_interlink_mod(app: QApplication, config) -> None:
    """First-run: ask once whether to install the bundled CNL Sentinel mod.

    Never blocks startup on a failure, and never asks twice: the answer is
    persisted as ``interlink_asked`` / ``interlink_mod``.
    """
    if getattr(config, "interlink_asked", False):
        return
    try:
        answer = QMessageBox.question(
            None,
            "安装互联 Mod？",
            "是否安装 CNL Sentinel 互联 Mod？\n\n"
            "它随启动器内置，提供内存优化指令接收与单人极限模式死亡保护"
            "（需要 Minecraft 1.21.1 + Fabric + Java 21，其他版本会静默忽略）。\n\n"
            "之后可在 设置 → 互联 Mod 中随时开启、安装或移除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        config.interlink_mod = answer == QMessageBox.StandardButton.Yes
    except Exception:
        config.interlink_mod = False
    config.interlink_asked = True
    try:
        save_config(config)
    except OSError:
        pass
    if config.interlink_mod:
        try:
            game_dir = str(getattr(config, "game_dir", "") or "").strip()
            if game_dir:
                mods_service.ensure_sentinel(game_dir)
        except Exception:
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CoreNextLauncher Minecraft 启动器")
    parser.add_argument("--game-dir", help="覆盖 .minecraft 目录")
    parser.add_argument("--exe", help="覆盖 mc_core.exe 路径")
    parser.add_argument("--theme", choices=("dark", "light"), help="启动时使用的主题")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    configure_high_dpi()
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("CoreNextLauncher")
    app.setStyle("Fusion")
    app.aboutToQuit.connect(shutdown_workers)
    app.aboutToQuit.connect(shutdown_tasks)

    ensure_workspace()
    config = load_config()
    if args.game_dir:
        config.game_dir = str(Path(args.game_dir))
    if args.theme:
        config.ui_style = "html" if args.theme == "light" else "liquid"
    style = config.ui_style
    profile = config.theme_profiles.get(style, {})
    apply_theme(
        app,
        style,
        str(profile.get("base") or ("light" if style in ("frosted", "html") else "dark")),
        str(profile.get("primary") or "#4f8cff"),
        str(profile.get("accent") or "#7b5cff"),
    )
    app.setWindowIcon(make_app_icon())
    # The startup scene obeys the same global switch and speed as every other
    # scene, so the persisted settings are applied before the splash exists.
    anim.set_speed(getattr(config, "animation_speed", 1.0))
    anim.set_loading_enabled(getattr(config, "loading_animation", True))

    # Legal gate: blocks the launcher until the user accepts the disclaimer.
    # Declining calls sys.exit(), so nothing below runs without consent.
    show_legal_gate(app, config)
    _ask_interlink_mod(app, config)

    splash = create_splash(config)
    if splash is not None:
        splash.show()
        app.processEvents()

    client = CoreClient(args.exe) if args.exe else CoreClient()
    window = MainWindow(client, config)
    window.show()
    if splash is not None:
        splash.finish(window)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
