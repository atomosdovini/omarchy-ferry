"""`ferry setup`: first-run wizard that writes ferry.json.

The pure pieces (detect_stack, build_config) are separate from the prompting so they can be tested.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

from ferry_common import CONFIG_HOME, DEFAULTS, EXAMPLES, deep_merge

# marker file -> (label, test command, lint command, test_result_regex, notes)
STACKS = [
    ("Gemfile", "Ruby", "bundle exec rspec {args}", "bundle exec rubocop {args}", r"(\d+) examples?, (\d+) failures?"),
    ("package.json", "Node", "npm test -- {args}", "npm run lint", r"Tests:\s+\d+ passed"),
    ("pyproject.toml", "Python", "python -m pytest {args}", "ruff check {args}", r"\d+ passed"),
    ("requirements.txt", "Python", "python -m pytest {args}", "ruff check {args}", r"\d+ passed"),
    ("go.mod", "Go", "go test {args}", "go vet ./...", r"^ok\s"),
    ("Cargo.toml", "Rust", "cargo test {args}", "cargo clippy", r"test result: ok"),
]


def detect_stack(repo):
    """Best-effort guess of the project's test/lint commands from marker files. None when nothing matches."""
    repo = Path(repo).expanduser()
    for marker, label, test, lint, result in STACKS:
        if (repo / marker).exists():
            return {"label": label, "test": test, "lint": lint, "result": result}
    return None


def ticket_pattern(example):
    """'ACME-123' -> '^ACME-\\d+$'. Falls back to the generic Jira shape."""
    m = re.match(r"^([A-Z][A-Z0-9]+)-\d+$", example.strip())
    return rf"^{m.group(1)}-\d+$" if m else DEFAULTS["ticket_pattern"]


def build_config(a):
    """Turn the wizard's answers into a ferry.json dict (only what differs from the generic profile)."""
    generic = json.loads((EXAMPLES / "generic.json").read_text())
    generic.pop("_comment", None)
    cfg = generic
    cfg["project"].update(name=a["name"], ticket_example=a["ticket_example"], repo_id=re.sub(r"\W+", "-", a["name"].lower()).strip("-") or "main",
                          conventions_file=a.get("conventions_file", "CLAUDE.md"))
    cfg.update(repo=a["repo"], worktrees_dir=a["worktrees_dir"], claude_config_dir=a["claude_config_dir"],
               default_base=a["base"], ticket_pattern=ticket_pattern(a["ticket_example"]),
               commit_name=a["commit_name"], commit_email=a["commit_email"], copy_files=a.get("copy_files", []))
    cfg["tracker"].update(site=a.get("jira_site", ""), cloud_id=a.get("cloud_id", ""))
    cmds = {}
    if a.get("test"):
        cmds["test"] = {"run": a["test"], "help": "run tests: `ferry-run test path/to/test`"}
    if a.get("lint"):
        cmds["lint"] = {"run": a["lint"], "help": "lint the project"}
    cfg["commands"] = cmds
    cfg["gate"].update(lint="lint" if "lint" in cmds else None, test="test" if "test" in cmds else None,
                       test_result_regex=a.get("result", ""))
    for key in ("test_map", "test_path_regex", "source_regex", "test_dir", "weakened_removed", "weakened_skips"):
        cfg["gate"].pop(key, None)
    return cfg


def git_out(args, cwd=None):
    r = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def claude_dirs():
    return [str(p) for p in sorted(Path.home().glob(".claude*")) if (p / ".claude.json").exists() or (p / "settings.json").exists()]


def tilde(path):
    p = Path(path).expanduser()
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


def run_setup(ask, say, target, force=False):
    """Interactive wizard. `ask(question, default)` returns the answer; `say(text)` prints."""
    target = Path(target)
    say("Ferry setup: a few questions, then ferry.json is written to " + tilde(target))
    say("Press Enter to accept the value in [brackets].\n")
    if target.exists() and not force:
        if ask(f"{tilde(target)} already exists. Overwrite?", "no").lower() not in ("y", "yes"):
            say("Left as it was.")
            return None
    missing = [t for t in ("claude", "gh", "git") if not shutil.which(t)]
    if missing:
        say(f"! Not found on PATH: {', '.join(missing)} (install them; `ferry doctor` checks again).")

    here = git_out(["rev-parse", "--show-toplevel"])
    repo = Path(ask("Path of the repository ferry works on", here or "~/code/my-project")).expanduser()
    if not (repo / ".git").exists():
        say(f"! {repo} is not a git checkout yet. Continuing; `ferry doctor` will flag it.")
    name = ask("Project name", repo.name)
    head = git_out(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=repo).removeprefix("origin/")
    base = ask("Branch pull requests target", head or "main")
    worktrees = ask("Where to keep ticket worktrees", str(repo.parent / "worktrees"))
    dirs = claude_dirs()
    cdir = ask("Claude Code config dir for the headless sessions" + (f" (found: {', '.join(tilde(d) for d in dirs)})" if dirs else ""),
               tilde(dirs[0]) if dirs else "~/.claude")
    example = ask("An example ticket key (sets which keys count as tickets)", "PROJ-123")
    site = ask("Jira site URL, or Enter to skip the sprint picker", "")
    cloud = ask("Atlassian cloud id (Enter to skip)", "") if site else ""
    stack = detect_stack(repo)
    if stack:
        say(f"Detected a {stack['label']} project.")
    test = ask("Test command (use {args} for file arguments), or Enter for none", stack["test"] if stack else "")
    lint = ask("Lint command, or Enter for none", stack["lint"] if stack else "")
    cname = ask("Name for commits", git_out(["config", "user.name"], cwd=repo) or "Your Name")
    cmail = ask("Email for commits", git_out(["config", "user.email"], cwd=repo) or "you@example.com")

    cfg = build_config(dict(name=name, repo=tilde(repo), base=base, worktrees_dir=tilde(worktrees),
                            claude_config_dir=cdir, ticket_example=example, jira_site=site, cloud_id=cloud,
                            test=test, lint=lint, result=stack["result"] if stack else "",
                            commit_name=cname, commit_email=cmail))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(cfg, indent=2) + "\n")
    say(f"\n✓ Wrote {tilde(target)}")
    return cfg
