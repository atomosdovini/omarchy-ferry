"""Read-only view of ferry state for the TUI. Pure stdlib; no Textual imports.

The constants below mirror the `ferry` script (which is not importable).
"""

import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ferry_common import load_config, pid_alive, read_state, ticket_dir  # noqa: E402

TERMINAL = {"READY_FOR_HUMAN", "DONE", "NEEDS_INPUT", "FAILED", "BLOCKED", "CANCELLED"}
NEEDS_YOU = {"NEEDS_INPUT", "BLOCKED", "FAILED", "READY_FOR_HUMAN", "PAUSED_USAGE_LIMIT"}
ICONS = {
    "QUEUED": "⚪", "FETCHING_CONTEXT": "🔵", "SETTING_UP": "🔵", "CLARIFYING": "🔵", "PLANNING": "🔵",
    "IMPLEMENTING": "🔵", "FIXING": "🔵", "VALIDATING": "🟡", "REVIEWING": "🟣", "COMMITTING": "🔵",
    "PUSHING": "🔵", "CREATING_PR": "🔵", "PR_REVIEW": "🟣", "READY_FOR_HUMAN": "🟢", "NEEDS_INPUT": "🟠",
    "PAUSED_USAGE_LIMIT": "⏸️", "FAILED": "🔴", "BLOCKED": "🔴", "CANCELLED": "⚫", "DONE": "✅",
}
PROGRESS = ["QUEUED", "FETCHING_CONTEXT", "SETTING_UP", "CLARIFYING", "PLANNING", "IMPLEMENTING", "VALIDATING",
            "REVIEWING", "COMMITTING", "PUSHING", "CREATING_PR", "PR_REVIEW", "READY_FOR_HUMAN"]


HINTS = {
    "NEEDS_INPUT": "waiting for you: a answer in Claude, A type it",
    "BLOCKED": "blocked: a answer in Claude, A type it, or r resume after fixing",
    "FAILED": "failed: check the log (1), then r resume or d discard",
    "PAUSED_USAGE_LIMIT": "usage limit: r resume later",
    "READY_FOR_HUMAN": "ready: p open PR, x done after merge",
    "DONE": "done: d clean up worktree and branch",
    "CANCELLED": "cancelled: r resume or d discard",
}


# Pipeline stages shown as a stepper; each groups one or more orchestrator states.
STAGES = [
    ("Context", ("QUEUED", "FETCHING_CONTEXT", "SETTING_UP")),
    ("Clarify", ("CLARIFYING",)),
    ("Plan", ("PLANNING",)),
    ("Implement", ("IMPLEMENTING", "FIXING")),
    ("Validate", ("VALIDATING",)),
    ("Review", ("REVIEWING",)),
    ("Ship", ("COMMITTING", "PUSHING", "CREATING_PR", "PR_REVIEW")),
    ("Ready", ("READY_FOR_HUMAN",)),
    ("Done", ("DONE",)),
]


def stage_index(state):
    for i, (_, states) in enumerate(STAGES):
        if state in states:
            return i
    return 0


def age(iso, now=None):
    """'3m ago' style age of an ISO timestamp; '' when unknown."""
    from datetime import datetime
    try:
        secs = int(((now or datetime.now()) - datetime.fromisoformat(iso)).total_seconds())
    except (TypeError, ValueError):
        return ""
    if secs < 5:
        return "just now"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if secs >= size:
            return f"{secs // size}{unit} ago"
    return f"{secs}s ago"


def read_artifact(cfg, key, name):
    try:
        return (ticket_dir(cfg, key) / name).read_text()
    except OSError:
        return None


def artifact_mtime(cfg, key, name):
    try:
        return (ticket_dir(cfg, key) / name).stat().st_mtime
    except OSError:
        return 0


def latest_review_name(cfg, key):
    d = ticket_dir(cfg, key)
    files = sorted(d.glob("review-*.json"), key=lambda p: int(p.stem.split("-")[1]) if p.stem.split("-")[1].isdigit() else 0)
    return files[-1].name if files else None


def review_markdown(text):
    """Render a review-N.json as markdown; falls back to the raw text when it is not the expected shape."""
    import json
    try:
        r = json.loads(text)
        out = [f"**Verdict:** {r.get('verdict', '?')}", "", r.get("summary", "")]
        for f in r.get("findings") or []:
            where = f"`{f.get('file', '')}:{f.get('line', '')}`" if f.get("file") else ""
            out += ["", f"### {f.get('severity', '?').upper()} · {f.get('confidence', '?')} · {f.get('category', '')}",
                    f.get("title", ""), where]
            if f.get("evidence"):
                out.append(f"> {str(f['evidence'])[:400]}")
        return "\n".join(out)
    except (ValueError, AttributeError, TypeError):
        return text


