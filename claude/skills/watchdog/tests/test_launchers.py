#!/usr/bin/env python3
"""Tests of the launcher layer (docs/plans/PLAN-watchdog-launchers.md v6, use cases 3-23 (24, the terminal launcher, removed 2026-11-26: KISS); step 3: written before
scripts/launchers/ exists). The numbered use cases were given in chat before this file."""
import json
import os
import shlex
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_watchdog import Base, T, PROJECT, OLD_ID, NEW_ID, SCRIPTS, wd  # noqa: E402

LABEL = "watchdog-master #aaaaaaaa"


def launchers():
    import launchers as mod  # scripts/launchers/ (sys.path has SCRIPTS through test_watchdog)
    return mod


def steps():
    from launchers import steps as mod
    return mod


def plan(argv=("claude", "--resume", OLD_ID, "-n", T, "the prompt"), window_label=LABEL, project_dir=PROJECT):
    return {"session": OLD_ID, "name": T, "argv": list(argv), "project_dir": project_dir, "window_label": window_label}


# ---- CLI: watchdog.py with a rex stub on PATH -------------------------------------------------------------------

STUB = r'''#!{py}
import json, sys
args = sys.argv[1:]
with open({log!r}, "a") as fh:
    fh.write(json.dumps(args) + "\n")
if args[:2] == ["session", "ls"]:
    print(json.dumps({{"sessions": [{{"session_id": "session:1", "label": "proj"}}]}}))
else:
    print("{{}}")
'''


class CliBase(Base):
    def setUp(self):
        super().setUp()
        self.rex_log = self.root / "rex.log"
        stub = self.bin / "rex"
        stub.write_text(STUB.format(py=sys.executable, log=str(self.rex_log)))
        stub.chmod(0o755)
        self.env["PATH"] = f"{self.bin}:/usr/bin:/bin"
        self.env["WATCHDOG_WAIT"] = "0"

    def rex_calls(self):
        if not self.rex_log.exists():
            return []
        return [json.loads(x) for x in self.rex_log.read_text().splitlines()]


class TestCliFrontend(CliBase):
    def test_frontend_rex_uses_rex_and_unknown_is_usage(self):  # 3
        r = self.cli("start", "--title", T, "--model", "claude-opus-5-5", "--project-dir", PROJECT, "--frontend", "rex")
        self.assertIn(["window", "new"], [c[:2] for c in self.rex_calls()], r.stderr)
        self.rex_log.unlink()
        r = self.cli("start", "--title", T, "--model", "claude-opus-5-5", "--project-dir", PROJECT, "--frontend", "x")
        self.assertEqual(r.returncode, 64, r.stderr)
        self.assertEqual(self.rex_calls(), [])

    def test_label_option_is_usage(self):  # 4
        for cmd in (["start", "--model", "claude-opus-5-5"], ["restore"]):
            r = self.cli(cmd[0], "--title", T, *cmd[1:], "--project-dir", PROJECT, "--frontend", "rex",
                         "--label", "x")
            self.assertEqual(r.returncode, 64, f"{cmd[0]}: {r.stderr}")
        self.assertEqual(self.rex_calls(), [])

    def test_frontend_rex_without_rex_on_path(self):  # 5
        self.env["PATH"] = str(self.root / "empty")
        r = self.cli("start", "--title", T, "--model", "claude-opus-5-5", "--project-dir", PROJECT, "--frontend", "rex")
        self.assertEqual(r.returncode, 64, r.stderr)
        self.assertIn("rex", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_restore_guard_before_any_rex_call(self):  # 12
        self.session(OLD_ID, "u1", "2026-11-24T10:00:00Z")
        self.live(OLD_ID, T)
        r = self.cli("restore", "--title", T, "--project-dir", PROJECT, "--frontend", "rex")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("still running", r.stderr)  # the guard, not an argparse usage error (also exit 2)
        self.assertEqual(self.rex_calls(), [])

    def test_new_without_the_name_in_time_exit_5(self):  # 13
        r = self.cli("start", "--title", T, "--model", "claude-opus-5-5", "--project-dir", PROJECT, "--frontend", "rex")
        self.assertEqual(r.returncode, 5, r.stderr)
        news = [c for c in self.rex_calls() if c[:2] == ["window", "new"]]
        self.assertEqual(len(news), 1)
        self.assertNotIn("started", r.stdout)

    def test_handoff_same_model_and_fable_refused(self):  # 14
        self.session(OLD_ID, "u1", "2026-11-24T10:00:00Z", title=f"{T} #aaaaaaaa", model="claude-sonnet-5-5")
        self.live(OLD_ID, f"{T} #aaaaaaaa")
        self.cli("handoff", "--title", T, "--handoff-file", "h.md", "--project-dir", PROJECT, "--frontend", "rex")
        news = [c for c in self.rex_calls() if c[:2] == ["window", "new"]]
        self.assertEqual(len(news), 1)
        argv = news[0][news[0].index("claude"):]  # after the shell wrapper
        self.assertEqual(argv[3:5], ["--model", "claude-sonnet-5-5"])
        self.rex_log.unlink()
        for p in self.procs:
            p.kill()
            p.wait()
        self.procs.clear()
        for f in self.sessions.glob("*.json"):
            f.unlink()
        self.session(NEW_ID, "u2", "2026-11-24T10:00:00Z", title=f"{T} #bbbbbbbb", model="claude-fable-5-2")
        self.live(NEW_ID, f"{T} #bbbbbbbb")
        r = self.cli("handoff", "--title", T, "--handoff-file", "h.md", "--project-dir", PROJECT, "--frontend", "rex")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.rex_calls(), [])


