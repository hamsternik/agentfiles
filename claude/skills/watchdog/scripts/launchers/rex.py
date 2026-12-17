"""The Rex front-end (replaces rex-watchdog.sh). Each Rex call is printed on stderr ("+ rex ...") before it runs.

Rex session of a project: addressed by its session id, never by its label (a Claude session may rename it). The id is
stored in <context cache dir>/<main repo slug>.rex. Search order: the stored id; the session labelled with the folder
name of the main repo; the session of the caller's pane ($REX_BLOCK) when that pane works in the same repo; else
`rex session new` (one call that also starts the watchdog in its first window). A session stored for a project of
another name is never taken. Each time the session is resolved, a changed label is set back, with no message.
In a git worktree it is the main repo's session, not one named after the worktree folder; no git: the project folder
name. The window cwd stays the project folder. `session=` (a label or id) overrides it; when it matches no session and
is the project name, the search above applies. REX_SESSION never chooses it.
"""
import json
import os
import pwd
import re
import shlex
import subprocess
import sys
from pathlib import Path

import context
import project

from . import CAPS, Pane, Started


class RexError(RuntimeError):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


# --format=vt: Claude Code writes grey text in the box itself: a placeholder is dim (SGR 2, maybe with an inverse cursor
# on its first letter); a prompt suggestion has the foreground colour of the hint line below the box ("(shift+tab to
# cycle)"). Typed text has no colour code. The colour is read from the hint line, never fixed: a theme can change it.
_GHOST = re.compile(r"(?:\x1b\[7m.(?:\x1b\[[0-9;]*m)*)?\x1b\[(?:0;)?2m[^\x1b\r\n]*")
_SKIP = re.compile(r"\x1b\[(\d*)C")  # cursor right: the capture writes spaces so
_TOKEN = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])|(.)", re.S)
HINTS = ("(shift+tab to cycle)", "? for shortcuts", "esc to interrupt")  # the hint line: its colour is the grey one
PROMPT = "❯"


def _foreground(params, fg):
    """The foreground colour after one SGR sequence: None (default), or a key such as "2;95;95;95" or "5;244"."""
    p = [int(x) if x.isdigit() else 0 for x in params.split(";")] if params else [0]
    i = 0
    while i < len(p):
        c = p[i]
        if c in (0, 39):
            fg = None
        elif c == 38 and i + 1 < len(p) and p[i + 1] in (2, 5):
            n = 4 if p[i + 1] == 2 else 2
            fg = ";".join(str(x) for x in p[i + 1:i + 1 + n])
            i += n
        elif 30 <= c <= 37 or 90 <= c <= 97:
            fg = str(c)
        i += 1
    return fg


def _cells(screen):
    """The screen as lines of (foreground colour, character)."""
    lines, line, fg = [], [], None
    for m in _TOKEN.finditer(screen):
        if m.group(3) is None:
            if m.group(2) == "m":
                fg = _foreground(m.group(1), fg)
        elif m.group(3) == "\n":
            lines.append(line)
            line = []
        elif m.group(3) != "\r":
            line.append((fg, m.group(3)))
    return [*lines, line]


def input_text(screen):
    """The text in Claude Code's input box (between the last two rule lines, after "❯"), or None when none shows. Grey
    text that Claude Code wrote (a placeholder, a prompt suggestion) is not text. An unknown colour is text: when no
    hint line shows, only SGR 2 is ignored."""
    screen = _GHOST.sub("", _SKIP.sub(lambda m: " " * int(m.group(1) or 1), screen))
    cells = _cells(screen)
    plain = ["".join(ch for _, ch in x).strip() for x in cells]
    rules = [i for i, x in enumerate(plain) if x.startswith("───") and x.endswith("─")]
    if len(rules) < 2:
        return None
    grey = None  # the colour of the hint line below the box
    for x in cells[rules[-1] + 1:]:
        line = "".join(ch for _, ch in x)
        at = next((line.find(h) for h in HINTS if h in line), -1)
        if at >= 0:
            grey = x[at][0]
            break
    box = []
    for x in cells[rules[-2] + 1:rules[-1]]:
        keep_prompt = not box
        box.append("".join(ch for fg, ch in x if grey is None or fg != grey or (keep_prompt and ch == PROMPT)).strip())
    if not box or not box[0].startswith(PROMPT):
        return None
    return "\n".join([box[0][1:], *box[1:]]).strip()


def _rex(args):
    print("+ rex " + shlex.join(args), file=sys.stderr)
    r = subprocess.run(["rex", *args], text=True, capture_output=True)
    if r.returncode:
        raise RexError(f"rex {' '.join(args[:2])} failed ({r.returncode}): {r.stderr.strip()}", r.returncode)
    return r.stdout




