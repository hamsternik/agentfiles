#!/usr/bin/env -S PATH=${PATH}:/opt/homebrew/bin:/usr/local/bin:${HOME}/.local/bin uv run --script
# /// script
# requires-python = "==3.15.*"
# dependencies = []
# ///
"""watchdog.py — the session logic of a project watchdog (skill watchdog; was in handoff-session-context, CLI v2).

Reads the transcripts (~/.claude/projects/<slug>/), the live sessions (~/.claude/sessions/<pid>.json) and the context
size (context.py). It decides; it knows no front-end. `--frontend rex` hands the decision to a launcher
(launchers/), which starts, types and renames; the default front-end, terminal, only prints.
Run `watchdog.py help` for the subcommands. Standard library only; writes the READY marker files, the
init files and (guard --install) one settings file.

Names: fixed title T; a session's name is `T #<first 8 hex of its id>` (old sessions: plain T).
Env: HANDOFF_PROJECTS_DIR, HANDOFF_SESSIONS_DIR, HANDOFF_CACHE_DIR (tests), plus the context.py variables.
"""
import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

_HERE = Path(__file__).resolve().parent  # the real folder in the clone (the skill link resolves to it)
sys.path.insert(0, str(_HERE))
sys.path.insert(1, str(_HERE.parent.parent / "handoff-session-context" / "scripts"))  # context.py stays there
import context  # noqa: E402
import archive  # noqa: E402
import board  # noqa: E402
import guard  # noqa: E402
import ship  # noqa: E402
import stophook  # noqa: E402
import project  # noqa: E402

LIVE_SECONDS = 120
SKILL_SCRIPTS = Path(os.path.abspath(__file__)).parent  # keeps the project link path when called through it

HELP = """watchdog.py — session logic of a project watchdog; the one entry point of the watchdog CLI

  status   [--title T] [--wait-name NAME --timeout S] [--check-files F ...]
           the sessions of T (or of every watchdog title): id, pid, name, status, last activity, context
  restore  --title T [--effort E] [FRONT-END]
           the latest session of T and its `claude --resume` line; refused while it still runs
  start    --model M [--machine NAME] [--title T] [--first-prompt TEXT] [--effort E]
           [--owner-said-fable] [FRONT-END]
           a new watchdog: T = "watchdog (<project>:<master|slave>)", always with the machine; --machine (master or
           slave) wins over the hostname rule (a hostname with "agent" or "masterslave" is the slave); the session name is "T #<short id>"; first prompt: run
           the project part; refused while T runs. Old titles "<project> (watchdog[-<machine>])" still count.
           a work session (a title without "watchdog"): only your prompt; with none it starts empty (not desktop)
           No --prompt-file: give --first-prompt "Read <file> first.". A prompt that names a hand-off file is refused
           (exit 2): a successor starts with `handoff` (D160)
  handoff  --title T --handoff-file F [--session ID] [--prompt-file F] [--effort E] [--owner-said-fable] [FRONT-END]
           the successor of a live session (same model) and the old session's pid. With --session the old session is
           found by its id, whatever its title; without it, by T. An old watchdog title as T gives the successor the
           new title "watchdog (<project>:<master|slave>)". Records old id -> successor id (not with --dry-run/--json)
           --prompt-file F is the kickoff: the prompt says "The kickoff F is the task; <hand-off file> is the state" and
           copies the open steps of F verbatim (numbered lines under "Steps:"; a step runs to the next step or heading;
           a number used twice, two steps lists, or a hand-off step the kickoff lacks: exit 2); the "## Kickoff steps"
           section of the hand-off file marks a step "done" or "dropped: <reason>" (named in the prompt); an unnamed
           step is open.
           "dropped" with no reason: exit 2. F or the hand-off file cannot be read: exit 1 (D157)
  ready    --session ID
           mark a successor ready (only then may the old session be archived)
  archive  --session ID [--caller ID] [--verify] [--keep-worktree] [FRONT-END] [--yes]   (`retire` is its alias)
           archive a session that is done. A WORK session: refused when its worktree is dirty or holds ignored files,
           its branch is not merged into origin/main (a squash merge counts: same tree as a commit of origin/main,
           or `git cherry` shows no patch left), or another live session shares the worktree (no --force).
           In the main checkout, changes and unpushed commits of only the decision queue file (dqueue) do not refuse.
           In the main checkout on main, --yes (with a front-end that acts) commits and pushes the session's own work and
           the queue file before the /exit (rules.md rule 10): the files its edit tools changed and its own commits. The
           dry run lists them. A file or commit that is not known as its work (also a change by a shell command, a
           file that another session changed too, or a file that held other changes before or after its edits), a
           merge in progress, a failed hook or push, new commits on origin/main, or a pull request project refuses.
           Never force, never --no-verify;
           --keep-worktree: only end the session (no git check, the worktree and branch stay, the board says done);
           --remove-worktree: the owner's explicit clean-up step (rules.md rule 12): run it only on his "clean up" for
           that worktree. The session is archived as above, then the worktree folder is MOVED to
           ~/.Trash/<project>-worktrees-<YYYYMMDD>/<name> (never rm), `git worktree prune`, `git branch -d` when merged
           (a squash merge counts). The dry run lists the path, the branch and its merge state, tracked changes, the
           untracked and ignored leftovers (they go to the Trash too) and every process that uses the folder (lsof,
           any program; the archived tab's own shell is the one allowed user). Refused, nothing changed: tracked
           changes, an unmerged branch, another process in the folder. With --keep-worktree: usage error (64);
           --yes types /exit, waits for the pid, renames the window archived-<label>, removes the clean merged
           worktree and branch, notes the session done on the board. A WATCHDOG session (its successor is ready):
           the hand-off. Archived: a session of any title by its recorded successor (--caller); with no record, a
           watchdog title whose successor has the same title (or its new form). The successor must be ready.
           --verify: is it archived?
           with --frontend rex: a dry run; --yes types /rename (watchdog only) and /exit, then renames the window.
           It types only when the session is idle and its input box is empty (grey text that Claude Code writes
           itself, a placeholder or a prompt suggestion, is not text; typed text is), and presses Enter only when the box
           holds exactly the command; else it stops (exit 11). Run it again after a partial archive.
           It types only into a pane that runs the session: a sessions file with a parkedJobId (the conversation
           moved to a background job) or a pane that now runs another session id: nothing typed (exit 12).
           A background session (`claude --bg`): no /rename (claude cannot rename it); its own Rex window (the label
           of restore, no other live session in it) is renamed archived-<label>, then `claude stop <short id>`.
  init     [--local]
           the project part from the template (never overwrites); --local: git-exclude it.
           The decision queue is not a watchdog file: the dqueue CLI (skill dqueue, `dqueue init`)
  public   public, private or unknown (gh repo view)
  whatsup  [--ssh HOST] [--queue-ssh HOST]
           one screen: the watchdog sessions of the project, the git state (commits not pushed, changed files), the
           Inbox outbox, the board; the skill adds the Inbox items (ArtifactData)
  board    [--ssh HOST] [--queue-ssh HOST] [--json]
           ONE table of the work sessions: machine, session, state (working / needs you / done / blocked), open D-ids
           (dqueue rows whose owner is the session id), last result. State file: <main repo>/.claude/watchdog/board.json
           (git-excluded). --ssh: also the board file of the other machine (read-only); --queue-ssh: the queue copy there
  note     --session ID --state working|needs-you|done|blocked [--title T] [--result LINE] [--question Q]
           set the state of a work session on the board (`start` registers it as working). needs-you + --question is
           the signal of a session whose queue is on the other machine
  guard    [--install --settings F]
           the PreToolUse hook (its JSON on stdin): in a session with "(watchdog" in its name, Edit, Write and
           NotebookEdit pass only on the project memory, the project part, *handoff* files and
           *-prompt-*.md; exit 2 = refused. A sub-agent and every other session pass, also after an error.
           --install: add the hook to the settings file F once (backup first); an older guard command is replaced;
           it adds the Stop hook of dqueue record too and replaces the older command stop-hook
  dqueue record  the Stop hook (its JSON on stdin): in a session with a watchdog title, a turn that ends with a decision
           question and made no `dqueue add|decide|default` call and no SendMessage is blocked once (rule 3);
           a second stop of the turn (stop_hook_active) and every error pass
  help     this text

FRONT-END: --frontend terminal|rex|desktop [--rex S] [--dry-run].
  --dry-run (or --json) only prints, on every front-end. terminal (the default) runs the claude line in this
  terminal (restore, start, handoff). It refuses inside a Claude Code session ($CLAUDECODE): use rex or desktop there. archive only prints.
  desktop prints the start_session arguments (title, cwd, model, prompt) as JSON; it cannot restore or type.
  rex starts the window (restore, new, handoff) or types into the pane (archive) through Rex, from a Rex pane or a
  plain terminal. The Rex session is the project's one (made when missing), addressed by its stored session id; its
  label is the folder name of the main repo (in a git worktree not the worktree folder name) and is set back when
  something renamed it. --rex S (label or id) overrides it. claude runs below a small `sh` wrapper, so after /exit
  the window holds the user's login shell (from the user record, not $SHELL) in the project folder. The first
  prompt ends with "Keep the Rex session label <name>": the Rex start hook would rename the session otherwise. The window label is `watchdog (<project>:<machine>) #<short id>` (an old title: `<role> #<short id>`): no --label option.
Common options: --project-dir DIR (default: $CLAUDE_PROJECT_DIR, else the project above the cwd), --json.
Exit codes: 0 ok, 1 no session, 2 refused, 3 duplicates, 4 Fable without the owner's word, 5 timeout, 6 not yet,
  7 rename not seen, 8 the old process did not exit, 9 no pane has the pid,
  10 the background-work menu and the successor may be its child (nothing chosen), 11 the session is busy or its
  input box is not empty, 12 the pane does not run the session, 13 `claude stop` failed, 64 usage; a failed rex call: its code.
Env: WATCHDOG_TRASH (the Trash folder for --remove-worktree, ~/.Trash), WATCHDOG_WAIT (s, 60: name wait), WATCHDOG_VERIFY (tries, 10: rename check), WATCHDOG_EXIT_WAIT (s, 30).
"""

