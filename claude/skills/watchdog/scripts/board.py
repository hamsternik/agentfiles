"""The board of a project watchdog: one table of the work sessions (rules.md, rule 2; owner 2026-12-15).

The owner works in one work session at a time. The watchdog is a silent control board: it starts sessions, checks their
results and shows ONE table on "status". The state file is `<main repo>/.claude/watchdog/board.json` (git-excluded, one
file per machine):

    {"sessions": {"<session id>": {"title", "state", "result", "question", "updated"}}}

`start` registers a work session; the session or the watchdog updates it with `watchdog.py note`. A row of the decision
queue whose owner is the session id (full or the first 8 characters) is an open decision of that session. The other
machine: its board file is read over ssh (read-only); the queue can be read over ssh too (the slave is the only
writer of the queue of some projects). Standard library only; no CLI (watchdog.py is the one entry point).
"""
import json
import os
import re
import subprocess
from pathlib import Path

import project

STATES = ("working", "needs-you", "done", "blocked")
SHOWN = {"needs-you": "needs you"}
REL = ".claude/watchdog/board.json"
EXCLUDE = "/.claude/watchdog/"
ORDER = {"needs you": 0, "blocked": 1, "working": 2, "done": 3}
SAFE = re.compile(r"[A-Za-z0-9._/-]+")  # the remote path: a plain word for sh and fish, no quoting needed
SSH_TIMEOUT = 30


class BoardError(RuntimeError):
    pass


def path(project_dir):
    """The state file of the main repo of project_dir (a worktree shares the file of its main repo)."""
    return project.roots(project_dir)[1] / REL


