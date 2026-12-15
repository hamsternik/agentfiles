"""Tests of `watchdog.py dqueue record`, the Stop hook that makes each decision question of a watchdog a dqueue row
(rules.md, rule 3), and of its install by `watchdog.py guard --install`.

The hook reads the Stop JSON on stdin. Block: exit 0, `{"decision": "block", "reason": ...}` on stdout. Pass: exit 0, no
output. The last message of the turn must ask a decision question; the turn must hold no `dqueue add|decide|default`
call and no SendMessage (the hand-off to the queue writer)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_guard import Base, MATCHER, SCRIPT, SID, WATCHDOG  # noqa: E402

sys.path.insert(0, str(HERE.parent / "scripts"))
from guard import STOP_COMMAND  # noqa: E402


def text(s):
    return {"type": "text", "text": s}


def bash(command):
    return {"type": "tool_use", "name": "Bash", "input": {"command": command}}


def entry(role, blocks):
    return {"type": role, "message": {"role": role, "content": blocks}}


class StopBase(Base):
    def setUp(self):
        super().setUp()
        self.live(WATCHDOG)

    def write(self, lines):
        p = self.projects / f"{SID}-stop.jsonl"
        p.write_text("".join(json.dumps(x) + "\n" for x in lines))
        return p

    def turn(self, last, tools=(), before=()):
        """A transcript: an old turn (`before`), the owner's message, tool calls, then the last assistant message."""
        lines = list(before) + [entry("user", "go on")]
        for t in tools:
            lines += [entry("assistant", [t]), entry("user", [{"type": "tool_result", "content": "ok"}])]
        lines.append(entry("assistant", [text(last)]))
        return self.write(lines)

    def stop(self, transcript, **extra):
        data = {"session_id": SID, "hook_event_name": "Stop", "cwd": str(self.proj),
                "transcript_path": str(transcript), **extra}
        return subprocess.run([sys.executable, str(SCRIPT), "dqueue", "record"], input=json.dumps(data), text=True,
                              capture_output=True, env=self.env(), cwd=self.root)

    def assertBlocked(self, r, msg=None):
        self.assertEqual(r.returncode, 0, f"{msg}: {r.stderr}")
        out = json.loads(r.stdout)
        self.assertEqual(out["decision"], "block", msg)
        self.assertIn("dqueue add", out["reason"], msg)
        self.assertIn("rule 3", out["reason"], msg)

    def assertPass(self, r, msg=None):
        self.assertEqual((r.returncode, r.stdout), (0, ""), f"{msg}: {r.stderr}")


class TestDetector(StopBase):
    def test_table(self):
        rows = [  # (last message, blocked)
            ("Done.\n\nDo you want the shorter form?", True),
            ("I checked.\n\nDo you approve the plan?", True),
            ("Should I merge the branch now?", True),
            ("Should the cache be stored in **sqlite** or a **JSON file**?", True),  # found by the e2e eval
            ("Should we keep the old name?", True),
            ("Should anything else wait?", False),  # not a decision form: a false negative is fine
            ("Options A and B.\n\nWhich option do you pick?", True),
            ("**Do you accept D-less default?**", True),
            ("> Do you want me to start the sub-agent?", True),
            ("Do you need a deeper explanation?", False),  # rule 15
            ("The test passed. Do you need a deeper explanation?", False),
            ("Do you want D12 to stay open?", False),  # names an existing D-id
            ("Which option do you pick for D07?", False),
            ("Do you want the plan?\n\nI wait for the answer.", False),  # the last paragraph is not a question
            ("Done. The file is ready.", False),
            ("The reason is simple: should I wonder?\n\nThen I stop.", False),
            ("", False),
        ]
        for last, blocked in rows:
            with self.subTest(last=last):
                r = self.stop(self.turn(last))
                (self.assertBlocked if blocked else self.assertPass)(r, last)