SUFFIX = re.compile(r" #[0-9a-f]{8}$")
STARTS = ("restore", "start", "handoff")  # the commands that start a session


# ---- names ---------------------------------------------------------------------------------------------------------

def matches(name, title):
    """True when a session name belongs to the fixed title: `T` or `T #<8 hex>`."""
    return isinstance(name, str) and (name == title or (name.startswith(title + " #") and bool(SUFFIX.search(name))
                                                        and len(name) == len(title) + 10))


def base_title(name):
    return SUFFIX.sub("", name or "")


def name_for(title, session):
    return f"{title} #{session[:8]}"


def label_for(label, session):
    return f"{label}-{session[:8]}"


ROLE = re.compile(r"\(([^()]*)\)")


def window_label_for(title, session):
    """The window label of a watchdog. New title `watchdog (<project>:<machine>)`: the full title + ` #<short id>`.
    Old title: `<role> #<short id>`; the role is the text in the last ( ... ) of the title (the project name is left
    out: the front-end's session already has it), else the whole base title."""
    base = base_title(title).strip()
    if context.WATCHDOG_NEW.fullmatch(base):
        return f"{base} #{session[:8]}"
    roles = [r.strip() for r in ROLE.findall(base) if r.strip()]
    return f"{roles[-1] if roles else base} #{session[:8]}"


def old_window_label(label, title, session):
    """True when a window label belongs to this session: the label of window_label_for, or the old style
    `<label>-<short id>` (before 2026-11-26), or a new-title label (`watchdog (<project>:<machine>) #<short id>`)
    with the same short id, when the session title is old-format. An `archived-...` label never matches."""
    label = label or ""
    if label.startswith("archived-"):
        return False
    short = session[:8]
    new_title = bool(context.WATCHDOG_NEW.fullmatch(base_title(title).strip()))
    new_style = (not new_title) and label.endswith(f" #{short}") and bool(context.WATCHDOG_NEW.fullmatch(label))
    machine = context.watchdog_machine(base_title(title).strip())  # the label before 2026-12-11: watchdog-<machine> #id
    previous = bool(machine) and label == f"watchdog-{machine} #{short}"
    return label == window_label_for(title, session) or label.endswith(f"-{short}") or new_style or previous


# ---- places --------------------------------------------------------------------------------------------------------

def default_project_dir(env=os.environ, cwd=None, projects=None):
    """$CLAUDE_PROJECT_DIR; else the nearest folder above the logical $PWD (keeps the skill link path), then above
    the real cwd, that has a transcripts folder; else the cwd."""
    if env.get("CLAUDE_PROJECT_DIR"):
        return env["CLAUDE_PROJECT_DIR"]
    cwd = cwd or os.getcwd()
    projects = Path(projects or context.projects_dir(env))
    for start in (env.get("PWD"), cwd):
        if not start:
            continue
        p = Path(start)
        for d in (d for d in (p, *p.parents) if d != d.parent):  # never the root folder
            if (projects / context.project_slug(d)).is_dir():
                return str(d)
    return cwd


def sessions_dir():
    return Path(os.environ.get("HANDOFF_SESSIONS_DIR") or Path.home() / ".claude" / "sessions")


def descends(pid, ancestor):
    """True when pid is a child (or a later descendant) of ancestor, by the parent pids of `ps`."""
    seen = set()
    while pid and pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            ppid = int(subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], text=True,
                                      capture_output=True).stdout.strip() or 0)
        except (OSError, ValueError):
            return False
        if ppid == ancestor:
            return True
        pid = ppid
    return False


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def live_entries(folder=None):
    """The entries of ~/.claude/sessions/<pid>.json whose pid is alive."""
    out = []
    for f in sorted(Path(folder or sessions_dir()).glob("*.json")):
        try:
            d = json.loads(f.read_text())
            pid = int(d.get("pid"))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if _alive(pid):
            d["pid"] = pid
            out.append(d)
    return out


def live_pid(session, folder=None):
    for d in live_entries(folder):
        if d.get("sessionId") == session:
            return d["pid"]
    return None


def live_by_session(folder=None):
    return {d.get("sessionId"): d for d in live_entries(folder)}


def live_by_pid(pid, folder=None):
    """The live sessions entry of this pid, read now, or None."""
    for d in live_entries(folder):
        if d["pid"] == pid:
            return d
    return None


def is_background(entry):
    """True for a `claude --bg` session: kind "bg" in its sessions file ("background" in `claude agents --json`)."""
    return entry.get("kind") in ("bg", "background") or bool(entry.get("jobId"))


# ---- transcripts ---------------------------------------------------------------------------------------------------

def summarize(path):
    """Last own title, last time, first uuid, last model and permission mode of one transcript."""
    s = {"session": path.stem, "transcript": str(path), "title": None, "last": "", "first_uuid": None,
         "model": None, "permission_mode": None}
    with open(path, errors="ignore") as fh:
        for raw in fh:
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            t = d.get("type")
            if t == "custom-title" and d.get("sessionId") == path.stem:
                s["title"] = d.get("customTitle")
            elif t == "permission-mode" and d.get("permissionMode"):
                s["permission_mode"] = d["permissionMode"]
            ts = d.get("timestamp")
            if isinstance(ts, str) and ts > s["last"]:
                s["last"] = ts
            if s["first_uuid"] is None and d.get("uuid"):
                s["first_uuid"] = d["uuid"]
            m = d.get("message")
            if isinstance(m, dict) and m.get("model") and m["model"] != "<synthetic>":
                s["model"] = m["model"]
    return s


