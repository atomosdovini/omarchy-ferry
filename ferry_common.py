"""Shared configuration and helpers for ferry and ferry-run.

Configuration is layered: generic defaults, then ferry.json. The file is looked up at $FERRY_CONFIG, then
~/.config/ferry/ferry.json, then next to the code. `ferry setup` creates it interactively.
"""

import copy
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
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
    # Where tickets come from. Empty = the single `tracker` above. Each: {"name", "type": "jira", "site", "cloud_id",
    # "ticket_pattern" (optional, defaults to the global one), "sprint_jql" (optional)}. A ticket is fetched from the
    # first source whose ticket_pattern matches its key.
    "sources": [],
    # Process-level isolation of agent sessions (bubblewrap), see ferry_sandbox.py.
    # mode: "required" (default), "auto" (use when available), "off" (no isolation).
    "sandbox": {"mode": "required", "ro_binds": [], "rw_binds": [], "keep_runtime_dir": False},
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


STATE_HOME = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ferry"
DEMO_MARKER = STATE_HOME / "demo-on"


def demo_active():
    """FERRY_DEMO=1 / FERRY_DEMO=0 decide when set; otherwise the `ferry demo on` marker does."""
    env = os.environ.get("FERRY_DEMO")
    if env is not None:
        return env not in ("", "0")
    return DEMO_MARKER.exists()


def load_config():
    if demo_active():
        import ferry_demo
        return ferry_demo.demo_config()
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


def matches(pattern, key):
    """re.match that treats a broken pattern in ferry.json as 'no match' instead of crashing every command."""
    try:
        return bool(re.match(pattern, key or ""))
    except re.error:
        return False


def is_ticket(key, cfg):
    patterns = [cfg["ticket_pattern"]] + [src["ticket_pattern"] for src in sources(cfg) if src["ticket_pattern"]]
    return any(matches(pat, key) for pat in patterns)


def ticket_dir(cfg, ticket):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ticket or "") or ".." in ticket:
        raise ValueError(f"not a valid ticket key: {ticket!r}")
    return Path(cfg["state_dir"]) / "tickets" / ticket


def ensure_private_dir(path):
    """Create `path` readable by this user only. Ticket text and logs can hold private data."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)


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


# ---- sources and accounts ------------------------------------------------

def sources(cfg):
    """The configured ticket sources, normalised. Falls back to the legacy single `tracker`."""
    tracker = cfg.get("tracker") or {}
    raw = list(cfg.get("sources") or [])
    if not raw and (tracker.get("site") or tracker.get("cloud_id")):
        raw = [{}]
    out = []
    for item in raw:
        src = {"type": "jira", "label": tracker.get("label", "Jira"), "site": "", "cloud_id": "",
               "sprint_jql": tracker.get("sprint_jql", ""), "ticket_pattern": ""}
        if not item.get("site") and not item.get("cloud_id"):
            src.update(site=tracker.get("site", ""), cloud_id=tracker.get("cloud_id", ""))
        src.update(item)
        src["name"] = src.get("name") or host_of(src["site"]) or src["label"]
        out.append(src)
    return out


def source_for(cfg, key):
    """The source a ticket belongs to: first whose ticket_pattern matches, else the first source, else `tracker`."""
    srcs = sources(cfg)
    for src in srcs:
        if src["ticket_pattern"] and matches(src["ticket_pattern"], key):
            return src
    if srcs:
        return srcs[0]
    return {"type": "jira", "name": "Jira", "label": "Jira", "site": "", "cloud_id": "", "sprint_jql": "",
            "ticket_pattern": ""}


def host_of(url):
    m = re.match(r"^(?:https?://)?([^/\s]+)", url or "")
    return m.group(1) if m else ""


def normalize_site(url):
    """'acme.atlassian.net' / 'https://acme.atlassian.net/jira/x' -> 'https://acme.atlassian.net'. '' if not a host."""
    host = host_of((url or "").strip())
    if not re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(:\d+)?$", host):
        return ""
    return "https://" + host


def resolve_cloud_id(site, timeout=8):
    """Atlassian publishes a site's cloud id at /_edge/tenant_info (no login). '' when it can't be read."""
    site = normalize_site(site)
    if not site:
        return ""
    class SameHost(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if host_of(newurl) != host_of(site) or not newurl.startswith("https://"):
                raise urllib.error.URLError("redirect to another host refused")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    try:
        opener = urllib.request.build_opener(SameHost)
        with opener.open(site + "/_edge/tenant_info", timeout=timeout) as r:
            cloud = str(json.loads(r.read(4096).decode()).get("cloudId") or "")
            return cloud if re.fullmatch(r"[0-9a-fA-F-]{8,64}", cloud) else ""
    except (OSError, ValueError):
        return ""


def update_config_file(mutate):
    """Apply `mutate(dict)` to ferry.json (created if missing) and write it back. Returns the path."""
    path = config_path()
    data = json.loads(path.read_text()) if path.exists() else {}
    mutate(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_private(path, json.dumps(data, indent=2) + "\n")
    return path


def claude_account(cfg):
    """Who the headless sessions run as, from the config dir's .claude.json: {email, org, plan, dir}."""
    d = Path(cfg["claude_config_dir"]).expanduser()
    info = {"email": "", "org": "", "plan": "", "dir": str(d)}
    try:
        acct = json.loads((d / ".claude.json").read_text()).get("oauthAccount") or {}
    except (OSError, ValueError):
        return info
    info["email"] = acct.get("emailAddress", "")
    org = acct.get("organizationName", "")
    info["org"] = "" if org.endswith("Organization") and info["email"] in org else org
    tier = (acct.get("organizationRateLimitTier") or acct.get("userRateLimitTier") or "").lower()
    m = re.search(r"max_?(\d+)x", tier)
    info["plan"] = (f"Max {m.group(1)}x" if m else "Max" if "max" in tier else "Pro" if "pro" in tier
                    else "Team" if "team" in tier else "Enterprise" if "enterprise" in tier else "")
    return info


