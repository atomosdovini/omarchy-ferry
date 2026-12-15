import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import contextlib
import importlib.machinery
import io
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_ferry(config_path):
    """Import the extensionless `ferry` script with FERRY_CONFIG pointing at config_path."""
    os.environ["FERRY_CONFIG"] = str(config_path)
    try:
        loader = importlib.machinery.SourceFileLoader("ferry_under_test", str(ROOT / "ferry"))
        spec = importlib.util.spec_from_loader("ferry_under_test", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module
    finally:
        del os.environ["FERRY_CONFIG"]


class FakeTicket:
    def __init__(self, worktree, implement=None):
        self.worktree = str(worktree)
        self._implement = implement or {}

    def read_json(self, name, default=None):
        return self._implement if name == "implement.json" else default


def write(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class GateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def config(self, name):
        data = json.loads((ROOT / "examples" / f"{name}.json").read_text())
        data["state_dir"] = str(self.dir / "state")
        path = self.dir / f"{name}.json"
        path.write_text(json.dumps(data))
        return path

    def test_rails_profile_maps_sources_to_specs(self):
        ferry = load_ferry(self.config("docker-staging"))
        wt = self.dir / "wt"
        write(wt / "spec/models/user_spec.rb")
        write(wt / "spec/lib/tools/x_spec.rb")
        write(wt / "spec/models/mentioned_spec.rb")
        t = FakeTicket(wt, {"tests_run": ["rspec spec/models/mentioned_spec.rb: 3 examples", "rspec spec/gone_spec.rb"]})
        files = ["app/models/user.rb", "lib/tools/x.rb", "spec/models/direct_spec.rb", "README.md", "app/models/none.rb"]
        write(wt / "spec/models/direct_spec.rb")
        self.assertEqual(ferry.specs_for(t, files), [
            "spec/lib/tools/x_spec.rb", "spec/models/direct_spec.rb", "spec/models/mentioned_spec.rb",
            "spec/models/user_spec.rb"])

    def test_other_stack_uses_its_own_mapping(self):
        ferry = load_ferry(self.config("generic"))
        wt = self.dir / "wt"
        write(wt / "test/util/slug.test.js")
        t = FakeTicket(wt)
        self.assertEqual(ferry.specs_for(t, ["src/util/slug.js", "src/other.js", "app/models/user.rb"]),
                         ["test/util/slug.test.js"])

    def test_unconfigured_gate_finds_no_tests_and_no_weakened_notes(self):
        path = self.dir / "bare.json"
        path.write_text(json.dumps({"state_dir": str(self.dir / "state")}))
        ferry = load_ferry(path)
        wt = self.dir / "wt"
        write(wt / "spec/a_spec.rb")
        t = FakeTicket(wt)
        self.assertEqual(ferry.specs_for(t, ["spec/a_spec.rb", "app/a.rb"]), [])
        self.assertEqual(ferry.weakened_tests(t), [])

    def test_prompts_carry_the_project_description(self):
        rails = load_ferry(self.config("docker-staging"))
        node = load_ferry(self.config("generic"))
        rails_text = rails.prompt("implementer_system", ticket="X-1", ticket_dir="/t", worktree="/w", base="m")
        node_text = node.prompt("implementer_system", ticket="X-1", ticket_dir="/t", worktree="/w", base="m")
        self.assertIn("ferry-run rspec", rails_text)
        self.assertIn("RuboCop", rails_text)
        self.assertIn("ferry-run test", node_text)
        self.assertNotIn("rspec", node_text.lower())
        self.assertNotIn("Rails", node_text)
        self.assertNotIn("FIFO", node_text)  # generic profile has no queue

    def test_context_schema_enum_follows_config(self):
        rails = load_ferry(self.config("docker-staging"))
        node = load_ferry(self.config("generic"))
        enum = lambda f: json.loads(f.schema("context"))["properties"]["target_repo"]["enum"]
        self.assertEqual(enum(rails), ["acme", "acme-ios", "acme-android", "other", "unknown"])
        self.assertEqual(enum(node), ["main", "other", "unknown"])

    def test_init_writes_a_usable_config(self):
        # cmd_init writes next to the script, so exercise it on a copy of the tree layout via the module
        ferry = load_ferry(self.config("generic"))
        ferry.ROOT = self.dir
        ferry.config_path = lambda: self.dir / "ferry.json"
        (self.dir / "examples").mkdir()
        (self.dir / "examples" / "generic.json").write_text((ROOT / "examples" / "generic.json").read_text())

        class Args:
            profile, force = "generic", False

        with contextlib.redirect_stdout(io.StringIO()):
            ferry.cmd_init(Args)
        written = json.loads((self.dir / "ferry.json").read_text())
        self.assertNotIn("_comment", written)
        self.assertIn("gate", written)
        with self.assertRaises(SystemExit):
            ferry.cmd_init(Args)  # refuses to overwrite


class EntryPointTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "c.json"
        path.write_text(json.dumps({"state_dir": str(Path(self.tmp.name) / "state")}))
        self.ferry = load_ferry(path)
        self.execs = []
        self.ferry.os.execv = lambda prog, argv: self.execs.append((prog, argv))

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, argv, interactive):
        old = sys.argv
        sys.argv = ["ferry", *argv]
        self.ferry.interactive = lambda: interactive
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.ferry.main()
        finally:
            sys.argv = old
        return out.getvalue()

    def test_bare_ferry_opens_the_dashboard_in_a_terminal(self):
        self.run_main([], interactive=True)
        self.assertEqual(len(self.execs), 1)
        self.assertTrue(self.execs[0][0].endswith("bin/ferry-tui"))

    def test_bare_ferry_prints_help_when_not_a_terminal(self):
        out = self.run_main([], interactive=False)
        self.assertEqual(self.execs, [])
        self.assertIn("usage: ferry", out)

    def test_subcommands_keep_working_and_tui_alias_stays(self):
        self.run_main(["tui"], interactive=True)
        self.assertEqual(len(self.execs), 1)
        out = self.run_main(["status"], interactive=True)
        self.assertIn("No tickets", out)
        self.assertEqual(len(self.execs), 1)  # status did not open the dashboard


if __name__ == "__main__":
    unittest.main()