def load(f):
    """The board data of file f; an empty board when the file is missing. BoardError for a file that is not a board."""
    f = Path(f)
    if not f.exists():
        return {"sessions": {}}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BoardError(f"{f}: not a board file: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        raise BoardError(f"{f}: not a board file (no sessions object)")
    return data


def resolve(sessions, session):
    """The key of `sessions` that names the session. A short id (the first characters) and a full id are the same
    session. An id that fits 2 entries is ambiguous (BoardError). No match: the id itself."""
    if session in sessions:
        return session
    hits = [k for k in sessions if k.startswith(session) or session.startswith(k)]
    if len(hits) > 1:
        raise BoardError(f"{session}: ambiguous, it fits {', '.join(sorted(hits))}")
    return hits[0] if hits else session


def find_live(live, sid):
    """The live entry of a board key (a full or a short id), or None."""
    if sid in live:
        return live[sid]
    hits = [e for k, e in live.items() if isinstance(k, str) and k.startswith(sid)]
    return hits[0] if len(hits) == 1 else None


def update(project_dir, session, now, title=None, state=None, result=None, question=None):
    """Create or change the entry of a session (a short id works). Returns the entry. The question is dropped when the
    state is not needs-you. A file that is not a board is never overwritten (BoardError)."""
    f = path(project_dir)
    data = load(f)
    key = resolve(data["sessions"], session)
    if key != session and len(session) > len(key):  # the full id replaces the short key
        data["sessions"][session] = data["sessions"].pop(key)
    elif key != session:
        session = key
    s = data["sessions"].setdefault(session, {"title": "", "state": "working", "result": "", "question": ""})
    for key, val in (("title", title), ("state", state), ("result", result), ("question", question)):
        if val is not None:
            s[key] = val
    if s["state"] != "needs-you" and question is None:
        s["question"] = ""
    s["updated"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        project.exclude(project.roots(project_dir)[1], [EXCLUDE])
    except project.ProjectError:
        pass  # not a git repo: nothing to exclude
    tmp = f.with_name(f".{f.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(f)
    return s


def is_work_session(project_dir, session):
    """True when the session is on the board of the project (the Stop hook: it fails open on any error)."""
    try:
        return bool(session) and any(session.startswith(k) for k in load(path(project_dir))["sessions"])
    except (BoardError, OSError, project.ProjectError):
        return False


def queue_rows(project_dir, queue_ssh=None):
    """(the rows of `dqueue list --all --json`, error text or None). queue_ssh: read the newest copy over ssh."""
    argv = ["dqueue"] + (["--fresh", "--ssh", queue_ssh] if queue_ssh else []) + ["list", "--all", "--json"]
    try:
        r = subprocess.run(argv, text=True, capture_output=True, cwd=str(project.roots(project_dir)[1]),
                           timeout=SSH_TIMEOUT * 2)
        if r.returncode:
            return [], (r.stderr.strip().splitlines() or [f"exit {r.returncode}"])[-1]
        rows = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return [], str(e)
    return ([x for x in rows if isinstance(x, dict)], None) if isinstance(rows, list) else ([], "not a list")


def remote_board(project_dir, host, env=os.environ):
    """(the board data of the other machine, error text or None): `ssh HOST cat ~/<path>`, read-only. The command is
    one plain word list: it parses in sh and fish. A missing file (cat exit 1) is an empty board."""
    main = project.roots(project_dir)[1]
    try:
        rel = main.relative_to(Path(env.get("HOME") or Path.home()).resolve())
    except ValueError:
        return None, f"{main} is not under the home folder: the remote path is unknown"
    remote = f"~/{rel.as_posix()}/{REL}"
    if not SAFE.fullmatch(remote[2:]):
        return None, f"{remote}: use a path of letters, digits, . _ - /"
    try:
        r = subprocess.run(["ssh", host, "cat", remote], text=True, capture_output=True, timeout=SSH_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    if r.returncode == 1:
        return {"sessions": {}}, None
    if r.returncode:
        return None, (r.stderr.strip().splitlines() or [f"exit {r.returncode}"])[-1]
    try:
        data = json.loads(r.stdout)
    except ValueError as e:
        return None, f"not JSON: {e}"
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), dict):
        return None, "not a board file"
    return data, None


def _minute(text):
    """'2026-12-15T12:00:05Z' or '2026-12-15 12:00 UTC' -> '2026-12-15 12:00' (the queue keeps minutes)."""
    return text.replace("T", " ")[:16]


def _answered(mine, noted):
    """True when the session asked after `noted` (its note time) and every row it opened since is decided."""
    since = [q for q in mine if _minute(q.get("opened", "")) >= _minute(noted)] if noted else []
    return bool(since) and all(q.get("status") != "open" for q in since)


def rows(boards, queue, live):
    """The table rows. boards: [(machine, data, is_local)]; queue: all rows of dqueue; live: sessionId -> live entry.
    needs you = an open row of the session, or the note needs-you that no row answered yet."""
    out = []
    for machine, data, local in boards:
        for sid, s in data["sessions"].items():
            short = sid[:8]
            mine = [q for q in queue if q.get("owner") in (short, sid) or (q.get("owner") or "").startswith(sid)]
            open_ = [q for q in mine if q.get("status") == "open"]
            dids = [q["id"] for q in open_]
            asks = bool(dids) or (s.get("state") == "needs-you" and not _answered(mine, s.get("updated", "")))
            state = "needs you" if asks else ("working" if s.get("state") == "needs-you" else
                                              SHOWN.get(s.get("state"), s.get("state")))
            question = s.get("question", "") if state == "needs you" else ""
            if state == "needs you" and not question and open_:
                question = "; ".join(f"{q['id']} ({q.get('title') or q.get('item', '')})" for q in open_)
            running = None if not local else (find_live(live, sid) or {}).get("status") or "not running"
            out.append({"machine": machine, "session": sid, "short": short, "title": s.get("title", ""),
                        "state": state, "running": running, "dids": dids, "question": question,
                        "result": s.get("result", ""), "updated": s.get("updated", "")})
    out.sort(key=lambda r: r["updated"], reverse=True)  # newest first, then the stable sort by state
    return sorted(out, key=lambda r: ORDER.get(r["state"], 9))


def _state_text(r):
    if r["state"] != "needs you":
        return r["state"]
    return f"needs you: #{r['short']}" + (", " + ", ".join(r["dids"]) if r["dids"] else "")


def render(rs, errors):
    """The one table as text; each error on its own line below."""
    if not rs:
        lines = ["Board: no work session"]
    else:
        cols = [(r["machine"], f"{r['title'] or '-'} #{r['short']}", _state_text(r),
                 r["running"] or "-", (f"asks: {r['question']}" if r["state"] == "needs you" and r["question"]
                                       else r["result"]) or "-", r["updated"][5:16].replace("T", " "))
                for r in rs]
        head = ("machine", "session", "state", "process", "last result / question", "updated (UTC)")
        w = [max(len(x[i]) for x in cols + [head]) for i in range(5)]
        fmt = lambda c: "  ".join(c[i].ljust(w[i]) for i in range(5)) + "  " + c[5]  # noqa: E731
        lines = ["Board:", "  " + fmt(head).rstrip()] + ["  " + fmt(c).rstrip() for c in cols]
    return "\n".join(lines + [f"  ! {e}" for e in errors])
