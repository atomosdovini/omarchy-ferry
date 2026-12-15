# Ferry

Ferry carries tickets across: it takes tracker tickets from a ticket ID to a reviewed pull request, 2–3 at a time,
using headless [Claude Code](https://claude.com/claude-code) sessions. Automation stops at **READY_FOR_HUMAN**:
nothing here merges, approves, deploys, or pushes anything except the ticket's own branch.

![Ferry: the bar widget, the themed dashboard, settings and four themes](preview.png)

This is an [Omarchy](https://omarchy.org) plugin: a **bar widget** shows what is running, what waits for your answer
and what is ready for review; clicking it opens a **dashboard that wears your current Omarchy theme**.

```
ferry  ▸ 2  ◆ 1  ✓ 2  ▲ 2        running · needs your answer · ready for review · stalled or failed
```

- **Bar widget** with live counts and a tooltip listing every ticket. Horizontal and vertical bars.
- **Dashboard** sorted by urgency, with a pipeline stepper, live log, plan, context and review tabs.
- **Follows your theme:** colours come from the active Omarchy theme (light ones too) and switch live.
- **Accounts and sources at a glance:** the Claude account and plan, the GitHub login and every ticket source.
- **Settings (`S`)**: switch Claude account, add or remove Jira sources by pasting a URL.
- **Guided setup** (`ferry setup`) that detects your stack, and a **demo mode** (`E` in the dashboard) with example
  tickets, so you can see everything before connecting anything.
- **Human in charge:** it stops at READY_FOR_HUMAN. It never merges, approves or deploys, and pushes only the ticket's own branch.

<p align="center">
  <img src="docs/shots/tokyo-night.png" width="49%" alt="Dashboard on Tokyo Night">
  <img src="docs/shots/settings.png" width="49%" alt="Settings: accounts and ticket sources">
</p>
<p align="center">
  <img src="docs/shots/catppuccin-latte.png" width="24%" alt="catppuccin-latte">
  <img src="docs/shots/gruvbox.png" width="24%" alt="gruvbox">
  <img src="docs/shots/rose-pine.png" width="24%" alt="rose-pine">
  <img src="docs/shots/nord.png" width="24%" alt="nord">
</p>

## Install

```bash
omarchy plugin add https://github.com/atomosdovini/omarchy-ferry.git --enable
```

Then click the widget (it says *ferry · set up*), or in a terminal:

```bash
~/.config/omarchy/plugins/io.github.atomosdovini.ferry/ferry setup
```

The setup asks about your repository, base branch, Claude config dir, tracker, test/lint commands and commit
identity (detecting what it can), writes `~/.config/ferry/ferry.json`, offers to put `ferry`, `ferry-run` and
`ferry-tui` on your PATH, and finishes with `ferry doctor`. Move the widget with
`omarchy bar move io.github.atomosdovini.ferry --after omarchy.clock`.

Requirements: Omarchy 4, `python3`, `git`, [`gh`](https://cli.github.com) (authenticated) and `claude`
([Claude Code](https://claude.com/claude-code)). The dashboard installs [Textual](https://textual.textualize.io) into
`~/.local/share/ferry/tui-venv` on first run. The sprint picker and ticket fetching use the claude.ai Atlassian
connector (Jira); ferry never writes to your tracker.

Try it without connecting anything: press `E` in the dashboard, or run `ferry demo` (`ferry demo on` also puts demo
tickets in the bar widget; `ferry demo off` goes back).

```bash
omarchy plugin update io.github.atomosdovini.ferry     # update
omarchy plugin remove io.github.atomosdovini.ferry     # remove the plugin
```

### What it writes, and how to remove everything

Nothing outside these locations, and only when you ask for it (`ferry setup`, a ticket, settings):

| Path | What |
|---|---|
| `~/.config/ferry/ferry.json` | your configuration (never overwritten without asking) |
| `~/.local/state/ferry/` (or your `state_dir`) | ticket state and logs |
| `~/.local/share/ferry/tui-venv/` | the dashboard's Python environment (Textual) |
| `~/.local/bin/ferry`, `ferry-run`, `ferry-tui` | symlinks, only if you accept them in the setup |
| `~/ferry/worktrees/` (or your `worktrees_dir`) | git worktrees, one per ticket |

To clean up after removing the plugin: `rm -rf ~/.config/ferry ~/.local/state/ferry ~/.local/share/ferry`,
delete the three symlinks, and `ferry cleanup TICKET` any ticket worktrees first.

## Use

```bash
ferry PROJ-1842 PROJ-1847                # start (base: your default_base)
ferry PROJ-1725 --base PROJ-1723         # epic sub-ticket on the epic branch
ferry PROJ-1842 --local                  # stop after the commit: no push, no PR
ferry                                    # no arguments: the dashboard (first run: the setup)
ferry status [PROJ-1842] [--json]        # overview / detail (questions, usage, recent log)
ferry logs PROJ-1842 -f
ferry respond PROJ-1842 [-m "answer"]    # answer NEEDS_INPUT, continues automatically
ferry respond PROJ-1842 --chat           # answer inside the ticket's Claude session instead
ferry resume PROJ-1842 [--push|--skip-review|--at VALIDATING|--reuse-branch|--force-repo]
ferry open PROJ-1842                     # interactive Claude in the worktree, same session
ferry stop PROJ-1842
ferry pr PROJ-1842
ferry done PROJ-1842                     # after merge: mark the ticket finished
ferry cleanup PROJ-1842                  # remove worktree, local branch, private bundle
ferry queue                              # shared resource queue (runner.queue)
ferry setup | init | doctor              # configure, write the example file, check prerequisites
```

## Pipeline

```
QUEUED → FETCHING_CONTEXT (Haiku + tracker connector) → SETTING_UP (git worktree)
→ CLARIFYING (warm-up + clarifying questions) → PLANNING → IMPLEMENTING (one persistent Opus session)
→ VALIDATING (orchestrator: lint + mapped tests) → FIXING ↺ → REVIEWING (fresh read-only Opus, max 2 fix cycles)
→ COMMITTING → PUSHING → CREATING_PR (draft) → PR_REVIEW (fresh read-only Sonnet) → READY_FOR_HUMAN → DONE (you, after merging)
exceptional: NEEDS_INPUT · BLOCKED · FAILED · CANCELLED · PAUSED_USAGE_LIMIT
```

CLARIFYING: after the warm-up, the agent lists questions that would give it better context, each with options and
the assumption it will follow. It stops at NEEDS_INPUT only when a question would change the implementation
(answer with `ferry respond TICKET`; `-m go` accepts its assumptions). Other questions and assumptions go into the PR
under "Assumptions to confirm". Only blocker/major review findings with medium+ confidence trigger fixes; the rest go
into the PR's Notes.

## Dashboard

Run `ferry` with no arguments (or `ferry tui`, or `bin/ferry-tui`) for a Textual TUI over the same state files: tickets sorted by urgency, a pipeline
stepper with the next action, and tabs for the live log, `plan.md`, `context.md` and the latest review. Actions call
the `ferry` CLI, so the rules stay in one place. Keys that don't apply to the selected ticket are dimmed.

`n` pick tickets from your active sprint and start them (`Space` select, `Enter` start, `L` local-only, `R` reload) · `a` answer inside the ticket's Claude session (continues when you leave it) · `A` type a short answer (Ctrl+G accepts the agent's assumptions) · `r` resume · `s` stop · `o` open Claude in the worktree ·
`p` PR · `x` done (after merge) · `d` discard ticket · `D` discard all (both `cleanup --force`, typed confirmation) · `1-4` tabs ·
`f` fullscreen tabs · `Ctrl+R`/`F5` refresh everything · `R` refresh one panel · `?` help · `Tab` switch pane on narrow terminals · `q` quit.

First run creates `tui/.venv` and installs `tui/requirements.txt`; the rest of Ferry stays dependency-free.
Tests: `tui/.venv/bin/python -m unittest discover -s tests` (the TUI smoke tests are skipped under system Python).

## Dashboard

Run `ferry` with no arguments (or click the widget). Tickets are sorted by urgency, with a pipeline stepper, the next
action, and tabs for the live log, `plan.md`, `context.md` and the latest review. Actions call the `ferry` CLI, so the
rules stay in one place. Keys that don't apply to the selected ticket are dimmed.

**Theme:** every colour comes from the active Omarchy theme (`~/.local/state/omarchy/current/theme/colors.toml`).
Surfaces, borders and dimmed text are blended from the theme's background and foreground, so light and dark themes
both work, and the dashboard restarts itself in the new colours when you switch themes. Without Omarchy it falls back
to Tokyo Night.

`n` pick tickets from your active sprint and start them (`Space` select, `Enter` start, `L` local-only, `R` reload) · `a` answer inside the ticket's Claude session (continues when you leave it) · `A` type a short answer (Ctrl+G accepts the agent's assumptions) · `r` resume · `s` stop · `o` open Claude in the worktree ·
`p` PR · `x` done (after merge) · `d` discard ticket · `D` discard all (both `cleanup --force`, typed confirmation) · `1-4` tabs ·
`f` fullscreen tabs · `Ctrl+R`/`F5` refresh everything · `R` refresh one panel · `?` help · `Tab` switch pane on narrow terminals · `q` quit.

## Settings, accounts and sources

The strip under the title shows who ferry works as and where tickets come from:

```
claude you@example.com · Max 5x   github you   tickets from ● acme.atlassian.net 6  ● studio.atlassian.net 2     ⚙ settings S
```

Press `S` (or click ⚙ settings) to switch the Claude account (any logged-in `~/.claude*` directory), see the GitHub
login, and **add or remove ticket sources**: paste a Jira site URL and ferry reads its cloud id for you; an optional key
prefix (`WEB`) routes tickets like `WEB-123` to that source. Several sources can be active at once; the sprint picker
lists your tickets from all of them. Changes are saved to `ferry.json`.

## Demo

`ferry demo` opens the dashboard on made-up tickets from two sources (nothing is read or written). `ferry demo on`
switches the bar widget and every read command to the demo data too, `ferry demo off` goes back; while it is on,
commands that would change anything refuse to run.

## Bar widget

Counts per group (running ▸, needs input ◆, ready ✓, stalled or failed ▲); hover lists the tickets; click opens the
dashboard; middle or right click refreshes. Check interval: `omarchy bar set io.github.atomosdovini.ferry interval 10`
(seconds, 3–300). The widget only runs `ferry status --json` (local files, no network) and `omarchy-launch-tui`.

## Configuration

Everything project-specific lives in `ferry.json` (default `~/.config/ferry/ferry.json`; `$FERRY_CONFIG` overrides the path). `ferry setup` writes it for you; `ferry init` writes the generic example to edit by hand; `examples/docker-staging.json` shows a Docker runner, a queue, a private bundle and a staging copy.

| Section | What it controls |
|---|---|
| `project` | `name`, `notes` (free text about the stack, fed into every prompt), `reviewer_persona`, `conventions_file` (repo file with house rules), `ticket_example`, `repo_id` / `other_repos` / `repo_routing` (how tickets are routed to repositories) |
| `repo`, `worktrees_dir`, `state_dir`, `default_base`, `ticket_pattern`, `copy_files` | where code and state live, the base branch, which keys count as tickets, and gitignored files each worktree needs |
| `staging_copy` | optional second PR with the same commits for a long-lived branch that drifted from `default_base` (`base`, `branch_suffix`, `title_suffix`). Example: cut `PROJ-1` from `origin/master`, open its PR to `master`, then on every push cherry-pick the new commits onto `PROJ-1-staging` (cut from `origin/staging`) and open `PROJ-1: … (staging)` → `staging`. A cherry-pick conflict stops at BLOCKED with the conflict left in the staging-copy worktree: resolve it, `git cherry-pick --continue`, then `ferry resume TICKET --at PUSHING`. `--base staging` skips the copy. |
| `tracker` | `type` (`jira`), `label`, `site`, `cloud_id` |
| `claude_config_dir`, `models`, `effort`, `max_*`, `max_concurrent`, `review_enabled` | the Claude account used and the pipeline's limits |
| `commit_name`, `commit_email`, `commit_trailer` | identity of the orchestrator's commits |
| `runner` | where agent commands run: `type` `local` or `docker` (+ `container`, `workspace_dir`, `container_workspace`, `start_hint`), `queue` / `queue_timeout` / `queued_env` to serialize commands on a shared resource, optional `private_bundle` for per-ticket dependency isolation |
| `commands` | named commands for `ferry-run <name> [args]`; templates may use `{args}` and `{base}`; `queued` puts them in the queue; `help` is shown to the agent |
| `gate` | what runs before review: `lint` / `test` (names from `commands`), `test_map` (changed file → test file), `test_path_regex`, `test_result_regex`, weakened-test patterns, `testing_footer` |
| `pr_notes` | `[{"if_changed": regex, "note": text}]` lines added to the PR's Notes |
| `guard` | `deny_extra`: tools agents may not run directly; `container_ok`: tools they may run through `ferry-run run '…'` |

`tracker.sprint_jql` is the query behind the dashboard's sprint picker (default: your open tickets in the active
sprint). It runs as one read-only Haiku call through the Jira connector.

`ferry doctor` shows which config is in use and checks the gate commands exist.

## Pieces

| File | Role |
|---|---|
| `ferry` | Orchestrator CLI and per-ticket worker (systemd user unit `ferry-TICKET`, falls back to setsid). |
| `bin/ferry-run` | The only way agents run project commands. Runs in the current worktree, optionally inside a container, with an optional FIFO queue and private dependency bundle. |
| `hooks/guard.py` | PreToolUse hook on every agent tool call: read-only git/gh, no direct infra or project tooling, file writes only inside the ticket worktree, connectors read-only. `python3 -m unittest discover -s tests`. |
| `prompts/`, `schemas/` | Per-phase prompts and structured-output schemas, filled from `ferry.json`. |
| `tui/`, `bin/ferry-tui` | The dashboard. |
| `ferry_setup.py` | The `ferry setup` wizard (stack detection, config builder). |
| `tui/theme.py` | Reads the Omarchy theme and derives the dashboard palette. |
| `manifest.json`, `BarWidget.qml` | The Omarchy plugin: manifest and bar widget. |
| `examples/` | `generic.json` and `docker-staging.json` profiles. |

Runtime state lives in `state_dir`: `tickets/TICKET/` (state.json, events.log, context.md, plan.md, review-N.json,
validation-N.log, guard.log, runs/ with raw Claude results), `queue/`, `bundles/`, `archive/`.

Claude always runs with `CLAUDE_CONFIG_DIR=<claude_config_dir>`, never with an API key.

## Tests

```bash
~/.local/share/ferry/tui-venv/bin/python -m unittest discover -s tests   # TUI tests are skipped under system Python
```

## License

[MIT](LICENSE)
