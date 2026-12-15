"""Shared configuration and helpers for ferry and ferry-run.

Configuration is layered: generic defaults, then ferry.json. The file is looked up at $FERRY_CONFIG, then
~/.config/ferry/ferry.json, then next to the code. `ferry setup` creates it interactively.
"""

import copy
import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"
# The claude.ai Atlassian connector's tool prefixes: "Atlassian" today, "Atlassian Rovo" on older accounts.
ATLASSIAN_PREFIXES = ("mcp__claude_ai_Atlassian__", "mcp__claude_ai_Atlassian_Rovo__")


def atlassian_tools(*actions):
    """--allowedTools value for these connector actions under every known connector name."""
    return ",".join(prefix + action for action in actions for prefix in ATLASSIAN_PREFIXES)

DEFAULTS = {
    # Describes the codebase to the agent; fed into the prompts.
    "project": {
        "name": "my-project",
        "notes": "",                      # free text about the stack and conventions
        "reviewer_persona": "senior software engineer",
        "conventions_file": "CLAUDE.md",  # repo file with house rules the agent must follow
        "ticket_example": "PROJ-123",
        "repo_id": "main",                # what the context step calls this repository
        "other_repos": [],                # other repositories the tracker may refer to (not handled by ferry)
        "repo_routing": "",               # how to tell which repository a ticket belongs to
    },
    "repo": "~/code/my-project",          # main checkout; worktrees are created from its .git
    "worktrees_dir": "~/ferry/worktrees",
    "state_dir": "~/.local/state/ferry",
    "claude_config_dir": "~/.claude",     # CLAUDE_CONFIG_DIR for the headless sessions
    "default_base": "main",
    # Optional second PR with the same commits, for a long-lived branch that drifted from default_base.
    # {"base": "staging", "branch_suffix": "-staging", "title_suffix": " (staging)"}: after each push the
    # ticket's new commits are cherry-picked onto TICKET-staging (cut from origin/staging) and a PR to staging is
    # opened. Skipped when the ticket's own base is that branch.
    "staging_copy": None,
    "ticket_pattern": r"^[A-Z][A-Z0-9]+-\d+$",
    "tracker": {
        "type": "jira", "label": "Jira", "site": "", "cloud_id": "",
        # What the dashboard's sprint picker (n) lists: your open tickets in the active sprint.
        "sprint_jql": "assignee = currentUser() AND sprint in openSprints() AND statusCategory != Done "
                      "ORDER BY priority DESC, rank",
    },
    "max_concurrent": 3,
    "models": {"context": "haiku", "implement": "opus", "review": "opus", "pr_review": "sonnet"},
    "effort": {"implement": "high", "review": "high", "pr_review": "medium"},
    "max_fix_rounds": 3,
    "max_review_cycles": 2,
    "max_pr_review_rounds": 1,
    "review_enabled": True,
    "pr_review_enabled": True,
    # Commits are made by the orchestrator with this identity, not the global git identity.
    "commit_name": "Ferry",
    "commit_email": "ferry@example.com",
    "commit_trailer": "Co-Authored-By: Claude <noreply@anthropic.com>",
    # Gitignored files every worktree needs, relative to the repo root.
    "copy_files": [],
    # Where agent commands run. "local" = in the worktree on this machine; "docker" = in a running container
    # that bind-mounts workspace_dir at container_workspace.
    "runner": {
        "type": "local",
        "container": "",
        "workspace_dir": "",
        "container_workspace": "",
        "start_hint": "",
        "queue": False,                   # serialize "queued" commands (e.g. a shared test database)
        "queue_timeout": 480,             # seconds an agent call waits for the queue (exit 75)
        "queued_env": {},                 # env exported for queued commands
        "private_bundle": None,           # optional per-ticket dependency isolation
    },
    # Named commands for `ferry-run <name> [args]`. Templates may use {args} and {base}.
    "commands": {},
    # What the orchestrator runs before review. `lint`/`test` name entries of "commands".
    "gate": {
        "lint": None,
        "test": None,
        "lint_description": "lint",
        "test_map": [],                   # [{"source": regex, "test": replacement}]: changed file -> test file
        "test_path_regex": "",            # a path that is itself a test file
        "test_result_regex": "",          # summary line to quote in the PR
        "source_regex": "",               # sources that should have tests (for a warning)
        "test_dir": "",                   # pathspec scanned for weakened tests
        "weakened_removed": "",
        "weakened_skips": "",
        "testing_footer": "",
    },
    # [{"if_changed": regex, "note": text}] appended to the PR's Notes section.
    "pr_notes": [],
    "guard": {"deny_extra": [], "container_ok": []},  # extra commands agents may not run directly / may run via ferry-run run
}

PROTECTED_BRANCHES = {"master", "main", "staging", "production", "prod"}


def deep_merge(base, over):
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            deep_merge(base[key], value)
        else:
            base[key] = value
    return base


CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ferry"


def config_path():
    """Where ferry.json lives (or should be created): $FERRY_CONFIG, else the first existing candidate, else XDG."""
    if os.environ.get("FERRY_CONFIG"):
        return Path(os.environ["FERRY_CONFIG"])
    for candidate in (CONFIG_HOME / "ferry.json", ROOT / "ferry.json"):
        if candidate.exists():
            return candidate
    return CONFIG_HOME / "ferry.json"


def load_config():
    cfg = copy.deepcopy(DEFAULTS)
    path = config_path()
    if path.exists():
        deep_merge(cfg, json.loads(path.read_text()))
        cfg["_source"] = str(path)
        cfg["_configured"] = True
    else:
        cfg["_source"] = "built-in defaults (run `ferry setup` to configure)"
        cfg["_configured"] = False
    for key in ("repo", "worktrees_dir", "state_dir", "claude_config_dir"):
        cfg[key] = str(Path(cfg[key]).expanduser())
    if cfg["runner"].get("workspace_dir"):
        cfg["runner"]["workspace_dir"] = str(Path(cfg["runner"]["workspace_dir"]).expanduser())
    return cfg


def run(cmd, cwd=None, check=True, capture=True, env=None, timeout=None):
    """Run a command; return CompletedProcess with text output."""
    return subprocess.run(
        cmd, cwd=cwd, check=check, text=True, env=env, timeout=timeout,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def git(args, cwd, check=True):
    return run(["git", *args], cwd=cwd, check=check).stdout.strip()


def is_ticket(key, cfg):
    return bool(re.match(cfg["ticket_pattern"], key or ""))


def ticket_dir(cfg, ticket):
    return Path(cfg["state_dir"]) / "tickets" / ticket


def read_state(cfg, ticket):
    path = ticket_dir(cfg, ticket) / "state.json"
    return json.loads(path.read_text()) if path.exists() else None


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def merge_base(cwd, base):
    return git(["merge-base", "HEAD", f"origin/{base}"], cwd)


def dep_files_changed(cwd, base, files):
    """True when the working tree's dependency manifests differ from where the branch forked."""
    if not files:
        return False
    mb = merge_base(cwd, base)
    result = run(["git", "diff", "--quiet", mb, "--", *files], cwd=cwd, check=False)
    return result.returncode != 0
