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

This guard is a best-effort denylist, not a sandbox. It blocks the common and the known tricky ways to push,
write outside the worktree or reach infrastructure. A determined agent that can run arbitrary programs can still
find a way around any denylist. Treat the agent's prompt input (ticket text) as untrusted and keep push
credentials out of the agent environment (ferry does this).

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
GIT_GLOBAL_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}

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
            "xargs", "eval", "stdbuf", "unbuffer", "watch", "strace", "ltrace", "flock", "setsid", "script",
            "busybox", "unshare", "chroot", "setpriv", "taskset", "parallel", "tmux", "screen", "fakeroot",
            "bwrap", "nsenter", "runuser", "su", "sg", "chrt", "cpulimit", "trap", "alias", "source", ".",
            "doas", "at", "batch", "systemd-run", "firejail", "proot", "faketime", "dbus-launch"}
# Shell keywords that are followed by a command.
KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "time", "coproc", "function", "select"}
# Interpreters whose inline code (-c/-e) the guard cannot read. Allowed only inside `ferry-run run`.
INTERPRETERS = {"python", "python3", "node", "nodejs", "ruby", "perl", "php", "lua", "awk", "gawk", "mawk", "deno", "bun"}
INLINE_FLAGS = {"-c", "-e", "-E", "-r", "--eval", "--exec", "-x"}
# Variables that change what a program loads or runs.
DANGEROUS_VARS = {"LD_PRELOAD", "LD_LIBRARY_PATH", "BASH_ENV", "ENV", "IFS", "PATH", "PYTHONSTARTUP", "PYTHONPATH",
                  "NODE_OPTIONS", "RUBYOPT", "PERL5OPT", "PROMPT_COMMAND", "SHELLOPTS"}
# Files the orchestrator owns inside the ticket directory.
ORCHESTRATOR_FILES = ("state.json", "guard.log", "events.log", "worker.log", "settings")
# Options that make an otherwise read-only git or gh command run programs, write files or reach other hosts.
GIT_BAD_OPTIONS = ("--output", "--upload-pack", "--receive-pack", "--ext-diff", "--textconv", "--unsafe-paths",
                   "--exec", "--config-env", "--open-files-in-pager", "-O")
GIT_BAD_GLOBALS = {"-c", "-C", "--git-dir", "--work-tree", "--exec-path", "--config-env", "--namespace"}
SHELLS = {"bash", "sh", "zsh", "dash", "fish", "ksh"}
# Fine inside `ferry-run run '...'`: that runs in the project environment, in the ticket's checkout,
# through the queue. Filled from ferry.json's guard.container_ok.
CONTAINER_OK = set()
WRITE_COMMANDS = {"rm", "mv", "cp", "ln", "mkdir", "rmdir", "touch", "chmod", "chown", "chgrp",
                  "truncate", "tee", "dd", "install", "rsync", "unzip", "tar", "patch", "shred",
                  "sed", "perl", "find"}

SEGMENT_SPLIT = re.compile(r"\|\||&&|[;&|\n(){}`]|\$\(")
REDIRECT = re.compile(r"(?:\d*|&)>{1,2}\|?\s*([^\s;&|<>()]+)")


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


def check_assignment(tok):
    name = tok.split("=", 1)[0]
    if name.startswith("GIT_") or name in DANGEROUS_VARS:
        raise Blocked(f"setting {name} is not allowed in agent sessions.")