def _summaries(project_dir, needle, keep, projects=None):
    folder = Path(projects or context.projects_dir()) / context.project_slug(project_dir)
    out = []
    for p in sorted(folder.glob("*.jsonl")):
        with open(p, errors="ignore") as fh:
            if needle not in fh.read():  # cheap filter before the JSON pass
                continue
        s = summarize(p)
        if keep(s["title"]):
            out.append(s)
    return sorted(out, key=lambda s: s["last"], reverse=True)


def _add_size(s):
    tokens, model = context.read_context(s["transcript"])
    window, _ = context.window_for(s["session"], model or s["model"], os.environ, context.cache_dir())
    lvl, pct = context.level(tokens, window, os.environ)
    s.update(tokens=tokens, window=window, pct=round(pct, 1), level=lvl)
    return s


def find_latest(title, project_dir, projects=None):
    """(best summary with size fields, [older forks]) or (None, [])."""
    matches_ = _summaries(project_dir, json.dumps(title)[1:-1], lambda t: matches(t, title), projects)
    if not matches_:
        return None, []
    best = matches_[0]
    forks = [s for s in matches_[1:] if best["first_uuid"] and s["first_uuid"] == best["first_uuid"]]
    return _add_size(best), forks


def status_rows(title, project_dir, projects=None):
    """One row per session of the title (or of every title with "watchdog" that is not deprecated), newest first."""
    if title:
        rows = _summaries(project_dir, json.dumps(title)[1:-1], lambda t: matches(t, title), projects)
    else:
        rows = _summaries(project_dir, "watchdog", lambda t: bool(t) and "watchdog" in t
                          and not t.startswith(("deprecated", "moved to")), projects)
    live = live_by_session()
    for r in rows:
        e = live.get(r["session"], {})
        r.update(short=r["session"][:8], pid=e.get("pid"), status=e.get("status"), name=e.get("name") or r["title"],
                 base=base_title(r["title"]))
        _add_size(r)
    return rows


def wait_name(name, timeout=60, poll=1.0):
    """True when a live session has this name before the timeout."""
    end = time.monotonic() + timeout
    while True:
        if any(d.get("name") == name for d in live_entries()):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(poll)


ID_RE = re.compile(r"(?:local_)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|#[0-9a-f]{8}\b")


def stale_ids(files, rows):
    """{file: [ids]}: session ids or `#short` suffixes in the files that are not a live session of the rows."""
    live_ids = {r["session"] for r in rows if r.get("pid")}
    live_short = {"#" + i[:8] for i in live_ids}
    out = {}
    for f in files:
        try:
            text = Path(f).read_text(errors="ignore")
        except OSError:
            continue
        found = []
        for m in ID_RE.findall(text):
            if m in live_ids or m in live_short or m in found:
                continue
            found.append(m)
        if found:
            out[str(f)] = found
    return out


# ---- command lines -------------------------------------------------------------------------------------------------

def resume_argv(s, effort=None):
    name = s.get("title")
    argv = ["claude", "--resume", s["session"], "-n", name]
    if s.get("model"):
        argv += ["--model", s["model"]]
    if effort:
        argv += ["--effort", effort]
    if s.get("permission_mode"):
        argv += ["--permission-mode", s["permission_mode"]]
    return argv + ["--remote-control", name, RESTORE_PROMPT]


def _parse(ts):
    return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def recently_active(last, now=None):
    now = _parse(now) if now else datetime.datetime.now(datetime.timezone.utc)
    return bool(last) and (now - _parse(last)).total_seconds() < LIVE_SECONDS


RESTORE_PROMPT = ("You were restored with `watchdog.py restore` after an exit or a crash. Your scheduled tasks are "
                  "gone: set your wake-ups, crons and background processes again, then continue your work.")


def _tail(session):
    return (f" Run `python3 {SKILL_SCRIPTS / 'watchdog.py'} ready --session {session}` first; "
            f"then set your wake-ups and crons again.")


def is_watchdog(title):
    """True for a watchdog title (the one strict matcher of context.py); retire takes only these."""
    return context.is_watchdog_title(title)


def new_plan(title, model, first_prompt="", effort=None, session=None, successor=False):
    session = session or str(uuid.uuid4())
    name = name_for(title, session)
    argv = ["claude", "--session-id", session, "--model", model, "-n", name, "--remote-control", name]
    if effort:
        argv += ["--effort", effort]
    # `ready` is for a session that may retire another one: a watchdog, or the successor of a hand-off
    tail = _tail(session) if successor or is_watchdog(title) else ""
    prompt = (first_prompt.strip() + tail).strip()
    return {"session": session, "short": session[:8], "name": name, "argv": argv + ([prompt] if prompt else []),
            "window_label": window_label_for(title, session), "has_prompt": bool(prompt)}


def _fable_refused(model, said):
    return "fable" in (model or "").lower() and not said


def live_of_title(title):
    return [d for d in live_entries() if matches(d.get("name"), title)]


# ---- subcommands ---------------------------------------------------------------------------------------------------

def _out(a, data, text):
    a.decision = data
    if getattr(a, "frontend", "terminal") != "terminal" and not (a.json or getattr(a, "dry_run", False)):
        return  # the launcher steps print their own lines
    print(json.dumps(data) if a.json else text)


def _err(msg, code):
    print(f"watchdog.py: {msg}", file=sys.stderr)
    return code


def cmd_status(a):
    if a.wait_name:  # a new session may have no transcript yet: the live entry is the answer
        if not wait_name(a.wait_name, a.timeout):
            return _err(f"no live session named {a.wait_name!r} after {a.timeout:g} s", 5)
        e = next(d for d in live_entries() if d.get("name") == a.wait_name)
        _out(a, e, f"{e.get('name')}  {e.get('sessionId')}  pid {e['pid']}")
        return 0
    rows = status_rows(a.title, a.project_dir)
    if not rows:
        return _err(f"no session of {a.title or 'any watchdog title'!r} in {a.project_dir}: run it from the project "
                    f"folder or give --project-dir <project folder>", 1)
    stale = stale_ids(a.check_files, rows) if a.check_files else {}
    groups = {}
    for r in rows:
        if r["pid"]:
            groups.setdefault(r["base"], []).append(r["session"])
    dups = {t: ids for t, ids in groups.items() if len(ids) > 1}
    lines = []
    for r in rows:
        live = f"pid {r['pid']} {r['status'] or ''}".strip() if r["pid"] else "not running"
        lines.append(f"{r['name']}  {r['session']}  {live}  last {r['last']}  context {r['tokens']:,} "
                     f"({r['pct']} %, {r['level']})  {r['model']}")
    for t, ids in dups.items():
        lines.append(f"WARNING: {len(ids)} live sessions of {t!r}: {', '.join(ids)}")
    for f, ids in stale.items():
        lines.append(f"stale in {f}: {', '.join(ids)}")
    _out(a, {"rows": rows, "duplicates": dups, "stale": stale}, "\n".join(lines))
    return 3 if dups else 0


