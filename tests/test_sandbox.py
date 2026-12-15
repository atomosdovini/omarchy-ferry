import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ferry_sandbox as sb  # noqa: E402

HOME = Path.home()


def cfg(tmp, mode="required"):
    return {"state_dir": str(Path(tmp) / "state"), "claude_config_dir": str(Path(tmp) / "claude"),
            "runner": {"type": "local"}, "sandbox": {"mode": mode}}


class ModeTest(unittest.TestCase):
    def test_off_adds_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(sb.wrap(cfg(tmp, "off"), ["claude"], cwd=tmp), ["claude"])

    def test_required_without_bwrap_refuses_to_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = sb.available
            sb.available = lambda: False
            try:
                with self.assertRaises(sb.SandboxError):
                    sb.build_argv(cfg(tmp), cwd=tmp)
                self.assertEqual(sb.build_argv(cfg(tmp, "auto"), cwd=tmp), [])
            finally:
                sb.available = old


@unittest.skipUnless(sb.available(), "bubblewrap is not usable here")
class IsolationTest(unittest.TestCase):
    """Runs real commands in the sandbox. The worktree lives under $HOME, like a real one."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="ferry-sbx-", dir=HOME))
        self.addCleanup(shutil.rmtree, self.base, True)
        subprocess.run(["git", "init", "-q", str(self.base / "repo")], check=True)
        env = {**os.environ, "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b.c", "GIT_COMMITTER_NAME": "a",
               "GIT_COMMITTER_EMAIL": "a@b.c"}
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "init"], cwd=self.base / "repo", check=True, env=env)
        subprocess.run(["git", "worktree", "add", "-q", str(self.base / "wt"), "-b", "T-1"], cwd=self.base / "repo", check=True)
        (self.base / "state/tickets/T-1").mkdir(parents=True)
        (self.base / "claude").mkdir()
        self.cfg = cfg(self.base)
        self.cfg["state_dir"] = str(self.base / "state")
        self.cfg["claude_config_dir"] = str(self.base / "claude")
        (self.base / "secret.txt").write_text("hidden")

    def run_in(self, script, **kw):
        argv = sb.wrap(self.cfg, ["bash", "-c", script], cwd=str(self.base / "wt"),
                       rw=[self.base / "state/tickets/T-1"], **kw)
        return subprocess.run(argv, capture_output=True, text=True, cwd=self.base / "wt")

    def test_worktree_and_ticket_dir_are_writable(self):
        r = self.run_in(f"touch x && touch {self.base}/state/tickets/T-1/y && echo ok")
        self.assertEqual(r.stdout.strip(), "ok", r.stderr)
        self.assertTrue((self.base / "wt/x").exists())

    def test_everything_else_in_home_is_hidden_or_read_only(self):
        r = self.run_in(f"cat {self.base}/secret.txt; ls {HOME}/.ssh; touch /etc/ferry-pwn; touch {self.base}/repo/.git/pwn")
        self.assertNotIn("hidden", r.stdout)
        self.assertEqual(r.stdout, "")
        self.assertFalse((self.base / "repo/.git/pwn").exists())
        self.assertFalse(Path("/etc/ferry-pwn").exists())

    def test_git_can_read_but_not_change_the_repository(self):
        r = self.run_in("git log --oneline | wc -l; git config user.name x 2>&1 | grep -c 'Read-only'")
        self.assertEqual(r.stdout.split(), ["1", "1"], r.stderr)

    def test_files_written_outside_the_allowed_paths_do_not_persist(self):
        self.run_in(f"touch {HOME}/ferry-sbx-leak; touch /tmp/ferry-sbx-leak")
        self.assertFalse((HOME / "ferry-sbx-leak").exists())
        self.assertFalse(Path("/tmp/ferry-sbx-leak").exists())

    def test_read_only_session_cannot_write_the_worktree(self):
        argv = sb.wrap(self.cfg, ["bash", "-c", "touch z 2>&1 | grep -c 'Read-only'"], cwd=str(self.base / "wt"),
                       writable_cwd=False)
        r = subprocess.run(argv, capture_output=True, text=True, cwd=self.base / "wt")
        self.assertEqual(r.stdout.strip(), "1", r.stderr)


if __name__ == "__main__":
    unittest.main()
