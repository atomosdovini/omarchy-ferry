import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import asyncio
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tui import sprint  # noqa: E402  (stdlib only)

try:
    import textual  # noqa: F401
except ImportError:
    textual = None

CFG = {
    "sandbox": {"mode": "off"},  # the fake claude of these tests lives in a temp dir
    "ticket_pattern": r"^[A-Z]+-\d+$",
    "state_dir": "/nonexistent-state",
    "claude_config_dir": "/work-claude",
    "models": {"context": "haiku"},
    "tracker": {"type": "jira", "label": "Jira", "cloud_id": "cloud-1", "sprint_jql": "assignee = currentUser() AND X"},
}


def ok(tickets):
    return json.dumps({"subtype": "success", "is_error": False, "structured_output": {"tickets": tickets}})


class ParseTest(unittest.TestCase):
    def test_parses_and_normalises(self):
        raw = ok([{"key": "tv-1", "summary": " Fix it ", "status": "In Progress", "priority": "High", "sprint": "S5"},
                  {"key": "TV-2", "summary": "Other", "status": "To Do"}])
        tickets = sprint.parse_result(raw, CFG)
        self.assertEqual([t.key for t in tickets], ["TV-1", "TV-2"])
        self.assertEqual((tickets[0].summary, tickets[0].priority, tickets[0].sprint), ("Fix it", "High", "S5"))
        self.assertEqual(tickets[1].priority, "")

    def test_drops_duplicates_and_keys_ferry_cannot_start(self):
        raw = ok([{"key": "TV-1", "summary": "a", "status": "x"}, {"key": "TV-1", "summary": "dup", "status": "x"},
                  {"key": "not a key", "summary": "b", "status": "x"}, {"key": "", "summary": "c", "status": "x"}])
        self.assertEqual([t.key for t in sprint.parse_result(raw, CFG)], ["TV-1"])

    def test_empty_sprint(self):
        self.assertEqual(sprint.parse_result(ok([]), CFG), [])

    def test_falls_back_to_result_text_json(self):
        raw = json.dumps({"subtype": "success", "result": json.dumps({"tickets": [
            {"key": "TV-9", "summary": "s", "status": "x"}]})})
        self.assertEqual([t.key for t in sprint.parse_result(raw, CFG)], ["TV-9"])

    def test_errors_are_readable(self):
        with self.assertRaisesRegex(sprint.SprintError, "usage limit"):
            sprint.parse_result("You have hit your usage limit", CFG)
        with self.assertRaisesRegex(sprint.SprintError, "no JSON"):
            sprint.parse_result("boom", CFG)
        with self.assertRaisesRegex(sprint.SprintError, "error_max_turns"):
            sprint.parse_result(json.dumps({"subtype": "error_max_turns", "is_error": True, "result": "x"}), CFG)
        with self.assertRaisesRegex(sprint.SprintError, "no structured output"):
            sprint.parse_result(json.dumps({"subtype": "success", "result": "plain text"}), CFG)

    def test_model_reported_error_is_not_an_empty_sprint(self):
        raw = json.dumps({"subtype": "success", "is_error": False,
                          "structured_output": {"tickets": [], "error": "the Jira search tool is not available"}})
        with self.assertRaisesRegex(sprint.SprintError, "Jira search failed: the Jira search tool"):
            sprint.parse_result(raw, CFG)

    def test_mark_known(self):
        tickets = sprint.parse_result(ok([{"key": "TV-1", "summary": "a", "status": "x"},
                                          {"key": "TV-2", "summary": "b", "status": "x"}]), CFG)
        sprint.mark_known(tickets, {"TV-2": "FAILED"})
        self.assertEqual([t.known_state for t in tickets], ["", "FAILED"])


class CommandTest(unittest.TestCase):
    def test_command_is_read_only_and_uses_the_configured_jql(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {**CFG, "state_dir": tmp}
            cmd = sprint.build_command(cfg)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1], sprint.SEARCH_TOOL)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(cmd[cmd.index("--model") + 1], "haiku")
        prompt = cmd[cmd.index("-p") + 1]
        self.assertIn("assignee = currentUser() AND X", prompt)
        self.assertIn("cloud-1", prompt)

    def test_env_has_no_api_keys_and_uses_the_work_config(self):
        os.environ["ANTHROPIC_API_KEY"] = "secret"
        try:
            env = sprint.build_env(CFG)
        finally:
            del os.environ["ANTHROPIC_API_KEY"]
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/work-claude")

    def test_needs_a_jira_cloud_id(self):
        cfg = {**CFG, "tracker": {**CFG["tracker"], "cloud_id": ""}}
        with self.assertRaisesRegex(sprint.SprintError, "cloud_id"):
            asyncio.run(sprint.fetch_sprint(cfg))

    def test_fetch_runs_claude_and_parses_its_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            fake = bin_dir / "claude"
            fake.write_text("#!/bin/sh\ncat <<'EOF'\n" + ok([{"key": "TV-7", "summary": "from fake", "status": "To Do"}])
                            + "\nEOF\n")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            old_path = os.environ["PATH"]
            os.environ["PATH"] = f"{bin_dir}:{old_path}"
            try:
                tickets = asyncio.run(sprint.fetch_sprint({**CFG, "state_dir": str(Path(tmp) / "state")}))
            finally:
                os.environ["PATH"] = old_path
        self.assertEqual([(t.key, t.summary) for t in tickets], [("TV-7", "from fake")])


