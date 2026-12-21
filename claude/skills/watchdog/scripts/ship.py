"""The commit and push of `watchdog.py archive --yes` (rules.md rule 10; the owner's choice of 2026-12-21): the owner's word
to archive a session is his word to commit and push that session's own work and the queue file, nothing else.

plan(state, session) reads the main checkout and the transcripts, changes nothing, and returns (the plan or None, the
reasons to refuse). run(plan) commits and pushes, before the /exit; it returns "" or why it stopped. Never force, never
--no-verify. Only the main checkout, on the branch of origin/main; a linked worktree and a feature branch are not
shipped (their merge needs a check), a pull request project gets no push to main.

Own work, from the transcript of the session and its sub-agents:
- a dirty file: an Edit/Write/NotebookEdit call that did not fail, later than the last commit of that file, and no
  such call of another session. A change by a shell command is not seen: it refuses.
- a commit: made while a `git commit` command of the session ran, with its subject in the command or its id in the
  output; or made by run() for this session (TRAILER).
Standard library only."""
import datetime
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import archive
import context

EDITS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
COMMIT = re.compile(r"\bgit\b[^\n;|&]*\b(commit|merge|revert|cherry-pick)\b")
TRAILER = "Archived-Session"
PIPELINE = Path(__file__).resolve().parents[4] / "tools/pipelinev2/skills/pipelinev2/scripts/pipelinev2/__main__.py"


def _git(top, *args):
    """(exit code, stdout as it is, stderr)."""
    r = subprocess.run(["git", "-C", str(top), *args], text=True, capture_output=True)
    return r.returncode, r.stdout, r.stderr.strip()


def _names(top, *args):
    code, out, err = _git(top, *args)
    if code:
        raise RuntimeError(f"git {args[0]}: {err}")
    return [n for n in (x.strip("\n") for x in out.split("\0")) if n]


def _time(text):
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError):
        return None


def _real(path):
    """The path with its folder resolved; the last part stays (a symlink is the file that git knows)."""
    p = Path(path)
    return str(p.parent.resolve() / p.name)


def _files_of(session, projects):
    return [*projects.glob(f"*/{session}.jsonl"), *projects.glob(f"*/{session}/subagents/**/*.jsonl")]


def _calls(path, needles=None):
    """(tool name, input, start, end, output text) of each finished tool call without an error. needles: read only the
    transcripts that hold one of these byte strings."""
    try:
        with open(path, "rb") as fh:
            if needles and not any(n in line for line in fh for n in needles):
                return
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return
    open_calls = {}
    with fh:
        for raw in fh:
            if '"tool_use"' not in raw and '"tool_result"' not in raw:
                continue
            try:
                d = json.loads(raw)
                blocks = d["message"]["content"]
            except (ValueError, KeyError, TypeError):
                continue
            for b in blocks if isinstance(blocks, list) else []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    open_calls[b.get("id")] = (b.get("name"), b.get("input") or {}, _time(d.get("timestamp")))
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in open_calls:
                    name, given, start = open_calls.pop(b["tool_use_id"])
                    end = _time(d.get("timestamp"))
                    if not b.get("is_error") and start is not None and end is not None:
                        yield name, given, start, end, json.dumps(b.get("content"), ensure_ascii=False)


def _edits(path, needles=None):
    """{file: the time of the last edit} of one transcript."""
    out = {}
    for name, given, _, end, _ in _calls(path, needles):
        f = given.get(EDITS.get(name, ""))
        if isinstance(f, str) and f:
            f = _real(f)
            out[f] = max(end, out.get(f, 0))
    return out


def _foreign_files(top, files, session, projects):
    """The dirty files that are not the session's own work: ["<file>", "<file> (also changed by session <id>)"]."""
    last = {}
    for f in files:
        out = _git(top, "log", "-1", "--format=%ct", "--", f":(top,literal){f}")[1].strip()
        last[_real(Path(top) / f)] = int(out) if out else 0
    own, own_paths = {}, _files_of(session, projects)
    for p in own_paths:
        for f, t in _edits(p).items():
            own[f] = max(t, own.get(f, 0))
    others = {}
    needles = [json.dumps(Path(f).name, ensure_ascii=a)[1:-1].encode() for f in files for a in (True, False)]
    oldest = min(last.values(), default=0)
    for p in projects.glob("**/*.jsonl"):
        try:
            if p in own_paths or p.stat().st_mtime < oldest:
                continue
        except OSError:
            continue
        for f, t in _edits(p, needles).items():
            if f in last and t >= last[f]:
                others[f] = p.parent.parent.name if p.parent.name == "subagents" else p.stem
    bad = []
    for f in files:
        full = _real(Path(top) / f)
        if full not in own or own[full] < last[full]:
            bad.append(f)
        elif full in others:
            bad.append(f"{f} (also changed by session {others[full][:8]})")
    return bad


