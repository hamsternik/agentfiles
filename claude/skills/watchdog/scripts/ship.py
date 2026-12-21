"""The commit and push of `watchdog.py archive --yes` (rules.md rule 10; the owner's choice of 2026-12-21): the owner's word
to archive a session is his word to commit and push that session's own work and the queue file, nothing else.

plan(state, session) reads the main checkout and the transcripts, changes nothing, and returns (the plan or None, the
reasons to refuse). run(plan) commits and pushes, before the /exit; it returns "" or why it stopped. Never force, never
--no-verify. Only the main checkout, on the branch of origin/main; a linked worktree and a feature branch are not
shipped (their merge needs a check), a pull request project gets no push to main.

Own work, from the transcript of the session and its sub-agents:
- a dirty file: an Edit/Write/NotebookEdit call that did not fail, later than the last commit of that file, and no
  such call of another session. From the last of these calls that found the file as the last commit has it, each next
  call must find what the one before it wrote, and the file must still hold what the last one wrote. A change by a shell command is not seen: it refuses.
- a commit: made while a `git commit` command of the session ran, with its subject line in the command or its id in the
  "[branch id]" line of the output; or made by run() for this session (TRAILER). A file in it that another session
  changed refuses. A file that no edit tool of the session changed is named in the dry run: the session committed it
  itself (a shell change is normal there), and nothing can tell it from a change of the owner.
Standard library only."""
import datetime
import hashlib
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import archive
import context