def cmd_restore(a):
    best, forks = find_latest(a.title, a.project_dir)
    if best is None:
        return _err(f"no session with the title {a.title!r} in {a.project_dir}: run it from the project folder or "
                    f"give --project-dir <project folder>", 1)
    pid = live_pid(best["session"])
    if pid:
        return _err(f"session {best['session']} is still running (pid {pid}): exit it first", 2)
    if recently_active(best["last"]):
        return _err(f"session {best['session']} was active less than {LIVE_SECONDS} s ago: check that it stopped", 2)
    argv = resume_argv(best, a.effort)
    warn = (f"WARNING: context {best['pct']} % ({best['level']}): do not resume; hand off with the skill "
            f"handoff-session-context from a new session") if best["level"] != "ok" else ""
    text = [f"session {best['session']}  last {best['last']}  context {best['tokens']:,} ({best['pct']} %, "
            f"{best['level']})  model {best['model']}  mode {best['permission_mode']}"]
    if forks:
        text.append("older forks: " + ", ".join(f["session"] for f in forks))
    if warn:
        text.append(warn)
        if getattr(a, "frontend", "terminal") != "terminal":
            print(warn, file=sys.stderr)
    text.append(" ".join(shlex.quote(x) for x in argv))
    _out(a, {**best, "older_forks": [f["session"] for f in forks], "argv": argv, "warning": warn,
             "project_dir": a.project_dir, "window_label": window_label_for(best["title"], best["session"]),
             "has_prompt": True},
         "\n".join(text))
    return 0


# Appended to the prompt of every work session that `start` gives a prompt (owner 2026-12-15): the commit is part of the job;
# the owner talks to the work session in its own window; the watchdog is a silent board.
DONE_BLOCK = (
    "Talk to the owner in this window. When you need him (a decision, a device check), record it, then stop: "
    "`dqueue add --title \"<at most 8 words>\" --item \"<question>\" --default \"<default>\" --owner <your session id>`; "
    "when the queue is on the other machine, run `watchdog.py note --session <your session id> --state needs-you "
    "--question \"<question>\"` instead (script: ~/.claude/skills/watchdog/scripts/watchdog.py). After his answer run "
    "`watchdog.py note --session <your session id> --state working`. Send the watchdog one line only: at the end "
    "(done + result, with `note --state done --result \"<line>\"`) or when blocked (`note --state blocked`). "
    "Done = the job, its tests, `make test` and `make lint` (or the repo's own checks) green, and the commit of the work. "
    "Commit without asking. Push per the project's push policy (its CLAUDE.md); with none, only on the owner's word. "
    "`pipelinev2 merge` is local; its `--push` needs the same word. Never force-push. Never `--no-verify`. "
    "Ask the owner only for a domain or requirement gap, a database write, a site request, a delete or a budget number."
)


def _first_prompt(a, session=""):
    text = getattr(a, "first_prompt", "") or ""
    if text.strip() and not is_watchdog(a.title):
        text = f"{text.strip()}\n\nYour session id: {session}.\n\n{DONE_BLOCK}"
    return text


def start_title(a):
    """(title, error): --title, else "watchdog (<project>:<machine>)", always with the machine (owner 2026-12-11).
    The machine: --machine, else the hostname rule (project.machine; owner 2026-11-10). No prose is read."""
    if a.title:
        return a.title, None
    name = Path(a.project_dir).name
    if a.machine and a.machine not in ("master", "slave"):
        return None, f"--machine {a.machine}: use master or slave"
    try:
        machine = a.machine or project.machine()
    except project.ProjectError as e:
        return None, str(e)
    if not re.fullmatch(r"[a-z0-9-]+", machine) or not context.WATCHDOG_NEW.fullmatch(f"watchdog ({name}:{machine})"):
        return None, f"--machine {machine}: use master or slave, and a project folder name of letters, digits, . _ -"
    return f"watchdog ({name}:{machine})", None


def _is_git_root(folder):
    try:
        return project.git_root(folder).resolve() == Path(folder).resolve()
    except project.ProjectError:
        return False


# A hand-off file in a start prompt: HANDOFF.md, HANDOFF-<x>.md, handoff-<x>.md, .claude/docs/handoffs/<x>.md (D160)
HANDOFF_NAME = re.compile(r"(?i)(?:^|(?<=[\s/\"'`(<\[]))(?:handoffs/\S+|handoff(?:[-_.][^\s/]*)?)\.md")


def cmd_start(a):
    if a.prompt_file:  # a prompt file goes in by name; its text is not read (owner 2026-12-21, D160)
        return _err(f"start has no --prompt-file: give --first-prompt \"Read {a.prompt_file} first.\". For the "
                    f"successor of a session use `watchdog.py handoff --prompt-file <kickoff> --handoff-file <file>`", 64)
    if a.first_prompt and HANDOFF_NAME.search(a.first_prompt):  # a successor without its kickoff steps (D157)
        return _err(f"the prompt names a hand-off file ({HANDOFF_NAME.search(a.first_prompt).group(0)}): start the "
                    f"successor with `watchdog.py handoff --title T --handoff-file <file> --prompt-file <kickoff> "
                    f"--session <old id>`; it copies the open kickoff steps", 2)
    if not a.title and not _is_git_root(a.project_dir):  # the title comes from the folder: it must be the project
        return _err(f"{a.project_dir} is not the git root of a project: run start in the project folder, or give "
                    f"--project-dir <the repo root> (owner rule 2026-11-27)", 64)
    a.title, err = start_title(a)
    if err:
        return _err(err, 64)
    if not a.first_prompt and is_watchdog(a.title):
        part = project.part_path(a.project_dir)
        if part.exists():
            a.first_prompt = f"Run {part.relative_to(a.project_dir)}."
    live = live_of_title(a.title)
    if live:
        return _err(f"a session of {a.title!r} still runs: {live[0].get('name')} (pid {live[0]['pid']})", 2)
    if _fable_refused(a.model, a.owner_said_fable):
        return _err("Fable only on the owner's word: add --owner-said-fable when he said so", 4)
    if a.frontend == "desktop" and not (_first_prompt(a).strip() or is_watchdog(a.title)):
        return _err("--frontend desktop needs a prompt: give --first-prompt", 64)
    session = str(uuid.uuid4())
    plan = new_plan(a.title, a.model, _first_prompt(a, session), a.effort, session=session)
    plan["project_dir"] = a.project_dir
    # a work session goes on the board; no project folder (a stub run), no board to write to
    if not is_watchdog(a.title) and not (a.json or a.dry_run) and Path(a.project_dir).is_dir():
        try:
            board.update(a.project_dir, session, _now(), title=a.title, state="working")
        except (board.BoardError, OSError) as e:
            return _err(f"not started: the session cannot go on the board ({e}); fix or move the board file and start "
                        f"again", 1)
    _out(a, plan, " ".join(shlex.quote(x) for x in plan["argv"]))
    return 0


def _record(session):
    """The file of the successors that `handoff` started for a session: one session id per line."""
    return context.cache_dir() / f"{session}.successor"


def recorded_successors(session):
    try:
        return _record(session).read_text().split()
    except OSError:
        return []


def new_form(title, project_dir):
    """(title, error): an old watchdog title as "watchdog (<project>:<master|slave>)"; any other title unchanged."""
    if not is_watchdog(title) or context.WATCHDOG_NEW.fullmatch(title):
        return title, None
    machine = context.watchdog_machine(title)
    return start_title(argparse.Namespace(title=None, project_dir=project_dir,
                                          machine=machine if machine in ("master", "slave") else None))


STEP = re.compile(r"(\s*)(\d+[a-zA-Z]?)[.)]\s+\S")
FENCE = re.compile(r"\s*(```|~~~)")


def _steps_head(line):
    """True for the line that starts the list: "Steps:", "## Steps (in order)", "**Steps:**", "steps:", "## Fix steps"."""
    heading = line.lstrip().startswith("#")
    core = line.strip().strip("#* \t")
    return bool(re.search(r"(?i)\bsteps\b", core)) and len(core) <= 60 and (heading or core.endswith(":"))


HEADING = re.compile(r" {0,3}#{1,6}(\s|$)")  # a CommonMark ATX heading


