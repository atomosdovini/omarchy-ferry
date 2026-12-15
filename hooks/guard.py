#!/usr/bin/env python3
"""PreToolUse guard for ferry sessions.

Claude Code runs this before every tool call (also in headless -p mode and under
bypassPermissions). Exit 2 blocks the call and shows stderr to the model.

  guard.py --role implementer|reviewer|context --worktree DIR --ticket-dir DIR [--protect FILE ...] [--deny-extra CMD ...] [--container-ok CMD ...]

Policy (implementer):
  * git: read-only subcommands only. No push/commit/add/checkout/switch/reset/
    rebase/merge/stash/worktree/branch changes/config. The orchestrator owns git.
  * gh: read-only (pr view/diff/list/checks, run view/list, GET api). Never
    merge, review, create, close, or write through the API.
  * No direct docker/make/bundle/rails/rspec/psql/kubectl/... The container is
    reached only through `ferry-run`, which applies the test queue, the worktree
    path and gem isolation.
  * File writes (Edit/Write and shell writes) only inside the ticket worktree,
    the ticket's state dir, or /tmp; never .git or the copied secret files.
Reviewer and context roles get no Bash and no file writes at all.

Command matching is deliberately strict: quotes are flattened so `bash -c "git
push"` is seen as `git push`, and chained/nested commands are checked one by one.
A false positive costs the agent a retry; a false negative could push to master.
"""

import argparse
import json
import os
import re
import shlex
import sys
import time

GIT_READ = {
    "status", "diff", "log", "show", "blame", "grep", "ls-files", "ls-tree", "rev-parse",
    "merge-base", "cat-file", "describe", "shortlog", "show-ref", "for-each-ref", "rev-list",
    "diff-tree", "name-rev", "fetch", "help", "version", "--version", "check-ignore", "var",
}
GIT_IMPLEMENTER_EXTRA = {"restore", "apply", "mv", "rm", "branch"}
GIT_GLOBAL_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}

GH_READ = {
    ("pr", "view"), ("pr", "diff"), ("pr", "list"), ("pr", "checks"), ("pr", "status"),
    ("run", "view"), ("run", "list"), ("issue", "view"), ("issue", "list"), ("repo", "view"),
    ("search", None), ("api", None), ("help", None), ("auth", "status"),
}

# Denied for every project. ferry.json's guard.deny_extra adds project tooling (e.g. rails, rspec, npm).
DENY_COMMANDS = {
    "docker", "docker-compose", "podman", "make", "kubectl", "helm", "aws", "ssh", "scp", "sftp", "sudo",
    "su", "doas", "pkexec", "systemctl", "systemd-run", "crontab", "at", "shutdown", "reboot", "claude",
    "ferry", "chsh",
}
INFRA_HINT = {"docker", "docker-compose", "podman", "make"}
# Prefixes that run the command that follows them.
WRAPPERS = {"env", "command", "builtin", "exec", "nohup", "time", "nice", "ionice", "timeout",
            "xargs", "eval", "stdbuf", "unbuffer", "watch", "strace", "flock", "setsid"}
SHELLS = {"bash", "sh", "zsh", "dash", "fish", "ksh"}
# Fine inside `ferry-run run '...'`: that runs in the project environment, in the ticket's checkout,
# through the queue. Filled from ferry.json's guard.container_ok.
CONTAINER_OK = set()
WRITE_COMMANDS = {"rm", "mv", "cp", "ln", "mkdir", "rmdir", "touch", "chmod", "chown", "chgrp",
                  "truncate", "tee", "dd", "install", "rsync", "unzip", "tar", "patch", "shred",
                  "sed", "perl", "find"}

SEGMENT_SPLIT = re.compile(r"\|\||&&|[;&|\n(){}`]|\$\(")
REDIRECT = re.compile(r"(?<![0-9&])>{1,2}\|?\s*([^\s;&|<>()]+)")


class Blocked(Exception):
    pass


def basename(tok):
    return tok.rsplit("/", 1)[-1]


def segments(command):
    flat = command.replace('"', " ").replace("'", " ").replace("\\\n", " ")
    for raw in SEGMENT_SPLIT.split(flat):
        raw = raw.strip()
        if not raw:
            continue
        try:
            tokens = shlex.split(raw, posix=True)
        except ValueError:
            tokens = raw.split()
        if tokens:
            yield tokens


