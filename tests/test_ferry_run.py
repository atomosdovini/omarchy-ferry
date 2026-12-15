import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = str(ROOT / "bin" / "ferry-run")


def sh(cmd, cwd, env=None):
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, env=env)


class LocalRunnerTest(unittest.TestCase):
    """ferry-run end to end with a local runner, a queue and no Docker."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.repo = tmp / "repo"
        self.repo.mkdir()
        for cmd in (["git", "init", "-q", "-b", "main"], ["git", "config", "user.email", "t@t"],
                    ["git", "config", "user.name", "t"], ["git", "commit", "-q", "--allow-empty", "-m", "init"]):
            sh(cmd, self.repo)
        cfg = {
            "repo": str(self.repo), "state_dir": str(tmp / "state"), "default_base": "main",
            "runner": {"type": "local", "queue": True, "queued_env": {"MODE": "test"}},
            "commands": {
                "say": {"run": "printf '%s|' $MODE {args} {base}", "queued": True},
                "plain": {"run": "echo plain-$MODE", "queued": False},
                "fail": {"run": "exit 3", "queued": True},
            },
        }
        self.cfg = tmp / "ferry.json"
        self.cfg.write_text(json.dumps(cfg))
        self.env = {**os.environ, "FERRY_CONFIG": str(self.cfg)}

    def tearDown(self):
        self.tmp.cleanup()

    def ferry_run(self, *args):
        return sh([sys.executable, RUN, *args], self.repo, self.env)

    def test_queued_command_gets_env_args_and_base(self):
        r = self.ferry_run("say", "a b", "c")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "test|a b|c|main|")  # "a b" stayed one argument

    def test_unqueued_command_has_no_queued_env(self):
        r = self.ferry_run("plain")
        self.assertEqual(r.stdout.strip(), "plain-")

    def test_exit_code_is_propagated(self):
        self.assertEqual(self.ferry_run("fail").returncode, 3)

    def test_run_subcommand_and_queue_view(self):
        r = self.ferry_run("run", "echo hello-$MODE")
        self.assertEqual(r.stdout.strip(), "hello-test")
        self.assertEqual(self.ferry_run("queue").stdout.strip(), "queue: empty")

    def test_unknown_command_and_help(self):
        r = self.ferry_run("nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown command", r.stderr)
        self.assertIn("ferry-run say", self.ferry_run("--help").stdout)

    def test_rejects_directories_outside_the_repo(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        sh(["git", "init", "-q"], other)
        r = sh([sys.executable, RUN, "plain"], other, self.env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("is not the", r.stderr)


if __name__ == "__main__":
    unittest.main()