class TestPass(StopBase):
    QUESTION = "Do you approve the plan?"

    def test_stop_hook_active_passes(self):
        self.assertPass(self.stop(self.turn(self.QUESTION), stop_hook_active=True))

    def test_dqueue_add_in_the_turn_passes(self):
        for cmd in ('dqueue add --title "x" --item "q" --default "y"', "cd /p && dqueue decide D04 yes",
                    "dqueue default D04", "/Users/x/bin/dqueue add --title t"):
            with self.subTest(cmd=cmd):
                self.assertPass(self.stop(self.turn(self.QUESTION, [bash(cmd)])), cmd)

    def test_other_dqueue_calls_do_not_pass(self):
        self.assertBlocked(self.stop(self.turn(self.QUESTION, [bash("dqueue list"), bash("echo dqueue")])))

    def test_a_dqueue_call_of_an_older_turn_does_not_pass(self):
        before = [entry("user", "old"), entry("assistant", [bash("dqueue add --title t")])]
        self.assertBlocked(self.stop(self.turn(self.QUESTION, before=before)))

    def test_send_message_to_the_queue_writer_passes(self):
        send = {"type": "tool_use", "name": "SendMessage", "input": {"to": "watchdog", "message": "add the row"}}
        self.assertPass(self.stop(self.turn(self.QUESTION, [send])))

    def test_a_work_session_passes(self):
        self.live("data load #1a2b3c4d")
        self.assertPass(self.stop(self.turn(self.QUESTION)))

    def test_a_sub_agent_passes(self):
        self.assertPass(self.stop(self.turn(self.QUESTION), agent_id="a1"))

    def test_bad_input_passes(self):
        self.assertPass(self.stop(self.projects / "missing.jsonl"))
        r = subprocess.run([sys.executable, str(SCRIPT), "dqueue", "record"], input="{ not json", text=True,
                           capture_output=True, env=self.env(), cwd=self.root)
        self.assertPass(r)


class TestRegisteredWorkSession(StopBase):
    """A work session that `start` registered on the board: its decision question needs a dqueue row (add --owner) or
    `watchdog.py note --state needs-you` (owner 2026-12-15; the queue can be on the other machine)."""
    QUESTION = "Which load order do you pick?"

    def setUp(self):
        super().setUp()
        self.live("data load #0a1b2c3d")
        f = self.proj / ".claude/watchdog/board.json"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"sessions": {SID: {"title": "data load", "state": "working"}}}))

    def test_a_question_without_a_record_is_blocked(self):
        r = self.stop(self.turn(self.QUESTION))
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["decision"]), (0, "block"), r.stderr)
        for must in ("dqueue add", "--owner <your session id>", "watchdog.py note", "--state needs-you"):
            self.assertIn(must, out["reason"])

    def test_dqueue_add_passes(self):
        self.assertPass(self.stop(self.turn(self.QUESTION, [bash('dqueue add --title t --item q --default A --owner 0a1b2c3d')])))

    def test_note_needs_you_passes(self):
        for cmd in ('python3 ~/.claude/skills/watchdog/scripts/watchdog.py note --session 0a1b --state needs-you --question "q"',
                    "watchdog.py note --state=needs-you --session x"):
            with self.subTest(cmd=cmd):
                self.assertPass(self.stop(self.turn(self.QUESTION, [bash(cmd)])), cmd)

    def test_other_notes_do_not_pass(self):
        for cmd in ("watchdog.py note --session x --state done --result ok", "watchdog.py board"):
            with self.subTest(cmd=cmd):
                self.assertEqual(json.loads(self.stop(self.turn(self.QUESTION, [bash(cmd)])).stdout)["decision"], "block")

    def test_send_message_does_not_pass_for_a_work_session(self):
        send = {"type": "tool_use", "name": "SendMessage", "input": {"to": "watchdog", "message": "done"}}
        self.assertEqual(json.loads(self.stop(self.turn(self.QUESTION, [send])).stdout)["decision"], "block")

    def test_a_second_stop_and_a_question_with_a_d_id_pass(self):
        self.assertPass(self.stop(self.turn(self.QUESTION), stop_hook_active=True))
        self.assertPass(self.stop(self.turn("Do you want D12 to stay open?")))

    def test_a_session_not_on_the_board_passes(self):
        (self.proj / ".claude/watchdog/board.json").write_text(json.dumps({"sessions": {}}))
        self.assertPass(self.stop(self.turn(self.QUESTION)))

    def test_a_broken_board_file_passes(self):
        (self.proj / ".claude/watchdog/board.json").write_text("{nope")
        self.assertPass(self.stop(self.turn(self.QUESTION)))