# After claude exits the window keeps the user's login shell, in the same folder. The argv follows as items, so a prompt
# with quotes, `$` or new lines needs no quoting. No `exec` before claude: the shell must run after it.
SHELL_AFTER = ["sh", "-c", 'shell=$1; shift; "$@"; exec "$shell" -l', "sh"]
SHELLS = frozenset({"fish", "zsh", "bash", "sh", "dash", "ksh", "tcsh"})


def login_shell():
    """The login shell in the user record (`pwd` reads the macOS directory): $SHELL can differ (zsh in a fish login).
    Then $SHELL, then /bin/sh."""
    try:
        found = pwd.getpwuid(os.getuid()).pw_shell
    except KeyError:
        found = ""
    return found or os.environ.get("SHELL") or "/bin/sh"


def _ppids():
    out = subprocess.run(["ps", "-axo", "pid=,ppid="], text=True, capture_output=True).stdout
    return {int(a): int(b) for a, b in (line.split() for line in out.splitlines() if line.strip())}


class Rex:
    name = "rex"
    caps = CAPS

    def __init__(self, session=None, run=None, ppids=None, shell=None):
        self.session = session
        self.run = run or _rex
        self.shell = shell or login_shell  # callable: the path of the login shell
        self.ppids = ppids or _ppids  # callable: {pid: parent pid} of every process (the tests pass a table)

    def _sessions(self):
        """{session id: label} of every Rex session."""
        out = json.loads(self.run(["session", "ls", "--json"]) or "{}")
        return {s["session_id"]: s.get("label") for s in out.get("sessions", [])}

    def _matching(self, sessions):
        """The ids that `session=` names, as an id or a label."""
        return [i for i, label in sessions.items() if self.session in (i, label)]

    @staticmethod
    def _main(project_dir):
        main = project.roots(project_dir)[1]
        return main, project.name_of(main)

    @staticmethod
    def _store(main):
        """The file of a project's session: line 1 the session id, line 2 the main repo."""
        return context.cache_dir() / f"{context.project_slug(main)}.rex"

    def _remember(self, main, sid):
        store = self._store(main)
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text(f"{sid}\n{main}\n", encoding="utf-8")

    @staticmethod
    def _stored(store):
        try:
            lines = store.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return None, None
        return (lines + [None, None])[0], (lines + [None, None])[1]

    def _taken(self, name):
        """The session ids stored for a project of another name: taking one would flip its label back and forth."""
        stored = (self._stored(f) for f in context.cache_dir().glob("*.rex"))
        return {sid for sid, main in stored if main and Path(main).name != name}

    def _callers(self, main):
        """The id of the Rex session of the caller's pane, when the process there works in the main repo `main`."""
        block = os.environ.get("REX_BLOCK")
        if not block:
            return None
        try:
            sid = json.loads(self.run(["window", "ls", "-s", block, "--json"]))["session_id"]
            proc = self._process(block, block)
            cwd = (proc.get("foreground") or proc.get("child") or {}).get("cwd")
        except (AttributeError, KeyError, TypeError, ValueError, RexError):
            return None
        return sid if cwd and project.roots(cwd)[1] == main else None

    def _project_session(self, project_dir):
        """The id of the project's session, or None. Stores it and sets its label back to the project name."""
        main, name = self._main(project_dir)
        sessions = self._sessions()
        sid = self._stored(self._store(main))[0]
        if sid not in sessions:
            taken = self._taken(name)
            sid = next((i for i, label in sessions.items() if label == name and i not in taken), None)
            if sid is None:
                sid = self._callers(main)
                if sid not in sessions or sid in taken:
                    return None
        self._remember(main, sid)
        if sessions[sid] != name:
            try:
                self.run(["session", "rename", sid, name])
            except RexError:
                pass  # every call goes by id: a label that stays wrong stops nothing
        return sid

    def _target_session(self, project_dir):
        """What `-s` gets: the id of the session that `session=` names, else of the project's session, else None."""
        if self.session:
            found = self._matching(self._sessions())
            if found:
                return found[0]
            if self.session != self._main(project_dir)[1]:
                return self.session  # rex reports that it does not exist
        return self._project_session(project_dir)

    def restore_label(self, project_dir):
        """For a call that needs no session of its own (retire): set the project session's label back."""
        if not self.session or self.session == self._main(project_dir)[1]:
            self._project_session(project_dir)

    def _argv(self, plan, name):
        """plan["argv"]; its prompt (the last item, when the plan says it has one) ends with the Rex session label to
        keep: the Rex start hook tells each new claude to rename the session, and the label is the project's name."""
        argv = list(plan["argv"])
        keep = name if not self.session else None if self.session.startswith("session:") else self.session
        if plan.get("has_prompt") and keep:
            argv[-1] += f" Keep the Rex session label `{keep}`: do not run `rex session rename`."
        return argv

    def start(self, plan):
        label, cwd = plan["window_label"], plan["project_dir"]
        main, name = self._main(cwd)
        tail = ["-c", cwd, "--keep-open", "--", *SHELL_AFTER, self.shell(), *self._argv(plan, name)]
        session = self._target_session(cwd)
        if session is None:
            before = set(self._sessions())
            self.run(["session", "new", name, "--window", label, *tail])
            made = [i for i, text in self._sessions().items() if text == name and i not in before]
            if made:
                self._remember(main, made[0])
            return Started(where=name, window_label=label)
        self.run(["window", "new", "-s", session, label, *tail])
        return Started(where=self.session or name, window_label=label)

    def find_ended(self, plan, match):
        session = self._target_session(plan["project_dir"])
        if session is None:
            return []
        found = []
        for w in json.loads(self.run(["window", "ls", "-s", session, "--json"]) or "{}").get("windows", []):
            if not match(w.get("label", "")):
                continue
            blocks = [b["block_id"] for layer in w.get("layers", []) for b in layer.get("blocks", [])]
            if blocks and all(self._ended(session, b) for b in blocks):
                found.append(Pane(session=session, window=w["window_id"], label=w.get("label", ""), block=blocks[0]))
        return found

    def _process(self, session, block):
        """The process of a block. -s: rex finds a block of another Rex session only with its session."""
        return json.loads(self.run(["block", "call", "-s", session, "-b", block, "process"]))

    def _ended(self, session, block):
        """No process in the block, or a shell with nothing below it (claude has exited)."""
        try:
            child = self._process(session, block).get("child")
            if not child:
                return True
            if Path(child.get("path") or child.get("name") or "").name not in SHELLS:
                return False  # claude itself (a window of the old kind) or another program
            table = self.ppids()
            return not any(self._below(pid, child["pid"], table) for pid in table)
        except (AttributeError, TypeError, ValueError, RexError):
            return False  # unknown: never rename it

    def _below(self, pid, ancestor, table=None):
        """True when pid is a descendant of ancestor (not ancestor itself)."""
        seen = set()
        while pid in table and pid not in seen:
            seen.add(pid)
            pid = table[pid]
            if pid == ancestor:
                return True
        return False

    @staticmethod
    def _pids(proc):
        """The pids of a block that can be claude: `child` (Rex started it) and `foreground` (it has the terminal;
        claude typed into a shell pane, where the child is login)."""
        return {(proc.get(k) or {}).get("pid") for k in ("child", "foreground")} - {None}

    def find_pane(self, pid):
        """The pane of a process: the process of the block, or one below it (claude runs below the shell wrapper)."""
        table = self.ppids()
        sessions = self._sessions()
        # the pid identifies the pane: a `session=` that matches nothing (an old label) searches every session
        for session in (self.session and self._matching(sessions)) or sessions:
            windows = json.loads(self.run(["window", "ls", "-s", session, "--json"]) or "{}").get("windows", [])
            for w in windows:
                for layer in w.get("layers", []):
                    for b in layer.get("blocks", []):
                        try:
                            pids = self._pids(self._process(session, b["block_id"]))
                        except (AttributeError, KeyError, TypeError, ValueError, RexError):
                            continue
                        if pid in pids or any(self._below(pid, p, table) for p in pids):
                            return Pane(session=session, window=w["window_id"], label=w.get("label", ""),
                                        block=b["block_id"])
        return None

    def find_windows(self, match):
        """(Pane, pids) for each window whose label match(label) accepts, in the sessions of find_pane. A window
        with a block whose process cannot be read is left out (never renamed)."""
        sessions = self._sessions()
        found = []
        for session in (self.session and self._matching(sessions)) or sessions:
            for w in json.loads(self.run(["window", "ls", "-s", session, "--json"]) or "{}").get("windows", []):
                if not match(w.get("label", "")):
                    continue
                blocks = [b["block_id"] for layer in w.get("layers", []) for b in layer.get("blocks", [])]
                try:
                    pids = set().union(*(self._pids(self._process(session, b)) for b in blocks))
                except (AttributeError, KeyError, TypeError, ValueError, RexError):
                    continue
                if blocks:
                    found.append((Pane(session=session, window=w["window_id"], label=w.get("label", ""),
                                       block=blocks[0]), pids))
        return found

    def send_text(self, pane, text):
        self.run(["send", "-s", pane.session, "-b", pane.block, text])

    def send_line(self, pane, text):
        if text:
            self.send_text(pane, text)
        self.run(["send-key", "-s", pane.session, "-b", pane.block, "enter"])

    def capture(self, pane):
        return self.run(["capture", "-s", pane.session, "-b", pane.block, "--trim"])

    def input_box(self, pane):
        return input_text(self.run(["capture", "-s", pane.session, "-b", pane.block, "--trim", "--format=vt"]))

    def rename_window(self, pane, label):
        self.run(["window", "rename", "-s", pane.session, pane.window, label])
