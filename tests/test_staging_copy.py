import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_ferry_gate import ROOT, load_ferry


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True).stdout.strip()


def commit(cwd, name, text, message):
    Path(cwd, name).write_text(text)
    sh(cwd, "git", "add", name)
    sh(cwd, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)
    return sh(cwd, "git", "rev-parse", "HEAD")


class FakeTicket:
    def __init__(self, ferry, key, worktree, base):
        self.ferry, self.key, self.worktree = ferry, key, str(worktree)
        self.s = {"base": base, "base_sha": sh(worktree, "git", "rev-parse", "HEAD")}
        self.events, self.halted = [], None

    def event(self, msg):
        self.events.append(msg)

    def save(self):
        pass

    def halt(self, state, reason, resume_state=None):
        self.halted = (state, reason, resume_state)
        raise self.ferry.Stop()


class StagingCopyTest(unittest.TestCase):
    """The official branch is cut from master; its commits are cherry-picked onto TICKET-staging from staging."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.origin, self.repo, self.worktrees = d / "origin.git", d / "repo", d / "worktrees"
        sh(d, "git", "init", "-q", "--bare", "-b", "master", str(self.origin))
        sh(d, "git", "clone", "-q", str(self.origin), str(self.repo))
        commit(self.repo, "shared.txt", "a\n", "init")
        sh(self.repo, "git", "push", "-q", "origin", "HEAD:master")
        sh(self.repo, "git", "checkout", "-q", "-b", "staging")
        commit(self.repo, "structure.sql", "staging only\n", "staging-only work")
        sh(self.repo, "git", "push", "-q", "origin", "HEAD:staging")
        sh(self.repo, "git", "fetch", "-q", "origin")
        data = json.loads((ROOT / "examples" / "docker-staging.json").read_text())
        data.update(repo=str(self.repo), worktrees_dir=str(self.worktrees), state_dir=str(d / "state"),
                    commit_name="Ferry", commit_email="ferry@example.com")
        (d / "ferry.json").write_text(json.dumps(data))
        self.ferry = load_ferry(d / "ferry.json")
        self.wt = self.worktrees / "TV-1"
        sh(self.repo, "git", "worktree", "add", "-q", "--no-track", "-b", "TV-1", str(self.wt), "origin/master")
        self.t = FakeTicket(self.ferry, "TV-1", self.wt, "master")

    def tearDown(self):
        self.tmp.cleanup()

    def remote_log(self, branch):
        sh(self.repo, "git", "fetch", "-q", "origin")
        return sh(self.repo, "git", "log", "--format=%s", f"origin/{branch}").splitlines()

    def test_docker_staging_profile_cuts_from_master_with_a_staging_copy(self):
        self.assertEqual(self.ferry.cfg["default_base"], "master")
        self.assertEqual(self.ferry.staging_branch(self.t), "TV-1-staging")

    def test_no_copy_when_the_ticket_already_targets_staging(self):
        self.t.s["base"] = "staging"
        self.assertIsNone(self.ferry.staging_copy(self.t))
        self.ferry.sync_staging_copy(self.t)
        self.assertFalse((self.worktrees / "TV-1-staging").exists())

    def test_copies_commits_onto_staging_and_later_fixes_only_once(self):
        commit(self.wt, "feature.txt", "1\n", "TV-1: first")
        self.ferry.sync_staging_copy(self.t)
        self.assertEqual(self.remote_log("TV-1-staging"), ["TV-1: first", "staging-only work", "init"])

        commit(self.wt, "feature.txt", "2\n", "TV-1: fix")
        self.ferry.sync_staging_copy(self.t)
        self.assertEqual(self.remote_log("TV-1-staging"), ["TV-1: fix", "TV-1: first", "staging-only work", "init"])

    def test_conflict_blocks_and_resume_continues_after_a_human_resolves_it(self):
        commit(self.wt, "structure.sql", "ticket line\n", "TV-1: migration")
        with self.assertRaises(self.ferry.Stop):
            self.ferry.sync_staging_copy(self.t)
        state, reason, resume = self.t.halted
        self.assertEqual((state, resume), ("BLOCKED", "PUSHING"))
        self.assertIn("structure.sql", reason)

        swt = self.worktrees / "TV-1-staging"
        with self.assertRaises(self.ferry.Stop):  # still mid cherry-pick
            self.ferry.sync_staging_copy(self.t)
        (swt / "structure.sql").write_text("staging only\nticket line\n")
        sh(swt, "git", "add", "structure.sql")
        sh(swt, "git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.editor=true",
           "cherry-pick", "--continue")

        self.ferry.sync_staging_copy(self.t)
        self.assertEqual(self.remote_log("TV-1-staging"), ["TV-1: migration", "staging-only work", "init"])
        self.assertIsNone(self.t.s["staging_pending"])


if __name__ == "__main__":
    unittest.main()
