"""ferry-tui: Textual dashboard over ferry's state. Actions delegate to the ferry CLI."""

import asyncio
import re
import subprocess
from pathlib import Path

from rich.console import Group
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Footer, Input, Markdown, OptionList, RichLog, SelectionList, Static, TabbedContent, TabPane
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from . import theme
import ferry_common as fc
import ferry_sandbox
from .sprint import SprintError, fetch_sprint, mark_known
from .data import (
    STAGES, LogTail, TicketView, age, artifact_mtime, latest_review_name, load_config_for_tui, load_tickets,
    read_artifact, review_markdown, slots_in_use,
)

ROOT = Path(__file__).resolve().parent.parent
FERRY_CLI = str(ROOT / "ferry")
FERRY_RUN = str(ROOT / "bin" / "ferry-run")
POLL_SECONDS = 1.0
QUEUE_SECONDS = 10.0
SPIN_SECONDS = 0.12
NARROW_COLUMNS = 110
RESTART = 75  # exit code that makes bin/ferry-tui start again (theme changed)
RESUME_AT = ("VALIDATING", "PLANNING", "IMPLEMENTING", "COMMITTING")

# One palette for everything (chrome, rows, stepper, log): the active Omarchy theme.
PAL = theme.load()
BG, DEEP, SURFACE, RAISED, BORDER = PAL.bg, PAL.deep, PAL.surface, PAL.raised, PAL.border
FG, DIM, ACCENT, MUTED = PAL.fg, PAL.dim, PAL.accent, PAL.muted
TONES = {"ok": PAL.ok, "wait": PAL.wait, "bad": PAL.bad, "warn": PAL.warn, "run": PAL.run, "idle": DIM, "off": DIM}
GLYPHS = {"ok": "✓", "wait": "◆", "bad": "✗", "warn": "▲", "idle": "○", "off": "–"}
SPINNER = "◐◓◑◒"
SHORT = {"READY_FOR_HUMAN": "Ready", "DONE": "Done", "NEEDS_INPUT": "Needs input", "PAUSED_USAGE_LIMIT": "Paused",
         "FETCHING_CONTEXT": "Context", "SETTING_UP": "Setting up", "CREATING_PR": "Creating PR",
         "PR_REVIEW": "PR review"}
URGENCY = {"wait": 0, "bad": 0, "warn": 0, "run": 1, "idle": 2, "ok": 3, "off": 4}
BAR_WIDTH = 8
ROW_WIDTH = 40


def short_label(state):
    return SHORT.get(state) or state.replace("_", " ").capitalize()


def glyph(v: TicketView, frame: int):
    return SPINNER[frame % len(SPINNER)] if v.tone == "run" else GLYPHS[v.tone]


def mini_bar(v: TicketView):
    filled = round(BAR_WIDTH * v.stage / (len(STAGES) - 1))
    t = Text()
    t.append("━" * filled, TONES[v.tone] if v.tone != "idle" else DIM)
    t.append("─" * (BAR_WIDTH - filled), BORDER)
    return t


def row_prompt(v: TicketView, selected: bool, frame: int):
    tone = TONES[v.tone]
    head = Text()
    head.append("▎" if selected else " ", ACCENT)
    head.append(f"{glyph(v, frame)} ", tone)
    head.append(f"{v.key:<8}", f"bold {FG}")
    head.append(f" {short_label(v.state)}", tone)
    pad = max(1, ROW_WIDTH - head.cell_len - BAR_WIDTH)
    head.append(" " * pad)
    head.append_text(mini_bar(v))
    sub = Text()
    sub.append("▎" if selected else " ", ACCENT)
    summary = v.summary or v.extra or ""
    sub.append("  " + (summary[:ROW_WIDTH - 4] + "…" if len(summary) > ROW_WIDTH - 3 else summary), DIM)
    return Text("\n").join([head, sub]) + Text("\n")


def stepper(v: TicketView, frame: int, width: int = 200):
    done = v.state == "DONE"
    plain = sum(len(n) + 2 for n, _ in STAGES)
    sep = " ─ " if plain + 3 * (len(STAGES) - 1) <= width else " " if plain + len(STAGES) - 1 <= width else None
    t = Text()
    for i, (name, _) in enumerate(STAGES):
        if i:
            t.append(sep or " ", DIM)
        if done or i < v.stage:
            t.append(f"✓ {name}" if sep else "✓", TONES["ok"])
        elif i == v.stage:
            t.append(f"{glyph(v, frame)} {name}", f"bold {TONES[v.tone] if v.tone != 'idle' else FG}")
        else:
            t.append(f"○ {name}" if sep else "○", DIM)
    return t


LOG_RULES = [
    (re.compile(r"\bfailed\b|\berror\b|\bblocked\b|\babort|not running", re.I), TONES["bad"]),
    (re.compile(r"needs input|usage limit|paused|stalled", re.I), TONES["wait"]),
    (re.compile(r"passed|ready for human|created|finished|loaded|resumed|received|✓", re.I), TONES["ok"]),
    (re.compile(r"review|finding", re.I), ACCENT),
    (re.compile(r"started|queued|fetching|resum", re.I), TONES["run"]),
]


def log_text(line: str):
    m = re.match(r"(\d{4})-(\d\d-\d\d) (\d\d:\d\d)\s+(.*)", line)
    t = Text()
    if not m:
        t.append(line, FG)
        return t
    _, day, hhmm, msg = m.groups()
    t.append(f"{day} {hhmm}  ", DIM)
    color = next((c for rx, c in LOG_RULES if rx.search(msg)), FG)
    t.append(msg, color)
    return t


def tolerant(fn):
    """Timer callbacks can fire while the app is tearing down; ignore a missing widget then."""
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except (NoMatches, IndexError):
            return None
    wrapper.__name__ = fn.__name__
    return wrapper


