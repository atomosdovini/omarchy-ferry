import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("FERRY_DEMO", "0")
import ferry_common as fc  # noqa: E402
import ferry_demo  # noqa: E402

try:
    import textual  # noqa: F401
except ImportError:
    textual = None


class SourcesTest(unittest.TestCase):
    CFG = {"tracker": {"label": "Jira", "site": "https://a.atlassian.net", "cloud_id": "c1", "sprint_jql": "x"},
           "sources": [], "ticket_pattern": r"^A-\d+$", "claude_config_dir": "/nonexistent"}

    def test_legacy_tracker_becomes_the_only_source(self):
        srcs = fc.sources(self.CFG)
        self.assertEqual([s["site"] for s in srcs], ["https://a.atlassian.net"])
        self.assertEqual(srcs[0]["name"], "a.atlassian.net")

    def test_ticket_routes_to_the_source_whose_pattern_matches(self):
        cfg = {**self.CFG, "sources": [{"site": "https://a.atlassian.net", "cloud_id": "c1", "ticket_pattern": r"^A-\d+$"},
                                       {"site": "https://b.atlassian.net", "cloud_id": "c2", "ticket_pattern": r"^B-\d+$"}]}
        self.assertEqual(fc.source_for(cfg, "B-7")["cloud_id"], "c2")
        self.assertEqual(fc.source_for(cfg, "A-1")["cloud_id"], "c1")
        self.assertTrue(fc.is_ticket("B-7", cfg))
        self.assertFalse(fc.is_ticket("C-7", cfg))

    def test_normalize_site(self):
        self.assertEqual(fc.normalize_site("acme.atlassian.net/jira/x"), "https://acme.atlassian.net")
        self.assertEqual(fc.normalize_site("http://x.example.com:8080/y"), "https://x.example.com:8080")
        self.assertEqual(fc.normalize_site("not a url"), "")
        self.assertEqual(fc.normalize_site("localhost"), "")

    def test_add_and_remove_source_persist_and_keep_the_legacy_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ferry.json"
            path.write_text(json.dumps({"tracker": self.CFG["tracker"]}))
            os.environ["FERRY_CONFIG"] = str(path)
            try:
                cfg = fc.load_config()
                with mock.patch.object(fc, "resolve_cloud_id", return_value="c9"):
                    new, found = fc.add_source(cfg, "b.atlassian.net", "web")
                self.assertTrue(found)
                self.assertEqual(new["ticket_pattern"], r"^WEB-\d+$")
                cfg = fc.load_config()
                self.assertEqual([s["site"] for s in fc.sources(cfg)], ["https://a.atlassian.net", "https://b.atlassian.net"])
                with self.assertRaises(ValueError):
                    fc.add_source(cfg, "https://b.atlassian.net")
                with self.assertRaises(ValueError):
                    fc.add_source(cfg, "nonsense")
                fc.remove_source(cfg, 0)
                self.assertEqual([s["site"] for s in fc.sources(fc.load_config())], ["https://b.atlassian.net"])
            finally:
                del os.environ["FERRY_CONFIG"]

    def test_claude_account_reads_the_config_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".claude.json").write_text(json.dumps({"oauthAccount": {
                "emailAddress": "me@example.com", "organizationName": "me@example.com's Organization",
                "organizationRateLimitTier": "default_claude_max_5x"}}))
            info = fc.claude_account({"claude_config_dir": tmp})
            self.assertEqual((info["email"], info["org"], info["plan"]), ("me@example.com", "", "Max 5x"))
        self.assertEqual(fc.claude_account({"claude_config_dir": "/nonexistent"})["email"], "")


class DemoTest(unittest.TestCase):
    def test_seed_makes_tickets_in_every_group_and_demo_config_is_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            ferry_demo.seed(tmp)
            states = {json.loads(p.read_text())["state"] for p in Path(tmp, "tickets").glob("*/state.json")}
            self.assertTrue({"IMPLEMENTING", "NEEDS_INPUT", "READY_FOR_HUMAN", "BLOCKED", "DONE"} <= states)
        os.environ["FERRY_DEMO"] = "1"
        try:
            cfg = fc.load_config()
        finally:
            os.environ["FERRY_DEMO"] = "0"
        self.assertTrue(cfg["_demo"])
        self.assertEqual(len(fc.sources(cfg)), 2)


@unittest.skipUnless(textual, "textual not installed")
class SettingsUiTest(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_shows_accounts_sources_and_opens_settings(self):
        os.environ["FERRY_DEMO"] = "1"
        try:
            from tui.app import SettingsModal, TvTui
            app = TvTui()
            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause(0.3)
                text = str(app.query_one("#accounts-left").render())
                self.assertIn("you@example.com", text)
                self.assertIn("acme.atlassian.net", text)
                self.assertIn("studio.atlassian.net", text)
                await pilot.press("S")
                await pilot.pause(0.2)
                self.assertIsInstance(app.screen, SettingsModal)
                await pilot.press("escape")
                await pilot.pause(0.1)
                self.assertNotIsInstance(app.screen, SettingsModal)
        finally:
            os.environ["FERRY_DEMO"] = "0"


@unittest.skipUnless(textual, "textual not installed")
class DemoToggleTest(unittest.IsolatedAsyncioTestCase):
    async def test_e_toggles_demo_data_on_an_empty_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["FERRY_CONFIG"] = str(Path(tmp) / "ferry.json")
            fc.DEMO_MARKER = Path(tmp) / "demo-on"  # never touch the real marker
            Path(tmp, "ferry.json").write_text(json.dumps({"state_dir": str(Path(tmp) / "state")}))
            try:
                from tui.app import TvTui
                app = TvTui()
                async with app.run_test(size=(140, 40)) as pilot:
                    await pilot.pause(0.3)
                    self.assertEqual(app.views, [])
                    await pilot.press("E")
                    await pilot.pause(0.5)
                    self.assertGreaterEqual(len(app.views), 8)
                    self.assertTrue(app.cfg["_demo"])
                    await pilot.press("E")
                    await pilot.pause(0.4)
                    self.assertEqual(app.views, [])
                    self.assertFalse(app.cfg.get("_demo"))
            finally:
                del os.environ["FERRY_CONFIG"]
                os.environ["FERRY_DEMO"] = "0"

    async def test_dashboard_follows_ferry_demo_off_from_another_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["FERRY_CONFIG"] = str(Path(tmp) / "ferry.json")
            marker = fc.DEMO_MARKER = Path(tmp) / "demo-on"
            Path(tmp, "ferry.json").write_text(json.dumps({"state_dir": str(Path(tmp) / "state")}))
            marker.write_text("")
            os.environ.pop("FERRY_DEMO", None)  # the marker decides
            try:
                from tui.app import TvTui
                app = TvTui()
                async with app.run_test(size=(140, 40)) as pilot:
                    await pilot.pause(0.3)
                    self.assertGreaterEqual(len(app.views), 8)
                    marker.unlink()  # `ferry demo off` elsewhere
                    app.refresh_data()
                    await pilot.pause(0.2)
                    self.assertEqual(app.views, [])
                    self.assertFalse(app.cfg.get("_demo"))
            finally:
                del os.environ["FERRY_CONFIG"]
                os.environ["FERRY_DEMO"] = "0"


if __name__ == "__main__":
    unittest.main()