def command_positions(tokens):
    """Yield (index, in_container) for every token that can be a command.

    After a wrapper (env, timeout, xargs ...) or a shell, every later token counts as a command, because the
    wrapper options and their arguments vary too much to parse. This can block a harmless word such as an
    `echo git` argument; the agent then retries.
    """
    i, n = 0, len(tokens)
    expect_cmd = True
    scan_all = False
    in_container = False
    while i < n:
        tok = tokens[i]
        name = basename(tok)
        if expect_cmd or scan_all:
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):      # VAR=value prefix
                check_assignment(tok)
                i += 1
                continue
            if tok in KEYWORDS:
                i += 1
                expect_cmd = True
                continue
            if "$" in tok or tok.startswith(("~", "\\")):
                raise Blocked("command names built from variables or escapes are not allowed.")
            if name in WRAPPERS or name in SHELLS:
                i += 1
                scan_all = True
                expect_cmd = True
                continue
            if name == "ferry-run" and i + 1 < n and tokens[i + 1] == "run":
                i += 2
                in_container = True
                continue
            if tok.startswith("-") or re.match(r"^\d+[smhd]?$", tok):
                i += 1                                           # wrapper option or number
                continue
            yield i, in_container
            expect_cmd = False
        if tok in ("-exec", "-execdir", "-ok", "-okdir"):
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
    for tok in tokens[i + 1:]:
        if tok in GIT_BAD_GLOBALS or tok.startswith(("--git-dir=", "--work-tree=", "--exec-path=", "--config-env=")):
            raise Blocked("git options that change the repository, the config or the programs git runs are not allowed.")
        if tok in ("-c", "-C"):
            raise Blocked("`git -c` and `git -C` are not allowed.")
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
    for tok in rest:
        if tok.startswith(GIT_BAD_OPTIONS):
            raise Blocked(f"`git {sub} {tok.split('=')[0]}` can run programs or write files; it is not allowed.")
    if sub == "fetch" and any(":" in t or t.startswith("+") for t in rest if not t.startswith("-")):
        raise Blocked("`git fetch` with a refspec can rewrite local branches; run it without a refspec.")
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
            if tok in ("-f", "-F", "--field", "--raw-field", "--input") or tok.startswith(("--field=", "--raw-field=", "--input=")) \
                    or re.match(r"^-[fF].", tok):
                raise Blocked("`gh api` with request fields can write; only plain GET requests are allowed.")
            if tok in ("-H", "--header", "--hostname") or tok.startswith(("--header=", "--hostname=", "-H")):
                raise Blocked("`gh api` headers and hostnames are not allowed.")
            if "://" in tok or tok.strip("/").split("?")[0] == "graphql" or tok == "--show-token":
                raise Blocked("`gh api` only reads `repos/...` paths on github.com (no URLs, no GraphQL).")
    if group == "auth" and "--show-token" in rest:
        raise Blocked("`gh auth status --show-token` prints a credential.")
    if "--web" in rest or "-w" in rest:
        raise Blocked("opening a browser is not allowed.")


class Paths:
    def __init__(self, worktree, ticket_dir, cwd, protect):
        self.ticket_dir = ticket_dir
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
        if "$" in path or "`" in path or "\x00" in path:
            raise Blocked(f"{what}: paths with variables or special characters are not allowed. Write the full path.")
        real = self.resolve(path)
        tdir = os.path.realpath(self.ticket_dir) if self.ticket_dir else None
        if tdir and os.path.dirname(real) == tdir and os.path.basename(real).startswith(ORCHESTRATOR_FILES):
            raise Blocked("this file belongs to the orchestrator; do not change it.")
        if not any(real == r or real.startswith(r + "/") for r in self.roots):
            raise Blocked(f"{what} outside the ticket worktree is not allowed: {real}")
        if self.worktree and (real == os.path.join(self.worktree, ".git")
                              or real.startswith(os.path.join(self.worktree, ".git") + "/")):
            raise Blocked("writing inside .git is not allowed.")
        if real in self.protect:
            raise Blocked(f"{real} is a copied local secrets/config file; do not modify it.")


SED_EXEC = re.compile(r"(?:^|[;{}\n])\s*[0-9,$]*\s*e\s+\S")
SED_WRITE = re.compile(r"(?:^|[;{}\n])\s*[0-9,$]*\s*[we]\s+\S")
PATH_OPTIONS = ("of=", "--target-directory=", "--directory=", "--output=", "--file=", "--to=")


def sed_writes(args):
    if any(re.match(r"^-[A-Za-z]*i", t) or t.startswith("--in-place") for t in args):
        return True
    return bool(SED_WRITE.search(" ".join(t for t in args if not t.startswith("-"))))