def kickoff_steps(text):
    """[(id, verbatim text)]: the numbered steps of the steps list of a kickoff (D157). After the first step every
    line belongs to the last step (text, bullets, code, deeper numbered items), so no line is lost; only a heading
    outside a code fence ends the list. The indent of the first step is the step level (a tab is 4 spaces).
    ValueError: a second steps list (the hand-off state could not tell their steps apart)."""
    steps, state, level, fence = [], "before", None, False
    for line in text.splitlines():
        if FENCE.match(line):
            fence = not fence
            if state == "in" and steps:
                steps[-1][1] += "\n" + line.rstrip()
            continue
        if fence:
            if state == "in" and steps:
                steps[-1][1] += "\n" + line.rstrip()
            continue
        if state != "in":
            if _steps_head(line):
                if state == "after":
                    raise ValueError(f"a second steps list ({line.strip()!r})")
                state = "in"
            continue
        if HEADING.match(line):
            if steps and _steps_head(line):
                raise ValueError(f"a second steps list ({line.strip()!r})")
            state = "after" if steps else ("in" if _steps_head(line) else "before")
            continue
        m = STEP.match(line)
        indent = len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip())
        if m and (level is None or indent <= level):
            level = indent if level is None else level
            steps.append([m.group(2).lower(), line.rstrip()])
        elif steps:
            steps[-1][1] += "\n" + line.rstrip()
    return [(sid, body.rstrip()) for sid, body in steps]


def kickoff_state(text):
    """{id: (state, reason)} from the "## Kickoff steps" section of a hand-off file: "- 4: done", "- 4: dropped: why"."""
    state, inside = {}, False
    for line in text.splitlines():
        if line.startswith("#"):
            inside = re.fullmatch(r"#+\s*Kickoff steps\s*", line.strip(), re.I) is not None
            continue
        m = inside and re.match(r"\s*[-*]\s*(\d+[a-zA-Z]?)\s*:\s*(done|open|dropped)\b\s*:?\s*(.*)", line, re.I)
        if m:
            state[m.group(1).lower()] = (m.group(2).lower(), m.group(3).strip())
    return state


def kickoff_block(kickoff, handoff_file):
    """(text, error): the kickoff part of a successor prompt (D157). Never "for the rules"; a step that the prompt
    does not carry is named "dropped: <reason>"."""
    try:
        steps = kickoff_steps(Path(kickoff).read_text())
    except ValueError as e:
        return None, (f"kickoff {kickoff}: {e}; the hand-off state cannot name each step: keep one steps list", 2)
    except OSError as e:
        return None, (f"cannot read the kickoff {kickoff} ({e.strerror}): no successor; give the kickoff of the "
                      f"session as --prompt-file", 1)
    try:
        state = kickoff_state(Path(handoff_file).read_text())
    except OSError as e:  # no state would bring done steps back as open
        return None, (f"cannot read the hand-off file {handoff_file} ({e.strerror}): no successor; write it first", 1)
    text = f" The kickoff {kickoff} is the task; {handoff_file} is the state."
    ids = [sid for sid, _ in steps]
    unknown = sorted(set(state) - set(ids))
    if unknown:  # a step the parser did not find, or joined to another one: never lose it silently
        return None, (f"{handoff_file} names kickoff step {', '.join(unknown)}, but the kickoff {kickoff} has "
                      f"{'only ' + ', '.join(ids) if ids else 'no steps list'}: fix the hand-off file or the kickoff", 2)
    if not steps:
        return text + " The kickoff has no numbered steps under \"Steps:\": do all of it.", None
    twice = sorted({sid for sid in ids if ids.count(sid) > 1})
    if twice:
        return None, (f"kickoff {kickoff}: step number {', '.join(twice)} is used more than once; the hand-off state "
                      f"cannot name each step: number the steps once each", 2)
    open_, dropped = [], []
    for sid, body in steps:
        st, why = state.get(sid, ("open", ""))
        if st == "dropped" and not why:
            return None, (f"kickoff step {sid} is \"dropped\" with no reason in {handoff_file}: write "
                          f"\"- {sid}: dropped: <reason>\", or mark it open", 2)
        if st == "dropped":
            dropped.append(f"dropped: {sid} ({body.split(None, 1)[1].splitlines()[0][:60]}): {why}")
        elif st != "done":
            open_.append(body)
    text += (" Open kickoff steps (verbatim; do each one, or name it in your hand-off as dropped: <reason>):\n" +
             "\n".join(open_) + "\n") if open_ else " Open kickoff steps: none (all done or dropped)."
    done = [sid for sid, _ in steps if state.get(sid, ("open",))[0] == "done"]
    if done:
        text += " Done (by the hand-off file): " + ", ".join(done) + "."
    if dropped:
        text += " Dropped by an earlier session: " + "; ".join(dropped) + "."
    return text, None


def cmd_handoff(a):
    if a.session:  # the session that hands off (the skill passes its own id): its title does not matter
        live = [d for d in live_entries() if d.get("sessionId") == a.session]
    else:
        live = live_of_title(a.title)
    if not live:
        return _err(f"no live session of {a.title!r}" + (f" with the id {a.session}" if a.session else "") +
                    " to hand off", 1)
    if len(live) > 1:
        return _err(f"{len(live)} live sessions of {a.title!r}: give --session <the id that hands off>", 3)
    old = live[0]
    transcript = context.find_transcript(old.get("sessionId"), a.project_dir)
    model = summarize(Path(transcript))["model"] if transcript else None
    if not model:
        return _err(f"no model found in the transcript of {old.get('sessionId')}", 1)
    if _fable_refused(model, a.owner_said_fable):
        return _err("the old session runs on Fable: Fable only on the owner's word (--owner-said-fable)", 4)
    a.title, err = new_form(a.title, a.project_dir)
    if err:
        return _err(err, 64)
    kick = ""
    if a.prompt_file:
        kick, err = kickoff_block(a.prompt_file, a.handoff_file)
        if err:
            return _err(*err)
    session = str(uuid.uuid4())
    prompt = (f"Read {a.handoff_file} first" + (f", then {a.prompt_file}" if a.prompt_file else "") + "." + kick +
              f" You continue the work of session {old.get('sessionId')} ({old.get('name')}).")
    plan = new_plan(a.title, model, prompt, a.effort, session, successor=True)
    plan["argv"][-1] += (f" Then archive the old session: python3 {SKILL_SCRIPTS / 'watchdog.py'} archive --session "
                         f"{old.get('sessionId')} --caller {session} --frontend {a.frontend} (dry run first, then "
                         f"add --yes).")
    data = {"old": {"session": old.get("sessionId"), "pid": old["pid"], "name": old.get("name")}, "new": plan,
            "project_dir": a.project_dir}
    if not (a.dry_run or a.json):  # before the start: the successor may run `retire` at once
        record = _record(old.get("sessionId"))
        record.parent.mkdir(parents=True, exist_ok=True)
        with open(record, "a") as fh:
            fh.write(session + "\n")
    _out(a, data, f"old {old.get('name')} (pid {old['pid']})\n" + " ".join(shlex.quote(x) for x in plan["argv"]))
    return 0


def cmd_ready(a):
    session = a.session or os.environ.get("CLAUDE_SESSION_ID")
    if not session or not re.fullmatch(r"[A-Za-z0-9_-]+", session):
        return _err("ready needs --session <your session id>", 2)
    cache = context.cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{session}.ready").write_text(datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
    _out(a, {"session": session, "ready": True}, f"ready {session}")
    return 0


def is_retired(session):
    """True when the session no longer runs, or runs with a `deprecated ...` name."""
    target = {d.get("sessionId"): d for d in live_entries()}.get(session)
    return target is None or str(target.get("name") or "").startswith("deprecated")


