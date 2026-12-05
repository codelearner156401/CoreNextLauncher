"""Theme palette derivation for the HTML style.

The 主题调色盘 lets the user pick one main colour; everything the flat HTML
style needs (a darker/lighter secondary, a readable text colour on top of the
accent, and the translucent-free shades used for hover/selection) is derived
here so the settings page only has to store a single hex string.

Pure colour math on ``#rrggbb`` strings: no Qt, no widgets, so it is cheap to
call while the user drags the colour picker and easy to unit test.
"""

from __future__ import annotations

import re

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
HEX_SHORT_RE = re.compile(r"^#?([0-9a-fA-F]{3})$")

# WCAG relative luminance thresholds used to decide black vs white text.
_DARK_TEXT = "#0f172a"
_LIGHT_TEXT = "#ffffff"


def normalize_hex(value: object, fallback: str = "#2563eb") -> str:
    """Return ``value`` as a lowercase ``#rrggbb`` string, or ``fallback``."""
    text = str(value or "").strip()
    match = HEX_RE.match(text)
    if match:
        return "#" + match.group(1).lower()
    short = HEX_SHORT_RE.match(text)
    if short:
        digits = "".join(ch * 2 for ch in short.group(1))
        return "#" + digits.lower()
    return fallback.lower()


def _rgb(color: str) -> tuple[int, int, int]:
    value = normalize_hex(color).lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _to_hex(red: float, green: float, blue: float) -> str:
    return f"#{max(0, min(255, round(red))):02x}{max(0, min(255, round(green))):02x}{max(0, min(255, round(blue))):02x}"


def mix(color: str, other: str, ratio: float) -> str:
    """Blend ``ratio`` (0..1) of ``other`` into ``color``."""
    ratio = max(0.0, min(1.0, float(ratio)))
    red, green, blue = _rgb(color)
    ored, ogreen, oblue = _rgb(other)
    return _to_hex(
        red * (1 - ratio) + ored * ratio,
        green * (1 - ratio) + ogreen * ratio,
        blue * (1 - ratio) + oblue * ratio,
    )


def darken(color: str, ratio: float = 0.2) -> str:
    return mix(color, "#000000", ratio)


def lighten(color: str, ratio: float = 0.2) -> str:
    return mix(color, "#ffffff", ratio)


def luminance(color: str) -> float:
    """Relative luminance in 0..1 (sRGB, WCAG definition)."""

    def channel(value: int) -> float:
        scaled = value / 255.0
        return scaled / 12.92 if scaled <= 0.03928 else ((scaled + 0.055) / 1.055) ** 2.4

    red, green, blue = _rgb(color)
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def readable_text(background: str, candidate: str | None = None) -> str:
    """Pick black or white text for ``background``, honouring WCAG AA.

    ``candidate`` is preferred when it already contrasts well; otherwise the
    better of pure black and pure white wins.
    """
    if candidate is not None:
        normalized = normalize_hex(candidate, _LIGHT_TEXT)
        if contrast_ratio(background, normalized) >= 4.5:
            return normalized
    if contrast_ratio(background, _LIGHT_TEXT) >= contrast_ratio(background, _DARK_TEXT):
        return _LIGHT_TEXT
    return _DARK_TEXT


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two colours (1..21)."""
    a, b = luminance(first), luminance(second)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


def ensure_readable(background: str, text: str, minimum: float = 4.5) -> str:
    """Push ``text`` lighter/darker until it contrasts with ``background``.

    The flat text colour is the main one: if the user picks a yellow accent,
    the white label that suits a blue accent becomes unreadable, so it is
    nudged towards black until the WCAG AA ratio is met.
    """
    candidate = text
    if contrast_ratio(background, candidate) >= minimum:
        return candidate
    target = "#ffffff" if luminance(background) < 0.45 else "#000000"
    for step in range(1, 21):
        candidate = mix(text, target, step / 20.0)
        if contrast_ratio(background, candidate) >= minimum:
            return candidate
    return target


def secondary_for(primary: str, base: str = "light") -> str:
    """Derive the secondary (``accent2``) colour from the main colour.

    The flat style uses the secondary for hover borders and pressed states, so
    it only has to be *slightly* different: a shifted hue with the same
    lightness reads as one palette rather than two unrelated colours.
    """
    red, green, blue = _rgb(primary)
    # Rotate the channels: R->B, G->R, B->G.  This keeps the colour in the same
    # family while guaranteeing the two are never identical.
    shifted = _to_hex(blue, red, green)
    if shifted == normalize_hex(primary):
        shifted = _to_hex(red, blue, green)
    ratio = 0.28 if base == "light" else 0.35
    return mix(primary, shifted, ratio)


def shade(color: str, base: str, amount: float) -> str:
    """A hover/selection tint that stays opaque (the flat style forbids alpha)."""
    surface = "#ffffff" if base == "light" else "#0b0e14"
    return mix(color, surface, max(0.0, min(1.0, amount)))


def palette_for(primary: str, base: str = "light") -> dict[str, str]:
    """Everything the HTML theme needs for one main colour."""
    main = normalize_hex(primary)
    secondary = secondary_for(main, base)
    on_main = readable_text(main)
    return {
        "primary": main,
        "accent": secondary,
        "on_primary": on_main,
        "on_accent": readable_text(secondary),
        "primary_hover": darken(main, 0.12) if base == "light" else lighten(main, 0.12),
        "primary_pressed": darken(main, 0.24),
        "secondary_hover": darken(secondary, 0.12),
        "tint": shade(main, base, 0.88),
        "tint_strong": shade(main, base, 0.78),
    }


# Presets offered in the 主题调色盘, tuned for the flat light surface.
# 蒂芙尼蓝 leads the list: it is the 2.0 Beta default accent.
HTML_PRESETS: tuple[tuple[str, str, str], ...] = (
    ("tiffany", "蒂芙尼蓝", "#77d7d7"),
    ("blue", "蓝色", "#2563eb"),
    ("green", "绿色", "#16a34a"),
    ("orange", "橙色", "#ea580c"),
    ("red", "红色", "#dc2626"),
    ("purple", "紫色", "#7c3aed"),
    ("cyan", "青色", "#0891b2"),
    ("pink", "粉色", "#db2777"),
    ("yellow", "黄色", "#ca8a04"),
    ("slate", "石板灰", "#475569"),
    ("black", "黑色", "#111827"),
)
