# Ferry

Ferry takes a ticket to a reviewed pull request. It uses headless [Claude Code](https://claude.com/claude-code) sessions.

![Ferry: bar widget, dashboard, settings and four themes](preview.png)

- It is an [Omarchy](https://omarchy.org) plugin.
- The **bar widget** shows one dot for the state of your tickets. Click it to open the dashboard.
- The **dashboard** uses your Omarchy theme.
- Ferry stops at READY_FOR_HUMAN. It never merges, approves or deploys.
- Ferry pushes only the branch of the ticket.

```
●        one dot, no text
```

- Red dot: a ticket needs your answer, or one stalled or failed.
- Accent dot: a ticket is ready for review.
- Pulsing plain dot: tickets are running.
- Dim ring: no open tickets (or Ferry is not set up yet).
- Hover shows each ticket.

## Install

```bash
omarchy plugin add https://github.com/atomosdovini/omarchy-ferry.git --enable
```

- Click the widget (it shows *ferry · set up*), or run `ferry setup`.
- The setup asks a few questions. It detects what it can.
- The setup writes `~/.config/ferry/ferry.json`. It asks before it overwrites the file.
- The setup offers to link `ferry`, `ferry-run` and `ferry-tui` into `~/.local/bin`.
- To move the widget: `omarchy bar move io.github.atomosdovini.ferry --after omarchy.clock`

### Requirements

- Omarchy 4
- `python3`, `git`, [`gh`](https://cli.github.com) (logged in), `claude` ([Claude Code](https://claude.com/claude-code))
- [`bubblewrap`](https://github.com/containers/bubblewrap) (`bwrap`) for the agent sandbox. Arch: `pacman -S bubblewrap`.
- The first dashboard start installs [Textual](https://textual.textualize.io) with `pip` into `~/.local/share/ferry/tui-venv`. The versions in `tui/requirements.txt` are exact.
- Jira access uses the claude.ai Atlassian connector. Ferry never writes to Jira.

### Try it without setup

- In the dashboard, press `E`. Press `E` again to leave.
- Or run `ferry demo`.
- `ferry demo on` shows demo tickets in the bar widget. `ferry demo off` stops it.
- In demo mode, every command that changes something refuses to run.

### Update and remove

```bash
omarchy plugin update io.github.atomosdovini.ferry
omarchy plugin remove io.github.atomosdovini.ferry
```

Ferry writes only to these paths. The paths below are the defaults. `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, `FERRY_CONFIG`, `state_dir` and `worktrees_dir` can change them.

| Path | Content |
|---|---|
| `~/.config/ferry/ferry.json` | Your configuration (mode 600) |
| `~/.local/state/ferry/` or your `state_dir` | Ticket state and logs (mode 700) |
| `~/.local/state/ferry-demo/` | Demo tickets. Ferry creates it only in demo mode. |
| `~/.local/share/ferry/tui-venv/` | Python environment of the dashboard |
| `~/.local/bin/ferry`, `ferry-run`, `ferry-tui` | Symbolic links. Only if you accept them. Ferry never replaces an existing file or link. |
| Your `worktrees_dir` | One git worktree for each ticket. The setup default is `worktrees` next to your repository. |

To remove all data, do these steps in order:

1. Run `ferry cleanup TICKET` for each ticket. This removes its worktree and branch.
2. Run `ferry demo off`.
3. Remove the plugin: `omarchy plugin remove io.github.atomosdovini.ferry`.
4. Delete the paths in the table: `rm -rf ~/.config/ferry ~/.local/state/ferry ~/.local/state/ferry-demo ~/.local/share/ferry`.
5. Delete the three symbolic links and your `worktrees_dir`.

## Use

```bash
ferry PROJ-1842 PROJ-1847                # start tickets
ferry PROJ-1725 --base PROJ-1723         # base on an epic branch
ferry PROJ-1842 --local                  # stop after the commit: no push, no PR
ferry                                    # dashboard (first run: setup)
ferry status [TICKET] [--json]           # overview or detail
ferry logs TICKET -f                     # follow the log
ferry respond TICKET [-m "answer"]       # answer NEEDS_INPUT
ferry respond TICKET --chat              # answer in the Claude session
ferry resume TICKET [--push|--skip-review|--at STATE|--reuse-branch|--force-repo]
ferry open TICKET                        # Claude in the worktree, same session
ferry stop TICKET
ferry pr TICKET
ferry done TICKET                        # after the merge
ferry cleanup TICKET                     # remove worktree, branch, bundle
ferry queue                              # show the shared queue
ferry setup | init | doctor | demo       # configure, example file, checks, demo
```

## Pipeline

```
QUEUED → FETCHING_CONTEXT → SETTING_UP → CLARIFYING → PLANNING
→ IMPLEMENTING → VALIDATING → FIXING ↺ → REVIEWING → COMMITTING
→ PUSHING → CREATING_PR (draft) → PR_REVIEW → READY_FOR_HUMAN → DONE
other states: NEEDS_INPUT · BLOCKED · FAILED · CANCELLED · PAUSED_USAGE_LIMIT
```

- CLARIFYING: the agent lists questions. Each question has options and an assumption.
- The agent stops (NEEDS_INPUT) only if the answer changes the code. Answer with `ferry respond`. `-m go` accepts the assumptions.
- Other questions go into the PR under "Assumptions to confirm".
- A second, read-only agent reviews the change. Only blocker and major findings with medium or high confidence cause fixes. The maximum is 2 cycles.
- VALIDATING runs lint and the mapped tests. Ferry refuses weakened or skipped tests.

## Dashboard

- Tickets are in order of urgency. Each ticket has a stepper, a log, a plan, a context and a review.
- Colors come from the active Omarchy theme, also light themes. The dashboard restarts when you change the theme.
- The top strip shows the Claude account and plan, the GitHub login and each ticket source.

| Key | Action |
|---|---|
| `n` | Pick tickets from your sprint (`Space` select, `Enter` start, `L` local only) |
| `S` | Settings: Claude account, ticket sources, demo |
| `E` | Demo data on or off |
| `a` / `A` | Answer in Claude / type a short answer (`Ctrl+G` accepts the assumptions) |
| `r` `s` `o` `p` `x` | Resume, stop, open Claude, open PR, mark done |
| `d` / `D` | Discard one / all tickets (you must type a confirmation) |
| `1`–`4`, `f` | Tabs, fullscreen |
| `Ctrl+R`, `R` | Refresh all / one panel |
| `?`, `q` | Help, quit |

## Settings

- Press `S` or click ⚙ settings.
- **Claude account:** choose any logged-in `~/.claude*` directory.
- **Ticket sources:** paste a Jira site URL. Ferry reads the cloud id from the site.
- Enter an optional key prefix (for example `WEB`). Ferry sends `WEB-123` to that source.
- You can use several sources. The sprint picker shows tickets from all sources.
- Ferry saves changes to `ferry.json`.

## Bar widget

- It shows one dot. The tooltip lists each ticket.
- Click: open the dashboard. Middle or right click: refresh.
- It works on horizontal and vertical bars.
- Change the interval: `omarchy bar set io.github.atomosdovini.ferry interval 10` (3–300 seconds).
- It runs only `ferry status --json` (local files, no network) and `omarchy-launch-or-focus-tui` (one dashboard window; a second click focuses it).

## Configuration

- File: `~/.config/ferry/ferry.json`. `$FERRY_CONFIG` overrides the path.
- Create it with `ferry setup`, or with `ferry init` and edit it.
- `examples/docker-staging.json` shows a Docker runner, a queue, a private bundle and a staging copy.

| Section | Controls |
|---|---|
| `project` | Name, notes for the agent, reviewer persona, conventions file, ticket example, repository routing |
| `repo`, `worktrees_dir`, `state_dir`, `default_base`, `ticket_pattern`, `copy_files` | Paths, base branch, ticket keys, files that each worktree needs |
| `sources` / `tracker` | Ticket sources (`name`, `site`, `cloud_id`, `ticket_pattern`, `sprint_jql`) |
| `staging_copy` | A second PR with the same commits for a long-lived branch |
| `claude_config_dir`, `models`, `effort`, `max_*`, `review_enabled` | Claude account and pipeline limits |
| `sandbox` | `mode` (`required`, `auto`, `off`), `ro_binds`, `rw_binds`, `keep_runtime_dir` |
| `commit_name`, `commit_email`, `commit_trailer` | Identity of the commits |
| `runner` | `local` or `docker`, queue, private dependency bundle |
| `commands` | Commands for `ferry-run <name>`. Use `{args}` and `{base}`. |
| `gate` | Lint and test commands, test mapping, weakened-test patterns |
| `pr_notes` | Lines that Ferry adds to the PR notes |
| `guard` | `deny_extra`: tools that agents must not run. `container_ok`: tools they can run through `ferry-run run`. |

`ferry doctor` checks the configuration.

## Security

Read this before you use Ferry on a project.

**Threat model**
- The text of a ticket goes into the prompt of the agent. Treat it as untrusted input.
- The agent runs with `bypassPermissions`. Two layers limit it: a sandbox and a guard.

**Layer 1: process sandbox (bubblewrap)**
- Ferry starts every `claude` session inside `bwrap` (`ferry_sandbox.py`).
- The root file system is read-only. Your home directory is hidden.
- Read-write paths: the worktree of the ticket, the ticket directory, the Claude config directory, the Ferry queue and bundle directories, a private `/tmp`.
- Read-only paths: tools in your `PATH`, the Claude binary, Ferry, `ferry.json` and the `.git` of the repository. The git directory of the worktree is writable.
- Not visible: `~/.ssh`, `~/.config/gh`, `~/.aws`, `~/.gnupg`, other repositories, other tickets, the SSH agent and the desktop bus.
- The agent has its own PID, IPC and UTS namespaces. The process stops with Ferry.
- Reviewer and context sessions get a read-only worktree.
- `sandbox.mode` in `ferry.json`: `required` (default: Ferry refuses to start an agent without the sandbox), `auto` (use it if available), `off` (no isolation, not recommended).
- Add paths with `sandbox.ro_binds` and `sandbox.rw_binds`.
- `ferry doctor` and the Settings screen show the sandbox state.

**Layer 2: guard (`hooks/guard.py`)**
- The guard checks every tool call. It fails closed: any error blocks the call.
- It allows read-only `git` and `gh`. It blocks `push`, `commit`, `config`, `-c`, `-C` and other write commands.
- It blocks `sudo`, `systemctl`, `docker`, `ssh` and project tools. Project tools run through `ferry-run`.
- It blocks writes outside the worktree, `/tmp` and the ticket directory, and writes to orchestrator files.
- It blocks inline interpreter code, variables in command names and connector write actions.

**Other measures**
- The agent environment has no tokens, no cloud keys and no SSH agent.
- Git hooks never run in the commit and push steps of Ferry.
- `ferry.json` and the state directory are private to your user (mode 600 and 700).
- Ticket keys are checked before Ferry uses them as directory names.
- Pinned `pip` packages. One lookup for the Jira cloud id (HTTPS, same host only, id check).
- Ferry never uses an API key. Claude runs with `CLAUDE_CONFIG_DIR=<claude_config_dir>`.

**Limits**
- The sandbox does not isolate the network. Claude, Jira and GitHub need it. The agent can run `curl`.
- The agent can read the Claude credentials in the Claude config directory. Claude needs them.
- With `runner.type = docker`, the Docker socket stays reachable. Use rootless Docker for stronger isolation.
- The guard is a best-effort denylist, not a second sandbox.
- The PR text contains the Jira summary and the Jira site URL. Do not use Ferry with a public repository and private tickets.
- `pip` does not check hashes of the pinned packages.
- The plugin uses `systemd-run --user` to start one worker for each ticket. It uses `setsid` if `systemd-run` is missing.

Report a security problem through a private GitHub security advisory on this repository.

## Files

| File | Role |
|---|---|
| `ferry` | Orchestrator and worker for each ticket (systemd user unit, or `setsid`) |
| `bin/ferry-run` | The only way agents run project commands |
| `ferry_sandbox.py` | Bubblewrap sandbox for agent sessions |
| `hooks/guard.py` | Guard for agent tool calls |
| `prompts/`, `schemas/` | Prompts and output schemas for each phase |
| `tui/`, `bin/ferry-tui` | Dashboard. `tui/theme.py` reads the Omarchy theme. |
| `ferry_setup.py` | Setup wizard |
| `ferry_demo.py` | Demo data |
| `manifest.json`, `BarWidget.qml` | Omarchy plugin and bar widget |
| `docs/` | Screenshot generator and the preview page |

## Tests

```bash
~/.local/share/ferry/tui-venv/bin/python -m unittest discover -s tests
```

The dashboard tests do not run under the system Python.

## License

[MIT](LICENSE)