def cmd_retire(a):
    entries = {d.get("sessionId"): d for d in live_entries()}
    target = entries.get(a.session)
    if a.verify:
        if is_retired(a.session):
            _out(a, {"session": a.session, "retired": True}, f"retired {a.session}")
            return 0
        return _err(f"session {a.session} still runs as {target.get('name')!r}", 6)
    if target is None:
        return _err(f"session {a.session} is not running", 2)
    if target.get("parkedJobId"):  # the sessions file is old: the pane of this pid runs another conversation now
        return _err(f"session {a.session} moved to the background job {target['parkedJobId']}: pid {target['pid']} "
                    f"runs another conversation now; nothing typed. Retire the session of that job (claude agents "
                    f"--json)", 12)
    name = target.get("name") or ""
    renamed = name.startswith("deprecated ")  # a partial retire: only /exit is left
    old_name = name[len("deprecated "):] if renamed else name
    title = base_title(old_name)
    if a.caller and a.caller == a.session:
        return _err("the caller cannot retire itself", 2)
    if name.startswith("moved to"):
        return _err(f"session {a.session} has the name {name!r}: not a watchdog title", 2)
    recorded = recorded_successors(a.session)
    succ = [d for sid, d in entries.items() if sid != a.session and sid in recorded]
    if succ:  # the record of the hand-off: any title, but only for its successor
        if a.caller:
            succ = [d for d in succ if d.get("sessionId") == a.caller]
            if not succ:
                return _err(f"the caller {a.caller} is not the recorded successor of {a.session}", 2)
        elif not is_watchdog(title):
            return _err(f"session {a.session} has the name {name!r}: give --caller <your session id>", 2)
    else:  # no record (before the record, by hand, Desktop): the successor has the same title, or its new form
        if not is_watchdog(title) or not matches(old_name, title):
            return _err(f"session {a.session} has the name {name!r}: not a watchdog title, and no successor of it "
                        f"is recorded", 2)
        titles = [t for t in (title, new_form(title, a.project_dir)[0]) if t]
        succ = [d for sid, d in entries.items()
                if sid != a.session and any(matches(d.get("name"), t) for t in titles)]
        if not succ:
            return _err(f"no live successor of {title!r}: start it first", 2)
    ready = [d for d in succ if (context.cache_dir() / f"{d.get('sessionId')}.ready").exists()]
    if not ready:
        return _err(f"the successor {succ[0].get('name')!r} is not ready: it must run `watchdog.py ready` first", 2)
    data = {"session": a.session, "pid": target["pid"], "name": name,
            "successor": ready[0].get("sessionId"), "successor_pid": ready[0].get("pid")}
    if is_background(target):  # no pane to type into, and claude cannot rename a bg session: stop it
        job = target.get("jobId") or a.session[:8]
        ids = [a.session] + [m.group(0)[2:] for m in [SUFFIX.search(old_name)] if m]
        data.update({"background": True, "job": job, "new_name": name, "type": [], "title": title,
                     "window_ids": sorted(set(i[:8] for i in ids))})
        _out(a, data, f"retire {name} (pid {target['pid']}): a background session: run `claude stop {job}`")
        return 0
    new_name = name if renamed else f"deprecated {name or a.session[:8]}"
    lines = ([] if renamed else [f"/rename {new_name}"]) + ["/exit"]
    data.update({"new_name": new_name, "type": lines})
    steps_text = ", then ".join(f"`{x}`, Enter" for x in lines)
    _out(a, data, f"retire {name} (pid {target['pid']}): type {steps_text}")
    return 0


def _claude_stop(job):
    """`claude stop <short id>` (the full uuid gives "No session matching"); its exit code."""
    print("+ claude stop " + job, file=sys.stderr)
    return subprocess.run(["claude", "stop", job]).returncode


def cmd_archive(a):
    """The plan to archive a finished WORK session: /exit, then the clean merged worktree and branch of it go."""
    live = {d.get("sessionId"): d for d in live_entries()}
    try:  # a short id works, as on the board
        a.session = board.resolve(live, a.session)
        a.caller = board.resolve(live, a.caller) if a.caller else a.caller
    except board.BoardError as e:
        return _err(str(e), 2)
    target = live.get(a.session)
    name = (target or {}).get("name") or ""
    hand_off = (a.verify or a.caller or target is None or is_watchdog(base_title(name))  # the strict matcher only
                or not name.strip() or name.lower().startswith(("deprecated ", "moved to"))
                or bool(recorded_successors(a.session)))
    if hand_off:  # a watchdog, or a session with a recorded successor: the hand-off steps (ready successor, /exit)
        if a.keep_worktree or a.remove_worktree:
            return _err("--keep-worktree and --remove-worktree are for a work session; a hand-off has no worktree", 2)
        return cmd_retire(a)
    state = None if a.keep_worktree else archive.git_state(target.get("cwd"))  # kept: no git check, no removal
    cleanup, shipping = None, None
    if a.remove_worktree:  # the owner's clean-up step (rules.md rule 12): the folder goes to the Trash
        found = archive.users(state["top"], archive.family(target["pid"])) if state and state["linked"] else []
        trash_root = os.environ.get("WATCHDOG_TRASH") or os.path.expanduser("~/.Trash")
        folder = (Path(trash_root) / f"{Path(state['main']).name}-worktrees-{_now().strftime('%Y%m%d')}") if state else None
        why = archive.remove_refusals(state, found, str(folder) if folder else None)  # before the /exit: nothing half done
        cleanup = {"worktree": state["top"], "branch": state["branch"], "merged_by": state["merged_by"],
                   "tracked": state["tracked"], "untracked": state["untracked"], "ignored": state["ignored"],
                   "users": found or []} if state else {}
    else:
        shipping, why = ship.plan(state, a.session)  # the work of the session and the queue file (rules.md rule 10)
    if state and state["linked"]:  # another live session in the same worktree would lose its folder
        for d in live_entries():
            cwd = Path(d.get("cwd") or "").resolve()
            if d.get("sessionId") != a.session and (cwd == Path(state["top"]) or Path(state["top"]) in cwd.parents):
                why.append(f"session {d.get('sessionId')} ({d.get('name')!r}) also runs in {state['top']}")
    if why:
        return _err(f"session {a.session} ({name!r}) is not archived: " + "; ".join(why) + " (ask the owner)", 2)
    if cleanup:
        trash = (os.environ.get("WATCHDOG_TRASH") or os.path.expanduser("~/.Trash"), Path(state["main"]).name,
                 _now().strftime("%Y%m%d"))
        gone = archive.plan(state, trash=trash, allowed=archive.family(target["pid"], descendants=False))
        cleanup["trash"] = str(archive._trash_target(gone))
    else:
        gone = archive.plan(state) if state else {"remove_worktree": None, "delete_branch": None, "main": None}
    data = {"session": a.session, "pid": target["pid"], "name": name, "new_name": name, "type": ["/exit"],
            "archive": {k: gone[k] for k in ("remove_worktree", "delete_branch")},
            "ship": ship.public(shipping), "_plan": gone, "_ship": shipping}
    steps_text = "; ".join([*ship.describe(shipping), "type `/exit`, Enter", "rename the window archived-<label>", *archive.describe(gone),
                            *(["the worktree stays (--keep-worktree)"] if a.keep_worktree else [])])
    if cleanup:
        data["cleanup"] = cleanup
        steps_text += "; " + "; ".join(
            f"{k}: {', '.join(map(str, cleanup[k]))}" for k in ("tracked", "untracked", "ignored") if cleanup[k])
    data_out = {k: v for k, v in data.items() if k not in ("_plan", "_ship")}
    _out(a, data_out, f"archive {name} (pid {target['pid']}): {steps_text}")
    a.decision = data
    return 0


