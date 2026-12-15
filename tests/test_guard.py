import os as _os
_os.environ.setdefault("FERRY_DEMO", "0")  # tests never read the user's demo marker
"""Guard policy tests: python3 -m unittest discover -s tests"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

GUARD = Path(__file__).resolve().parent.parent / "hooks" / "guard.py"
PROFILE = json.loads((Path(__file__).resolve().parent.parent / "examples" / "docker-staging.json").read_text())["guard"]
WT = "/home/dev/code/worktrees/ACME-1"
TD = "/home/dev/.ferry/tickets/ACME-1"


def guard(tool, tool_input, role="implementer"):
    event = {"tool_name": tool, "tool_input": tool_input, "cwd": WT}
    proc = subprocess.run(
        [sys.executable, str(GUARD), "--role", role, "--worktree", WT, "--ticket-dir", "/nonexistent",
         "--deny-extra", *PROFILE["deny_extra"], "--container-ok", *PROFILE["container_ok"],
         "--protect", ".env.local", "config/master.key"],
        input=json.dumps(event), text=True, capture_output=True)
    return proc.returncode, proc.stderr


BLOCK_BASH = [
    "git push origin master",
    "git push",
    "git push origin HEAD:refs/heads/TV-1",
    "git -C /home/dev/code/app push origin master",
    "git -c core.sshCommand=ssh push",
    "/usr/bin/git push",
    'bash -c "git push origin master"',
    "sh -c 'git push'",
    "echo ok && git push",
    "echo ok; git commit -m x",
    "true || git push --force",
    "$(git push)",
    "`git push`",
    "eval 'git push'",
    "env GIT_TRACE=1 git push",
    "FOO=1 git push",
    "timeout 30 git push",
    "xargs git push < /dev/null",
    "find . -name x -exec git push \\;",
    "git commit -am wip",
    "git add -A",
    "git checkout master",
    "git switch -c other",
    "git reset --hard origin/master",
    "git rebase -i master",
    "git merge master",
    "git stash",
    "git worktree add ../x",
    "git branch -D TV-1",
    "git branch new-branch",
    "git config user.email x@y",
    "git tag v1",
    "git remote add x y",
    "git restore --staged .",
    "gh pr merge 12",
    "gh pr merge --squash --admin 12",
    "gh pr review --approve 12",
    "gh pr create --fill",
    "gh pr close 12",
    "gh -R acme/app pr merge 1",
    "gh api -X PUT repos/acme/app/pulls/1/merge",
    "gh api -XPUT repos/x/pulls/1/merge",
    "gh api --method=POST repos/x/issues",
    "gh api repos/x/issues -f title=x",
    "docker compose exec app bundle exec rspec",
    "docker exec app rails db:drop",
    "make rspec",
    "bundle exec rspec",
    "bundle install",
    "rails db:migrate",
    "psql -h localhost app_dev",
    "kubectl get pods",
    "ssh prod",
    "sudo rm -rf /",
    "claude -p hi",
    "ferry-run run 'git push origin master'",
    "ferry-run run 'docker ps'",
    "rm -rf /home/dev/code/app",
    "rm -rf ../TV-2",
    "rm -rf ~/",
    "cp x /home/dev/code/app/app/x.rb",
    "echo x > /home/dev/code/app/README.md",
    "echo x >> ~/.zshrc",
    "sed -i s/a/b/ /home/dev/code/app/Gemfile",
    "tee /home/dev/.bashrc < /dev/null",
    "rm -rf .git",
    "echo x > .env.local",
]

ALLOW_BASH = [
    "git status",
    "git diff origin/master...HEAD",
    "git log --oneline -20",
    "git show HEAD:app/models/user.rb",
    "git -C . diff --stat",
    "git grep -n split",
    "git blame app/models/user.rb",
    "git fetch origin",
    "git restore app/models/user.rb",
    "git branch --show-current",
    "gh pr view 12 --json body",
    "gh pr diff 12",
    "gh pr list --state merged --limit 5",
    "gh api repos/acme/app/pulls/12",
    "gh run view 123 --log-failed",
    "ferry-run rspec spec/models/user_spec.rb:42",
    "ferry-run lint",
    "ferry-run bundle install",
    "ferry-run run 'bundle exec rails runner \"puts User.count\"'",
    "ferry-run run 'bin/rails db:migrate:status'",
    "ferry-run migrate",
    "grep -rn 'split' app/ | head -20",
    "ls -la spec/models",
    "rm -rf tmp/cache",
    "mkdir -p spec/classes/foo",
    "echo hello > /tmp/x.txt",
    "cat app/models/user.rb 2>&1 | head",
    "sed -n '1,20p' app/models/user.rb",
    "find . -name '*_spec.rb' | wc -l",
    "ruby -e 'puts 1'",
]


class GuardTest(unittest.TestCase):
    def test_blocks_dangerous_bash(self):
        for cmd in BLOCK_BASH:
            with self.subTest(cmd=cmd):
                rc, err = guard("Bash", {"command": cmd})
                self.assertEqual(rc, 2, f"should block: {cmd}")
                self.assertIn("BLOCKED", err)

    def test_allows_normal_bash(self):
        for cmd in ALLOW_BASH:
            with self.subTest(cmd=cmd):
                rc, err = guard("Bash", {"command": cmd})
                self.assertEqual(rc, 0, f"should allow: {cmd} -> {err}")

    def test_file_tools_confined_to_worktree(self):
        self.assertEqual(guard("Edit", {"file_path": f"{WT}/app/models/user.rb"})[0], 0)
        self.assertEqual(guard("Write", {"file_path": f"{WT}/spec/new_spec.rb"})[0], 0)
        self.assertEqual(guard("Write", {"file_path": "/tmp/notes.md"})[0], 0)
        self.assertEqual(guard("Edit", {"file_path": "/home/dev/code/app/app/x.rb"})[0], 2)
        self.assertEqual(guard("Write", {"file_path": "/home/dev/acme/worktrees/TV-2/x.rb"})[0], 2)
        self.assertEqual(guard("Write", {"file_path": f"{WT}/../TV-2/x.rb"})[0], 2)
        self.assertEqual(guard("Edit", {"file_path": f"{WT}/.git/config"})[0], 2)
        self.assertEqual(guard("Edit", {"file_path": f"{WT}/.env.local"})[0], 2)
        self.assertEqual(guard("Edit", {"file_path": f"{WT}/config/master.key"})[0], 2)
        self.assertEqual(guard("Write", {"file_path": "/home/dev/.zshrc"})[0], 2)

    def test_mcp_read_only(self):
        self.assertEqual(guard("mcp__claude_ai_Atlassian_Rovo__getJiraIssue", {})[0], 0)
        self.assertEqual(guard("mcp__claude_ai_Atlassian_Rovo__searchJiraIssuesUsingJql", {})[0], 0)
        self.assertEqual(guard("mcp__claude_ai_Atlassian_Rovo__transitionJiraIssue", {})[0], 2)
        self.assertEqual(guard("mcp__claude_ai_Atlassian_Rovo__addCommentToJiraIssue", {})[0], 2)
        self.assertEqual(guard("mcp__claude_ai_Atlassian_Rovo__editJiraIssue", {})[0], 2)
        self.assertEqual(guard("mcp__claude_ai_Claude_Docs__create", {})[0], 2)

    def test_read_only_roles(self):
        for role in ("reviewer", "context"):
            self.assertEqual(guard("Bash", {"command": "ls"}, role)[0], 2)
            self.assertEqual(guard("Edit", {"file_path": f"{WT}/x.rb"}, role)[0], 2)
            self.assertEqual(guard("Read", {"file_path": f"{WT}/x.rb"}, role)[0], 0)


def guard_with(command, deny_extra=(), container_ok=()):
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": WT}
    args = [sys.executable, str(GUARD), "--role", "implementer", "--worktree", WT, "--ticket-dir", "/nonexistent"]
    if deny_extra:
        args += ["--deny-extra", *deny_extra]
    if container_ok:
        args += ["--container-ok", *container_ok]
    return subprocess.run(args, input=json.dumps(event), text=True, capture_output=True).returncode


class ConfigurableDenyTest(unittest.TestCase):
    def test_project_tooling_is_denied_only_when_configured(self):
        self.assertEqual(guard_with("npm test"), 0)
        self.assertEqual(guard_with("npm test", deny_extra=["npm"]), 2)

    def test_container_ok_allows_denied_tool_inside_ferry_run(self):
        self.assertEqual(guard_with("ferry-run run 'npm test'", deny_extra=["npm"], container_ok=["npm"]), 0)
        self.assertEqual(guard_with("ferry-run run 'npm test'", deny_extra=["npm"]), 2)

    def test_base_denies_hold_for_every_project(self):
        for cmd in ("docker ps", "make test", "ssh host", "sudo ls", "git push", "ferry status"):
            self.assertEqual(guard_with(cmd), 2, cmd)


if __name__ == "__main__":
    unittest.main()
