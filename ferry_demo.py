"""Demo mode: made-up tickets, accounts and sources, so the dashboard and the bar widget can be seen without a
tracker, a Claude account or a repository. Nothing here touches real state: it lives in its own directory and every
command that would change something refuses to run.

    ferry demo          open the dashboard on demo data (nothing persists)
    ferry demo on|off   make the bar widget and every command use the demo data until switched off
"""

import json
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

DEMO_STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ferry-demo"

SOURCES = [
    {"name": "acme.atlassian.net", "type": "jira", "site": "https://acme.atlassian.net", "cloud_id": "demo-1",
     "ticket_pattern": r"^ACME-\d+$"},
    {"name": "studio.atlassian.net", "type": "jira", "site": "https://studio.atlassian.net", "cloud_id": "demo-2",
     "ticket_pattern": r"^WEB-\d+$"},
]
ACCOUNTS = {"claude": {"email": "you@example.com", "org": "Acme", "plan": "Max 5x", "dir": "~/.claude"},
            "github": "you-on-github"}

# key, state, summary, minutes since update, extra state fields
TICKETS = [
    ("ACME-2041", "IMPLEMENTING", "Add CSV export to the billing report", 4, {"fix_rounds": 0}),
    ("ACME-2038", "NEEDS_INPUT", "Show seat usage on the team settings page", 22,
     {"reason": "2 questions need an answer", "resume_state": "CLARIFYING", "questions": [
         "Should admins see usage for deactivated seats?\n  options: (a) include them, (b) hide them\n  assumption: (b)",
         "Is the new column visible to the 'viewer' role?\n  options: (a) yes, (b) no\n  assumption: (b)"]}),
    ("WEB-377", "REVIEWING", "Landing page: replace the hero video with a poster image", 9, {"review_runs": 1}),
    ("ACME-2033", "READY_FOR_HUMAN", "Retry webhook deliveries with exponential backoff", 55,
     {"pr_number": 482, "pr_url": "https://github.com/acme/app/pull/482", "review_runs": 2, "pr_review_runs": 1}),
    ("WEB-371", "READY_FOR_HUMAN", "Fix broken anchor links on the pricing page", 140,
     {"pr_number": 91, "pr_url": "https://github.com/acme/site/pull/91", "review_runs": 1, "pr_review_runs": 1}),
    ("ACME-2029", "BLOCKED", "Migrate invoices to the new tax service", 180,
     {"reason": "Merge conflict while rebasing on master", "resume_state": "COMMITTING"}),
    ("ACME-2027", "PAUSED_USAGE_LIMIT", "Cache the permissions lookup per request", 95,
     {"reason": "Usage limit reached, resets at 18:00", "resume_state": "IMPLEMENTING"}),
    ("ACME-2019", "DONE", "Rename `account_owner` to `workspace_owner` in the API", 1500,
     {"pr_number": 471, "pr_url": "https://github.com/acme/app/pull/471", "review_runs": 1, "pr_review_runs": 1}),
]
USAGE = {"runs": 7, "output_tokens": 41200, "list_price_usd": 6.9}

PLAN = """# Plan

## What changes
- `app/services/report_export.rb`: stream rows as CSV instead of building the file in memory.
- `app/controllers/reports_controller.rb`: new `export` action, same authorization as `show`.

## Patterns followed
Existing `InvoiceExport` service and its spec.

## Tests
Request spec for the happy path, the empty report, and a viewer without access.

## Risks
Large accounts: stream with `find_each`, no `to_a`.
"""
CONTEXT = """# {key}: {summary}

- Link: {site}/browse/{key}
- Type: Story · Status: In Progress · Priority: High

## Description
Customers ask for the report as a file they can open in a spreadsheet.

## Acceptance criteria
- A button on the report downloads a CSV with the visible columns.
- Users without access get the same 403 as the report page.
"""
REVIEW = {"verdict": "changes_requested", "summary": "Solid change; one missing edge case.", "acceptance_criteria": [],
          "findings": [{"severity": "major", "confidence": "high", "category": "correctness", "file": "app/services/report_export.rb",
                        "line": 41, "title": "Empty report raises instead of returning a header-only file",
                        "evidence": "report.rows is [] -> rows.first.keys raises NoMethodError"}]}
EVENTS = ["Fetching Jira context", "Jira context loaded", "Worktree ready", "Clarifying questions: none that change the code",
          "Plan written", "Implementing", "Validation passed (lint + 4 specs)", "Review round 1: 1 major finding", "Fixing review findings"]


def seed(root=DEMO_STATE):
    """(Re)create the demo state with timestamps relative to now.

    Built next to the target and swapped in, so the widget and the dashboard can both ask for it at once.
    """
    root = Path(root)
    final, root = root, root.with_name(f"{root.name}.tmp{os.getpid()}")
    shutil.rmtree(root, ignore_errors=True)
    now = datetime.now()
    for key, state, summary, minutes, extra in TICKETS:
        d = root / "tickets" / key
        d.mkdir(parents=True)
        stamp = (now - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        site = (SOURCES[1] if key.startswith("WEB-") else SOURCES[0])["site"]
        s = {"state": state, "summary": summary, "base": "master", "updated_at": stamp, "demo": True,
             "usage": USAGE, "fix_rounds": 0, "review_runs": 0, "pr_review_runs": 0, **extra}
        (d / "state.json").write_text(json.dumps(s, indent=2))
        events = EVENTS[: {"IMPLEMENTING": 6, "REVIEWING": 8}.get(state, len(EVENTS))]
        (d / "events.log").write_text("\n".join(f"{(now - timedelta(minutes=minutes + len(events) - i)):%H:%M:%S}  {e}"
                                                for i, e in enumerate(events)) + "\n")
        if state != "QUEUED":
            (d / "context.md").write_text(CONTEXT.format(key=key, summary=summary, site=site))
        if state not in ("QUEUED", "FETCHING_CONTEXT", "SETTING_UP", "CLARIFYING"):
            (d / "plan.md").write_text(PLAN)
        if s["review_runs"]:
            (d / "review-1.json").write_text(json.dumps(REVIEW))
    old = final.with_name(f"{final.name}.old{os.getpid()}")
    try:
        if final.exists():
            os.rename(final, old)
        os.rename(root, final)
    except OSError:
        pass  # another process swapped its copy in first; that one is just as good
    shutil.rmtree(old, ignore_errors=True)
    shutil.rmtree(root, ignore_errors=True)
    return final


def demo_config():
    """Generic defaults pointing at the demo state, with demo accounts. Marked `_demo` so actions are refused."""
    import copy
    import ferry_common as fc
    cfg = copy.deepcopy(fc.DEFAULTS)
    fresh = (DEMO_STATE / "tickets").exists() and time.time() - (DEMO_STATE / "tickets").stat().st_mtime < 1800
    cfg.update(state_dir=str(DEMO_STATE if fresh else seed()), sources=copy.deepcopy(SOURCES), _demo=True, _configured=True,
               _source="demo data (ferry demo off to leave)", _demo_accounts=ACCOUNTS,
               repo="~/code/acme", worktrees_dir="~/code/worktrees")
    cfg["project"].update(name="Acme", ticket_example="ACME-123")
    cfg["tracker"].update(site=SOURCES[0]["site"], cloud_id="demo-1")
    for key in ("repo", "worktrees_dir", "state_dir", "claude_config_dir"):
        cfg[key] = str(Path(cfg[key]).expanduser())
    return cfg