def gh_account(timeout=6):
    try:
        r = subprocess.run(["gh", "api", "user", "-q", ".login"], text=True, capture_output=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def claude_dirs():
    """Claude Code config dirs found in $HOME that are logged in."""
    return [str(p) for p in sorted(Path.home().glob(".claude*")) if (p / ".claude.json").exists()]


def _raw_source(src):
    return {k: src[k] for k in ("name", "type", "label", "site", "cloud_id", "ticket_pattern", "sprint_jql") if src.get(k)}


def add_source(cfg, site, ticket_prefix=""):
    """Persist a new Jira source (the current effective sources are kept). Returns (source, cloud_id_found)."""
    site = normalize_site(site)
    if not site:
        raise ValueError("That doesn't look like a site address (e.g. https://your-team.atlassian.net).")
    if any(src["site"] == site for src in sources(cfg)):
        raise ValueError(f"{host_of(site)} is already a source.")
    cloud = resolve_cloud_id(site)
    new = {"name": host_of(site), "type": "jira", "site": site, "cloud_id": cloud}
    prefix = re.sub(r"[^A-Za-z0-9]", "", ticket_prefix).upper()
    if prefix:
        new["ticket_pattern"] = rf"^{prefix}-\d+$"
    keep = [_raw_source(src) for src in sources(cfg)]
    update_config_file(lambda d: d.__setitem__("sources", keep + [new]))
    return new, bool(cloud)


def remove_source(cfg, index):
    keep = [_raw_source(src) for src in sources(cfg)]
    gone = keep.pop(index)
    update_config_file(lambda d: d.__setitem__("sources", keep))
    return gone


def tilde(path):
    p = Path(path).expanduser()
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


SECRET_NAME = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|CREDENTIAL|PRIVATE_?KEY)", re.I)
SECRET_PREFIXES = ("GH_", "GITHUB_", "AWS_", "AZURE_", "GOOGLE_APPLICATION", "ANTHROPIC_", "CLAUDE_CODE_OAUTH")
SECRET_NAMES = {"SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS", "GPG_AGENT_INFO"}


def scrub_env(env):
    """A copy of `env` without credentials. Agent sessions get this: ticket text is untrusted input, so the
    agent must not find push tokens, cloud keys or the SSH agent in its environment."""
    return {k: v for k, v in env.items()
            if not (SECRET_NAME.search(k) or k.startswith(SECRET_PREFIXES) or k in SECRET_NAMES)}


def write_private(path, text):
    """Write a file that only this user can read, without a window where it is world-readable."""
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    path.chmod(0o600)
