import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tui"))
import ferry_setup  # noqa: E402
from tui import theme  # noqa: E402


class SetupTest(unittest.TestCase):
    def test_detects_stack_from_marker_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(ferry_setup.detect_stack(tmp))
            (Path(tmp) / "package.json").write_text("{}")
            self.assertEqual(ferry_setup.detect_stack(tmp)["label"], "Node")

    def test_ticket_pattern_from_example_key(self):
        self.assertEqual(ferry_setup.ticket_pattern("ACME-42"), r"^ACME-\d+$")
        self.assertEqual(ferry_setup.ticket_pattern("whatever"), r"^[A-Z][A-Z0-9]+-\d+$")

    def test_build_config_wires_the_gate_to_the_commands(self):
        cfg = ferry_setup.build_config(dict(
            name="My App", repo="~/code/app", base="develop", worktrees_dir="~/code/wt", claude_config_dir="~/.claude",
            ticket_example="APP-1", test="npm test -- {args}", lint="", commit_name="A", commit_email="a@b.c"))
        self.assertEqual(cfg["project"]["repo_id"], "my-app")
        self.assertEqual(cfg["default_base"], "develop")
        self.assertEqual(cfg["gate"]["test"], "test")
        self.assertIsNone(cfg["gate"]["lint"])
        self.assertEqual(list(cfg["commands"]), ["test"])
        json.dumps(cfg)

    def test_wizard_writes_the_file_with_scripted_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "app"
            (repo / ".git").mkdir(parents=True)
            answers = iter([str(repo), "App", "main", str(Path(tmp) / "wt"), "~/.claude", "APP-1", "", "", "", "A", "a@b.c"])
            target = Path(tmp) / "cfg" / "ferry.json"
            out = []
            cfg = ferry_setup.run_setup(lambda q, d="": next(answers) or d, out.append, target)
            self.assertTrue(target.exists())
            self.assertEqual(json.loads(target.read_text())["project"]["name"], "App")
            self.assertEqual(cfg["tracker"]["site"], "")


class ThemeTest(unittest.TestCase):
    def test_parses_omarchy_colors_and_blends_surfaces(self):
        colors = theme.parse_colors('accent = "#B0B8D0"\nbackground = "#0A0F1F"\nforeground = "#FFFFFF"\ncolor1 = "#647cb4"\n# c = "x"')
        self.assertEqual(colors["background"], "#0a0f1f")
        pal = theme.build(colors, "artemis")
        self.assertEqual(pal.accent, "#b0b8d0")
        self.assertEqual(pal.bad, "#647cb4")
        self.assertLess(theme.luminance(pal.bg), theme.luminance(pal.surface))
        self.assertLess(theme.luminance(pal.surface), theme.luminance(pal.raised))

    def test_light_themes_blend_towards_black(self):
        pal = theme.build({"background": "#ffffff", "foreground": "#000000"})
        self.assertLess(theme.luminance(pal.raised), theme.luminance(pal.bg))

    def test_tones_stay_readable_on_a_light_background(self):
        pal = theme.build({"background": "#ffffff", "foreground": "#222222", "color3": "#f9e2af", "color2": "#a6e3a1"})
        for tone in (pal.ok, pal.wait, pal.accent, pal.dim):
            self.assertGreaterEqual(theme.contrast(tone, pal.bg), 2.5)
        self.assertGreaterEqual(theme.contrast(pal.muted, pal.bg), 4.4)

    def test_falls_back_without_omarchy(self):
        old = theme.THEME_FILE
        theme.THEME_FILE = Path("/nonexistent/colors.toml")
        try:
            self.assertEqual(theme.load().bg, "#1a1b26")
        finally:
            theme.THEME_FILE = old


if __name__ == "__main__":
    unittest.main()
