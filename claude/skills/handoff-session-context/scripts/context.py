#!/usr/bin/env python3
"""The context size of a Claude Code session, and the hand-off trigger (skill handoff-session-context).

Standard library only. Read-only on transcripts; writes only small files in the cache folder.

    context.py size [--session <id>] [--transcript <path>] [--cwd <dir>] [--json]
    context.py hook                                   Stop hook: hook JSON on stdin
    context.py record                                 statusline: statusline JSON on stdin, writes the window size
    context.py statusline                             the minimal statusline: record, then print "<model> #<id> ctx <pct>%"
    context.py mark-done --session <id> --file <handoff file>
    context.py handoff-path --cwd <dir> --title "<title>"
    context.py install-hook --settings <project>/.claude/settings.local.json   add the Stop hook once (backup first)
    context.py install-statusline --settings ~/.claude/settings.json --command "<cmd>"   set the minimal statusline

Context now = input + cache write + cache read tokens of the newest main-part reply in the transcript.
Levels: ok < HANDOFF_AT_PCT (50) <= handoff, as a share of the model's window. No upper limit: the session finishes its
active tasks, then hands off; the Stop hook reminds at each further STEP_PCT.
Env: HANDOFF_WINDOW_TOKENS, HANDOFF_AT_PCT, HANDOFF_CACHE_DIR, HANDOFF_PROJECTS_DIR.
"""
import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HOME_CLAUDE = Path.home() / ".claude"
TAIL_BYTES = 2_000_000
STEP_PCT = 5
SKILL = "handoff-session-context"


def cache_dir(env=os.environ):
    return Path(env.get("HANDOFF_CACHE_DIR") or HOME_CLAUDE / "context-window")


def projects_dir(env=os.environ):
    return Path(env.get("HANDOFF_PROJECTS_DIR") or HOME_CLAUDE / "projects")


def project_slug(cwd):
    """The transcript folder name Claude Code uses for a project folder."""
    return re.sub(r"[^A-Za-z0-9-]", "-", str(cwd))


# The one strict watchdog title matcher (owner 2026-12-11). New: `watchdog (<project>:<master|slave>) #<8 hex>`.
# Old strict forms stay until the running watchdogs hand off: `<project> (watchdog) #<id>`, `<project> (watchdog-<machine>) #<id>`.
WATCHDOG_NEW = re.compile(r"watchdog \((?P<project>[A-Za-z0-9._-]+):(?P<machine>master|slave)\)( #[0-9a-f]{8})?")
WATCHDOG_OLD = re.compile(r".+ \(watchdog(-(?P<machine>[a-z0-9-]+))?\)( #[0-9a-f]{8})?")


def is_watchdog_title(title):
    """True for a watchdog title or session name (with or without the ` #<id>`), new or old strict form."""
    return isinstance(title, str) and bool(WATCHDOG_NEW.fullmatch(title) or WATCHDOG_OLD.fullmatch(title))


def watchdog_machine(title):
    """The machine in a watchdog title (`master`, `slave`, an old `<machine>`), else None."""
    if not isinstance(title, str):
        return None
    m = WATCHDOG_NEW.fullmatch(title) or WATCHDOG_OLD.fullmatch(title)
    return m.group("machine") if m else None


def _safe_id(session):
    return bool(session) and re.fullmatch(r"[A-Za-z0-9_-]+", str(session)) is not None


def find_transcript(session, cwd=None, projects=None):
    """<projects>/<slug of cwd>/<session>.jsonl; else the first <projects>/*/<session>.jsonl. None if not found."""
    if not _safe_id(session):
        return None
    projects = Path(projects or projects_dir())
    if cwd:
        p = projects / project_slug(cwd) / f"{session}.jsonl"
        if p.is_file():
            return p
    for p in sorted(projects.glob(f"*/{session}.jsonl")):
        if p.is_file():
            return p
    return None