def command_positions(tokens):
    """Yield (index, in_container) for every token in command position."""
    i, n = 0, len(tokens)
    expect_cmd = True
    in_container = False
    while i < n:
        tok = tokens[i]
        name = basename(tok)
        if expect_cmd:
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):      # VAR=value prefix
                i += 1
                continue
            if name in WRAPPERS:
                i += 1
                # skip wrapper options (timeout 10, nice -n 5, env -i, xargs -0 ...)
                while i < n and (tokens[i].startswith("-") or re.match(r"^\d+[smhd]?$", tokens[i])
                                 or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[i])):
                    i += 1
                continue
            if name in SHELLS:
                i += 1
                while i < n and tokens[i].startswith("-"):
                    i += 1
                continue
            if name == "ferry-run" and i + 1 < n and tokens[i + 1] == "run":
                i += 2
                in_container = True
                continue
            yield i, in_container
            expect_cmd = False
        if tok in ("-exec", "-execdir", "-ok"):
            expect_cmd = True
        i += 1


def git_subcommand(tokens, i):
    j = i + 1
    while j < len(tokens):
        tok = tokens[j]
        if tok in GIT_GLOBAL_OPTS_WITH_ARG:
            j += 2
            continue
        if tok.startswith("-") and tok not in ("--version", "--help"):
            j += 1
            continue
        return tok, tokens[j + 1:]
    return None, []


def check_git(tokens, i, role):
    sub, rest = git_subcommand(tokens, i)
    if sub is None:
        return
    allowed = GIT_READ | (GIT_IMPLEMENTER_EXTRA if role == "implementer" else set())
    if sub not in allowed:
        raise Blocked(f"`git {sub}` is not allowed. The orchestrator handles commits, branches and "
                      "pushes; agents may only read git state and edit files in the worktree.")
    if sub == "branch" and any(t in rest for t in ("-d", "-D", "-m", "-M", "-c", "-C", "-f",
                                                    "--delete", "--move", "--copy", "--force",
                                                    "-u", "--set-upstream-to", "--unset-upstream")):
        raise Blocked("changing branches is not allowed; stay on the ticket branch.")
    if sub == "branch" and [t for t in rest if not t.startswith("-")]:
        raise Blocked("creating branches is not allowed; stay on the ticket branch.")
    if sub in ("restore",) and any(t in rest for t in ("--staged", "-S")):
        raise Blocked("the index is managed by the orchestrator; do not use `git restore --staged`.")
    if sub == "apply" and any(t in rest for t in ("--index", "--cached")):
        raise Blocked("the index is managed by the orchestrator; use `git apply` without --index/--cached.")
    if sub in ("rm", "mv") and "--cached" in rest:
        raise Blocked("the index is managed by the orchestrator.")


def check_gh(tokens, i):
    rest = tokens[i + 1:]
    words = [t for t in rest if not t.startswith("-")]
    group = words[0] if words else None
    action = words[1] if len(words) > 1 else None
    if (group, action) not in GH_READ and (group, None) not in GH_READ:
        raise Blocked(f"`gh {group or ''} {action or ''}` is not allowed. Agents may only read from "
                      "GitHub; the orchestrator creates PRs and nobody automated merges or approves.")
    if group == "api":
        for k, tok in enumerate(rest):
            if tok in ("-X", "--method") and k + 1 < len(rest) and rest[k + 1].upper() != "GET":
                raise Blocked("only GET requests are allowed through `gh api`.")
            inline = re.match(r"^(?:-X|--method=)(.+)$", tok)
            if inline and inline.group(1).upper() != "GET":
                raise Blocked("only GET requests are allowed through `gh api`.")
            if tok in ("-f", "-F", "--field", "--raw-field", "--input") or tok.startswith(("--field=", "--raw-field=", "--input=")):
                raise Blocked("`gh api` with request fields can write; only plain GET requests are allowed.")


