"""Process-level isolation for agent sessions (bubblewrap).

The guard hook checks tool calls, but it is a denylist. This module puts the whole `claude` process in a
bubblewrap sandbox, so the limits hold even if the guard is bypassed:

  * The root file system is read-only. Your home directory is hidden (an empty tmpfs).
  * Only these paths come back into the sandbox:
      read-write: the ticket worktree, the ticket directory, the Claude config directory,
                  the ferry queue and bundle directories, a private /tmp
      read-only:  tools (PATH entries and the Claude binary under your home), ferry itself, ferry.json,
                  the repository's .git (the git dir of the worktree stays writable)
  * Not available: ~/.ssh, ~/.config/gh, ~/.aws, ~/.gnupg, browser profiles, other repositories, the SSH agent
    and desktop bus sockets in /run/user, other tickets' state.
  * Separate PID, IPC and UTS namespaces. The process dies with its parent.

Not isolated: the network (Claude, Jira and GitHub need it), and the Claude credentials in the Claude config
directory (Claude needs them). With `runner.type = docker` the Docker socket stays reachable; use rootless
Docker if that matters.

Mode (`sandbox.mode` in ferry.json): "required" (default: refuse to run without it), "auto" (use it when
available), "off" (no isolation; not recommended).
"""

import functools
import os
import shutil
import subprocess
from pathlib import Path

DEFAULTS = {"mode": "required", "ro_binds": [], "rw_binds": [], "keep_runtime_dir": False}


class SandboxError(Exception):
    pass


def settings(cfg):
    return {**DEFAULTS, **(cfg.get("sandbox") or {})}


@functools.lru_cache(maxsize=1)
def available():
    """True when bubblewrap exists and can create the namespaces it needs."""
    exe = shutil.which("bwrap")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "--ro-bind", "/", "/", "--unshare-pid", "--die-with-parent", "true"],
                           capture_output=True, timeout=15)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _under_home(path):
    try:
        Path(path).resolve().relative_to(Path.home().resolve())
        return True
    except ValueError:
        return False


def _git_dirs(worktree):
    """(git dir of the worktree, common git dir) as absolute paths, or (None, None)."""
    def q(flag):
        r = subprocess.run(["git", "rev-parse", "--path-format=absolute", flag], cwd=worktree, text=True,
                           capture_output=True)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
    return q("--git-dir"), q("--git-common-dir")


def build_argv(cfg, *, cwd, rw=(), ro=(), writable_cwd=True, env_path=None, root=None):
    """The `bwrap ...` prefix for a command that runs in `cwd`. Raises SandboxError when it cannot be used."""
    conf = settings(cfg)
    if conf["mode"] == "off":
        return []
    if not available():
        if conf["mode"] == "auto":
            return []
        raise SandboxError(
            "bubblewrap (bwrap) is not installed or cannot create a sandbox here. Install it "
            "(Arch: pacman -S bubblewrap) or set sandbox.mode to \"auto\" or \"off\" in ferry.json "
            "(\"off\" runs the agent without isolation).")
    home = Path.home()
    root = Path(root or Path(__file__).resolve().parent)
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            "--tmpfs", str(home), "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try",
            "--die-with-parent", "--new-session", "--cap-drop", "ALL"]
    uid = os.getuid()
    runtime = Path(f"/run/user/{uid}")
    if runtime.exists() and not conf["keep_runtime_dir"] and "DOCKER_HOST" not in os.environ:
        argv += ["--tmpfs", str(runtime)]           # hides the SSH agent, the desktop bus and the keyring sockets
    if cfg.get("runner", {}).get("type") != "docker":
        for sock in ("/var/run/docker.sock", "/run/docker.sock"):
            if os.path.exists(sock):
                argv += ["--ro-bind", "/dev/null", sock]

    seen = set()

    def bind(flag, path):
        path = str(Path(path).expanduser())
        if not path or path in seen or not os.path.exists(path):
            return
        seen.add(path)
        argv.extend([flag, path, path])

    # Read-only: tools and ferry itself. Anything outside the home directory is already visible read-only.
    for entry in (env_path or os.environ.get("PATH", "")).split(":"):
        if entry and _under_home(entry):
            bind("--ro-bind", entry)
    claude = shutil.which("claude")
    if claude and _under_home(claude):
        bind("--ro-bind", Path(claude).resolve().parent)
        bind("--ro-bind", Path(claude).parent)
    for tool_dir in (home / ".local" / "share" / "mise", home / ".local" / "bin"):
        bind("--ro-bind", tool_dir)
    if _under_home(root):
        bind("--ro-bind", root)
    from ferry_common import config_path
    bind("--ro-bind", config_path())
    git_dir, common = _git_dirs(cwd) if cwd and Path(cwd).exists() else (None, None)
    if common and _under_home(common):
        bind("--ro-bind", common)
    for path in conf["ro_binds"] or []:
        bind("--ro-bind", path)
    for path in ro:
        if path:
            bind("--ro-bind", path)

    # Read-write: only what this agent session must change.
    state = Path(cfg["state_dir"]).expanduser()
    for sub in ("queue", "bundles"):
        (state / sub).mkdir(parents=True, exist_ok=True)
        bind("--bind", state / sub)
    bind("--bind", Path(cfg["claude_config_dir"]).expanduser())
    if git_dir and _under_home(git_dir):
        bind("--bind", git_dir)
    for path in list(rw) + list(conf["rw_binds"] or []):
        if path:
            bind("--bind", path)
    if cwd:
        bind("--bind" if writable_cwd else "--ro-bind", cwd)
    if cwd:
        argv += ["--chdir", str(cwd)]
    return argv


def wrap(cfg, cmd, **kwargs):
    """`cmd` prefixed with the sandbox, or unchanged when the mode allows running without one."""
    return build_argv(cfg, **kwargs) + list(cmd)
