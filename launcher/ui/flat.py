"""Extreme-flat styling for the HTML 界面 style.

The HTML style is deliberately *not* a glass style: no shadows, no blur, no
half-transparent fills and no gradients.  Instead every surface is a plain,
fully opaque colour block with square or 2 px corners.

The base sheet (``resources/themes/<base>.qss``) is written for the glass
styles, so rather than maintaining a second 700-line copy of it, the handful of
rules that carry softness are rewritten here:

* every ``qlinear/radial-gradient`` fill becomes the flat primary colour,
* every ``border-radius`` above 2 px is clamped to 2 px,
* every ``rgba(...)`` / translucent fill becomes an opaque palette colour,
* drop shadows and graphics effects are dropped in code (see
  ``launcher.ui.flat``), because QSS cannot express them.

Everything else (fonts, spacing, states, colours that are already flat) is
inherited unchanged, so the flat style keeps the exact hit areas and layout.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import palette

FLAT_RADIUS = 2

_GRADIENT_RE = re.compile(
    r"(?:qlineargradient|qradialgradient|qconicalgradient)\s*\([^)]*\)",
    re.IGNORECASE,
)
_RADIUS_RE = re.compile(r"border-radius:\s*([\d.]+)px")
_RGBA_RE = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)")
_SHADOW_RE = re.compile(r"^\s*(?:box-shadow|drop-shadow|text-shadow)\s*:.*$", re.IGNORECASE)
_BLUR_RE = re.compile(r"^\s*(?:blur|backdrop-filter)\s*:.*$", re.IGNORECASE)


def _is_light(hex_color: str) -> bool:
    value = hex_color.lstrip("#")
    if len(value) != 6:
        return True
    red, green, blue = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    # Rec. 601 luma; anything brighter than this reads as a light surface.
    return (0.299 * red + 0.587 * green + 0.114 * blue) > 160


def _blend_on(red: int, green: int, blue: int, alpha: float, surface: str) -> str:
    """Composite a translucent colour over an opaque surface colour."""
    base = surface.lstrip("#")
    sr, sg, sb = (int(base[i : i + 2], 16) for i in (0, 2, 4))
    return f"#{round(red * alpha + sr * (1 - alpha)):02x}{round(green * alpha + sg * (1 - alpha)):02x}{round(blue * alpha + sb * (1 - alpha)):02x}"


def flatten_stylesheet(
    text: str,
    primary: str,
    accent: str,
    surface: str,
    text_color: str,
) -> str:
    """Rewrite a glass-oriented sheet into the flat HTML sheet.

    ``surface`` is the opaque colour that translucent fills are composited
    against, and ``text_color`` is used for dark overlays.
    """

    def gradient(match: re.Match[str]) -> str:
        # A gradient is a blend between primary and accent; a flat fill picks
        # the primary so the block stays a single solid colour.
        return primary

    def radius(match: re.Match[str]) -> str:
        try:
            value = float(match.group(1))
        except ValueError:
            return f"border-radius: {FLAT_RADIUS}px"
        return f"border-radius: {min(value, FLAT_RADIUS):g}px"

    def rgba(match: re.Match[str]) -> str:
        red, green, blue = (int(match.group(i)) for i in (1, 2, 3))
        alpha_text = match.group(4)
        alpha = 1.0 if alpha_text is None else min(1.0, max(0.0, float(alpha_text)))
        # White veils lighten the surface, black veils darken it.
        if red >= 248 and green >= 248 and blue >= 248:
            target = surface
        elif red <= 8 and green <= 8 and blue <= 8:
            target = text_color
        else:
            target = surface
        return _blend_on(red, green, blue, alpha, target)

    kept: list[str] = []
    for line in text.splitlines():
        if _SHADOW_RE.match(line) or _BLUR_RE.match(line):
            continue
        kept.append(line)
    text = "\n".join(kept)

    text = _GRADIENT_RE.sub(gradient, text)
    text = _RADIUS_RE.sub(radius, text)
    text = _RGBA_RE.sub(rgba, text)
    return text


def build_flat_sheet(
    base_sheet: str,
    primary: str,
    accent: str,
    surface: str,
    text_color: str,
    muted: str,
    border: str,
    base: str = "light",
) -> str:
    """Return the final flat sheet: rewritten base + explicit flat overrides.

    ``primary`` is the colour the user picked in the 主题调色盘; every other
    accent shade (hover, pressed, label colour) is derived from it here so a
    single stored hex string drives the whole flat theme.
    """
    flat = flatten_stylesheet(base_sheet, primary, accent, surface, text_color)
    shades = palette.palette_for(primary, base)
    on_primary = shades["on_primary"]
    hover = shades["primary_hover"]
    pressed = shades["primary_pressed"]
    # The overrides below make the "flat" contract explicit rather than implied
    # by pattern matching, so a future edit to the base sheet cannot quietly
    # reintroduce rounding onto the HTML style.
    overrides = f"""
/* ------------------------------------------------ HTML flat theme overrides */
/* No shadow, no blur, no translucent fill: only solid blocks and 2px corners. */

QSplitter::handle {{
    background: {border};
}}

QPushButton#LaunchButton,
QPushButton#Primary,
QPushButton#Accent {{
    background: {primary};
    border: none;
    border-radius: {FLAT_RADIUS}px;
    color: {on_primary};
}}

QPushButton#LaunchButton:hover,
QPushButton#Primary:hover,
QPushButton#Accent:hover {{
    background: {hover};
    color: {on_primary};
}}

QPushButton#LaunchButton:pressed,
QPushButton#Primary:pressed,
QPushButton#Accent:pressed {{
    background: {pressed};
    color: {on_primary};
}}

QPushButton#LaunchButton:disabled,
QPushButton#Primary:disabled,
QPushButton#Accent:disabled {{
    background: {border};
    color: {muted};
}}

QProgressBar#InstallProgress::chunk,
QProgressBar#DownloadBar::chunk,
QProgressBar#OptBar::chunk,
QProgressBar::chunk {{
    background: {primary};
    border-radius: {FLAT_RADIUS}px;
}}

QSlider::sub-page:horizontal {{
    background: {primary};
    border-radius: {FLAT_RADIUS}px;
}}

QSlider::handle:horizontal {{
    border: 2px solid {primary};
    border-radius: {FLAT_RADIUS}px;
}}

QTabBar::tab::after,
QTabBar#MainTabBar::tab::after {{
    border-radius: 0px;
}}
"""
    return flat.rstrip() + "\n" + overrides


def sheet_path(base: str) -> Path:
    return (
        Path(__file__).resolve().parent.parent
        / "resources"
        / "themes"
        / f"{base}.qss"
    )
