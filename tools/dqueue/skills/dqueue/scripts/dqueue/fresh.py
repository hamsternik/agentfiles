"""Is the local queue file the newest one? The check between 2 machines that share the file through git.

The other machine pushes its queue changes to the upstream branch. A check runs `git fetch` and compares the local
file with `git show <upstream>:<file>`; the working tree and HEAD do not change. Local edits and local commits that
are not pushed win (no compare). When the fetch fails, ssh to the other machine (`cat ~/<same path>`) is the
fallback. Each git or ssh call has a time limit ($DQUEUE_TIMEOUT, default 30 s).
A local-only queue (`*.local.*`, .dqueue/queue.local.md) has no upstream: each clone owns it. A write never compares;
a read takes the local file, or with an ssh host the copy on that host (`cat ~/<same path>`).
Moved from shelf-crawl .claude/skills/whatsup-watchdog/scripts/status.py section 1b on 2026-12-02.
"""
import os
import shlex
import signal
import subprocess

SAME, OUTDATED, LOCAL, UNKNOWN = "same", "outdated", "local", "unknown"


def _timeout():
    return float(os.environ.get("DQUEUE_TIMEOUT", "30"))


def run_limited(cmd, cwd=None):
    """The output of cmd, or None when it fails or takes longer than the time limit. A timeout kills the whole
    process group: git starts child processes (ssh, git-remote-https) that hold the output pipe."""
    try:
        p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace", start_new_session=True,
                             env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except OSError:
        return None
    try:
        out = p.communicate(timeout=_timeout())[0]
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return None
    return out if p.returncode == 0 else None


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def compare(path, ssh=None):
    """(state, local text, newest text, note). state: SAME, OUTDATED (newest text is not the local one), LOCAL
    (local changes win, not compared) or UNKNOWN (no check possible)."""
    path = os.path.realpath(path)
    mine = _read(path)
    if ".local." in os.path.basename(path):
        return _compare_local(path, mine, ssh)
    where = {"cwd": os.path.dirname(path)}

    def git(*args):
        return run_limited(["git", *args], cwd=where["cwd"])

    top = (git("rev-parse", "--show-toplevel") or "").strip()
    if top:
        where["cwd"] = top  # a pathspec is relative to the working folder: run every later call from the root
    up = (git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}") or "").strip() if top else ""
    if not up:
        return UNKNOWN, mine, mine, "no upstream"
    rel = os.path.relpath(path, os.path.realpath(top))
    if git("status", "--porcelain", "--", rel):
        return LOCAL, mine, mine, "local changes, not compared"
    if git("log", "--oneline", "@{u}..HEAD", "--", rel):
        return LOCAL, mine, mine, "local commits not pushed, not compared"
    if git("fetch", "-q", up.split("/", 1)[0]) is not None:
        theirs = git("show", f"{up}:{rel}")
        if theirs is None:
            return UNKNOWN, mine, mine, f"not on {up}, not compared"
        if theirs == mine:
            return SAME, mine, mine, f"up to date with {up}"
        return OUTDATED, mine, theirs, f"local file is outdated, read from {up}"
    if not ssh:
        return UNKNOWN, mine, mine, "may be outdated (fetch failed)"
    theirs = _over_ssh(path, ssh)
    if theirs is None:
        return UNKNOWN, mine, mine, "may be outdated (fetch and ssh failed)"
    if theirs == mine:
        return SAME, mine, mine, f"fetch failed, read over ssh {ssh}: same as the local file"
    return OUTDATED, mine, theirs, f"fetch failed, read over ssh {ssh}: local file is outdated"


def _over_ssh(path, ssh):
    home_rel = os.path.relpath(path, os.path.realpath(os.path.expanduser("~")))  # the same path under ~ on both
    return run_limited(["ssh", "-o", "BatchMode=yes", ssh, f"cat ~/{shlex.quote(home_rel)}"])


def _compare_local(path, mine, ssh):
    """A local-only queue: the copy on the ssh host when one is given (it is that host's own queue), else the local file."""
    if not ssh:
        return LOCAL, mine, mine, "local-only queue"
    theirs = _over_ssh(path, ssh)
    if theirs is None:
        return UNKNOWN, mine, mine, f"local-only queue, ssh {ssh} failed: the local file"
    return LOCAL, mine, theirs, f"local-only queue, read over ssh {ssh}"


def read_fresh(path, ssh=None):
    """(text or None, note): the newest queue text that this machine can read."""
    _, _, newest, note = compare(path, ssh)
    return newest, note


def write_refusal(path, ssh=None):
    """(reason or None, warning or None) before a write of the local file: a reason when the file is outdated
    (the write would overwrite rows of the other machine); a warning when the check could not run.
    A local-only queue is never compared: this clone owns it."""
    if ".local." in os.path.basename(path):
        return None, None
    state, _, _, note = compare(path, ssh)
    if state == OUTDATED:
        return f"not written: {note}; pull the newest queue first (or --no-fresh)", None
    return None, note if state == UNKNOWN else None