class TestInstallStop(StopBase):
    def setUp(self):
        super().setUp()
        self.settings = self.proj / ".claude/settings.local.json"
        self.settings.parent.mkdir()

    def install(self):
        return subprocess.run([sys.executable, str(SCRIPT), "guard", "--install", "--settings", str(self.settings)],
                              text=True, capture_output=True, env=self.env(), cwd=self.root)

    def stops(self):
        data = json.loads(self.settings.read_text())
        return [h["command"] for g in data["hooks"].get("Stop", []) for h in g["hooks"] if h.get("command") == STOP_COMMAND]

    def test_a_new_file_gets_both_hooks_once(self):
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "added"), r.stderr)
        self.assertEqual(len(self.stops()), 1)
        self.install()
        self.assertEqual(len(self.stops()), 1)

    def test_a_file_with_only_the_guard_is_upgraded(self):
        from guard import HOOK_COMMAND
        self.settings.write_text(json.dumps({"hooks": {"PreToolUse": [
            {"matcher": MATCHER, "hooks": [{"type": "command", "command": HOOK_COMMAND, "timeout": 10}]}]}}))
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "updated"), r.stderr)
        self.assertEqual(len(self.stops()), 1)
        self.assertEqual(len(list(self.settings.parent.glob("settings.local.json.bak-*"))), 1)
        self.assertEqual(self.install().stdout.strip(), "present")

    def test_other_stop_hooks_stay(self):
        other = {"hooks": [{"type": "command", "command": "other"}]}
        self.settings.write_text(json.dumps({"hooks": {"Stop": [other]}}))
        self.install()
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["hooks"]["Stop"][0], other)
        self.assertEqual(len(self.stops()), 1)

    OLD = 'f="$HOME/.claude/skills/watchdog/scripts/watchdog.py"; [ ! -f "$f" ] || "$f" stop-hook'

    def commands(self):
        data = json.loads(self.settings.read_text())
        return [h["command"] for g in data["hooks"]["Stop"] for h in g["hooks"]]

    def old_entry(self):
        return {"matcher": "*", "hooks": [{"type": "command", "command": self.OLD, "timeout": 10}]}

    def test_the_old_stop_hook_command_is_replaced(self):  # a settings file installed before the rename
        self.settings.write_text(json.dumps({"hooks": {"Stop": [self.old_entry()]}}))
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "updated"), r.stderr)
        self.assertEqual(self.commands(), [STOP_COMMAND])
        self.assertEqual(self.install().stdout.strip(), "present")

    def test_the_old_and_the_new_command_leave_one_entry(self):  # the state after the first install on a rename
        new = {"matcher": "*", "hooks": [{"type": "command", "command": STOP_COMMAND, "timeout": 10}]}
        other = {"hooks": [{"type": "command", "command": "other"}]}
        self.settings.write_text(json.dumps({"hooks": {"Stop": [other, self.old_entry(), new]}}))
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "updated"), r.stderr)
        self.assertEqual(self.commands(), ["other", STOP_COMMAND])
        self.assertEqual(len(list(self.settings.parent.glob("settings.local.json.bak-*"))), 1)

    def test_an_old_entry_beside_other_hooks_keeps_them(self):
        entry = {"matcher": "*", "hooks": [{"type": "command", "command": "other"},
                                           {"type": "command", "command": self.OLD}]}
        self.settings.write_text(json.dumps({"hooks": {"Stop": [entry]}}))
        self.install()
        self.assertEqual(self.commands(), ["other", STOP_COMMAND])

    def test_the_stop_command_runs_through_the_launcher(self):
        self.assertIn('"$f" dqueue record', STOP_COMMAND)
        self.assertNotIn("python3", STOP_COMMAND)


if __name__ == "__main__":
    unittest.main()