# ---- names (decision layer) ---------------------------------------------------------------------------------------

class TestNames(Base):
    SID = "de18597a-0000-4000-8000-000000000001"

    def test_window_label_for(self):  # 6
        cases = {"proj (watchdog-master)": "watchdog-master #de18597a",
                 "proj/ (watchdog)": "watchdog #de18597a",
                 "a (b) (watchdog-slave)": "watchdog-slave #de18597a",
                 "plain title": "plain title #de18597a",
                 "proj (watchdog-master) #aaaaaaaa": "watchdog-master #de18597a"}
        for title, label in cases.items():
            self.assertEqual(wd.window_label_for(title, self.SID), label, title)

    def test_names_do_not_depend_on_the_caller(self):  # 7
        self.session(OLD_ID, "u1", "2026-11-24T10:00:00Z", title=f"{T} #aaaaaaaa")
        callers = [({}, None),
                   ({"REX_SESSION": "session:other", "REX_BLOCK": "block:feature-review"}, None),
                   ({}, str(self.root))]
        seen = []
        for extra, cwd in callers:
            env = {**os.environ, **self.env, **extra}
            import subprocess
            r = subprocess.run([sys.executable, str(SCRIPTS / "watchdog.py"), "restore", "--title", T,
                                "--project-dir", PROJECT, "--json"], text=True, capture_output=True, env=env, cwd=cwd)
            self.assertEqual(r.returncode, 0, r.stderr)
            d = json.loads(r.stdout)
            seen.append((d["window_label"], d["title"]))
        self.assertEqual(seen, [("watchdog-master #aaaaaaaa", f"{T} #aaaaaaaa")] * 3)
        n = json.loads(self.cli("start", "--title", T, "--model", "claude-opus-5-5", "--project-dir", PROJECT,
                                "--json").stdout)
        self.assertEqual(n["window_label"], f"watchdog-master #{n['session'][:8]}")


class TestOldWindowLabel(unittest.TestCase):
    SID = "b7e63c93-6629-4a87-a274-8760e70bb5f0"

    def test_new_title_label(self):  # owner 2026-12-11: the window label is the full new title + short id
        title = "watchdog (agentfiles:master) #b7e63c93"
        for label in ("watchdog (agentfiles:master) #b7e63c93", "watchdog-master #b7e63c93",
                      "watchdog-master-b7e63c93"):
            self.assertTrue(wd.old_window_label(label, title, self.SID), label)
        for label in ("watchdog (agentfiles:master) #aaaaaaaa", "watchdog (agentfiles:slave) #b7e63c93",
                      "archived-watchdog (agentfiles:master) #b7e63c93", "watchdog (agentfiles:master)"):
            self.assertFalse(wd.old_window_label(label, title, self.SID), label)

    def test_old_title_accepts_a_new_title_label_with_the_same_id(self):  # the master watchdog window itself
        title = "agentfiles (watchdog-master) #b7e63c93"
        self.assertTrue(wd.old_window_label("watchdog (agentfiles:master) #b7e63c93", title, self.SID))
        self.assertFalse(wd.old_window_label("watchdog (agentfiles:master) #aaaaaaaa", title, self.SID))
        self.assertFalse(wd.old_window_label("archived-watchdog (agentfiles:master) #b7e63c93", title, self.SID))

    def test_old_window_label(self):  # D1
        title = "proj (watchdog-master) #b7e63c93"
        for label in ("watchdog-master #b7e63c93", "watchdog-master-b7e63c93"):
            self.assertTrue(wd.old_window_label(label, title, self.SID), label)
        for label in ("watchdog-master #aaaaaaaa", "watchdog-slave #b7e63c93", "watchdog-master", "b7e63c93",
                      "archived-watchdog-master #b7e63c93x",
                      "archived-watchdog-master-b7e63c93"):
            self.assertFalse(wd.old_window_label(label, title, self.SID), label)


# ---- rex launcher with a recording run ----------------------------------------------------------------------------