def _archive_after(a, plan):
    """After a good /exit: remove the worktree and the branch, note the session done on the board."""
    code = archive.apply(plan, sys.stderr)
    try:
        board.update(_git_project(a), a.session, _now(), state="done")
    except (project.ProjectError, board.BoardError) as e:
        print(f"watchdog.py: the board was not updated: {e}", file=sys.stderr)
    return code


def _git_project(a):
    """The git root of --project-dir; else of the cwd; else of $CLAUDE_PROJECT_DIR (init, public, whatsup,
    start). The cwd comes before $CLAUDE_PROJECT_DIR: a session may run the CLI for another repo."""
    if a.project_dir:
        return project.git_root(a.project_dir)
    try:
        return project.git_root(os.getcwd())
    except project.ProjectError:
        if os.environ.get("CLAUDE_PROJECT_DIR"):
            return project.git_root(os.environ["CLAUDE_PROJECT_DIR"])
        raise


def cmd_init(a):
    for line in project.init(_git_project(a), local=a.local):
        print(line)
    return 0


def cmd_public(a):
    print(project.public(_git_project(a)))
    return 0


def _now():
    """Now in UTC; WATCHDOG_NOW (ISO) sets it for tests."""
    if os.environ.get("WATCHDOG_NOW"):
        return _parse(os.environ["WATCHDOG_NOW"])
    return datetime.datetime.now(datetime.timezone.utc)


def _af():
    """The af CLI for the Inbox: $WATCHDOG_AF, else ~/.claude/inbox/af (install_inbox), else af on PATH; or None."""
    if "WATCHDOG_AF" in os.environ:  # set (tests): only this one, never a fallback to the real Inbox
        c = os.environ["WATCHDOG_AF"]
        return c if c and os.access(c, os.X_OK) else None
    for c in (str(Path.home() / ".claude/inbox/af"), shutil.which("af")):
        if c and os.access(c, os.X_OK):
            return c
    return None


def _inbox(args):
    """Run `af inbox <args>`; the stdout, or None with a warning when there is no Inbox."""
    import subprocess
    af = _af()
    if not af:
        print("watchdog.py: no Inbox on this machine (no af)", file=sys.stderr)
        return None
    r = subprocess.run([af, "inbox", *args], text=True, capture_output=True)
    if r.returncode:
        print(f"watchdog.py: af inbox {args[0]} failed ({r.returncode}): {r.stderr.strip()}", file=sys.stderr)
        return None
    return r.stdout.strip()


def _git_out(proj, *args):
    import subprocess
    r = subprocess.run(["git", "-C", str(proj), *args], text=True, capture_output=True)
    return r.stdout.strip() if r.returncode == 0 else None


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def cmd_whatsup(a):
    """One screen: the watchdog sessions, the git state, the Inbox outbox (the open decisions: `dqueue list`)."""
    proj = _git_project(a)
    now = _now()
    print(f"== {proj.name}  ({now:%Y-%m-%d %H:%M} UTC)")
    rows = status_rows(None, str(proj))
    print("Sessions:" if rows else "Sessions: no watchdog session in this project")
    for r in rows:
        live = f"pid {r['pid']} {r['status'] or ''}".strip() if r["pid"] else "not running"
        print(f"  {r['name']}  {live}  last {r['last']}  context {r['pct']} % ({r['level']})")
    branch = _git_out(proj, "rev-parse", "--abbrev-ref", "HEAD") or "?"
    ahead = _git_out(proj, "rev-list", "--count", "@{u}..HEAD")
    dirty = [x for x in (_git_out(proj, "status", "--porcelain") or "").splitlines() if x]
    push = "no upstream" if ahead is None else f"{_plural(int(ahead), 'commit')} not pushed"
    print(f"Git: {branch}, {push}, {_plural(len(dirty), 'file')} changed")
    st = _inbox(["status"]) if _af() else None
    if st is None:
        print("Inbox: not set up on this machine")
    else:
        n = dict(x.split("=", 1) for x in st.splitlines() if "=" in x).get("outbox", "0")
        print(f"Inbox: {n} changes wait in the outbox" + (" (flush: skill triage-inbox)" if n != "0" else ""))
    print("Inbox items of the project: the skill reads them (triage-inbox, ArtifactData)")
    print(_board_text(a, proj))
    return 0


def _machine_label():
    try:
        return project.machine()
    except project.ProjectError:
        return "local"


def _board_text(a, proj, as_json=False):
    """The board: one table of the work sessions (board.py). Text, or the JSON of the rows and errors."""
    boards = [(_machine_label(), board.load(board.path(proj)), True)]
    errors = []
    if getattr(a, "ssh", None):
        data, err = board.remote_board(proj, a.ssh)
        if err:
            errors.append(f"{a.ssh}: board not read: {err}")
        else:
            boards.append((a.ssh, data, False))
    queue, err = board.queue_rows(proj, getattr(a, "queue_ssh", None))
    if err:
        errors.append(f"queue not read: {err}")
    rs = board.rows(boards, queue, live_by_session())
    return json.dumps({"rows": rs, "errors": errors}) if as_json else board.render(rs, errors)


def cmd_board(a):
    """ONE table: each work session, its state, its open D-ids, its last result (rules.md, rule 2)."""
    print(_board_text(a, _git_project(a), a.json))
    return 0


def cmd_note(a):
    """Set the state of a work session on the board: working, needs-you, done, blocked."""
    s = board.update(_git_project(a), a.session, _now(), title=a.title, state=a.state, result=a.result,
                     question=a.question)
    print(f"noted #{a.session[:8]}: {s['state']}")
    return 0


def _session_name(data):
    """The name of the session of a hook input: its live entry, else the own title in its transcript."""
    name = live_by_session().get(data.get("session_id"), {}).get("name")
    if name:
        return name
    transcript = data.get("transcript_path")
    return summarize(Path(transcript))["title"] if transcript and Path(transcript).is_file() else None


def cmd_guard(a):
    if a.install:
        if not a.settings:
            return _err("guard --install needs --settings <file>", 64)
        try:
            print(guard.install(a.settings))
        except (OSError, ValueError, AttributeError, TypeError) as e:
            return _err(f"{a.settings}: not changed: {e}", 1)
        return 0
    try:
        why = guard.refusal(json.loads(sys.stdin.read()), _session_name)
    except Exception as e:  # a hook fails open: an error here must never block a session
        return _err(f"guard: not checked: {e}", 0)
    if why:
        print(why, file=sys.stderr)
        return 2
    return 0


def cmd_stop_hook(a):
    try:
        out = stophook.block(json.loads(sys.stdin.read()), _session_name,
                             lambda d: board.is_work_session(d.get("cwd") or os.getcwd(), d.get("session_id")))
    except Exception as e:  # a hook fails open: an error here must never block a session
        return _err(f"dqueue record: not checked: {e}", 0)
    if out:
        print(out)
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # a usage error is exit 64 (2 is "refused")
        self.print_usage(sys.stderr)
        self.exit(64, f"{self.prog}: error: {message}\n")


def _frontend(p, retire=False):
    p.add_argument("--frontend", choices=("terminal", "rex", "desktop"), default="terminal")
    p.add_argument("--dry-run", action="store_true", help="print the decision and the claude line; act on no front-end")
    p.add_argument("--rex", help="the Rex session for the window, a label or id (default: the project's session)")
    if retire:
        p.add_argument("--yes", action="store_true", help="with a front-end that types: act, not a dry run")


