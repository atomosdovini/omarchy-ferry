#!/usr/bin/env python3
"""Regenerate the README/marketplace screenshots from the demo data (needs the TUI venv and rsvg-convert).

    ~/.local/share/ferry/tui-venv/bin/python docs/make_screenshots.py
"""
import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "shots"
THEMES = {"tokyo-night": "dashboard", "catppuccin-latte": "light", "gruvbox": "gruvbox", "rose-pine": "rose", "nord": "nord"}
FONT = "JetBrainsMono Nerd Font"


def render_one(theme_name):
    """Child process: palette is read at import, so one process per theme."""
    sys.path.insert(0, str(ROOT))
    from tui.app import TvTui

    async def main():
        app = TvTui()
        async with app.run_test(size=(132, 38)) as pilot:
            await pilot.pause(0.5)
            await pilot.press("j", "j")          # land on the ticket that needs an answer
            await pilot.pause(0.3)
            app.save_screenshot(str(OUT / f"{theme_name}.svg"))
            if theme_name == "tokyo-night":
                await pilot.press("S"); await pilot.pause(0.3)
                app.save_screenshot(str(OUT / "settings.svg"))
                await pilot.press("escape"); await pilot.pause(0.2)
                await pilot.press("4"); await pilot.pause(0.2)
                await pilot.press("k", "k", "k", "k", "k", "k", "k"); await pilot.pause(0.2)
    asyncio.run(main())


def to_png(svg):
    text = svg.read_text()
    text = re.sub(r"font-family:\s*[^;]+;", f'font-family: "{FONT}", monospace;', text)
    text = text.replace("Fira Code", FONT)
    # rsvg ignores textLength and collapses spaces: turn the nbsp back into spaces and preserve them
    text = text.replace("&#160;", " ").replace("<text ", '<text xml:space="preserve" ')
    svg.write_text(text)
    subprocess.run(["rsvg-convert", "-w", "1800", str(svg), "-o", str(svg.with_suffix(".png"))], check=True)
    svg.unlink()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        render_one(sys.argv[1])
        sys.exit()
    OUT.mkdir(parents=True, exist_ok=True)
    for name in THEMES:
        env = {**os.environ, "FERRY_DEMO": "1", "FERRY_THEME_FILE": f"/usr/share/omarchy/themes/{name}/colors.toml"}
        subprocess.run([sys.executable, __file__, name], env=env, check=True)
    for svg in OUT.glob("*.svg"):
        to_png(svg)
    print("wrote", *sorted(p.name for p in OUT.glob("*.png")))