class FakeRex:
    """Answers the rex calls that the launcher makes; records each argv."""

    def __init__(self, sessions=("proj",), windows=None, pids=None, caller=None, foreground=None, shells=None):
        self.calls = []
        self.sessions = list(sessions)  # labels; the id of label x is session:x
        self.windows = windows or {}  # session label -> [(window id, label, [block ids])]
        self.pids = pids or {}  # block id -> child pid
        self.foreground = foreground or {}  # block id -> foreground pid (Rex: the process that has the terminal)
        self.shells = shells or {}  # block id -> the name of the child, when it is a shell
        self.caller = caller or self.sessions[0]  # the Rex session of the pane that runs watchdog.py

    @staticmethod
    def _label(target):
        return target.removeprefix("session:")

    def _owned(self, args):
        """Like rex: a block call with no -s finds only a block of the caller's session ("block target not found")."""
        s = self._label(args[args.index("-s") + 1]) if "-s" in args else self.caller
        b = args[args.index("-b") + 1]
        if not any(b in blocks for _, _, blocks in self.windows.get(s, [])):
            from launchers.rex import RexError
            raise RexError(f"rex {' '.join(args[:2])} failed (1): block target not found")
        return b

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ["session", "ls"]:
            return json.dumps({"sessions": [{"session_id": f"session:{s}", "label": s} for s in self.sessions]})
        if args[:2] == ["session", "new"]:
            self.sessions.append(args[2])
        if args[:2] == ["window", "ls"]:
            s = self._label(args[args.index("-s") + 1])
            return json.dumps({"windows": [{"window_id": wid, "label": label,
                                            "layers": [{"blocks": [{"block_id": b} for b in blocks]}]}
                                           for wid, label, blocks in self.windows.get(s, [])]})
        if args[:2] == ["block", "call"] or args[:1] in (["send"], ["send-key"], ["capture"]):
            b = self._owned(args)
            if args[0] != "block":
                return ""
            if b not in self.pids:
                return json.dumps({"last_exit": {"exit_code": 0}})
            proc = {"last_exit": None, "child": {"pid": self.pids[b], "name": self.shells.get(b, "claude")}}
            if b in self.foreground:
                fg = self.foreground[b]
                proc["foreground"] = None if fg is None else {"pid": fg}
            return json.dumps(proc)
        return "{}"