class AnswerModal(ModalScreen):
    """Shows the agent's questions; returns the answer text ('go' accepts its assumptions)."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel"), Binding("ctrl+g", "accept", "Accept assumptions")]

    def __init__(self, view: TicketView):
        super().__init__()
        self.view = view

    def compose(self) -> ComposeResult:
        qs = self.view.questions or [self.view.reason or "(no questions recorded)"]
        with Vertical(classes="modal"):
            yield Static(f"[b {ACCENT}]{self.view.key}[/] [b]needs your answer[/]")
            with VerticalScroll(classes="modal-scroll"):
                for i, q in enumerate(qs, 1):
                    yield Static(f"[{TONES['wait']}]{i}.[/] {escape(q)}\n")
            yield Input(placeholder="Type your answer…", id="answer")
            yield Static(f"[{DIM}]Enter send · Ctrl+G accept the agent's assumptions · Esc cancel[/]")

    def on_mount(self):
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted):
        text = event.value.strip()
        if text:
            self.dismiss(text)

    def action_accept(self):
        self.dismiss("go")


class ChoiceModal(ModalScreen):
    """Pick one of several (label, value) options; returns the value."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel")]

    def __init__(self, title, choices):
        super().__init__()
        self.title_text = title
        self.choices = choices

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal"):
            yield Static(f"[b]{escape(self.title_text)}[/]")
            yield OptionList(*[Option(label, id=str(i)) for i, (label, _) in enumerate(self.choices)])
            yield Static(f"[{DIM}]Enter select · Esc cancel[/]")

    def on_mount(self):
        self.query_one(OptionList).focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected):
        self.dismiss(self.choices[int(event.option.id)][1])


STATUS_TONE = {"in progress": TONES["run"], "in review": ACCENT, "code review": ACCENT, "blocked": TONES["bad"]}


def sprint_row(t):
    """One line per sprint ticket: key, status, priority, summary; already-tracked tickets are dimmed."""
    row = Text()
    if t.known_state:
        row.append(f"{t.key:<9}", DIM)
        row.append(f"{t.summary[:60]}", DIM)
        row.append(f"   in ferry: {short_label(t.known_state)}", DIM)
        return row
    row.append(f"{t.key:<9}", f"bold {FG}")
    row.append(f"{t.status[:18]:<19}", STATUS_TONE.get(t.status.lower(), MUTED))
    row.append(f"{t.priority[:8]:<9}", TONES["warn"] if t.priority.lower() in ("highest", "high", "blocker") else DIM)
    row.append(t.summary[:64], FG)
    return row


class SprintModal(ModalScreen):
    """Pick tickets from your active sprint; dismisses with (keys, local_only) or None."""

    BINDINGS = [
        Binding("escape", "dismiss(None)", "Cancel"),
        Binding("enter", "start", "Start", priority=True),
        Binding("l", "toggle_local", "Local only"),
        Binding("r", "reload", "Reload"),
    ]

    def __init__(self, fetch, states):
        super().__init__()
        self.fetch = fetch
        self.states = states
        self.local = False
        self.tickets = []

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal"):
            yield Static(f"[b {ACCENT}]◈[/] [b]Your tickets in the active sprint[/]", id="sprint-title")
            yield Static("", id="sprint-status")
            yield SelectionList(id="sprint-list")
            yield Static("", id="sprint-hint")

    def on_mount(self):
        self.reload()

    def reload(self):
        self.tickets = []
        self.query_one("#sprint-list", SelectionList).display = False
        self.set_status(f"[{TONES['run']}]Fetching from Jira…[/]")
        self.refresh_hint()
        self.run_worker(self.load(), exclusive=True, group="sprint")

    async def load(self):
        try:
            tickets = mark_known(await self.fetch(), self.states)
        except SprintError as exc:
            self.set_status(f"[{TONES['bad']}]✗ {escape(str(exc))}[/]  [{DIM}](r to retry)[/]")
            return
        except Exception as exc:  # a broken fetch must not take the dashboard down
            self.set_status(f"[{TONES['bad']}]✗ {escape(type(exc).__name__)}: {escape(str(exc))}[/]  [{DIM}](r to retry)[/]")
            return
        self.tickets = tickets
        lst = self.query_one("#sprint-list", SelectionList)
        lst.clear_options()
        if not tickets:
            self.set_status(f"[{DIM}]No open tickets assigned to you in the active sprint.[/]")
            return
        lst.add_options([Selection(sprint_row(t), t.key, False, id=t.key, disabled=bool(t.known_state))
                        for t in tickets])
        lst.display = True
        lst.focus()
        free = sum(1 for t in tickets if not t.known_state)
        self.set_status(f"[{DIM}]{len(tickets)} ticket(s); {free} can be started.[/]")
        self.refresh_hint()

    def set_status(self, markup):
        self.query_one("#sprint-status", Static).update(markup)

    def selected(self):
        return list(self.query_one("#sprint-list", SelectionList).selected)

    def refresh_hint(self):
        n = len(self.selected()) if self.tickets else 0
        local = f"[{TONES['warn']}]on[/]" if self.local else "off"
        self.query_one("#sprint-hint", Static).update(
            f"[{DIM}]Space select · [/][b]Enter[/][{DIM}] start {n or ''} · L local-only: [/]{local}"
            f"[{DIM}] · R reload · Esc cancel[/]")

    def on_selection_list_selected_changed(self, _event):
        self.refresh_hint()

    def action_start(self):
        keys = self.selected()
        if not keys:
            self.notify("Select tickets with Space first", severity="warning")
            return
        self.dismiss((keys, self.local))

    def action_toggle_local(self):
        self.local = not self.local
        self.refresh_hint()

    def action_reload(self):
        self.reload()


class ConfirmTextModal(ModalScreen):
    """Destructive confirmation: the user must type the exact word."""

    BINDINGS = [Binding("escape", "dismiss(False)", "Cancel")]

    def __init__(self, title, body, word):
        super().__init__()
        self.title_text, self.body, self.word = title, body, word

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal danger"):
            yield Static(f"[b {TONES['bad']}]✗ {escape(self.title_text)}[/]")
            yield Static(escape(self.body) + f"\n\nType [b]{self.word}[/b] to confirm:")
            yield Input(id="confirm")
            yield Static(f"[{DIM}]Enter confirm · Esc cancel[/]")

    def on_mount(self):
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted):
        self.dismiss(event.value.strip().lower() == self.word)