BUSY = (("MERGE_HEAD", "merge"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"))
EDITS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
COMMIT = re.compile(r"\bgit\b[^\n;|&]*\b(commit|merge|revert|cherry-pick)\b")
TRAILER = "Archived-Session"
SLACK = 2  # seconds between the write of a file and the record of the edit call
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
    """(tool name, input, start, end, output text, toolUseResult) of each finished tool call without an error. needles: read only the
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
                        text = json.dumps(b.get("content"), ensure_ascii=False)
                        yield name, given, start, end, text, d.get("toolUseResult")


def _edits(path, needles=None):
    """(file, the time of the edit, its toolUseResult, the tool name, its input) of each edit call of one transcript."""
    for name, given, _, end, _, done in _calls(path, needles):
        f = given.get(EDITS.get(name, ""))
        if isinstance(f, str) and f:
            yield _real(f), end, done, name, given


def _own_edits(session, projects):
    """{file: [(time, toolUseResult, tool name, input)], oldest first} of the session and its sub-agents."""
    out = {}
    for p in _files_of(session, projects):
        for f, t, done, name, given in _edits(p):
            out.setdefault(f, []).append((t, done, name, given))
    return {f: sorted(edits, key=lambda e: e[0]) for f, edits in out.items()}


def _other_edits(files, since, session, projects):
    """{file: [(time, session id)]}: the edits of files (full paths) by every other session, from the time since on."""
    out, own = {}, set(_files_of(session, projects))
    if not files:
        return out
    needles = [json.dumps(Path(f).name, ensure_ascii=a)[1:-1].encode() for f in files for a in (True, False)]
    for p in projects.glob("**/*.jsonl"):
        try:
            if p in own or p.stat().st_mtime < since:
                continue
        except OSError:
            continue
        for f, t, *_ in _edits(p, needles):
            if f in files:
                out.setdefault(f, []).append((t, p.parent.parent.name if p.parent.name == "subagents" else p.stem))
    return out


def _commit_time(top, rel, rev="HEAD"):
    """The time of the last commit of the file up to rev; 0 for none."""
    out = _git(top, "log", "-1", "--format=%ct", rev, "--", f":(top,literal){rel}")[1].strip()
    return int(out) if out else 0


def _same(text, data):
    """True when the text of a transcript is the bytes of a file (line ends aside)."""
    return isinstance(text, str) and data is not None and \
        text.replace("\r\n", "\n").encode("utf-8", "surrogateescape") == data.replace(b"\r\n", b"\n")


def _head_bytes(top, rel):
    """The bytes of the file in HEAD; None when HEAD has no such file."""
    r = subprocess.run(["git", "-C", str(top), "cat-file", "blob", f"HEAD:{rel}"], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def _clean_start(top, rel, done):
    """True when the edit call found the file as HEAD has it (its toolUseResult keeps the text before the edit)."""
    if not isinstance(done, dict):
        return False
    head = _head_bytes(top, rel)
    if head is None:  # not in HEAD: the call must have made the file
        return done.get("originalFile") is None and done.get("type") == "create"
    return _same(done.get("originalFile"), head)


def _after(name, given, done):
    """The text that the edit call wrote, or None when it cannot be known."""
    if name == "Write":
        return given.get("content") if isinstance(given.get("content"), str) else None
    before = done.get("originalFile") if isinstance(done, dict) else None
    old, new = given.get("old_string"), given.get("new_string")
    if name != "Edit" or not all(isinstance(x, str) for x in (before, old, new)) or old not in before:
        return None
    return before.replace(old, new) if given.get("replace_all") else before.replace(old, new, 1)


def _foreign_file(top, rel, own, others):
    """Why the dirty file is not only the session's own work: "" (it is), "<file>" or "<file> (<reason>)"."""
    full, last = _real(Path(top) / rel), _commit_time(top, rel)
    mine = [e for e in own.get(full, ()) if e[0] >= last]
    if not mine:
        return rel
    also = [sid for t, sid in others.get(full, ()) if t >= last]
    if also:
        return f"{rel} (also changed by session {also[0][:8]})"
    starts = [n for n, e in enumerate(mine) if _clean_start(top, rel, e[1])]
    if not starts:
        return f"{rel} (it held other changes before the first edit)"
    chain = mine[starts[-1]:]
    for (_, done, name, given), (_, nxt, _, _) in zip(chain, chain[1:]):
        before = _after(name, given, done)
        if before is None or not isinstance(nxt, dict) or not _same(before, (nxt.get("originalFile") or "").encode(
                "utf-8", "surrogateescape")):
            return f"{rel} (it changed between its edits)"
    try:
        now = Path(full).read_bytes() if not os.path.islink(full) else None
        late = os.lstat(full).st_mtime > mine[-1][0] + SLACK
    except OSError:
        now, late = None, True  # deleted: no edit tool does that
    _, done, name, given = chain[-1]
    if late or not _same(_after(name, given, done), now):
        return f"{rel} (changed after its last edit)"
    return ""


def _made_by(command, text, sha, subject):
    """True when this git command made the commit: the subject is a whole line or a whole quoted text of the command, or
    the output has the line "[branch id] subject" of git."""
    if any(sha.startswith(x) for x in re.findall(r"\[[^\]\[]*?\b([0-9a-f]{7,40})\]", text)):
        return True
    return bool(subject) and bool(re.search(r"(?:^|[\"'\n])[ \t]*" + re.escape(subject) + r"[ \t]*(?:$|[\"'\n])", command))


def _commits(top, default, queue):
    """The commits that `default` does not have, oldest first: dicts with id, parents, time, subject, trailer, files."""
    code, out, err = _git(top, "log", "--reverse", "--format=%H%x00%P%x00%ct%x00%s%x00%(trailers:key=" + TRAILER +
                          ",valueonly,separator=%x2C)", f"{default}..HEAD")
    if code:
        raise RuntimeError(f"git log: {err}")
    found = []
    for line in out.splitlines():
        sha, parents, at, subject, trailer = line.split("\0")
        files = _names(top, "log", "-1", "-c", "--no-renames", "--name-only", "--format=", "-z", sha)
        merge = " " in parents
        found.append({"sha": sha, "at": int(at), "subject": subject, "files": files, "sessions": trailer.split(","),
                      "neutral": set(files) <= set(queue) and bool(files or merge)})  # only the queue; a plain merge
    return found


def _check_commits(top, session, default, commits, own, others, projects):
    """(the lines of the plan, the commits that are not the session's)."""
    runs = [(g["command"], start, end, text) for p in _files_of(session, projects) for name, g, start, end, text, _
            in _calls(p) if name == "Bash" and isinstance(g.get("command"), str) and COMMIT.search(g["command"])] \
        if commits else []
    lines, bad = [], []
    for c in commits:
        line = f"{c['sha'][:7]} {c['subject']}"
        if not c["neutral"] and session not in c["sessions"]:
            if not any(int(start) <= c["at"] <= end and _made_by(command, text, c["sha"], c["subject"])
                       for command, start, end, text in runs):
                bad.append(line)
                continue
            unknown, taken = [], []
            for rel in c["files"]:
                full, last = _real(Path(top) / rel), _commit_time(top, rel, c["sha"] + "~1")
                also = [sid for t, sid in others.get(full, ()) if last <= t <= c["at"] + 1]
                if also:
                    taken.append(f"{rel} changed by session {also[0][:8]}")
                elif full not in own and rel not in archive.queue_files():
                    unknown.append(rel)
            if taken:
                bad.append(f"{line} ({', '.join(taken)})")
                continue
            if unknown:
                line += f" (not by its edit tools: {', '.join(unknown)})"
        lines.append(line)
    if commits:
        lost = set(_names(top, "diff", "--no-renames", "--name-only", "-z", f"{default}...HEAD")) - {
            f for c in commits for f in c["files"]}
        if lost:
            bad.append(f"a merge changes work of {default}: {', '.join(sorted(lost))}")
    return lines, bad


def _digest(top, rel):
    """What the file holds now: the plan and the commit must see the same."""
    p = Path(top) / rel
    try:
        if p.is_symlink():
            return "link " + os.readlink(p)
        return hashlib.sha256(p.read_bytes()).hexdigest() + str(os.stat(p).st_mode)
    except OSError:
        return ""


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
    for ref, what in BUSY:
        if not _git(top, "rev-parse", "--verify", "--quiet", ref)[0]:
            return None, [f"a {what} is in progress in {top}: finish it first"]
    try:
        dirty = _dirty(top)
        rows = [f for f in dirty if f in queue[:1]]  # the shared queue; a local queue stays on this machine
        work = [f for f in dirty if f not in queue]
        commits = _commits(top, default, queue)
        inside = {f for c in commits if not c["neutral"] and session not in c["sessions"] for f in c["files"]}
        since = min([_commit_time(top, f) for f in work] +
                    [_commit_time(top, f, commits[0]["sha"] + "~1") for f in inside], default=0)
        own = _own_edits(session, projects)
        others = _other_edits({_real(Path(top) / f) for f in {*work, *inside} - set(queue)}, since, session, projects)
        bad_files = [x for x in (_foreign_file(top, f, own, others) for f in work) if x]
        lines, bad_commits = _check_commits(top, session, default, commits, own, others, projects)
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
            "push": lines, "to": default, "dirty": sorted(dirty), "digest": {f: _digest(top, f) for f in dirty}}, []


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
    if now != (p["head"], branch, p["dirty"]) or any(_digest(top, f) != d for f, d in p["digest"].items()):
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