class TestRexLauncher(unittest.TestCase):
    def setUp(self):  # never the real cache dir, never the Rex pane that runs the tests
        import tempfile
        from unittest import mock
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HANDOFF_CACHE_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("REX_BLOCK", None)

    def rex(self, fake, session=None, ppids=None, shell="/opt/homebrew/bin/fish"):
        return launchers().get("rex", session=session, run=fake, ppids=(lambda: ppids or {}), shell=(lambda: shell))

    @staticmethod
    def wrapped(argv, shell="/opt/homebrew/bin/fish"):  # what Rex runs: claude, then the login shell, same window
        return ["sh", "-c", 'shell=$1; shift; "$@"; exec "$shell" -l', "sh", shell, *argv]

    def test_project_session_not_the_callers(self):  # 8
        fake = FakeRex(sessions=("other", "proj"))
        os.environ["REX_SESSION"] = "session:other"
        try:
            self.rex(fake).start(plan())
        finally:
            os.environ.pop("REX_SESSION")
        news = [c for c in fake.calls if c[:2] == ["window", "new"]]
        self.assertEqual(len(news), 1)
        self.assertEqual(news[0][2:4], ["-s", "session:proj"])

    def test_missing_project_session_one_session_new(self):  # 9
        fake = FakeRex(sessions=("other",))
        p = plan()
        self.rex(fake).start(p)
        made = [c for c in fake.calls if c[:2] != ["session", "ls"]]
        self.assertEqual(made, [["session", "new", "proj", "--window", LABEL, "-c", PROJECT, "--keep-open", "--",
                                 *self.wrapped(p["argv"])]])

    def test_rex_override_wins(self):  # 10
        fake = FakeRex(sessions=("proj", "S"))
        self.rex(fake, session="S").start(plan())
        self.assertEqual([c[:2] for c in fake.calls], [["session", "ls"], ["window", "new"]])
        self.assertEqual(fake.calls[-1][2:4], ["-s", "session:S"])

    def test_worktree_targets_the_main_repo_session(self):  # bug 2026-12-03 (shelf-app): not the worktree folder
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            repo, wt = Path(tmp) / "proj", Path(tmp) / "proj-pr1"
            git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
            subprocess.run([*git, "worktree", "add", "-q", str(wt), "-b", "pr1"], check=True, capture_output=True)
            for project_dir, name in ((str(wt), "worktree"), (str(repo), "plain repo")):
                fake = FakeRex(sessions=("proj", "proj-pr1"))
                self.rex(fake).start(plan(project_dir=project_dir))
                news = [c for c in fake.calls if c[:2] == ["window", "new"]]
                self.assertEqual([c[2:4] for c in news], [["-s", "session:proj"]], name)
                self.assertEqual(news[0][news[0].index("-c") + 1], project_dir, name)  # the cwd stays the worktree
            fake = FakeRex(sessions=("proj",))
            self.rex(fake, session="S").start(plan(project_dir=str(wt)))
            self.assertEqual(fake.calls[-1][2:4], ["-s", "S"])  # --rex still wins

    def test_no_git_targets_the_folder_name(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "loose"
            d.mkdir()
            fake = FakeRex(sessions=("loose",))
            self.rex(fake).start(plan(project_dir=str(d)))
            self.assertEqual(fake.calls[-1][2:4], ["-s", "session:loose"])

    def test_start_exact_argv(self):  # 21
        fake = FakeRex()
        p = plan()
        started = self.rex(fake).start(p)
        self.assertEqual(fake.calls[-1], ["window", "new", "-s", "session:proj", LABEL, "-c", PROJECT, "--keep-open", "--",
                                          *self.wrapped(p["argv"])])
        self.assertEqual(fake.calls[-1][-1], "the prompt")  # the prompt is one argv item: no quoting, any characters
        self.assertEqual(started.window_label, LABEL)

    def test_prompt_keeps_the_rex_session_label(self):  # 2026-12-15: the Rex start hook renames the session of a new claude
        note = "Keep the Rex session label `proj`: do not run `rex session rename`."
        for sessions, name in ((("proj",), "session in place"), (("other",), "session new")):
            fake = FakeRex(sessions=sessions)
            self.rex(fake).start({**plan(), "has_prompt": True})
            call = [c for c in fake.calls if c[:2] in (["window", "new"], ["session", "new"])][-1]
            self.assertTrue(call[-1].startswith("the prompt "), name)  # the prompt text stays first
            self.assertTrue(call[-1].endswith(note), f"{name}: {call[-1]!r}")
            self.assertEqual(call[call.index("claude"):-1], plan()["argv"][:-1], name)  # nothing else changes
        fake = FakeRex(sessions=("proj", "S"))
        self.rex(fake, session="S").start({**plan(), "has_prompt": True})
        self.assertIn("label `S`:", fake.calls[-1][-1])  # --rex S: the label of that session
        fake = FakeRex()
        self.rex(fake).start(plan())  # a start with no prompt: no note
        self.assertEqual(fake.calls[-1][-1], "the prompt")

    def test_plans_say_whether_they_end_with_a_prompt(self):
        self.assertTrue(wd.new_plan(T, "claude-opus-5-5", "go")["has_prompt"])
        self.assertFalse(wd.new_plan("proj: x", "claude-opus-5-5")["has_prompt"])

    def test_find_pane(self):  # 22
        fake = FakeRex(windows={"proj": [("window:1", "a", ["block:1"]), ("window:2", LABEL, ["block:2", "block:3"])]},
                       pids={"block:1": 11, "block:3": 4242})
        pane = self.rex(fake).find_pane(4242)
        self.assertEqual((pane.session, pane.window, pane.block), ("session:proj", "window:2", "block:3"))
        self.assertIsNone(self.rex(fake).find_pane(999))

    def test_find_pane_by_foreground_pid(self):  # rev 31 check 2026-12-06: claude typed into a shell pane
        # Rex started login (child); login -> fish -> claude, and claude has the terminal (foreground only)
        fake = FakeRex(windows={"proj": [("window:1", "Window d72d4e18", ["block:1"]), ("window:2", LABEL, ["block:2"])]},
                       pids={"block:1": 58101, "block:2": 4242}, foreground={"block:1": 7277, "block:2": 4242})
        r = self.rex(fake)
        pane = r.find_pane(7277)
        self.assertIsNotNone(pane, "a claude that is only the foreground process is not found")
        self.assertEqual((pane.session, pane.window, pane.block), ("session:proj", "window:1", "block:1"))
        self.assertEqual(r.find_pane(4242).block, "block:2")  # a started claude: child = foreground, as before
        self.assertIsNone(r.find_pane(999))

    def test_find_pane_below_the_wrapper(self):  # 2026-12-15: sh runs claude, then execs the shell; sh has the terminal
        fake = FakeRex(windows={"proj": [("window:1", LABEL, ["block:1"])]}, pids={"block:1": 100},
                       foreground={"block:1": 100}, shells={"block:1": "sh"})
        r = self.rex(fake, ppids={4242: 100, 100: 1, 555: 1})  # claude 4242 is a child of sh 100
        self.assertEqual(r.find_pane(4242).block, "block:1")
        self.assertIsNone(r.find_pane(555))  # a process of another tree

    def test_find_ended_shell_after_claude(self):  # 2026-12-15: the window keeps a shell, so "no child" is not the test
        fake = FakeRex(windows={"proj": [("window:1", LABEL, ["block:1"]),   # idle shell: claude is gone
                                         ("window:2", LABEL, ["block:2"])]},  # sh still runs claude (pid 4242)
                       pids={"block:1": 100, "block:2": 200}, foreground={"block:1": 100, "block:2": 200},
                       shells={"block:1": "fish", "block:2": "sh"})
        r = self.rex(fake, ppids={4242: 200, 200: 1, 100: 1})
        self.assertEqual([p.window for p in r.find_ended(plan(), lambda label: label == LABEL)], ["window:1"])

    def test_find_ended_shell_with_claude_typed_in(self):  # a shell where claude has the terminal is not ended
        fake = FakeRex(windows={"proj": [("window:1", LABEL, ["block:1"])]}, pids={"block:1": 100},
                       foreground={"block:1": 7277}, shells={"block:1": "fish"})
        self.assertEqual(self.rex(fake, ppids={7277: 100}).find_ended(plan(), lambda label: True), [])

    def test_find_ended_old_window_with_claude_as_child(self):  # a window started before this change: claude is the child
        fake = FakeRex(windows={"proj": [("window:1", LABEL, ["block:1"])]}, pids={"block:1": 4242})
        self.assertEqual(self.rex(fake).find_ended(plan(), lambda label: True), [])

    def test_login_shell_from_the_user_record(self):  # 2026-12-15: $SHELL is zsh on the master, whose login shell is fish
        mod = launchers()
        from unittest import mock
        rec = mock.Mock(pw_shell="/opt/homebrew/bin/fish")
        with mock.patch("pwd.getpwuid", return_value=rec), mock.patch.dict(os.environ, {"SHELL": "/bin/zsh"}):
            self.assertEqual(mod.rex.login_shell(), "/opt/homebrew/bin/fish")
        with mock.patch("pwd.getpwuid", side_effect=KeyError), mock.patch.dict(os.environ, {"SHELL": "/bin/zsh"}):
            self.assertEqual(mod.rex.login_shell(), "/bin/zsh")  # fallback 1
        with mock.patch("pwd.getpwuid", side_effect=KeyError), mock.patch.dict(os.environ, {"SHELL": ""}):
            self.assertEqual(mod.rex.login_shell(), "/bin/sh")  # fallback 2

    def test_find_pane_null_foreground(self):  # a null or missing foreground is no match, not a crash
        fake = FakeRex(windows={"proj": [("window:1", "a", ["block:1"])]}, pids={"block:1": 11},
                       foreground={"block:1": None})
        self.assertIsNone(self.rex(fake).find_pane(999))
        self.assertEqual(self.rex(fake).find_pane(11).block, "block:1")

    def test_find_ended(self):  # R1, R2
        fake = FakeRex(sessions=("other", "proj"),
                       windows={"proj": [("window:1", LABEL, ["block:1"]),             # ended, same label
                                         ("window:2", "watchdog-master-aaaaaaaa", ["block:2"]),  # ended, old style
                                         ("window:3", LABEL, ["block:3"]),             # same label, live
                                         ("window:4", "other #aaaaaaaa", ["block:4"])],  # ended, no match
                                "other": [("window:5", LABEL, ["block:5"])]},
                       pids={"block:3": 4242})
        match = lambda label: label in (LABEL, "watchdog-master-aaaaaaaa")  # noqa: E731
        panes = self.rex(fake).find_ended(plan(), match)
        self.assertEqual([(p.session, p.window, p.label) for p in panes],
                         [("session:proj", "window:1", LABEL), ("session:proj", "window:2", "watchdog-master-aaaaaaaa")])
        self.assertNotIn(["window", "ls", "-s", "session:other", "--json"], fake.calls)
        fake2 = FakeRex(sessions=("S",), windows={"S": [("window:7", LABEL, ["block:7"])]})
        self.assertEqual([p.window for p in self.rex(fake2, session="S").find_ended(plan(), match)], ["window:7"])

    def test_pane_in_a_second_rex_session(self):  # bug 2026-11-27 (SM): block calls need -s of their window's session
        fake = FakeRex(sessions=("other", "proj"), caller="other",
                       windows={"other": [("window:1", "x", ["block:1"])],
                                "proj": [("window:2", LABEL, ["block:2"])]},
                       pids={"block:1": 11, "block:2": 4242})
        r = self.rex(fake)
        pane = r.find_pane(4242)
        self.assertEqual((pane.session, pane.window, pane.block), ("session:proj", "window:2", "block:2"))
        r.send_line(pane, "/exit")
        self.assertEqual(fake.calls[-2:], [["send", "-s", "session:proj", "-b", "block:2", "/exit"],
                                           ["send-key", "-s", "session:proj", "-b", "block:2", "enter"]])

    def test_find_ended_in_a_second_rex_session(self):  # the same bug in find_ended
        fake = FakeRex(sessions=("other", "proj"), caller="other",
                       windows={"proj": [("window:2", LABEL, ["block:2"])]})
        panes = self.rex(fake).find_ended(plan(), lambda label: label == LABEL)
        self.assertEqual([p.window for p in panes], ["window:2"])

    def test_capture_argv(self):  # bug 1: read the old pane (with -s, like every block call)
        fake = FakeRex(windows={"proj": [("window:2", LABEL, ["block:2"])]}, pids={"block:2": 77})
        r = self.rex(fake)
        r.capture(r.find_pane(77))
        self.assertEqual(fake.calls[-1], ["capture", "-s", "session:proj", "-b", "block:2", "--trim"])
        self.assertIn("capture", r.caps)

    def test_label_with_space_and_hash(self):  # 23
        fake = FakeRex(windows={"proj": [("window:2", "watchdog-master #de18597a", ["block:2"])]},
                       pids={"block:2": 77})
        r = self.rex(fake)
        pane = r.find_pane(77)
        self.assertEqual(pane.label, "watchdog-master #de18597a")
        r.rename_window(pane, "archived-" + pane.label)
        self.assertEqual(fake.calls[-1], ["window", "rename", "-s", "session:proj", "window:2",
                                          "archived-watchdog-master #de18597a"])


# ---- orchestration with a fake launcher ---------------------------------------------------------------------------

class FakeLauncher:
    name = "fake"

    def __init__(self, caps=("start", "find_pane", "send", "rename", "find_ended", "capture"), pane=True, events=None,
                 windows=(), screen=""):
        self.caps = frozenset(caps)
        self.screen = screen  # the text of the old pane after /exit
        self.box = ""  # the input box
        self.events = [] if events is None else events
        self.windows = windows  # (label, ended) pairs in the target session
        self.pane = launchers().Pane(session="proj", window="window:2", label=LABEL, block="block:2") if pane else None

    def start(self, p):
        self.events.append(("start", p))
        return launchers().Started(where="proj", window_label=p["window_label"])

    def find_pane(self, pid):
        self.events.append(("find_pane", pid))
        return self.pane

    def find_ended(self, p, match):
        self.events.append(("find_ended",))
        return [launchers().Pane(session="proj", window=f"window:{i}", label=label, block=f"block:{i}")
                for i, (label, ended) in enumerate(self.windows) if ended and match(label)]

    def send_text(self, pane, text):
        self.box += text

    def send_line(self, pane, text):
        self.events.append(("send", self.box + text))
        self.box = ""

    def input_box(self, pane):
        return self.box

    def rename_window(self, pane, label):
        self.events.append(("rename", label))

    def capture(self, pane):
        self.events.append(("capture",))
        return self.screen


RETIRE = {"session": OLD_ID, "pid": 4242, "name": f"{T} #aaaaaaaa", "new_name": f"deprecated {T} #aaaaaaaa",
          "successor": NEW_ID, "successor_pid": 5151, "type": [f"/rename deprecated {T} #aaaaaaaa", "/exit"]}
MENU = ("Background work is running\n  1. Exit and stop tasks\n  2. Move to background and exit\n  3. Stay")


class TestSteps(Base):
    def retire(self, fake, yes=True, verified=lambda: True, alive=lambda pid: False, descends=lambda c, a: False,
               plan=None):
        import io
        out, err = io.StringIO(), io.StringIO()
        self.err = err
        ev = fake.events

        def v():
            ev.append(("verified",))
            return verified()

        def a(pid):
            ev.append(("alive",))
            return alive(pid)
        code = steps().retire(fake, plan or RETIRE, yes=yes, verified=v, alive=a, sleep=lambda s: None,
                              verify_tries=3, exit_wait=3, out=out, err=err, descends=descends)
        return code, out.getvalue()

    def sends(self, fake):
        return [e[1] for e in fake.events if e[0] == "send"]

    def test_start_passes_the_plan_unchanged(self):  # 11
        self.session(OLD_ID, "u1", "2026-11-24T10:00:00Z")
        p = json.loads(self.cli("restore", "--title", T, "--project-dir", PROJECT, "--json").stdout)
        fake = FakeLauncher()
        waited = []
        import io
        code = steps().start(fake, dict(p), p["title"], wait_name=lambda n, t: waited.append(n) or True,
                             timeout=1, out=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(fake.events, [("start", p)])
        self.assertEqual(fake.events[0][1]["argv"][-1], wd.RESTORE_PROMPT)
        self.assertEqual(waited, [p["title"]])

    def start_restore(self, fake):
        import io
        p = plan(argv=("claude", "--resume", OLD_ID, "-n", f"{T} #aaaaaaaa", "the prompt"))
        p["title"] = f"{T} #aaaaaaaa"
        code = steps().start(fake, p, p["title"], wait_name=lambda n, t: True, timeout=1, out=io.StringIO(),
                             match=lambda label: wd.old_window_label(label, p["title"], OLD_ID))
        return code, [e for e in fake.events if e[0] in ("rename", "start")]

    def test_restore_archives_the_ended_window_first(self):  # A1, A2, A3
        fake = FakeLauncher(windows=[(LABEL, True), ("watchdog-master-aaaaaaaa", True), (LABEL, False),
                                     ("watchdog-master #bbbbbbbb", True)])
        code, ev = self.start_restore(fake)
        self.assertEqual(code, 0)
        self.assertEqual([e[0] for e in ev], ["rename", "rename", "start"])
        self.assertEqual([e[1] for e in ev[:2]], [f"archived-{LABEL}", "archived-watchdog-master-aaaaaaaa"])

    def test_no_find_ended_cap_no_call(self):  # A4
        fake = FakeLauncher(caps=("start",), windows=[(LABEL, True)])
        code, ev = self.start_restore(fake)
        self.assertEqual(code, 0)
        self.assertEqual([e[0] for e in fake.events], ["start"])

    def test_retire_order(self):  # 15
        fake = FakeLauncher()
        code, _ = self.retire(fake)
        self.assertEqual(code, 0)
        order = [e for e in fake.events if e[0] != "find_pane"]
        self.assertEqual(order, [("send", f"/rename deprecated {T} #aaaaaaaa"), ("verified",), ("send", "/exit"),
                                 ("alive",), ("rename", f"archived-{LABEL}")])

    HAND = "archived-agentfiles: watchdog question row hook #39f9edea"  # defect of 2026-12-15: it became archived-archived-

    def test_retire_keeps_a_label_that_is_already_archived(self):
        fake = FakeLauncher()
        fake.pane = launchers().Pane(session="proj", window="window:2", label=self.HAND, block="block:2")
        code, out = self.retire(fake)
        self.assertEqual(code, 0)
        self.assertEqual([e for e in fake.events if e[0] == "rename"], [("rename", self.HAND)])
        self.assertNotIn("archived-archived-", out)

    def test_retire_dry_run_names_the_kept_label(self):
        fake = FakeLauncher()
        fake.pane = launchers().Pane(session="proj", window="window:2", label=self.HAND, block="block:2")
        code, out = self.retire(fake, yes=False)
        self.assertEqual(code, 0)
        self.assertNotIn("archived-archived-", out)

    def test_restore_keeps_an_ended_window_that_is_already_archived(self):
        fake = FakeLauncher(windows=[(self.HAND, True)])
        import io
        p = plan(argv=("claude", "--resume", OLD_ID, "-n", f"{T} #aaaaaaaa", "the prompt"))
        p["title"] = f"{T} #aaaaaaaa"
        steps().start(fake, p, p["title"], wait_name=lambda n, t: True, timeout=1, out=io.StringIO(),
                      match=lambda label: True)
        self.assertEqual([e for e in fake.events if e[0] == "rename"], [("rename", self.HAND)])

    def test_rename_not_seen_exit_7(self):  # 16
        fake = FakeLauncher()
        code, _ = self.retire(fake, verified=lambda: False)
        self.assertEqual(code, 7)
        self.assertNotIn("/exit", self.sends(fake))
        self.assertNotIn("rename", [e[0] for e in fake.events])

    def test_process_does_not_end_exit_8(self):  # 17
        fake = FakeLauncher()
        code, _ = self.retire(fake, alive=lambda pid: True)
        self.assertEqual(code, 8)
        self.assertIn("/exit", self.sends(fake))
        self.assertNotIn("rename", [e[0] for e in fake.events])

    def alive_until_1(self, fake):  # the old process ends once "1" is typed into the menu
        return lambda pid: "1" not in self.sends(fake)

    def test_background_menu_exit_and_stop(self):  # bug 1: the menu, the successor no child -> 1, then rename
        fake = FakeLauncher(screen=MENU)
        seen = []
        code, out = self.retire(fake, alive=self.alive_until_1(fake), descends=lambda c, a: seen.append((c, a)))
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(seen, [(5151, 4242)])
        self.assertEqual(self.sends(fake)[-2:], ["/exit", "1"])
        self.assertEqual(self.sends(fake).count("1"), 1)
        self.assertIn(("rename", f"archived-{LABEL}"), fake.events)
        self.assertIn("Exit and stop tasks", out)

    def test_background_menu_successor_is_a_child_exit_10(self):  # it would stop the successor: choose nothing
        fake = FakeLauncher(screen=MENU)
        code, _ = self.retire(fake, alive=lambda pid: True, descends=lambda c, a: True)
        self.assertEqual(code, 10)
        self.assertNotIn("1", self.sends(fake))
        self.assertNotIn("rename", [e[0] for e in fake.events])
        self.assertIn("Background work", self.err.getvalue())

    def test_background_menu_no_successor_pid_exit_10(self):  # unknown: choose nothing
        fake = FakeLauncher(screen=MENU)
        plan = {k: v for k, v in RETIRE.items() if k != "successor_pid"}
        code, _ = self.retire(fake, alive=lambda pid: True, plan=plan)
        self.assertEqual(code, 10)
        self.assertNotIn("1", self.sends(fake))

    def test_no_menu_no_answer(self):  # a slow exit with no menu: wait as before (exit 8)
        fake = FakeLauncher(screen="> ")
        code, _ = self.retire(fake, alive=lambda pid: True)
        self.assertEqual(code, 8)
        self.assertNotIn("1", self.sends(fake))

    def test_no_capture_cap_waits_as_before(self):
        fake = FakeLauncher(caps=("find_pane", "send", "rename"), screen=MENU)
        code, _ = self.retire(fake, alive=lambda pid: True)
        self.assertEqual(code, 8)
        self.assertNotIn(("capture",), fake.events)

    def test_no_pane_exit_9(self):  # 18
        fake = FakeLauncher(pane=False)
        code, _ = self.retire(fake)
        self.assertEqual(code, 9)
        self.assertEqual(self.sends(fake), [])

    def test_dry_run_sends_nothing(self):  # 19
        fake = FakeLauncher()
        code, out = self.retire(fake, yes=False)
        self.assertEqual(code, 0)
        self.assertEqual(self.sends(fake), [])
        self.assertIn(f"/rename deprecated {T} #aaaaaaaa", out)

    def test_no_caps_prints_the_lines(self):  # 20
        fake = FakeLauncher(caps=())
        code, out = self.retire(fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.events, [])
        for line in RETIRE["type"]:
            self.assertIn(line, out)


class TestInputText(unittest.TestCase):
    """rex.input_text: the text in Claude Code's input box, as `rex capture --format=vt` shows it. Grey text that Claude
    Code writes itself (a placeholder, a prompt suggestion) is not text of a person. Formats seen on 2026-12-17:
    placeholder = SGR 2; suggestion = the colour of the hint line (shift+tab to cycle); typed text = no colour code."""
    RULE = "\x1b[0m\x1b[38;2;136;136;136m" + "─" * 30 + "\x1b[0m\r\n"

    def screen(self, box, hint_sgr="38;2;95;95;95", hint=True):
        line = (f"  \x1b[0m\x1b[38;2;255;193;7m⏵⏵ auto mode on\x1b[0m\x1b[{hint_sgr}m (shift+tab to cycle)\x1b[0m"
                if hint else "  \x1b[0m\x1b[38;2;255;193;7m⏵⏵ auto mode on\x1b[0m")
        return "\r\n" * 3 + self.RULE + box + "\r\n" + self.RULE + "  /tmp/x model\r\n" + line

    def text(self, *a, **k):
        from launchers import rex
        return rex.input_text(self.screen(*a, **k))

    def test_an_empty_box(self):
        self.assertEqual(self.text("❯\xa0\x1b[0m"), "")

    def test_a_placeholder_in_sgr_2_is_not_text(self):
        self.assertEqual(self.text('❯\xa0\x1b[0m\x1b[2mTry "how does <filepath> work?"\x1b[0m'), "")

    def test_a_suggestion_in_the_colour_of_the_hint_line_is_not_text(self):  # the line the owner's watchdog captured
        box = "❯ \x1b[0m\x1b[38;2;95;95;95mgo ahead with the handoff\x1b[0m"
        self.assertEqual(self.text(box), "")
        self.assertEqual(self.text(box.replace("❯ ", "❯\xa0")), "")

    def test_the_colour_is_read_from_the_hint_line_not_fixed(self):
        box = "❯\xa0\x1b[0m\x1b[38;2;10;20;30mgo ahead\x1b[0m"
        self.assertEqual(self.text(box, hint_sgr="38;2;10;20;30"), "")
        self.assertEqual(self.text(box, hint_sgr="38;2;95;95;95"), "go ahead")  # another colour: text, so refuse

    def test_the_same_colour_on_a_256_colour_theme(self):
        box = "❯\xa0\x1b[0m\x1b[38;5;244mgo ahead\x1b[0m"
        self.assertEqual(self.text(box, hint_sgr="38;5;244"), "")

    def test_the_prompt_sign_itself_in_the_hint_colour_keeps_the_box(self):
        self.assertEqual(self.text("\x1b[0m\x1b[38;2;95;95;95m❯\xa0go ahead\x1b[0m"), "")

    def test_typed_text_is_text(self):
        self.assertEqual(self.text("❯\xa0typed words"), "typed words")

    def test_typed_text_with_a_grey_completion_is_still_text(self):
        box = "❯\xa0typed words\x1b[0m\x1b[38;2;95;95;95m and a completion\x1b[0m"
        self.assertEqual(self.text(box), "typed words")

    def test_the_box_shows_exactly_the_typed_line_after_typing(self):  # the suggestion goes away when a person types
        self.assertEqual(self.text("❯\xa0/exit"), "/exit")

    def test_no_hint_line_means_no_colour_is_known_so_grey_text_is_text(self):  # the safe default: refuse
        box = "❯\xa0\x1b[0m\x1b[38;2;95;95;95mgo ahead\x1b[0m"
        self.assertEqual(self.text(box, hint=False), "go ahead")

    def test_a_second_text_line_in_the_box_counts(self):
        box = "❯\xa0line one\r\n  line two"
        self.assertEqual(self.text(box), "line one\nline two")

    def test_no_box_is_none(self):
        from launchers import rex
        self.assertIsNone(rex.input_text("just text\r\n"))


if __name__ == "__main__":
    unittest.main()
