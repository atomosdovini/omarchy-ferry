import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import textual  # noqa: F401
except ImportError:  # system python has no textual; run with ~/.local/share/ferry/tui-venv/bin/python
    textual = None


@unittest.skipUnless(textual, "textual not installed (use ~/.local/share/ferry/tui-venv/bin/python)")
class AppSmokeTest(unittest.IsolatedAsyncioTestCase):
    async def test_lists_tickets_and_selects(self):
        from tui.app import TvTui

        with tempfile.TemporaryDirectory() as tmp:
            for key, st in (("TV-1", "IMPLEMENTING"), ("TV-2", "NEEDS_INPUT")):
                d = Path(tmp) / "tickets" / key
                d.mkdir(parents=True)
                (d / "state.json").write_text(json.dumps(
                    {"state": st, "summary": "s", "questions": ["q?"] if st == "NEEDS_INPUT" else []}))
                (d / "events.log").write_text("2026-10-02 10:00  hello\n")
            app = TvTui()
            app.cfg = {**app.cfg, "state_dir": tmp}
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                self.assertEqual([v.key for v in app.views], ["TV-1", "TV-2"])
                self.assertEqual(app.selected, "TV-1")
                await pilot.press("j")
                await pilot.pause()
                self.assertEqual(app.selected, "TV-2")
                await pilot.press("A")
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "AnswerModal")
                await pilot.press("escape")
                await pilot.press("D")
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "ConfirmTextModal")
                await pilot.press("escape")
                await pilot.press("question_mark")
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "HelpModal")
                await pilot.press("escape")

    async def test_done_key_only_for_ready_tickets(self):
        from tui.app import TvTui

        with tempfile.TemporaryDirectory() as tmp:
            for key, st in (("TV-1", "READY_FOR_HUMAN"), ("TV-2", "DONE")):
                d = Path(tmp) / "tickets" / key
                d.mkdir(parents=True)
                (d / "state.json").write_text(json.dumps({"state": st, "pr_number": 5, "summary": "s"}))
            app = TvTui()
            app.cfg = {**app.cfg, "state_dir": tmp}
            calls = []
            app.run_cli = lambda *args: calls.append(args)
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                self.assertTrue(app.check_action("done", ()))
                await pilot.press("x")
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "ChoiceModal")
                await pilot.press("enter")  # first choice: the PR is merged
                await pilot.pause()
                self.assertEqual(calls, [("done", "TV-1")])
                await pilot.press("j")
                await pilot.pause()
                self.assertEqual(app.selected, "TV-2")
                self.assertIsNone(app.check_action("done", ()))
                await pilot.press("x")
                await pilot.pause()
                self.assertNotEqual(type(app.screen).__name__, "ChoiceModal")
                self.assertEqual(len(calls), 1)

    async def test_dashboard_keeps_updating_under_modal(self):
        from tui.app import TvTui

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "tickets" / "TV-1"
            d.mkdir(parents=True)
            (d / "state.json").write_text(json.dumps({"state": "NEEDS_INPUT", "questions": ["q?"]}))
            app = TvTui()
            app.cfg = {**app.cfg, "state_dir": tmp}
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.press("A")
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "AnswerModal")
                await asyncio.sleep(1.5)  # poll + spinner timers fire while the modal is open
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "AnswerModal")
                self.assertTrue(app.is_running)

    async def test_forced_refresh_reloads_without_duplicating(self):
        from tui.app import TvTui

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "tickets" / "TV-1"
            d.mkdir(parents=True)
            (d / "state.json").write_text(json.dumps({"state": "IMPLEMENTING", "worker_pid": 1}))
            (d / "events.log").write_text("2026-10-02 10:00  one\n2026-10-02 10:01  two\n")
            (d / "plan.md").write_text("# Plan\n\nfirst")
            app = TvTui()
            app.cfg = {**app.cfg, "state_dir": tmp}
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                log = app.q("#logview")
                self.assertEqual(len(log.lines), 2)
                await pilot.press("ctrl+r")  # everything: the log is re-read, not appended twice
                await pilot.pause()
                self.assertEqual(len(log.lines), 2)
                # A change the timers would pick up later is visible right after a forced refresh.
                with open(d / "events.log", "a") as fh:
                    fh.write("2026-10-02 10:02  three\n")
                app.action_refresh("log")
                await pilot.pause()
                self.assertEqual(len(log.lines), 3)
                # The per-panel menu opens and a choice runs the matching refresh.
                await pilot.press("R")
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "ChoiceModal")
                await pilot.press("escape")
                app._artifact_seen["plan-md"] = "stale"
                app.refresh_panel("plan")
                self.assertNotEqual(app._artifact_seen.get("plan-md"), "stale")
                app._row_keys = ["stale"]
                app.refresh_panel("tickets")
                self.assertEqual(app._row_keys, ["TV-1"])


@unittest.skipUnless(textual, "textual not installed (use ~/.local/share/ferry/tui-venv/bin/python)")
class LogStyleTest(unittest.TestCase):
    def test_zero_failures_is_not_an_error(self):
        from tui.app import TONES, log_text

        passed = log_text("2026-10-02 12:09  Validation passed (15 examples, 0 failures)")
        failed = log_text("2026-10-02 12:09  Validation failed (2 failures)")
        self.assertEqual(str(passed.spans[-1].style), TONES["ok"])
        self.assertEqual(str(failed.spans[-1].style), TONES["bad"])


if __name__ == "__main__":
    unittest.main()