class Paths:
    def __init__(self, worktree, ticket_dir, cwd, protect):
        self.roots = [os.path.realpath(p) for p in (worktree, ticket_dir, "/tmp") if p]
        self.worktree = os.path.realpath(worktree) if worktree else None
        self.cwd = cwd or worktree or os.getcwd()
        self.protect = {os.path.realpath(os.path.join(worktree, p)) for p in protect} if worktree else set()

    def resolve(self, path):
        path = os.path.expanduser(path)
        if not os.path.isabs(path):
            path = os.path.join(self.cwd, path)
        return os.path.realpath(path)

    def check_write(self, path, what):
        if path in ("/dev/null", "/dev/stdout", "/dev/stderr") or path.startswith("/dev/fd/"):
            return
        real = self.resolve(path)
        if not any(real == r or real.startswith(r + "/") for r in self.roots):
            raise Blocked(f"{what} outside the ticket worktree is not allowed: {real}")
        if self.worktree and (real == os.path.join(self.worktree, ".git")
                              or real.startswith(os.path.join(self.worktree, ".git") + "/")):
            raise Blocked("writing inside .git is not allowed.")
        if real in self.protect:
            raise Blocked(f"{real} is a copied local secrets/config file; do not modify it.")


def check_bash(command, role, paths):
    if role != "implementer":
        raise Blocked("this session is read-only; Bash is not available.")
    for target in REDIRECT.findall(command):
        if not target.startswith("&"):
            paths.check_write(target.strip("'\""), "redirecting output")
    for tokens in segments(command):
        for i, in_container in command_positions(tokens):
            name = basename(tokens[i])
            if in_container and name in CONTAINER_OK:
                continue
            if name == "git":
                check_git(tokens, i, role)
            elif name == "gh":
                check_gh(tokens, i)
            elif name in DENY_COMMANDS:
                hint = (" Use `ferry-run` (see `ferry-run --help`) to run project commands."
                        if name in INFRA_HINT or name in CONTAINER_OK else "")
                raise Blocked(f"`{name}` is not allowed in agent sessions.{hint}")
            elif name in WRITE_COMMANDS:
                if name == "sed" and not any(t.startswith("-i") or t == "--in-place" for t in tokens[i + 1:]):
                    continue
                if name == "perl" and not any(t.startswith("-i") or t.startswith("-pi") for t in tokens[i + 1:]):
                    continue
                if name == "find" and not any(t in ("-delete", "-exec", "-execdir", "-fprint") for t in tokens[i + 1:]):
                    continue
                for tok in tokens[i + 1:]:
                    if not tok.startswith("-"):
                        paths.check_write(tok, f"`{name}`")


def check_file_tool(tool_input, role, paths):
    if role != "implementer":
        raise Blocked("this session is read-only; file edits are not available.")
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if path:
        paths.check_write(path, "editing a file")


MCP_READ_VERBS = ("get", "search", "fetch", "lookup", "list", "read", "query", "atlassianUserInfo")


def check_mcp(tool):
    """Agents may read from connectors (Jira, Confluence) but never write to them."""
    action = tool.split("__")[-1]
    if not action.startswith(MCP_READ_VERBS):
        raise Blocked(f"connector action `{action}` writes data; agent sessions are read-only "
                      "outside the worktree.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", required=True, choices=["implementer", "reviewer", "context"])
    ap.add_argument("--worktree", default="")
    ap.add_argument("--ticket-dir", default="")
    ap.add_argument("--protect", nargs="*", default=[])
    ap.add_argument("--deny-extra", nargs="*", default=[])
    ap.add_argument("--container-ok", nargs="*", default=[])
    args = ap.parse_args()
    DENY_COMMANDS.update(args.deny_extra)
    CONTAINER_OK.update(args.container_ok)

    event = json.load(sys.stdin)
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    paths = Paths(args.worktree, args.ticket_dir, event.get("cwd"), args.protect)
    try:
        if tool == "Bash":
            check_bash(tool_input.get("command", ""), args.role, paths)
        elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            check_file_tool(tool_input, args.role, paths)
        elif tool.startswith("mcp__"):
            check_mcp(tool)
    except Blocked as exc:
        if args.ticket_dir:
            try:
                with open(os.path.join(args.ticket_dir, "guard.log"), "a") as fh:
                    fh.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "role": args.role,
                                         "tool": tool, "input": tool_input, "reason": str(exc)}) + "\n")
            except OSError:
                pass
        print(f"BLOCKED by ferry guard: {exc}", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