def check_bash(command, role, paths):
    if role != "implementer":
        raise Blocked("this session is read-only; Bash is not available.")
    if not isinstance(command, str) or "\x00" in command:
        raise Blocked("the command is not valid text.")
    for target in REDIRECT.findall(command):
        if not target.startswith("&"):
            paths.check_write(target.strip("'\""), "redirecting output")
    for tokens in segments(command):
        for i, in_container in command_positions(tokens):
            name = basename(tokens[i])
            args = tokens[i + 1:]
            if in_container and name in CONTAINER_OK:
                continue
            if name in ("cd", "pushd"):
                target = next((t for t in args if not t.startswith("-")), os.path.expanduser("~"))
                paths.check_write(target, f"`{name}`")          # must stay inside the writable roots
                paths.cwd = paths.resolve(target)
            elif name == "git":
                check_git(tokens, i, role)
            elif name == "gh":
                check_gh(tokens, i)
            elif name in DENY_COMMANDS:
                hint = (" Use `ferry-run` (see `ferry-run --help`) to run project commands."
                        if name in INFRA_HINT or name in CONTAINER_OK else "")
                raise Blocked(f"`{name}` is not allowed in agent sessions.{hint}")
            elif name in INTERPRETERS and not in_container and any(t in INLINE_FLAGS for t in args):
                raise Blocked(f"inline code for `{name}` cannot be checked. Write a script file in the worktree "
                              "or run it with `ferry-run run`.")
            elif name in WRITE_COMMANDS:
                if name == "sed" and SED_EXEC.search(" ".join(t for t in args if not t.startswith("-"))):
                    raise Blocked("the sed `e` command runs programs; it is not allowed.")
                if name == "sed" and not sed_writes(args):
                    continue
                if name == "perl" and not any(t.startswith("-i") or t.startswith("-pi") for t in args):
                    continue
                if name == "find" and not any(t in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0",
                                                    "-fprintf", "-fls") for t in args):
                    continue
                for k, tok in enumerate(args):
                    opt = next((o for o in PATH_OPTIONS if tok.startswith(o)), None)
                    if opt:
                        paths.check_write(tok[len(opt):], f"`{name}`")
                    elif name == "tar" and tok in ("-C", "--directory") and k + 1 < len(args):
                        paths.check_write(args[k + 1], "`tar`")
                    elif not tok.startswith("-"):
                        paths.check_write(tok, f"`{name}`")


def check_file_tool(tool_input, role, paths):
    if role != "implementer":
        raise Blocked("this session is read-only; file edits are not available.")
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if path:
        paths.check_write(path, "editing a file")


MCP_READ_VERBS = ("get", "search", "fetch", "lookup", "list", "read", "query", "atlassianUserInfo")
MCP_WRITE_WORDS = {"delete", "create", "update", "write", "post", "send", "add", "remove", "edit", "transition",
                   "assign", "comment", "execute", "replace", "move", "upload", "merge", "approve", "publish",
                   "submit", "run", "cancel", "reply", "archive", "invite", "share", "insert", "put", "patch",
                   "modify", "apply", "save", "import", "trigger", "start", "stop", "or", "and", "then"}
MCP_WRITE_SUBSTRINGS = ("delete", "create", "update", "write", "remove", "replace", "publish", "upload", "execute")


def check_mcp(tool):
    """Agents may read from connectors (Jira, Confluence) but never write to them.

    The action must start with a read verb and must not contain a write word anywhere, so
    `getAndDelete` or `searchAndReplace` are blocked as well as `createIssue`.
    """
    action = tool.split("__")[-1]
    words = {w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", action)}
    lowered = action.lower()
    if (not action.startswith(MCP_READ_VERBS) or words & MCP_WRITE_WORDS
            or any(w in lowered for w in MCP_WRITE_SUBSTRINGS)):
        raise Blocked(f"connector action `{action}` can write data or is not a plain read; agent sessions "
                      "may only use read actions such as get, search, list.")


def run_guard(args, event):
    tool = event.get("tool_name", "")
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        raise Blocked("the tool call has an unexpected shape.")
    paths = Paths(args.worktree, args.ticket_dir, event.get("cwd"), args.protect)
    try:
        if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            check_file_tool(tool_input, args.role, paths)
        elif tool.startswith("mcp__"):
            check_mcp(tool)
        elif tool == "Bash" or "command" in tool_input:        # Bash, Monitor and any tool that runs a command
            check_bash(tool_input.get("command", ""), args.role, paths)
    except Blocked as exc:
        if args.ticket_dir:
            try:
                with open(os.path.join(args.ticket_dir, "guard.log"), "a") as fh:
                    fh.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "role": args.role,
                                         "tool": tool, "input": tool_input, "reason": str(exc)}) + "\n")
            except OSError:
                pass
        raise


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
    try:
        run_guard(args, json.load(sys.stdin))
    except Blocked as exc:
        print(f"BLOCKED by ferry guard: {exc}", file=sys.stderr)
        sys.exit(2)
    except BaseException as exc:                              # fail closed: any other exit code lets the call run
        print(f"BLOCKED by ferry guard: it could not check this call ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