def _commits(top, session, default, queue, projects):
    """The commits that `default` does not have, oldest first: ([(id, subject)], [the ones that are not the
    session's]). A commit of only the queue file, and a merge that adds nothing, belong to nobody and pass."""
    code, out, err = _git(top, "log", "--reverse", "--format=%H%x00%P%x00%ct%x00%s%x00%(trailers:key=" + TRAILER +
                          ",valueonly,separator=%x2C)", f"{default}..HEAD")
    if code:
        raise RuntimeError(f"git log: {err}")
    rows = [line.split("\0") for line in out.splitlines()]
    if not rows:
        return [], []
    runs = [(g["command"], start, end, text) for p in _files_of(session, projects) for name, g, start, end, text
            in _calls(p) if name == "Bash" and isinstance(g.get("command"), str) and COMMIT.search(g["command"])]
    bad, touched = [], set()
    for sha, parents, at, subject, trailer in rows:
        names = set(_names(top, "log", "-1", "-c", "--no-renames", "--name-only", "--format=", "-z", sha))
        touched |= names
        if names <= set(queue) and (names or " " in parents) or session in trailer.split(","):
            continue
        if not any(int(start) <= int(at) <= end and (subject and subject in command or sha[:7] in text)
                   for command, start, end, text in runs):
            bad.append(f"{sha[:7]} {subject}")
    lost = set(_names(top, "diff", "--no-renames", "--name-only", "-z", f"{default}...HEAD")) - touched
    if lost:
        bad.append(f"a merge changes work of {default}: {', '.join(sorted(lost))}")
    return [(sha, subject) for sha, _, _, subject, _ in rows], bad


def _pull_request(main):
    """Why there is no push to main in this project (its finish mode, owned by the pipelinev2 tool), or ""."""
    if not PIPELINE.is_file():
        return "the push policy cannot be read (no pipelinev2 tool)"
    spec = importlib.util.spec_from_file_location("pipelinev2_cli", PIPELINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        mode = module.finish_mode(SimpleNamespace(root=Path(main)))
    except module.Refused as e:
        return str(e)
    return "this project uses a pull request: no push to main" if mode == "pr" else ""


def _dirty(top):
    """The paths with a change (a rename is two paths), relative to the top folder."""
    return [x[3:] for x in _names(top, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all")]


def plan(state, session, projects=None):
    """(what `archive --yes` commits and pushes or None, the reasons to refuse) for the checkout of archive.git_state."""
    usual = archive.refusals(state)
    if state is None or state["linked"] or not state["has_default"] or not (state["dirty"] or not state["merged"]):
        return None, usual
    top, default = state["top"], state["default"]
    remote, branch = default.split("/", 1)
    if state["branch"] != branch:
        return None, usual
    policy = _pull_request(state["main"])
    if policy:
        return None, [f"{w} ({policy})" for w in usual]
    projects = Path(projects or context.projects_dir())
    queue = archive.queue_files()
    try:
        dirty = _dirty(top)
        rows = [f for f in dirty if f in queue[:1]]  # the shared queue; a local queue stays on this machine
        work = [f for f in dirty if f not in queue]
        bad_files = _foreign_files(top, work, session, projects) if work else []
        commits, bad_commits = _commits(top, session, default, queue, projects)
    except RuntimeError as e:
        return None, [f"{top}: {e}"]
    why = []
    if bad_files:
        why.append(f"{top} has uncommitted changes that are not known as work of this session: {', '.join(bad_files)}")
    if bad_commits:
        why.append(f"branch {branch} is not merged into {default} ({top}), and these commits are not known as work of "
                   f"this session: {'; '.join(bad_commits)}")
    groups = [g for g in (work, rows) if g]
    if why or not (groups or commits):
        return None, why
    if _behind(top, default):
        return None, [_behind(top, default)]
    return {"top": top, "session": session, "head": state["head"], "commit": groups, "queue": rows,
            "push": [f"{sha[:7]} {subject}" for sha, subject in commits], "to": default, "dirty": sorted(dirty)}, []


def _behind(top, default):
    n = _git(top, "rev-list", "--count", f"HEAD..{default}")[1].strip()
    return "" if n == "0" else f"{default} has commits that {top} does not have: pull first"


def public(p):
    """The part of the plan for --json."""
    return {k: p[k] for k in ("commit", "push", "to")} if p else None


def describe(p):
    if not p:
        return []
    return [*(f"commit {', '.join(g)}" for g in p["commit"]),
            f"push to {p['to']}" + (f" (with {'; '.join(p['push'])})" if p["push"] else "")]


def run(p, name):
    """Commit and push the plan. "" or why it stopped (then the caller does not end the session)."""
    top, (remote, branch) = p["top"], p["to"].split("/", 1)
    code, _, err = _git(top, "fetch", "--quiet", remote, branch)
    if code:
        return f"git fetch: {err}"
    if _behind(top, p["to"]):
        return _behind(top, p["to"])
    try:
        now = (_git(top, "rev-parse", "HEAD")[1].strip(), _git(top, "rev-parse", "--abbrev-ref", "HEAD")[1].strip(),
               sorted(_dirty(top)))
    except RuntimeError as e:
        return str(e)
    if now != (p["head"], branch, p["dirty"]):
        return f"{top} changed after the check: run archive again"
    for group in p["commit"]:
        subject = "dqueue: the decision queue" if group == p["queue"] else f"{name}: work of the session"
        paths = [f":(top,literal){f}" for f in group]
        new = [f for f, s in zip(group, paths) if not _git(top, "ls-files", "-z", "--", s)[1]
               and os.path.lexists(Path(top) / f)]
        specs = [f":(top,literal){f}" for f in new]
        if new:
            code, _, err = _git(top, "add", "--", *specs)
            if code:
                return f"git add: {err}"
        code, out, err = _git(top, "commit", "--quiet", "-m", subject, "-m", f"{TRAILER}: {p['session']}", "--only",
                              "--", *paths)
        if code:
            if new:  # as before: an untracked file is untracked again
                _git(top, "reset", "--quiet", "--", *specs)
            return f"git commit ({', '.join(group)}): {err or out.strip()}"
    head = _git(top, "rev-parse", "HEAD")[1].strip()
    code, _, err = _git(top, "push", "--quiet", "--no-follow-tags", remote, f"{head}:refs/heads/{branch}")
    if code:
        return f"git push (the commits stay in {top}): {err}"
    return ""