class HelpModal(ModalScreen):
    BINDINGS = [Binding("escape,question_mark,q", "dismiss(None)", "Close")]

    def compose(self) -> ComposeResult:
        rows = [("↑ ↓  j k", "select ticket"), ("n", "pick tickets from your active sprint and start them"), ("a", "answer in Claude: opens the ticket's session, continues when you leave"),
                ("A", "type a short answer (Ctrl+G accepts assumptions)"),
                ("r", "resume, choosing where"), ("s", "stop the worker"),
                ("o", "open Claude in the worktree"), ("p", "open the PR"),
                ("x", "mark a ready ticket done (after the PR is merged)"),
                ("d", "discard ticket (cleanup --force)"), ("D", "discard ALL idle tickets"),
                ("1 2 3 4", "tabs: Log · Plan · Context · Review"), ("f", "fullscreen the tabs (Esc back)"),
                ("Ctrl+R  F5", "refresh every panel now"), ("R", "refresh one panel (menu)"),
                ("S", "settings: accounts and ticket sources"), ("E", "show or hide example tickets"),
                ("Tab", "switch pane on narrow terminals"), ("?", "this help"), ("q", "quit")]
        table = Table.grid(padding=(0, 2))
        for key, what in rows:
            table.add_row(Text(key, f"bold {ACCENT}"), Text(what, FG))
        note = Text("\nDiscard removes the worktree (uncommitted work is lost), the local branch and the private "
                    "bundle, and archives the state. Pushed branches and PRs are untouched. "
                    "Running tickets are skipped.", DIM)
        with Vertical(classes="modal"):
            yield Static(Text("Keys", "bold"))
            yield Static(Group(table, note))