def _env_num(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


def _launch(a):
    """Run the decision of a.cmd (a.decision) through the launcher of a.frontend."""
    import launchers
    from launchers import steps
    from launchers.rex import RexError
    launcher = launchers.get(a.frontend, session=a.rex)
    d = a.decision
    wait = _env_num("WATCHDOG_WAIT", 60)
    try:
        if a.cmd == "start":
            return steps.start(launcher, d, d["name"], wait_name, wait)
        if a.cmd == "restore" and a.frontend == "terminal":
            return steps.start(launcher, d, d["title"], wait_name, wait)
        if a.cmd == "restore":  # first archive the ended window of the same session (Rex keeps it open)
            return steps.start(launcher, d, d["title"], wait_name, wait,
                               match=lambda label: old_window_label(label, d["title"], d["session"]))
        if a.cmd == "handoff":
            plan = {**d["new"], "project_dir": d["project_dir"]}
            return steps.start(launcher, plan, plan["name"], wait_name, wait)
        if a.frontend == "rex" and a.yes:  # a dry run changes nothing
            launcher.restore_label(a.project_dir)
        if d.get("_ship") and a.yes:  # commit and push before the /exit: a refusal leaves the session as it is
            state = live_by_session().get(a.session, {}).get("status")
            if state not in steps.IDLE:
                return _err(f"session {a.session} is {state}: nothing committed or pushed; run archive again when it is "
                            f"idle", 11)
            for line in ship.describe(d["_ship"]):  # what the owner's word ships, also without a dry run first
                print(line, file=sys.stderr)
            why = ship.run(d["_ship"], base_title(d["name"]))
            if why:
                return _err(f"session {a.session} ({d['name']!r}) is not archived: {why} (ask the owner)", 2)
            print(f"committed and pushed to {d['_ship']['to']}", file=sys.stderr)
        if d.get("_plan"):  # a work session: no rename, then the git side
            code = steps.retire(launcher, d, a.yes, verified=lambda: True, alive=_alive, descends=descends,
                                status=lambda: live_by_session().get(a.session, {}).get("status"),
                                verify_tries=int(_env_num("WATCHDOG_VERIFY", 10)),
                                exit_wait=_env_num("WATCHDOG_EXIT_WAIT", 30), entry=live_by_pid)
            return _archive_after(a, d["_plan"]) if code == 0 and a.yes else code
        return steps.retire(launcher, d, a.yes, verified=lambda: is_retired(a.session), alive=_alive, descends=descends,
                            status=lambda: live_by_session().get(a.session, {}).get("status"),
                            verify_tries=int(_env_num("WATCHDOG_VERIFY", 10)),
                            exit_wait=_env_num("WATCHDOG_EXIT_WAIT", 30),
                            entry=live_by_pid, stop=_claude_stop,
                            sessions=lambda: {e["pid"]: e.get("sessionId") for e in live_entries()},
                            match=lambda label: any(old_window_label(label, d.get("title", ""), i)
                                                    for i in d.get("window_ids", [])))
    except RexError as e:
        return _err(str(e), e.code)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(HELP, end="")
        return 0
    if argv[0] == "new":
        return _err("`new` is now `start`: start --model M [--machine NAME] [--title T] ... (watchdog.py help)", 64)
    ap = _Parser(prog="watchdog.py", add_help=False)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, **kw):
        p = sub.add_parser(name, **kw)
        p.add_argument("--project-dir")
        p.add_argument("--json", action="store_true")
        return p

    p = add("status")
    p.add_argument("--title")
    p.add_argument("--wait-name")
    p.add_argument("--timeout", type=float, default=60)
    p.add_argument("--check-files", nargs="*", default=[])
    p = add("restore")
    p.add_argument("--title", required=True)
    p.add_argument("--effort")
    _frontend(p)
    p = add("start")
    p.add_argument("--title", help="default: watchdog (<project>:<master|slave>)")
    p.add_argument("--machine", help="master or slave; default: the hostname rule (project.machine)")
    p.add_argument("--model", required=True)
    p.add_argument("--first-prompt")
    p.add_argument("--prompt-file", help=argparse.SUPPRESS)  # refused with a hint (D160)
    p.add_argument("--effort")
    p.add_argument("--owner-said-fable", action="store_true")
    _frontend(p)
    p = add("handoff")
    p.add_argument("--title", required=True)
    p.add_argument("--handoff-file", required=True)
    p.add_argument("--session", help="the session that hands off (needed when 2 sessions of T run)")
    p.add_argument("--prompt-file", help="the kickoff of the session: its open steps go into the prompt (D157)")
    p.add_argument("--effort")
    p.add_argument("--owner-said-fable", action="store_true")
    _frontend(p)
    p = add("ready")
    p.add_argument("--session")
    p = add("archive", aliases=["retire"])  # one command: `retire` is the old name of it
    p.add_argument("--session", required=True)
    p.add_argument("--caller")
    p.add_argument("--verify", action="store_true")
    keep = p.add_mutually_exclusive_group()
    keep.add_argument("--keep-worktree", action="store_true", help="end the session only: no git check, worktree stays")
    keep.add_argument("--remove-worktree", action="store_true",
                      help="the owner's clean-up step: the worktree folder goes to the Trash")
    _frontend(p, retire=True)
    p = add("init")
    p.add_argument("--local", action="store_true", help="hide the project part in the repo's git exclude file")
    add("public")
    for name in ("whatsup", "board"):
        p = add(name)
        p.add_argument("--ssh", help="the other machine: read its board file over ssh (read-only)")
        p.add_argument("--queue-ssh", help="the machine whose queue is the newest copy: dqueue --fresh --ssh HOST")
    p = add("note")
    p.add_argument("--session", required=True)
    p.add_argument("--state", required=True, choices=board.STATES)
    p.add_argument("--title")
    p.add_argument("--result")
    p.add_argument("--question")
    p = add("dqueue")
    p.add_subparsers(dest="dq", required=True).add_parser("record")
    p = add("guard")
    p.add_argument("--install", action="store_true", help="add the hook to --settings once")
    p.add_argument("--settings")
    a = ap.parse_args(argv)
    if a.cmd == "retire":
        a.cmd = "archive"
    if a.cmd == "guard":
        return cmd_guard(a)
    if a.cmd == "dqueue":  # the only subcommand: record
        return cmd_stop_hook(a)
    if a.cmd in ("init", "public", "whatsup", "board", "note"):
        try:
            return {"init": cmd_init, "public": cmd_public, "whatsup": cmd_whatsup, "board": cmd_board,
                    "note": cmd_note}[a.cmd](a)
        except (project.ProjectError, board.BoardError) as e:
            return _err(str(e), 1)
    if a.cmd == "start" and not a.project_dir:  # a new session: the git root of the cwd, never a parent folder
        try:
            a.project_dir = str(_git_project(a))
        except project.ProjectError:
            pass
    a.project_dir = a.project_dir or default_project_dir()
    frontend = getattr(a, "frontend", "terminal")
    if frontend == "rex" and not shutil.which("rex"):
        return _err("--frontend rex: no `rex` command on PATH (install Rex, or use --frontend terminal)", 64)
    if frontend == "desktop" and a.cmd == "restore":
        return _err("--frontend desktop cannot resume a session: restore with --frontend terminal or rex", 64)
    execs = frontend == "terminal" and a.cmd in STARTS and not (a.json or a.dry_run)
    code = {"status": cmd_status, "restore": cmd_restore, "start": cmd_start, "handoff": cmd_handoff,
            "ready": cmd_ready, "archive": cmd_archive}[a.cmd](a)
    if code != 0 or getattr(a, "verify", False) or a.cmd in ("status", "ready") or getattr(a, "dry_run", False):
        return code  # a refusal keeps its own exit code; --dry-run never acts, on any front-end
    if execs and os.environ.get("CLAUDECODE"):  # a refusal only: CLAUDECODE never chooses the front-end
        return _err("inside a Claude Code session the terminal front-end cannot run claude: use --frontend rex or "
                    "--frontend desktop (or --dry-run to print the line)", 64)
    if frontend == "terminal" and not execs:
        return code  # printed: --dry-run, --json, or retire (the terminal cannot type into another pane)
    return _launch(a)


if __name__ == "__main__":
    sys.exit(main())