def progress_bar(state, width=10):
    state = {"DONE": "READY_FOR_HUMAN", "FIXING": "IMPLEMENTING"}.get(state, state)
    idx = PROGRESS.index(state) if state in PROGRESS else 0
    filled = round(width * idx / (len(PROGRESS) - 1))
    return "█" * filled + "░" * (width - filled)


def worker_alive(state, proc="/proc"):
    if (state or {}).get("demo"):
        return state.get("state") not in TERMINAL and state.get("state") != "PAUSED_USAGE_LIMIT"
    pid = (state or {}).get("worker_pid")
    if not pid_alive(pid):
        return False
    try:
        return "ferry" in Path(f"{proc}/{pid}/cmdline").read_text()
    except OSError:
        return False


@dataclass
class TicketView:
    key: str
    state: str
    summary: str = ""
    reason: str = ""
    base: str = ""
    worktree: str = ""
    pr_url: str = ""
    pr_number: int | None = None
    worker_pid: int | None = None
    running: bool = False
    stalled: bool = False
    needs_you: bool = False
    progress_state: str = "QUEUED"
    questions: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    rounds: tuple = (0, 0, 0)
    updated_at: str = ""
    local_only: bool = False

    @property
    def icon(self):
        return ICONS.get(self.state, " ")

    @property
    def tone(self):
        """Semantic colour class; the UI maps it to a palette (ok/wait/bad/warn/run/idle/off)."""
        if self.stalled or self.state == "PAUSED_USAGE_LIMIT":
            return "warn"
        if self.state in ("FAILED", "BLOCKED"):
            return "bad"
        if self.state == "NEEDS_INPUT":
            return "wait"
        if self.state in ("READY_FOR_HUMAN", "DONE"):
            return "ok"
        if self.state == "CANCELLED":
            return "off"
        return "run" if self.running else "idle"

    @property
    def stage(self):
        return stage_index(self.progress_state)

    @property
    def hint(self):
        if self.stalled:
            return "worker died: r resume"
        return HINTS.get(self.state, "")

    @property
    def label(self):
        return self.state.replace("_", " ")

    @property
    def bar(self):
        return progress_bar(self.progress_state)

    @property
    def extra(self):
        if self.stalled:
            return "worker not running"
        if self.state in NEEDS_YOU and self.reason:
            return self.reason[:60]
        return f"PR #{self.pr_number}" if self.pr_number else ""


def make_view(key, s, proc="/proc"):
    state = s.get("state") or "QUEUED"
    running = worker_alive(s, proc)
    resume = s.get("resume_state")
    at = resume if state in TERMINAL - {"READY_FOR_HUMAN", "DONE"} else state
    return TicketView(
        key=key, state=state, summary=s.get("summary") or "", reason=s.get("reason") or "",
        base=s.get("base") or "", worktree=s.get("worktree") or "", pr_url=s.get("pr_url") or "",
        pr_number=s.get("pr_number"), worker_pid=s.get("worker_pid"), running=running,
        stalled=state not in TERMINAL and state != "PAUSED_USAGE_LIMIT" and not running,
        needs_you=state in NEEDS_YOU, progress_state=at or state,
        questions=list(s.get("questions") or []) if state == "NEEDS_INPUT" else [],
        usage=s.get("usage") or {},
        rounds=(s.get("fix_rounds", 0), s.get("review_runs", 0), s.get("pr_review_runs", 0)),
        updated_at=s.get("updated_at") or "", local_only=bool(s.get("local_only")),
    )


def load_tickets(cfg, proc="/proc"):
    base = Path(cfg["state_dir"]) / "tickets"
    if not base.exists():
        return []
    views = []
    for p in sorted(base.iterdir()):
        try:
            s = read_state(cfg, p.name)
        except (OSError, ValueError):
            continue  # mid-write or corrupt: caller keeps its previous view
        if s:
            views.append(make_view(p.name, s, proc))
    return views


def slots_in_use(views):
    return sum(1 for v in views if v.running)


class LogTail:
    """Incremental reader for a ticket's events.log (like tail -f, by offset)."""

    def __init__(self, cfg, key, initial_lines=200):
        self.path = ticket_dir(cfg, key) / "events.log"
        self.offset = 0
        self.initial_lines = initial_lines
        self.started = False

    def read_new(self):
        if not self.path.exists():
            return []
        size = self.path.stat().st_size
        if size < self.offset:  # truncated/rotated
            self.offset = 0
            self.started = False
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            data = fh.read()
            self.offset = fh.tell()
        lines = data.decode("utf-8", "replace").splitlines()
        if not self.started:
            self.started = True
            lines = lines[-self.initial_lines:]
        return lines


def load_config_for_tui():
    return load_config()