def tickets_for_ui():
    return [sprint.SprintTicket("TV-1", "Already tracked", "In Progress", "High"),
            sprint.SprintTicket("TV-2", "Pick me", "To Do", "Medium"),
            sprint.SprintTicket("TV-3", "Not me", "To Do", "Low")]


@unittest.skipUnless(textual, "textual not installed (use ~/.local/share/ferry/tui-venv/bin/python)")
class SprintModalTest(unittest.IsolatedAsyncioTestCase):
    def make_app(self, tmp, fetch):
        from tui.app import TvTui

        d = Path(tmp) / "tickets" / "TV-1"
        d.mkdir(parents=True)
        (d / "state.json").write_text(json.dumps({"state": "FAILED"}))
        app = TvTui()
        app.cfg = {**app.cfg, "state_dir": tmp}
        app.sprint_fetch = fetch
        app.started = []
        app.run_cli = lambda *args: app.started.append(args)
        return app

    async def test_select_and_start(self):
        async def fetch():
            return tickets_for_ui()

        with tempfile.TemporaryDirectory() as tmp:
            app = self.make_app(tmp, fetch)
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.press("n")
                await pilot.pause(); await pilot.pause()
                modal = app.screen
                self.assertEqual(type(modal).__name__, "SprintModal")
                lst = modal.query_one("#sprint-list")
                self.assertTrue(lst.display)
                self.assertTrue(lst.get_option("TV-1").disabled)  # already in ferry
                await pilot.press("enter")  # nothing selected: stays open
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "SprintModal")
                await pilot.press("down", "space")  # toggles TV-2 (TV-1 is skipped as disabled)
                await pilot.pause()
                self.assertEqual(modal.selected(), ["TV-2"])
                await pilot.press("enter")
                await pilot.pause()
                self.assertEqual(app.started, [("start", "TV-2")])
                self.assertNotEqual(type(app.screen).__name__, "SprintModal")

    async def test_local_only_toggle(self):
        async def fetch():
            return tickets_for_ui()

        with tempfile.TemporaryDirectory() as tmp:
            app = self.make_app(tmp, fetch)
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.press("n")
                await pilot.pause(); await pilot.pause()
                await pilot.press("down", "space", "down", "space", "l", "enter")
                await pilot.pause()
                self.assertEqual(app.started, [("start", "TV-2", "TV-3", "--local")])

    async def test_error_is_shown_and_retry_works(self):
        calls = {"n": 0}

        async def fetch():
            calls["n"] += 1
            if calls["n"] == 1:
                raise sprint.SprintError("connector not connected")
            return tickets_for_ui()

        with tempfile.TemporaryDirectory() as tmp:
            app = self.make_app(tmp, fetch)
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.press("n")
                await pilot.pause(); await pilot.pause()
                status = str(app.screen.query_one("#sprint-status").render())
                self.assertIn("connector not connected", status)
                self.assertFalse(app.screen.query_one("#sprint-list").display)
                await pilot.press("r")
                await pilot.pause(); await pilot.pause()
                self.assertTrue(app.screen.query_one("#sprint-list").display)
                self.assertEqual(calls["n"], 2)

    async def test_empty_sprint_and_unexpected_errors_do_not_crash(self):
        async def empty():
            return []

        async def broken():
            raise RuntimeError("kaboom")

        for fetch, expected in ((empty, "No open tickets"), (broken, "kaboom")):
            with tempfile.TemporaryDirectory() as tmp:
                app = self.make_app(tmp, fetch)
                async with app.run_test(size=(120, 40)) as pilot:
                    await pilot.press("n")
                    await pilot.pause(); await pilot.pause()
                    self.assertIn(expected, str(app.screen.query_one("#sprint-status").render()))
                    self.assertTrue(app.is_running)
                    await pilot.press("escape")


if __name__ == "__main__":
    unittest.main()
