"""Palette for the dashboard, taken from the active Omarchy theme.

Omarchy keeps the current theme's colours in ~/.local/state/omarchy/current/theme/colors.toml (ANSI colours 0-15
plus accent/foreground/background). Everything else (surfaces, borders, dimmed text) is blended from those, so the
dashboard follows the theme without any colour of its own. Without Omarchy it falls back to Tokyo Night.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path

STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "omarchy" / "current"
THEME_FILE = Path(os.environ.get("FERRY_THEME_FILE") or STATE / "theme" / "colors.toml")  # env: for screenshots/tests
THEME_NAME = STATE / "theme.name"

FALLBACK = {
    "background": "#1a1b26", "foreground": "#c0caf5", "accent": "#bb9af7",
    "color1": "#f7768e", "color2": "#9ece6a", "color3": "#e0af68", "color4": "#7aa2f7",
    "color5": "#bb9af7", "color6": "#7dcfff", "color11": "#ff9e64",
}
HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


def parse_colors(text):
    """Minimal reader for the flat `key = "#rrggbb"` lines of colors.toml (no TOML dependency on old Pythons)."""
    out = {}
    for line in text.splitlines():
        m = re.match(r'\s*([A-Za-z0-9_]+)\s*=\s*["\']([^"\']+)["\']', line)
        if m and HEX.match(m.group(2)):
            out[m.group(1)] = "#" + HEX.match(m.group(2)).group(1).lower()
    return out


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t):
    """Blend colour a towards b by t (0..1)."""
    ra, rb = _rgb(a), _rgb(b)
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ra, rb))


def luminance(h):
    r, g, b = (c / 255 for c in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio between two colours (1..21)."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def readable(color, bg, ratio):
    """Keep the hue but push `color` away from the background until it reaches `ratio` contrast on it (themes
    often ship pastel accents that vanish on a light background)."""
    away = "#000000" if luminance(bg) > 0.5 else "#ffffff"
    for step in range(11):
        candidate = mix(color, away, step / 10)
        if contrast(candidate, bg) >= ratio:
            return candidate
    return away


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str
    deep: str       # footer / header strip
    surface: str    # cards, modals
    raised: str     # highlighted row
    border: str
    dim: str
    muted: str
    fg: str
    accent: str
    ok: str
    wait: str
    bad: str
    warn: str
    run: str
    on_tone: str    # text drawn on a coloured chip


def build(colors, name="tokyo-night"):
    c = {**FALLBACK, **colors}
    bg, fg = c["background"], c["foreground"]
    light = luminance(bg) > 0.5
    toward = "#000000" if light else "#ffffff"
    return Palette(
        name=name, bg=bg,
        deep=mix(bg, "#ffffff" if light else "#000000", 0.06 if light else 0.25),
        surface=mix(bg, toward, 0.05), raised=mix(bg, toward, 0.11), border=mix(bg, fg, 0.22),
        dim=readable(mix(bg, fg, 0.45), bg, 3.0), muted=readable(mix(bg, fg, 0.62), bg, 4.5), fg=fg,
        accent=readable(c.get("accent") or c["color5"], bg, 2.6),
        ok=readable(c["color2"], bg, 2.6), wait=readable(c["color3"], bg, 2.6),
        bad=readable(c["color1"], bg, 2.6), warn=readable(c["color11"], bg, 2.6),
        run=readable(c["color4"], bg, 2.6), on_tone=bg)


def theme_stamp():
    """Changes whenever the Omarchy theme is switched (used to restart the dashboard in the new colours)."""
    try:
        return (THEME_NAME.read_text().strip(), THEME_FILE.stat().st_mtime_ns)
    except OSError:
        return None


def load():
    try:
        colors = parse_colors(THEME_FILE.read_text())
        name = THEME_NAME.read_text().strip() if THEME_NAME.exists() else "omarchy"
    except OSError:
        return build({})
    return build(colors, name)