class InputModal(ModalScreen):
    """One line of text; dismisses with the text (possibly empty) or None on Esc."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel")]

    def __init__(self, title, hint="", placeholder="", value=""):
        super().__init__()
        self.title_text, self.hint, self.placeholder, self.value = title, hint, placeholder, value

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal"):
            yield Static(f"[b]{escape(self.title_text)}[/]")
            if self.hint:
                yield Static(Text(self.hint, DIM))
            yield Input(value=self.value, placeholder=self.placeholder)
            yield Static(f"[{DIM}]Enter confirm · Esc cancel[/]")

    def on_mount(self):
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted):
        self.dismiss(event.value.strip())


class SettingsModal(ModalScreen):
    """Accounts and ticket sources. Dismisses with an action tuple for the app to carry out, or None."""

    BINDINGS = [
        Binding("escape,S,q", "dismiss(None)", "Close"),
        Binding("d,delete", "remove", "Remove source"),
    ]

    def __init__(self, cfg, accounts):
        super().__init__()
        self.cfg, self.accounts = cfg, accounts

    def rows(self):
        a, rows = self.accounts, []
        claude = a.get("claude") or {}
        who = claude.get("email") or "not signed in"
        plan = f" · {claude['plan']}" if claude.get("plan") else ""
        org = f" · {claude['org']}" if claude.get("org") else ""
        rows.append(Option(Text("ACCOUNTS", f"bold {MUTED}"), disabled=True))
        rows.append(Option(Text.assemble(("  claude   ", DIM), (who, FG), (plan + org, MUTED),
                                         (f"   {fc.tilde(claude.get('dir', ''))}" if claude.get("dir") else "", DIM),
                                         ("   Enter: change", ACCENT)), id="claude"))
        rows.append(Option(Text.assemble(("  github   ", DIM), (a.get("github") or "not signed in", FG),
                                         ("" if a.get("github") else "   run: gh auth login", DIM)), disabled=True))
        mode = ferry_sandbox.settings(self.cfg)["mode"]
        live = mode != "off" and ferry_sandbox.available()
        rows.append(Option(Text.assemble(("  sandbox  ", DIM), ("on (bubblewrap)" if live else "OFF", TONES["ok"] if live else TONES["bad"]),
                                         ("" if live else "   agents run without isolation. Install bubblewrap.", DIM)), disabled=True))
        rows.append(Option(Text(""), disabled=True))
        rows.append(Option(Text("TICKET SOURCES", f"bold {MUTED}"), disabled=True))
        for i, src in enumerate(fc.sources(self.cfg)):
            ok = bool(src["cloud_id"])
            rows.append(Option(Text.assemble(
                ("  ● " if ok else "  ○ ", TONES["ok"] if ok else TONES["warn"]), (f"{src['name']:<28}", FG),
                (src["type"], MUTED), (f"   {src['ticket_pattern']}" if src["ticket_pattern"] else "   all keys", DIM),
                ("" if ok else "   no cloud id. Remove it and add it again.", TONES["warn"])), id=f"src:{i}"))
        if not fc.sources(self.cfg):
            rows.append(Option(Text("  no source", DIM), disabled=True))
        rows.append(Option(Text("  + Add a source (paste its URL)", f"bold {ACCENT}"), id="add"))
        rows.append(Option(Text(""), disabled=True))
        rows.append(Option(Text("PREVIEW", f"bold {MUTED}"), disabled=True))
        demo = self.cfg.get("_demo")
        rows.append(Option(Text.assemble(("  demo data  ", DIM), ("on" if demo else "off", TONES["warn"] if demo else FG),
                                         ("   Enter: " + ("leave the demo" if demo else "show example tickets"), ACCENT)),
                           id="demo"))
        return rows

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal"):
            yield Static(Text("Settings", "bold"))
            yield OptionList(*self.rows(), id="settings-list")
            yield Static(Text("Enter: select · d: remove source · Esc: close", DIM))
            if self.cfg.get("_demo"):
                yield Static(Text("Demo data is on. Ferry does not save changes.", TONES["warn"]))

    def on_mount(self):
        ol = self.query_one("#settings-list", OptionList)
        ol.focus()
        ol.highlighted = next((i for i, o in enumerate(self.rows()) if o.id == "add"), 0)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected):
        self.dismiss((event.option.id,))

    def action_remove(self):
        ol = self.query_one("#settings-list", OptionList)
        opt = ol.get_option_at_index(ol.highlighted) if ol.highlighted is not None else None
        if opt and str(opt.id).startswith("src:"):
            self.dismiss(("remove", int(str(opt.id)[4:])))


class SettingsButton(Static):
    def on_click(self):
        self.app.action_settings()


class TvTui(App):
    TITLE = "ferry"
    ENABLE_COMMAND_PALETTE = False
    CSS = f"""
    * {{ scrollbar-background: {BG}; scrollbar-background-hover: {BG}; scrollbar-background-active: {BG};
         scrollbar-color: {BORDER}; scrollbar-color-hover: {DIM}; scrollbar-color-active: {ACCENT};
         scrollbar-corner-color: {BG}; }}
    Screen {{ background: {BG}; }}
    #header {{ height: 1; background: {DEEP}; padding: 0 1; }}
    #header-left {{ width: 1fr; }}
    #header-right {{ width: auto; }}
    #accounts {{ height: 1; background: {DEEP}; padding: 0 1; }}
    #accounts-left {{ width: 1fr; }}
    #accounts-right {{ width: auto; }}
    #accounts-right:hover {{ background: {RAISED}; }}
    #body {{ height: 1fr; padding: 0 1; }}
    #left {{ width: 46; border: round {BORDER}; background: {BG}; }}
    #left:focus-within {{ border: round {ACCENT}; }}
    #right {{ width: 1fr; margin-left: 1; }}
    #detail {{ height: auto; max-height: 16; border: round {BORDER}; padding: 0 2; background: {SURFACE}; }}
    #tabs {{ height: 1fr; border: round {BORDER}; background: {BG}; }}
    #tabs:focus-within {{ border: round {ACCENT}; }}
    TabbedContent {{ background: {BG}; }}
    Tabs {{ background: {BG}; }}
    TabPane {{ padding: 0 1; background: {BG}; }}
    #tickets {{ height: 1fr; background: {BG}; border: none; padding: 0; }}
    #tickets > .option-list--option {{ padding: 0; }}
    #tickets > .option-list--option-highlighted {{ background: {RAISED}; text-style: none; }}
    #tickets:focus > .option-list--option-highlighted {{ background: {RAISED}; text-style: none; }}
    #tickets > .option-list--option-hover {{ background: {RAISED}; }}
    #log, #logview, RichLog {{ background: {BG}; }}
    Markdown {{ background: {BG}; padding: 0 1; }}
    Footer {{ background: {DEEP}; }}
    ModalScreen {{ align: center middle; background: {BG} 70%; }}
    .modal SelectionList {{ background: {SURFACE}; border: none; margin: 1 0; height: auto; max-height: 18; }}
    .modal SelectionList > .option-list--option-highlighted {{ background: {RAISED}; text-style: none; }}
    .modal SelectionList:focus > .option-list--option-highlighted {{ background: {RAISED}; text-style: none; }}
    .modal SelectionList > .selection-list--button {{ color: {BORDER}; background: {SURFACE}; }}
    .modal SelectionList > .selection-list--button-highlighted {{ color: {DIM}; background: {RAISED}; }}
    .modal SelectionList > .selection-list--button-selected {{ color: {PAL.ok}; background: {SURFACE}; text-style: bold; }}
    .modal SelectionList > .selection-list--button-selected-highlighted {{ color: {PAL.ok}; background: {RAISED}; text-style: bold; }}
    .modal {{ width: 80%; max-width: 100; height: auto; max-height: 85%; border: round {ACCENT};
              background: {SURFACE}; padding: 1 2; }}
    .modal.danger {{ border: round {TONES['bad']}; }}
    .modal-scroll {{ height: auto; max-height: 18; margin: 1 0; }}
    .modal Input {{ margin: 1 0; }}
    .modal OptionList {{ background: {SURFACE}; border: none; margin: 1 0; height: auto; max-height: 14; }}
    .modal OptionList > .option-list--option-highlighted {{ background: {RAISED}; text-style: none; }}
    .modal OptionList:focus > .option-list--option-highlighted {{ background: {RAISED}; text-style: none; }}
    .modal OptionList > .option-list--option-disabled {{ color: {DIM}; }}
    .narrow #left {{ width: 1fr; }}
    .narrow #right {{ display: none; margin-left: 0; }}
    .narrow.show-detail #left {{ display: none; }}
    .narrow.show-detail #right {{ display: block; }}
    """
    BINDINGS = [
        Binding("j,down", "move(1)", "Down", show=False),
        Binding("k,up", "move(-1)", "Up", show=False),
        Binding("n", "sprint", "Sprint"),
        Binding("S", "settings", "Settings"),
        Binding("E", "demo", "Demo data"),
        Binding("a", "answer", "Answer"),
        Binding("A", "answer_text", "Type answer", show=False),
        Binding("r", "resume", "Resume"),
        Binding("s", "stop", "Stop", show=False),
        Binding("o", "open", "Open"),
        Binding("p", "pr", "PR"),
        Binding("x", "done", "Done", show=False),
        Binding("d", "discard", "Discard", show=False),
        Binding("D", "discard_all", "Discard all", show=False),
        Binding("ctrl+r,f5", "refresh('all')", "Refresh"),
        Binding("R", "refresh_menu", "Refresh…", show=False),
        Binding("f", "full_tabs", "Fullscreen", show=False),
        Binding("1", "tab('log')", "Log", show=False),
        Binding("2", "tab('plan')", "Plan", show=False),
        Binding("3", "tab('context')", "Context", show=False),
        Binding("4", "tab('review')", "Review", show=False),
        Binding("question_mark", "help", "Help"),
        Binding("tab", "toggle_pane", "Pane", show=False),
        Binding("escape", "minimize", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.cfg = load_config_for_tui()
        self.views: list[TicketView] = []
        self.selected: str | None = None
        self.tail: LogTail | None = None
        self.queue_text = ""
        self.frame = 0
        self.sprint_fetch = lambda: fetch_sprint(self.cfg)  # replaced in tests
        self._row_keys: list[str] = []
        self._artifact_seen: dict = {}
        self.accounts: dict = {}

    def q(self, selector, widget_type=None):
        """Query the main screen, even while a modal is on top (timers keep updating the dashboard)."""
        return self.screen_stack[0].query_one(selector, widget_type)

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Static(id="header-left")
            yield Static(id="header-right")
        with Horizontal(id="accounts"):
            yield Static(id="accounts-left")
            yield SettingsButton(Text.assemble(("⚙ settings ", MUTED), ("S", f"bold {ACCENT}")), id="accounts-right")
        with Horizontal(id="body"):
            with Vertical(id="left"):
                yield OptionList(id="tickets")
            with Vertical(id="right"):
                yield Static(id="detail")
                with TabbedContent(id="tabs", initial="log"):
                    with TabPane("Log", id="log"):
                        yield RichLog(id="logview", wrap=True, markup=False, highlight=False)
                    with TabPane("Plan", id="plan"):
                        with VerticalScroll():
                            yield Markdown(id="plan-md")
                    with TabPane("Context", id="context"):
                        with VerticalScroll():
                            yield Markdown(id="context-md")
                    with TabPane("Review", id="review"):
                        with VerticalScroll():
                            yield Markdown(id="review-md")
        yield Footer()

    def on_mount(self):
        self.theme = "textual-light" if theme.luminance(BG) > 0.5 else "textual-dark"
        self.q("#tickets").focus()
        self.refresh_data()
        self.set_interval(POLL_SECONDS, self.refresh_data)
        self.set_interval(SPIN_SECONDS, self.tick)
        self.set_interval(QUEUE_SECONDS, self.refresh_queue)
        self.load_accounts()
        self.theme_stamp = theme.theme_stamp()
        self.set_interval(2.0, self.check_theme)
        self.refresh_queue()
        self.on_resize()

    def load_accounts(self):
        """Who the sessions run as (Claude + GitHub) and where tickets come from; the gh call runs off the UI thread."""
        if self.cfg.get("_demo"):
            self.accounts = dict(self.cfg["_demo_accounts"])
            self.render_accounts()
            return
        self.accounts = {"claude": fc.claude_account(self.cfg), "github": self.accounts.get("github", "")}
        self.render_accounts()

        async def github():
            login = await asyncio.to_thread(fc.gh_account)
            if login != self.accounts.get("github"):
                self.accounts["github"] = login
                self.render_accounts()
        self.run_worker(github(), exclusive=True, group="accounts")

    @tolerant
    def render_accounts(self):
        a = self.accounts
        claude = a.get("claude") or {}
        t = Text()
        t.append("claude ", DIM)
        t.append(claude.get("email") or "not signed in", FG if claude.get("email") else TONES["warn"])
        if claude.get("plan"):
            t.append(f" · {claude['plan']}", MUTED)
        t.append("   github ", DIM)
        t.append(a.get("github") or "—", FG if a.get("github") else DIM)
        srcs = fc.sources(self.cfg)
        t.append("   tickets from ", DIM)
        if not srcs:
            t.append("no source (press S)", TONES["warn"])
        for i, src in enumerate(srcs):
            n = sum(1 for v in self.views if fc.source_for(self.cfg, v.key)["name"] == src["name"])
            t.append(("" if i == 0 else "  ") + "● ", TONES["ok"] if src["cloud_id"] else TONES["warn"])
            t.append(src["name"], FG)
            t.append(f" {n}", MUTED)
        self.q("#accounts-left", Static).update(t)

    def action_settings(self):
        if isinstance(self.screen, ModalScreen):
            return
        self.push_screen(SettingsModal(self.cfg, self.accounts), self.settings_done)

    def settings_done(self, result):
        if not result:
            return
        action = result[0]
        if action == "demo":
            return self.action_demo()
        if self.cfg.get("_demo"):
            self.notify("Demo data is on. Ferry does not save settings. Press E to leave.", severity="warning")
            return self.action_settings()
        if action == "add":
            self.push_screen(InputModal("Add a ticket source", "Enter the address of your Jira site.",
                                        "https://your-team.atlassian.net"), self.source_url)
        elif action == "claude":
            dirs = fc.claude_dirs()
            if len(dirs) < 2:
                self.notify("Ferry found only one Claude account (" + (fc.tilde(dirs[0]) if dirs else "none") +
                            "). To add one, run: CLAUDE_CONFIG_DIR=<dir> claude", severity="warning", timeout=8)
                return self.action_settings()
            choices = [(f"{fc.claude_account({'claude_config_dir': d})['email'] or 'not signed in'}   {fc.tilde(d)}", d)
                       for d in dirs]
            self.push_screen(ChoiceModal("Claude account for ferry's sessions", choices), self.claude_picked)
        elif action == "remove":
            gone = fc.remove_source(self.cfg, result[1])
            self.notify(f"Removed source {gone['name']}.")
            self.reload_config()
            self.action_settings()
        else:
            self.action_settings()

    def source_url(self, url):
        if not url:
            return self.action_settings()
        self.push_screen(InputModal("Ticket key prefix (optional)",
                                    "Tickets with this prefix (for example WEB-123) use this source. Press Enter to accept all keys.", "WEB"),
                         lambda prefix: self.add_source(url, prefix))

    def add_source(self, url, prefix):
        if prefix is None:
            return self.action_settings()

        async def work():
            try:
                src, found = await asyncio.to_thread(fc.add_source, self.cfg, url, prefix)
            except ValueError as e:
                self.notify(str(e), severity="error")
            else:
                self.notify(f"Added {src['name']}" + ("" if found else " (couldn't read its cloud id; the sprint picker needs one)"),
                            severity="information" if found else "warning", timeout=6)
            self.reload_config()
            self.action_settings()
        self.notify("Reading the site…", timeout=2)
        self.run_worker(work(), group="source")

    def claude_picked(self, directory):
        if directory:
            fc.update_config_file(lambda d: d.__setitem__("claude_config_dir", fc.tilde(directory)))
            self.notify("Claude account changed. New sessions use it.")
            self.reload_config()
        self.action_settings()

    def action_demo(self):
        """Preview the dashboard on made-up tickets (E again to leave). Your real tickets and config stay untouched."""
        import os
        if self.cfg.get("_demo"):
            os.environ.pop("FERRY_DEMO", None)
            fc.DEMO_MARKER.unlink(missing_ok=True)
            self.notify("Demo data is off.")
        else:
            os.environ["FERRY_DEMO"] = "1"
            self.notify("Demo data is on. The tickets are not real. Press E to leave.", timeout=5)
        self.selected, self._row_keys, self.views = None, [], []
        self.reload_config()
        self.refresh_data()

    def reload_config(self):
        self.cfg = load_config_for_tui()
        self.load_accounts()

    def check_theme(self):
        """Omarchy theme switched: leave with RESTART so ferry-tui relaunches in the new colours."""
        if theme.theme_stamp() != self.theme_stamp:
            self.exit(return_code=RESTART)

    def on_resize(self, _event=None):
        self.set_class(self.size.width < NARROW_COLUMNS, "narrow")

    # ---- data refresh -------------------------------------------------

    @tolerant
    def sync_demo(self):
        """`ferry demo on|off` in another terminal: follow it, so demo tickets never stay on screen."""
        if fc.demo_active() == bool(self.cfg.get("_demo")):
            return
        self.selected, self._row_keys, self.views = None, [], []
        self.reload_config()
        self.notify("Demo data is on." if self.cfg.get("_demo") else "Demo data is off.")

    def refresh_data(self):
        if not self.screen_stack[0].query("#left"):
            return  # the timer fired before the screen was built or after it was closed
        self.sync_demo()
        views = sorted(load_tickets(self.cfg), key=lambda v: (URGENCY[v.tone], v.key))
        if not views and self.views and self._has_state_files():
            views = self.views  # a read failed mid-write: keep the last good view
        changed = [(v.key, v.state, v.running, v.stalled) for v in views] != \
                  [(v.key, v.state, v.running, v.stalled) for v in self.views]
        self.views = views
        if self.selected not in [v.key for v in views]:
            self.selected = views[0].key if views else None
        self.q("#left").border_title = f"Tickets ({len(views)})" if views else "Tickets"
        self.render_rows()
        self.render_detail()
        self.render_header()
        self.pump_log()
        self.pump_artifacts()
        if changed:
            self.refresh_bindings()

    def _has_state_files(self):
        base = Path(self.cfg["state_dir"]) / "tickets"
        return base.exists() and any((p / "state.json").exists() for p in base.iterdir())

    @tolerant
    def tick(self):
        self.frame += 1
        if any(v.tone == "run" for v in self.views):
            self.render_rows()
            self.render_detail()

    def render_header(self):
        n = self.cfg.get("max_concurrent", 3)
        left = Text()
        left.append("◈ ferry", f"bold {ACCENT}")
        running = slots_in_use(self.views)
        left.append(f"   {running}/{n} running", TONES["run"] if running else DIM)
        for label, tone, pred in (
            ("waiting for you", "wait", lambda v: v.state in ("NEEDS_INPUT", "BLOCKED")),
            ("failed", "bad", lambda v: v.state == "FAILED"),
            ("stalled", "warn", lambda v: v.stalled),
            ("ready", "ok", lambda v: v.state == "READY_FOR_HUMAN"),
            ("done", "ok", lambda v: v.state == "DONE"),
        ):
            count = sum(1 for v in self.views if pred(v))
            if count:
                left.append(f"   {GLYPHS[tone]} {count}" + ("" if self.has_class("narrow") else f" {label}"),
                            TONES[tone])
        self.render_accounts()
        self.q("#header-left", Static).update(left)
        right = Text()
        if self.cfg.get("_demo"):
            right.append(" DEMO DATA ", f"bold {BG} on {TONES['warn']}")
            right.append("  E to leave   ", DIM)
        right.append(self.queue_text, DIM)
        self.q("#header-right", Static).update(right)

    def render_rows(self):
        ol = self.q("#tickets", OptionList)
        keys = [v.key for v in self.views]
        if keys != self._row_keys:
            self._row_keys = keys
            ol.clear_options()
            if not self.views:
                ol.add_option(Option(Text.assemble(("\n  No tickets yet.\n\n", FG), ("  n", ACCENT), ("  pick tickets from your sprint\n", DIM), ("  S", ACCENT), ("  add a ticket source\n", DIM), ("  E", ACCENT), ("  look at example tickets\n", DIM), ("\n  Or in a terminal:  ferry <TICKET>\n", DIM)),
                                     disabled=True))
                return
            ol.add_options([Option(row_prompt(v, v.key == self.selected, self.frame), id=v.key)
                            for v in self.views])
            ol.highlighted = keys.index(self.selected) if self.selected in keys else 0
            return
        for v in self.views:
            ol.replace_option_prompt(v.key, row_prompt(v, v.key == self.selected, self.frame))

    def render_detail(self):
        v = self.current()
        box = self.q("#detail", Static)
        if not v:
            box.update(Text("Select a ticket", DIM))
            return
        tone = TONES[v.tone]
        title = Text()
        title.append(v.key, f"bold {ACCENT}")
        title.append("  " + (v.summary or ""), f"bold {FG}")
        chips = Text()
        chips.append(f" {glyph(v, self.frame)} {short_label(v.state).upper()} ", f"bold {BG} on {tone}")
        chips.append(f"   {age(v.updated_at)}", DIM)
        chips.append("   worker ", DIM)
        chips.append(f"pid {v.worker_pid}" if v.running else "idle", TONES["run"] if v.running else DIM)
        parts = [title, chips, Text(), stepper(v, self.frame, max(20, box.size.width - 6))]
        if v.hint or v.questions:
            nxt = Text()
            nxt.append("→ ", f"bold {tone}")
            nxt.append(v.hint or "", FG)
            if v.questions:
                nxt.append(f"  ({len(v.questions)} question{'s' if len(v.questions) != 1 else ''})", DIM)
            parts += [Text(), Panel(nxt, border_style=tone, padding=(0, 1), style=f"on {SURFACE}")]
        if v.reason and v.state in ("FAILED", "BLOCKED", "NEEDS_INPUT", "PAUSED_USAGE_LIMIT") and v.reason != v.hint:
            parts.append(Text(v.reason[:300], DIM))
        meta = Table.grid(padding=(0, 2))
        meta.add_column(style=DIM)
        meta.add_column(style=FG, overflow="fold")
        meta.add_column(style=DIM)
        meta.add_column(style=FG, overflow="fold")
        meta.add_row("base", v.base or "-", "rounds", f"fix {v.rounds[0]} · review {v.rounds[1]} · pr {v.rounds[2]}")
        usage = f"{v.usage.get('runs', 0)} runs · {v.usage.get('output_tokens', 0):,} tok" if v.usage else "-"
        meta.add_row("PR", v.pr_url or ("local only" if v.local_only else "-"), "usage", usage)
        parts += [Text(), meta]
        box.update(Group(*parts))

    @tolerant
    def refresh_queue(self):
        async def go():
            try:
                proc = await asyncio.create_subprocess_exec(
                    FERRY_RUN, "queue", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                out, _ = await asyncio.wait_for(proc.communicate(), 3)
                self.queue_text = (out.decode().splitlines() or [""])[0]
            except Exception:
                self.queue_text = "queue: unavailable"
            self.render_header()
        self.run_worker(go(), exclusive=True, group="queue")

    # ---- log and artifacts --------------------------------------------

    def pump_log(self):
        v = self.current()
        log = self.q("#logview", RichLog)
        if not v:
            return
        if self.tail is None or self.tail.path.parent.name != v.key:
            self.tail = LogTail(self.cfg, v.key)
            log.clear()
        for line in self.tail.read_new():
            log.write(log_text(line))

    def pump_artifacts(self):
        v = self.current()
        if not v:
            return
        review = latest_review_name(self.cfg, v.key)
        sources = {"plan-md": ("plan.md", None), "context-md": ("context.md", None),
                   "review-md": (review, review_markdown)}
        for widget_id, (name, transform) in sources.items():
            stamp = (v.key, name, artifact_mtime(self.cfg, v.key, name) if name else 0)
            if self._artifact_seen.get(widget_id) == stamp:
                continue
            self._artifact_seen[widget_id] = stamp
            text = read_artifact(self.cfg, v.key, name) if name else None
            if text is None:
                text = "*Nothing here yet.*"
            elif transform:
                text = transform(text)
            self.q(f"#{widget_id}", Markdown).update(text)

    # ---- selection ----------------------------------------------------

    def current(self) -> TicketView | None:
        return next((v for v in self.views if v.key == self.selected), None)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted):
        if event.option_list.id == "tickets" and event.option.id and event.option.id != self.selected:
            self.selected = event.option.id
            self.render_rows()
            self.render_detail()
            self.pump_log()
            self.pump_artifacts()
            self.refresh_bindings()

    def check_action(self, action, parameters):
        """Footer shows only what applies to the selected ticket (others are dimmed)."""
        v = self.current()
        rules = {
            "answer": v and v.state in ("NEEDS_INPUT", "BLOCKED"),
            "answer_text": v and v.state in ("NEEDS_INPUT", "BLOCKED"),
            "resume": v and not v.running and v.state != "NEEDS_INPUT",
            "stop": v and v.running,
            "open": v and not v.running,
            "pr": v and v.pr_number,
            "done": v and not v.running and v.state == "READY_FOR_HUMAN",
            "discard": v and not v.running,
            "discard_all": any(not x.running for x in self.views),
        }
        if action in rules:
            return True if rules[action] else None
        return True

    def action_move(self, delta):
        ol = self.q("#tickets", OptionList)
        ol.action_cursor_down() if delta > 0 else ol.action_cursor_up()

    def action_tab(self, name):
        self.q(TabbedContent).active = name

    # ---- forced refresh -----------------------------------------------

    PANELS = [
        ("Everything", "all"),
        ("Tickets list", "tickets"),
        ("Detail", "detail"),
        ("Log tab", "log"),
        ("Plan tab", "plan"),
        ("Context tab", "context"),
        ("Review tab", "review"),
        ("Header and queue", "queue"),
    ]

    def refresh_panel(self, name):
        """Force one panel to reload from disk, bypassing the change detection the timers rely on."""
        if name in ("all", "tickets"):
            self._row_keys = []  # rebuild the list from scratch
        if name in ("all", "log"):
            self.tail = None  # re-read events.log from the start (pump_log clears the view)
        if name in ("all", "plan"):
            self._artifact_seen.pop("plan-md", None)
        if name in ("all", "context"):
            self._artifact_seen.pop("context-md", None)
        if name in ("all", "review"):
            self._artifact_seen.pop("review-md", None)
        if name in ("all", "queue"):
            self.refresh_queue()
        if name == "detail":
            self.views = load_tickets(self.cfg) or self.views
            self.render_detail()
        else:
            self.refresh_data()

    def action_refresh(self, name="all"):
        self.refresh_panel(name)
        label = dict((v, k) for k, v in self.PANELS).get(name, name)
        self.notify(f"Refreshed: {label}", timeout=2)

    def action_refresh_menu(self):
        def done(name):
            if name:
                self.action_refresh(name)
        self.push_screen(ChoiceModal("Refresh which panel?", self.PANELS), done)

    def action_toggle_pane(self):
        self.toggle_class("show-detail")

    def action_full_tabs(self):
        self.screen.maximize(self.q("#tabs"))

    def action_minimize(self):
        self.screen.minimize()

    # ---- actions (delegate to the CLI) --------------------------------

    def run_cli(self, *args):
        """Run `ferry <args>`; show its output (or error) as a notification."""
        async def go():
            proc = await asyncio.create_subprocess_exec(
                FERRY_CLI, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                stdin=asyncio.subprocess.DEVNULL, cwd=str(ROOT))
            out, _ = await proc.communicate()
            text = out.decode(errors="replace").strip() or "(no output)"
            self.notify(text[-400:], severity="information" if proc.returncode == 0 else "error", timeout=8)
            self.refresh_data()
        self.run_worker(go(), group="cli")

    def run_cli_many(self, commands):
        async def go():
            results = []
            for args in commands:
                proc = await asyncio.create_subprocess_exec(
                    FERRY_CLI, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                    stdin=asyncio.subprocess.DEVNULL, cwd=str(ROOT))
                out, _ = await proc.communicate()
                results.append((args[1], proc.returncode, out.decode(errors="replace").strip()))
            failed = [(k, o) for k, rc, o in results if rc != 0]
            if failed:
                self.notify("\n".join(f"{k}: {o[-120:]}" for k, o in failed), severity="error", timeout=12)
            ok = len(results) - len(failed)
            if ok:
                self.notify(f"{ok} ticket(s) discarded", timeout=6)
            self.selected = None
            self.refresh_data()
        self.run_worker(go(), group="cli")

    def need(self):
        v = self.current()
        if not v:
            self.notify("No ticket selected", severity="warning")
        return v

    def action_answer(self):
        """Answer inside the ticket's Claude session; the ticket resumes when you leave it."""
        v = self.need()
        if not v:
            return
        if v.state not in ("NEEDS_INPUT", "BLOCKED"):
            self.notify(f"{v.key} is not waiting for input ({short_label(v.state)})", severity="warning")
            return
        with self.suspend():
            subprocess.call([FERRY_CLI, "respond", v.key, "--chat"], cwd=str(ROOT))
        self.refresh_data()

    def action_answer_text(self):
        v = self.need()
        if not v:
            return
        if v.state not in ("NEEDS_INPUT", "BLOCKED"):
            self.notify(f"{v.key} is not waiting for input ({short_label(v.state)})", severity="warning")
            return

        def done(answer):
            if answer:
                self.run_cli("respond", v.key, "-m", answer)
        self.push_screen(AnswerModal(v), done)

    def action_resume(self):
        v = self.need()
        if not v:
            return
        if v.state == "NEEDS_INPUT":
            self.notify(f"{v.key} is waiting for answers: press a", severity="warning")
            return
        choices = [("Resume where it stopped", ()),
                   ("Accept remaining review findings and continue  (--skip-review)", ("--skip-review",)),
                   ("Push and open the PR for a local-only ticket  (--push)", ("--push",))]
        choices += [(f"Restart at {s.capitalize()}  (--at {s})", ("--at", s)) for s in RESUME_AT]

        def done(extra):
            if extra is not None:
                self.run_cli("resume", v.key, *extra)
        self.push_screen(ChoiceModal(f"Resume {v.key}", choices), done)

    def action_stop(self):
        v = self.need()
        if not v:
            return

        def done(ok):
            if ok:
                self.run_cli("stop", v.key)
        self.push_screen(ChoiceModal(f"Stop {v.key}?", [("Yes, stop the worker", True), ("No", False)]), done)

    def action_sprint(self):
        states = {v.key: v.state for v in self.views}

        def done(result):
            if result:
                keys, local = result
                self.run_cli("start", *keys, *(["--local"] if local else []))
        self.push_screen(SprintModal(self.sprint_fetch, states), done)

    def action_help(self):
        self.push_screen(HelpModal())

    def action_done(self):
        v = self.need()
        if not v:
            return
        if v.state == "DONE":
            self.notify(f"{v.key} is already done", severity="warning")
            return
        if v.running:
            self.notify(f"{v.key} is running: stop it first (s)", severity="warning")
            return
        if v.state != "READY_FOR_HUMAN":
            self.notify(f"{v.key} is not ready yet ({short_label(v.state)})", severity="warning")
            return
        choices = [("Yes, the PR is merged  (checks with gh)" if v.pr_number else "Yes, mark it done", ()),
                   ("Mark it done without checking the PR  (--force)", ("--force",)),
                   ("No", None)]

        def done(extra):
            if extra is not None:
                self.run_cli("done", v.key, *extra)
        self.push_screen(ChoiceModal(f"Mark {v.key} done?", choices), done)

    def action_discard(self):
        v = self.need()
        if not v:
            return
        if v.running:
            self.notify(f"{v.key} is running: stop it first (s)", severity="warning")
            return
        body = (f"Remove the worktree (uncommitted work is lost), local branch and bundle of {v.key}.\n"
                f"State is archived. Pushed branch/PR are untouched.")

        def done(ok):
            if ok:
                self.run_cli("cleanup", v.key, "--force")
        self.push_screen(ConfirmTextModal(f"Discard {v.key}?", body, "discard"), done)

    def action_discard_all(self):
        idle = [v.key for v in self.views if not v.running]
        busy = [v.key for v in self.views if v.running]
        if not idle:
            self.notify("Nothing to discard" if not busy else "Everything is running: stop tickets first",
                        severity="warning")
            return
        body = (f"Discard {len(idle)} ticket(s): {', '.join(idle)}\n"
                "Worktrees (uncommitted work is lost), local branches and bundles are removed; state is archived."
                + (f"\nSkipped (running): {', '.join(busy)}" if busy else ""))

        def done(ok):
            if ok:
                self.run_cli_many([("cleanup", k, "--force") for k in idle])
        self.push_screen(ConfirmTextModal("Discard ALL tickets?", body, "discard"), done)

    def action_open(self):
        v = self.need()
        if not v:
            return
        with self.suspend():
            subprocess.call([FERRY_CLI, "open", v.key], cwd=str(ROOT))
        self.refresh_data()

    def action_pr(self):
        v = self.need()
        if v:
            self.run_cli("pr", v.key)


def main():
    raise SystemExit(TvTui().run() or 0)
