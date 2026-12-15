"""Fetch the user's tickets in the active sprint: one read-only, headless Claude call through the Jira connector.

No Textual imports. The dashboard awaits `fetch_sprint(cfg)`; tests inject a fake instead.
"""

import asyncio
import json
import shlex
import os
import re
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from string import Template

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ferry_sandbox
from ferry_common import ROOT, atlassian_tools, is_ticket  # noqa: E402

SECRET_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
SEARCH_TOOL = atlassian_tools("searchJiraIssuesUsingJql")
TIMEOUT_SECONDS = 180


class SprintError(Exception):
    pass


@dataclass
class SprintTicket:
    key: str
    summary: str
    status: str
    priority: str = ""
    issue_type: str = ""
    sprint: str = ""
    known_state: str = ""  # ferry's state for this ticket when it is already tracked


def scratch_dir(cfg):
    return Path(cfg["state_dir"]) / "sprint"


def render_prompt(cfg):
    tracker = cfg["tracker"]
    text = (ROOT / "prompts" / "sprint.md").read_text()
    return Template(text).safe_substitute(
        tracker_label=tracker["label"], cloud_id=tracker["cloud_id"], jql=tracker["sprint_jql"])


def settings_file(cfg):
    """Defence in depth behind --allowedTools: the same read-only guard the context step runs under."""
    scratch = scratch_dir(cfg)
    hook = shlex.join(["python3", str(ROOT / "hooks" / "guard.py"), "--role", "context",
                       "--worktree", str(scratch), "--ticket-dir", str(scratch)])
    settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": hook, "timeout": 20}]}]}}
    path = scratch / "settings.json"
    path.write_text(json.dumps(settings, indent=2))
    return str(path)


def build_command(cfg):
    scratch_dir(cfg).mkdir(parents=True, exist_ok=True)
    schema = (ROOT / "schemas" / "sprint.json").read_text()
    return ["claude", "-p", render_prompt(cfg), "--output-format", "json", "--model", cfg["models"]["context"],
            "--max-turns", "8", "--settings", settings_file(cfg), "--json-schema", schema,
            "--tools", "", "--permission-mode", "dontAsk", "--allowedTools", SEARCH_TOOL,
            "--session-id", str(uuid.uuid4())]


def build_env(cfg):
    from ferry_common import scrub_env
    env = scrub_env(os.environ)
    env["CLAUDE_CONFIG_DIR"] = cfg["claude_config_dir"]
    return env


def parse_result(raw_text, cfg):
    """Turn `claude -p --output-format json` output into SprintTickets; raises SprintError with a readable message."""
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        if re.search(r"usage limit|session limit|rate.?limit|limit reached|hit your", raw_text, re.I):
            raise SprintError("Claude usage limit reached; try again later.")
        raise SprintError("Claude returned no JSON: " + raw_text.strip()[-300:])
    result_text = str(data.get("result") or "")
    if data.get("is_error") or data.get("subtype") != "success":
        if re.search(r"usage limit|session limit|rate.?limit|limit reached|hit your|\b429\b", result_text, re.I):
            raise SprintError("Claude usage limit reached; try again later.")
        raise SprintError(f"{data.get('subtype') or 'error'}: {result_text.strip()[:300]}")
    structured = data.get("structured_output")
    if structured is None:
        try:
            structured = json.loads(result_text)
        except json.JSONDecodeError:
            raise SprintError("no structured output returned")
    if structured.get("error"):
        # The model reports when it could not actually run the Jira search (connector missing,
        # auth expired, call failed); an empty list then must not read as "no tickets".
        raise SprintError(f"Jira search failed: {str(structured['error']).strip()[:200]}")
    tickets, seen = [], set()
    for item in structured.get("tickets") or []:
        key = (item.get("key") or "").strip().upper()
        if not key or key in seen or not is_ticket(key, cfg):
            continue  # ferry only handles keys matching ticket_pattern; the rest could not be started anyway
        seen.add(key)
        tickets.append(SprintTicket(
            key=key, summary=(item.get("summary") or "").strip(), status=(item.get("status") or "").strip(),
            priority=(item.get("priority") or "").strip(), issue_type=(item.get("issue_type") or "").strip(),
            sprint=(item.get("sprint") or "").strip()))
    return tickets


def mark_known(tickets, states):
    """Flag tickets ferry already tracks; `states` maps ticket key -> ferry state."""
    for t in tickets:
        t.known_state = states.get(t.key, "")
    return tickets


async def fetch_sprint(cfg):
    """Your sprint tickets from every Jira source (one read-only call each); errors only if none can be read."""
    from ferry_common import sources
    jira = [src for src in sources(cfg) if src["type"] == "jira" and src["cloud_id"]]
    if not jira:
        raise SprintError("No Jira source yet. Add one in settings (S), or set tracker.cloud_id in ferry.json.")
    tickets, errors = [], []
    for src in jira:
        try:
            tickets += await fetch_source(cfg, src)
        except SprintError as e:
            errors.append(f"{src['name']}: {e}")
    if errors and not tickets:
        raise SprintError("; ".join(errors))
    return tickets


async def fetch_source(cfg, src):
    cfg = {**cfg, "tracker": {**cfg["tracker"], **{k: src[k] for k in ("label", "cloud_id", "site") if src.get(k)},
                              "sprint_jql": src.get("sprint_jql") or cfg["tracker"]["sprint_jql"]}}
    try:
        cmd = ferry_sandbox.wrap(cfg, build_command(cfg), cwd=str(scratch_dir(cfg)), env_path=build_env(cfg).get("PATH"))
    except ferry_sandbox.SandboxError as exc:
        raise SprintError(str(exc))
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=str(scratch_dir(cfg)), env=build_env(cfg), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError:
        raise SprintError("`claude` is not on PATH.")
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        proc.kill()
        raise SprintError(f"Timed out after {TIMEOUT_SECONDS // 60} minutes.")
    return parse_result((out + err).decode(errors="replace") if not out.strip() else out.decode(errors="replace"), cfg)
