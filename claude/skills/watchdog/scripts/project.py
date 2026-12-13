"""The project side of a watchdog: the git root, the project part, the machine role, init and public.

The project part is `.claude/docs/prompts/<project>-watchdog.md` (older projects: `docs/prompts/<project>-watchdog.md`).
It is a prompt for the session: no code reads data from its prose. The machine role comes from the hostname (`machine`).
The decision queue is not a watchdog file: the `dqueue` CLI owns it (agentfiles tools/dqueue).
Standard library only; no CLI (watchdog.py is the one entry point).
"""
import datetime
import os
import shutil
import subprocess
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
# The owner's rule (2026-11-10): a hostname that contains one of these words (any case) is the slave; else the master.
SLAVE_WORDS = ("masterslave", "agent")


class ProjectError(RuntimeError):
    pass


def _git(project_dir, *args):
    return subprocess.run(["git", "-C", str(project_dir), *args], text=True, capture_output=True)


def git_root(path):
    """The top folder of the git repo or worktree that holds path."""
    r = _git(path, "rev-parse", "--show-toplevel")
    if r.returncode:
        raise ProjectError(f"not a git repo: {path}")
    return Path(r.stdout.strip())


def roots(start):
    """(the git root of start, the root of the main repo): they differ in a worktree. No git: start itself."""
    try:
        root = git_root(start).resolve()
    except ProjectError:
        root = Path(start).resolve()
        return root, root
    r = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    common = Path(r.stdout.strip()) if r.returncode == 0 else None
    return root, common.parent.resolve() if common and common.name == ".git" else root


def name_of(project_dir):
    return Path(project_dir).name


def part_path(project_dir):
    d, name = Path(project_dir), name_of(project_dir)
    new = d / ".claude/docs/prompts" / f"{name}-watchdog.md"
    old = d / "docs/prompts" / f"{name}-watchdog.md"
    return old if not new.exists() and old.exists() else new


def hostname(env=os.environ):
    """The LocalHostName of this Mac; $WATCHDOG_HOSTNAME sets it (tests). Empty when it cannot be read."""
    if "WATCHDOG_HOSTNAME" in env:
        return env["WATCHDOG_HOSTNAME"].strip()
    try:
        r = subprocess.run(["scutil", "--get", "LocalHostName"], text=True, capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def machine(env=os.environ):
    """master or slave, from the hostname (SLAVE_WORDS). ProjectError when there is no hostname."""
    name = hostname(env)
    if not name:
        raise ProjectError("cannot read the hostname (scutil --get LocalHostName): give --machine master or slave")
    return "slave" if any(w in name.lower() for w in SLAVE_WORDS) else "master"


def _render(src, dst, name):
    if dst.exists():
        return f"kept     {dst}"
    text = src.read_text().replace("{{PROJECT}}", name).replace(
        "{{DATE}}", datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"))
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text)
    return f"created  {dst}"


def exclude_file(project_dir):
    r = _git(project_dir, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    if r.returncode:
        raise ProjectError(f"not a git repo: {project_dir}")
    return Path(r.stdout.strip())


def exclude(project_dir, paths):
    """Add each /path to the repo's local exclude file once. Returns the added lines."""
    f = exclude_file(project_dir)
    text = f.read_text() if f.exists() else ""
    new = [p for p in paths if p not in text.splitlines()]
    if new:
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a") as fh:
            fh.write(("\n" if text and not text.endswith("\n") else "") + "".join(p + "\n" for p in new))
    return new


def init(project_dir, local=False):
    """Write the project part from the template (never overwrite). local: hide it from git.
    The decision queue: `dqueue init` (not a watchdog file)."""
    d = Path(project_dir)
    name = name_of(d)
    part = d / ".claude/docs/prompts" / f"{name}-watchdog.md"
    lines = [_render(TEMPLATES / "project-watchdog.md", part, name)]
    if local:
        added = exclude(d, ["/" + str(part.relative_to(d))])
        lines += [f"excluded {p}" for p in added]
    return lines


def public(project_dir):
    """public, private or unknown, from `gh repo view` (no gh, an error or another answer: unknown)."""
    if not shutil.which("gh"):
        return "unknown"
    r = subprocess.run(["gh", "repo", "view", "--json", "visibility", "-q", ".visibility"], cwd=str(project_dir),
                       text=True, capture_output=True)
    if r.returncode:
        return "unknown"
    vis = r.stdout.strip().lower()
    return {"public": "public", "private": "private", "internal": "private"}.get(vis, "unknown")