def _scan(lines):
    """(tokens, model) of the last usable usage line in lines, or None."""
    best = None
    for raw in lines:
        if '"usage"' not in raw:
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        m = d.get("message") if isinstance(d, dict) else None
        u = m.get("usage") if isinstance(m, dict) else None
        if not isinstance(u, dict) or m.get("model") == "<synthetic>":
            continue
        best = (int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
                + int(u.get("cache_read_input_tokens") or 0), m.get("model"))
    return best


def read_context(transcript, tail_bytes=TAIL_BYTES):
    """(tokens, model) of the newest reply. Reads the tail first; the whole file only if the tail has no usage."""
    path = Path(transcript)
    size = path.stat().st_size
    with open(path, "rb") as fh:
        if size > tail_bytes:
            fh.seek(size - tail_bytes)
            tail = fh.read().decode("utf-8", "ignore").split("\n")[1:]  # the first line is cut
            found = _scan(tail)
            if found:
                return found
            fh.seek(0)
        found = _scan(fh.read().decode("utf-8", "ignore").split("\n"))
    return found or (0, None)


def window_for(session, model, env, cache):
    """(window tokens, source): env HANDOFF_WINDOW_TOKENS > statusline cache > CLAUDE_CODE_MAX_CONTEXT_TOKENS > table."""
    try:
        if env.get("HANDOFF_WINDOW_TOKENS"):
            return int(env["HANDOFF_WINDOW_TOKENS"]), "env"
    except ValueError:
        pass
    if _safe_id(session):
        try:
            w = int(json.loads((Path(cache) / f"{session}.json").read_text())["window"])
            if w > 0:
                return w, "cache"
        except (OSError, ValueError, KeyError, TypeError):
            pass
    try:
        if env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS"):
            return int(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"]), "maxctx"
    except ValueError:
        pass
    m = (model or "").lower()
    # Claude 5 family: 1 M (Haiku 5.5 too: statusline 8 % at about 79 k tokens, 2026-11-26); unknown: the safe 200 k
    return (1_000_000 if any(k in m for k in ("opus", "fable", "sonnet", "haiku")) else 200_000), "table"


def _limit(env):
    try:
        return float(env.get("HANDOFF_AT_PCT") or 50)
    except ValueError:
        return 50.0


def level(tokens, window, env):
    """(level, pct): ok or handoff."""
    pct = tokens * 100.0 / window if window else 0.0
    return ("handoff" if pct >= _limit(env) else "ok"), pct


def measure(session=None, transcript=None, cwd=None, env=os.environ):
    if transcript is None:
        transcript = find_transcript(session, cwd, projects_dir(env))
    if transcript is None or not Path(transcript).is_file():
        return None
    tokens, model = read_context(transcript)
    session = session or Path(transcript).stem
    window, source = window_for(session, model, env, cache_dir(env))
    lvl, pct = level(tokens, window, env)
    return {"session": session, "transcript": str(transcript), "tokens": tokens, "window": window,
            "pct": round(pct, 1), "level": lvl, "model": model, "source": source}


def hook(stdin_text, env, cache):
    """Stop hook. Returns the JSON text to print, or "" (no block). Never raises."""
    try:
        data = json.loads(stdin_text)
        if not isinstance(data, dict) or data.get("stop_hook_active"):
            return ""
        session, transcript = data.get("session_id"), data.get("transcript_path")
        if not _safe_id(session) or not transcript or not Path(transcript).is_file():
            return ""
        cache = Path(cache)
        if (cache / f"{session}.handoff").exists():
            return ""
        tokens, model = read_context(transcript)
        window, _ = window_for(session, model, env, cache)
        lvl, pct = level(tokens, window, env)
        if lvl == "ok":
            return ""
        text = (f"Context {tokens:,} of {window:,} tokens ({pct:.1f} %). Tell the owner in one line (a work session: "
                f"tell its watchdog) the context size and the open tasks. Finish the active tasks. "
                f"Then run the skill {SKILL}: write the hand-off file, start the successor.")
        at = _limit(env)
        step = int(at + STEP_PCT * ((pct - at) // STEP_PCT))
        warned = cache / f"{session}.warned"
        try:
            if int(warned.read_text().strip()) >= step:
                return ""
        except (OSError, ValueError):
            pass
        cache.mkdir(parents=True, exist_ok=True)
        warned.write_text(f"{step}\n")
        return json.dumps({"decision": "block", "reason": text})
    except Exception:  # a broken hook must never stop a session
        return ""


def record(stdin_text, cache):
    """Statusline: write <cache>/<session_id>.json with the window size. Never raises, never prints."""
    try:
        d = json.loads(stdin_text)
        session = d.get("session_id")
        window = int((d.get("context_window") or {}).get("context_window_size") or 0)
        if not _safe_id(session) or window <= 0:
            return
        model = (d.get("model") or {}).get("id") if isinstance(d.get("model"), dict) else d.get("model")
        cache = Path(cache)
        cache.mkdir(parents=True, exist_ok=True)
        tmp = cache / f".{session}.json.tmp"
        tmp.write_text(json.dumps({"window": window, "model": model,
                                   "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}))
        tmp.replace(cache / f"{session}.json")
    except Exception:
        return


def statusline(stdin_text, env, cache):
    """The minimal statusline: what a watchdog needs. Records the window, returns
    "<model> #<short id> ctx <pct>%" plus HAND OFF from the limit. Never raises."""
    try:
        d = json.loads(stdin_text)
        if not isinstance(d, dict):
            return ""
        record(stdin_text, cache)
        m = d.get("model")
        model = (m.get("display_name") or m.get("id") or "") if isinstance(m, dict) else str(m or "")
        session = str(d.get("session_id") or "")[:8]
        used = (d.get("context_window") or {}).get("used_percentage")
        if used is None:
            return f"{model} #{session} ctx -"
        pct = float(used)
        mark = " HAND OFF" if pct >= _limit(env) else ""
        return f"{model} #{session} ctx {pct:.0f}%{mark}"
    except Exception:
        return ""


def _script_name(command):
    """The file name of the last word of a statusline command: sh "/a/claude/statusline.sh" -> statusline.sh."""
    try:
        words = shlex.split(command or "")
    except ValueError:
        return ""
    return Path(words[-1]).name if words else ""


def install_statusline(settings, command, today=None):
    """Set statusLine in a user settings.json to the minimal statusline. Returns "added", "present",
    "updated" (the same script file name, another clone path) or "foreign" (the owner's own: left alone).
    Backs up the old file. A file that is not valid JSON is left alone (ValueError)."""
    settings = Path(settings)
    text = settings.read_text() if settings.exists() else ""
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError(f"{settings}: not a JSON object")
    old = (data.get("statusLine") or {}).get("command") if isinstance(data.get("statusLine"), dict) else None
    if old == command:
        return "present"
    if old and _script_name(old) != _script_name(command):
        return "foreign"
    result = "updated" if old else "added"
    if text:
        today = today or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        settings.with_name(f"{settings.name}.bak-{today}").write_text(text)
    data["statusLine"] = {"type": "command", "command": command}
    settings.parent.mkdir(parents=True, exist_ok=True)
    tmp = settings.with_name(f".{settings.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")  # keep "—" as it is
    tmp.replace(settings)
    return result


def mark_done(session, file, cache):
    if not _safe_id(session):
        raise ValueError(f"bad session id: {session!r}")
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{session}.handoff").write_text(json.dumps({
        "file": str(file), "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}) + "\n")


def _git_root(start):
    p = Path(start).resolve()
    for d in (p, *p.parents):
        if (d / ".git").exists():
            return d
    return None


def _main_clone(start):
    """The main clone of the repo at start (git common dir -> its parent), or the plain git root, or None."""
    try:
        r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=str(start),
                           text=True, capture_output=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            common = Path(r.stdout.strip())
            if common.name == ".git":
                return common.parent
    except (OSError, subprocess.SubprocessError):
        pass
    return _git_root(start)


def handoff_path(cwd, title, today=None):
    """<main clone>/.claude/docs/handoffs/<slug>-handoff-<date>.md (created); the old <main clone>/docs/local/ only
    when the main clone has no .claude/docs/ but has docs/local/; else <cwd>. -2, -3 ... if it exists."""
    today = today or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "session"
    root = _main_clone(cwd)
    if root is None:
        folder = Path(cwd)
    elif not (root / ".claude" / "docs").is_dir() and (root / "docs" / "local").is_dir():
        folder = root / "docs" / "local"
    else:
        folder = root / ".claude" / "docs" / "handoffs"
        folder.mkdir(parents=True, exist_ok=True)
    p, n = folder / f"{slug}-handoff-{today}.md", 2
    while p.exists():
        p, n = folder / f"{slug}-handoff-{today}-{n}.md", n + 1
    return p


# the skill is linked per work project (.claude/skills/), so the hook finds it through the project dir
HOOK_COMMAND = 'python3 "$CLAUDE_PROJECT_DIR/.claude/skills/handoff-session-context/scripts/context.py" hook'


def install_hook(settings, today=None, command=HOOK_COMMAND):
    """Add the Stop hook to a settings.json once. Returns "added" or "present". Backs up the old file.
    A file that is not valid JSON is left alone (ValueError)."""
    settings = Path(settings)
    text = settings.read_text() if settings.exists() else ""
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError(f"{settings}: not a JSON object")
    stop = data.setdefault("hooks", {}).setdefault("Stop", [])
    if any(h.get("command") == command for g in stop for h in g.get("hooks", [])):
        return "present"
    if text:
        today = today or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        settings.with_name(f"{settings.name}.bak-{today}").write_text(text)
    stop.append({"matcher": "*", "hooks": [{"type": "command", "command": command, "timeout": 10}]})
    settings.parent.mkdir(parents=True, exist_ok=True)
    tmp = settings.with_name(f".{settings.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")  # keep "—" as it is
    tmp.replace(settings)
    return "added"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("size")
    s.add_argument("--session")
    s.add_argument("--transcript")
    s.add_argument("--cwd", default=os.getcwd())
    s.add_argument("--json", action="store_true")
    sub.add_parser("hook")
    sub.add_parser("record")
    m = sub.add_parser("mark-done")
    m.add_argument("--session", required=True)
    m.add_argument("--file", required=True)
    h = sub.add_parser("handoff-path")
    h.add_argument("--cwd", default=os.getcwd())
    h.add_argument("--title", required=True)
    i = sub.add_parser("install-hook")
    i.add_argument("--settings", required=True, help="for example <project>/.claude/settings.local.json")
    i.add_argument("--command", default=HOOK_COMMAND)
    sub.add_parser("statusline")
    t = sub.add_parser("install-statusline")
    t.add_argument("--settings", required=True, help="the user settings, ~/.claude/settings.json")
    t.add_argument("--command", required=True, help='sh "<clone>/claude/statusline.sh"')
    a = ap.parse_args(argv)

    if a.cmd == "statusline":
        print(statusline(sys.stdin.read(), os.environ, cache_dir()))
        return 0
    if a.cmd == "install-statusline":
        print(install_statusline(a.settings, a.command))
        return 0

    if a.cmd == "install-hook":
        print(f"{install_hook(a.settings, command=a.command)} Stop hook in {a.settings}")
        return 0
    if a.cmd == "hook":
        out = hook(sys.stdin.read(), os.environ, cache_dir())
        if out:
            print(out)
        return 0
    if a.cmd == "record":
        record(sys.stdin.read(), cache_dir())
        return 0
    if a.cmd == "mark-done":
        mark_done(a.session, a.file, cache_dir())
        print(f"marked {a.session}: hook silent from now on")
        return 0
    if a.cmd == "handoff-path":
        print(handoff_path(a.cwd, a.title))
        return 0
    if not (a.session or a.transcript):
        ap.error("size needs --session or --transcript")
    r = measure(a.session, a.transcript, a.cwd)
    if r is None:
        print(f"context.py: no transcript for session {a.session or a.transcript}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(r))
    else:
        print(f"tokens={r['tokens']} window={r['window']} pct={r['pct']} level={r['level']} "
              f"model={r['model']} source={r['source']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
