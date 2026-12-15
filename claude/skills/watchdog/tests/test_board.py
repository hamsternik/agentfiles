#!/usr/bin/env python3
"""Tests of the board model: `watchdog.py note`, `watchdog.py board`, the registration of a work session by `start`,
the board part of `whatsup`, and the work-session case of the Stop hook (owner 2026-12-15, "the watchdog becomes a
silent control board").

The state file is `<main repo>/.claude/watchdog/board.json` (git-excluded). One row per work session: its state
(working / needs you / done / blocked), its open D-ids (dqueue rows whose owner is the session id) and its last result.
The other machine: `--ssh HOST` reads its board file (read-only); `--queue-ssh HOST` reads the queue over ssh."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_frontends import FrontBase  # noqa: E402
from test_watchdog import wd  # noqa: E402

SESSION = "11112222-3333-4444-5555-666677778888"
SHORT = SESSION[:8]
OTHER = "99990000-3333-4444-5555-666677778888"
NOW = "2026-12-15T12:00:00Z"


class BoardBase(FrontBase):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q", str(self.proj)], check=True)
        self.board_file = self.proj / ".claude/watchdog/board.json"
        # fake dqueue and ssh on PATH: they log their argv and print canned output
        self.dq_rows = []
        self.dq_log = self.root / "dqueue.log"
        self.ssh_log = self.root / "ssh.log"
        self.ssh_out = self.root / "ssh.out"
        self.stub("dqueue", f"printf '%s\\n' \"$*\" >> {self.dq_log}\ncat {self.root / 'dq.json'}\n")
        self.stub("ssh", f"printf '%s\\n' \"$*\" >> {self.ssh_log}\ncat {self.ssh_out}\n")
        (self.root / "dq.json").write_text("[]")

    def stub(self, name, body):
        p = self.bin / name
        p.write_text(f"#!/bin/sh\n{body}")
        p.chmod(0o755)

    def queue(self, *rows):
        (self.root / "dq.json").write_text(json.dumps(list(rows)))

    def row(self, did, title, owner, status="open"):
        return {"id": did, "opened": "2026-12-15 12:05 UTC", "item": title, "scope": "", "default": "A",
                "owner": owner, "status": status, "title": title}

    def run_(self, *args, **kw):
        extra = {"WATCHDOG_NOW": NOW, "HOME": str(self.root), **kw.pop("extra", {})}
        return self.cli(*args, "--project-dir", str(self.proj), extra=extra, **kw)

    def note(self, session=SESSION, *args):
        r = self.run_("note", "--session", session, *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def data(self):
        return json.loads(self.board_file.read_text())


class TestNote(BoardBase):
    def test_note_writes_the_state_file(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        s = self.data()["sessions"][SESSION]
        self.assertEqual((s["title"], s["state"]), ("data load", "working"))

    def test_note_updates_state_result_and_question(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.note(SESSION, "--state", "needs-you", "--question", "Which load order?")
        s = self.data()["sessions"][SESSION]
        self.assertEqual((s["title"], s["state"], s["question"]), ("data load", "needs-you", "Which load order?"))
        self.note(SESSION, "--state", "done", "--result", "merged abc1234")
        s = self.data()["sessions"][SESSION]
        self.assertEqual((s["state"], s["result"]), ("done", "merged abc1234"))

    def test_the_file_is_git_excluded(self):
        self.note(SESSION, "--state", "working")
        r = subprocess.run(["git", "-C", str(self.proj), "status", "--porcelain"], text=True, capture_output=True)
        self.assertNotIn("watchdog", r.stdout)

    def test_a_worktree_writes_to_the_main_repo(self):
        subprocess.run(["git", "-C", str(self.proj), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        wt = self.root / "wt"
        subprocess.run(["git", "-C", str(self.proj), "worktree", "add", "-q", "-b", "b", str(wt)], check=True)
        r = self.cli("note", "--session", SESSION, "--state", "working", "--project-dir", str(wt))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.board_file.is_file())
        self.assertFalse((wt / ".claude/watchdog/board.json").exists())

    def test_a_wrong_state_is_a_usage_error(self):
        r = self.run_("note", "--session", SESSION, "--state", "sleeping")
        self.assertEqual(r.returncode, 64)

    def test_a_broken_file_is_refused_not_overwritten(self):
        self.board_file.parent.mkdir(parents=True)
        self.board_file.write_text("{not json")
        r = self.run_("note", "--session", SESSION, "--state", "working")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.board_file.read_text(), "{not json")


class TestBoard(BoardBase):
    def board(self, *args):
        r = self.run_("board", *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def rows(self, *args):
        return json.loads(self.board("--json", *args))["rows"]

    def test_empty_board(self):
        self.assertIn("no work session", self.board())

    def test_one_table_with_state_and_result(self):
        self.note(SESSION, "--title", "data load", "--state", "done", "--result", "merged abc1234")
        out = self.board()
        for want in ("data load", f"#{SHORT}", "done", "merged abc1234"):
            self.assertIn(want, out)
        self.assertEqual(len([x for x in out.splitlines() if "data load" in x]), 1)

    def test_working_session_shows_busy_or_idle_of_its_live_entry(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.live(SESSION, f"data load #{SHORT}")
        (r,) = self.rows()
        self.assertEqual((r["state"], r["running"]), ("working", "idle"))

    def test_a_session_that_does_not_run_is_marked(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        (r,) = self.rows()
        self.assertEqual(r["running"], "not running")

    def test_an_open_row_of_the_session_makes_needs_you_with_the_d_id(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.queue(self.row("D12", "load of the test data", SHORT), self.row("D13", "other", OTHER[:8]))
        (r,) = self.rows()
        self.assertEqual(r["state"], "needs you")
        self.assertEqual(r["dids"], ["D12"])
        self.assertIn(f"needs you: #{SHORT}, D12", self.board())

    def test_the_owner_may_hold_the_full_session_id(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.queue(self.row("D12", "x", SESSION))
        self.assertEqual(self.rows()[0]["dids"], ["D12"])

    def test_a_decided_row_is_not_open(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.queue(self.row("D12", "x", SHORT, status="decided 2026-12-15: A"))
        (r,) = self.rows()
        self.assertEqual((r["state"], r["dids"]), ("working", []))

    def test_needs_you_by_note_shows_before_the_row_exists(self):
        self.note(SESSION, "--title", "data load", "--state", "needs-you", "--question", "Which load order?")
        (r,) = self.rows()
        self.assertEqual((r["state"], r["dids"], r["question"]), ("needs you", [], "Which load order?"))
        self.assertIn(f"needs you: #{SHORT}", self.board())

    def test_blocked(self):
        self.note(SESSION, "--title", "data load", "--state", "blocked", "--result", "no disk space")
        self.assertEqual(self.rows()[0]["state"], "blocked")

    def test_the_queue_is_read_with_json_and_the_ssh_host(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.board("--queue-ssh", "slave")
        self.assertIn("--fresh --ssh slave list --all --json", self.dq_log.read_text())

    def test_no_queue_ssh_reads_the_local_queue(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.board()
        self.assertIn("list --all --json", self.dq_log.read_text())
        self.assertNotIn("--ssh", self.dq_log.read_text())

    def test_an_unreadable_queue_is_said_not_hidden(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.stub("dqueue", "echo boom >&2\nexit 2\n")
        r = self.run_("board")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("queue not read", r.stdout)

    def test_the_other_machine_is_read_over_ssh_and_marked(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.ssh_out.write_text(json.dumps({"sessions": {OTHER: {"title": "crawler", "state": "done",
                                                                  "result": "merged def5678",
                                                                  "updated": "2026-12-15T11:00:00Z"}}}))
        rows = self.rows("--ssh", "slave")
        self.assertEqual({(r["machine"], r["title"]) for r in rows},
                         {("master", "data load"), ("slave", "crawler")})
        argv = self.ssh_log.read_text().strip()
        self.assertIn("slave cat ~/", argv)
        self.assertIn(".claude/watchdog/board.json", argv)

    def test_the_remote_command_has_no_quotes_or_shell_syntax(self):
        """It must parse in fish and sh (CLAUDE.md): a plain `cat ~/path`."""
        self.ssh_out.write_text(json.dumps({"sessions": {}}))
        self.board("--ssh", "slave")
        cmd = self.ssh_log.read_text().strip().split(" ", 1)[1]
        self.assertRegex(cmd, r"^cat ~/[A-Za-z0-9._/-]+$")

    def test_an_unreachable_other_machine_is_said(self):
        self.stub("ssh", "exit 255\n")
        r = self.run_("board", "--ssh", "slave")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("slave: board not read", r.stdout)

    def test_a_missing_remote_file_is_an_empty_board(self):
        self.stub("ssh", "echo 'cat: no such file' >&2\nexit 1\n")
        r = self.run_("board", "--ssh", "slave")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("board not read", r.stdout)

    def test_a_remote_row_gets_its_d_id_from_the_queue_too(self):
        self.ssh_out.write_text(json.dumps({"sessions": {OTHER: {"title": "crawler", "state": "working"}}}))
        self.queue(self.row("D20", "x", OTHER[:8]))
        rows = self.rows("--ssh", "slave")
        self.assertEqual([r["dids"] for r in rows if r["machine"] == "slave"], [["D20"]])


class TestFollowUp(BoardBase):
    """Owner's defects of 2026-12-15 (the watchdog registered 8 sessions with short ids)."""

    def rows(self, *args):
        r = self.run_("board", "--json", *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["rows"]

    # 1. a short id works for note and for the process match
    def test_a_short_id_matches_the_live_session(self):
        self.note(SHORT, "--title", "data load", "--state", "working")
        self.live(SESSION, f"data load #{SHORT}")
        (r,) = self.rows()
        self.assertEqual(r["running"], "idle")

    def test_a_full_id_after_a_short_id_is_the_same_row(self):
        self.note(SHORT, "--title", "data load", "--state", "working")
        self.note(SESSION, "--state", "done", "--result", "ok")
        self.assertEqual(list(self.data()["sessions"]), [SESSION])
        self.assertEqual(self.data()["sessions"][SESSION]["title"], "data load")

    def test_a_short_id_finds_the_full_entry(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.note(SHORT, "--state", "done", "--result", "ok")
        self.assertEqual(list(self.data()["sessions"]), [SESSION])
        self.assertEqual(self.data()["sessions"][SESSION]["state"], "done")

    def test_an_ambiguous_short_id_is_refused(self):
        self.note(SESSION, "--state", "working")
        self.note(SHORT + "-aaaa-bbbb-cccc-dddddddddddd", "--state", "working")
        r = self.run_("note", "--session", SHORT, "--state", "done")
        self.assertEqual(r.returncode, 1)
        self.assertIn("ambiguous", r.stderr)

    def test_the_stop_hook_finds_a_short_id_entry(self):
        import board
        self.note(SHORT, "--state", "working")
        self.assertTrue(board.is_work_session(str(self.proj), SESSION))
        self.assertFalse(board.is_work_session(str(self.proj), OTHER))

    # 2. the question is in the "needs you" row
    def test_the_question_shows_even_with_an_older_result(self):
        self.note(SESSION, "--title", "data load", "--state", "done", "--result", "step 1 merged")
        self.note(SESSION, "--state", "needs-you", "--question", "Which load order?")
        out = self.run_("board").stdout
        self.assertIn("Which load order?", out)
        self.assertNotIn("step 1 merged", out)

    def test_a_row_of_the_queue_gives_the_question_when_the_note_has_none(self):
        self.note(SESSION, "--title", "data load", "--state", "working")
        self.queue(self.row("D12", "load order of the test data", SHORT))
        (r,) = self.rows()
        self.assertIn("D12", r["question"])
        self.assertIn("load order of the test data", self.run_("board").stdout)

    # 3. the way out of "needs you": the owner decided the row of the session
    def queue_all(self, *rows):
        self.queue(*rows)

    def test_a_decided_row_after_the_note_ends_needs_you(self):
        self.note(SESSION, "--title", "data load", "--state", "needs-you", "--question", "Which order?")
        self.queue(self.row("D12", "order", SHORT, status="decided 2026-12-15: A"))
        (r,) = self.rows()
        self.assertEqual((r["state"], r["dids"]), ("working", []))

    def test_a_decided_row_from_before_the_note_does_not_end_it(self):
        row = self.row("D10", "old", SHORT, status="decided 2026-12-14: A")
        row["opened"] = "2026-12-14 09:00 UTC"
        self.note(SESSION, "--title", "data load", "--state", "needs-you", "--question", "Which order?")
        self.queue(row)
        (r,) = self.rows()
        self.assertEqual(r["state"], "needs you")

    def test_an_open_row_keeps_needs_you(self):
        self.note(SESSION, "--title", "data load", "--state", "needs-you", "--question", "Which order?")
        self.queue(self.row("D12", "order", SHORT), self.row("D11", "older", SHORT, status="decided 2026-12-15: A"))
        (r,) = self.rows()
        self.assertEqual((r["state"], r["dids"]), ("needs you", ["D12"]))

    def test_the_watchdog_can_note_another_session_back_to_working(self):
        self.note(SESSION, "--title", "data load", "--state", "needs-you", "--question", "Which order?")
        self.note(SHORT, "--state", "working")
        self.assertEqual(self.rows()[0]["state"], "working")

    # 4. a failed registration in `start` is visible and stops the start
    def test_start_refuses_when_the_board_file_is_broken(self):
        self.board_file.parent.mkdir(parents=True)
        self.board_file.write_text("{nope")
        r = self.run_("start", "--model", "claude-sonnet-5-5", "--title", "data load", "--first-prompt", "Do it.")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("board", r.stderr)
        self.assertIn("not started", r.stderr)
        self.assertEqual(self.execs(), [])


class TestStartNoProjectFolder(BoardBase):
    """tests/watchdog-frontend-rex.test.sh starts work sessions for a project folder that does not exist (a stub run):
    there is no board to write to, so `start` goes on and writes nothing (it must not create the folder)."""

    def test_a_missing_project_folder_is_not_created_and_does_not_stop_start(self):
        gone = self.root / "home/u/Developer/proj"
        r = self.cli("start", "--model", "claude-sonnet-5-5", "--title", "data load", "--first-prompt", "Do it.",
                     "--project-dir", str(gone), "--frontend", "desktop", extra={"WATCHDOG_NOW": NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(gone.exists())
        self.assertIn("data load", r.stdout)


class TestStartRegisters(BoardBase):
    def setUp(self):
        super().setUp()
        self.part = self.proj / ".claude/docs/prompts/proj-watchdog.md"

    def start(self, *extra, **kw):
        return self.run_("start", "--model", "claude-sonnet-5-5", *extra, **kw)

    def test_a_work_session_is_registered_working(self):
        r = self.start("--title", "data load", "--first-prompt", "Do it.", "--frontend", "terminal")
        self.assertEqual(r.returncode, 0, r.stderr)
        (run,) = self.execs()
        sid = run["argv"][1]
        s = self.data()["sessions"][sid]
        self.assertEqual((s["title"], s["state"]), ("data load", "working"))

    def test_dry_run_and_json_register_nothing(self):
        self.start("--title", "data load", "--first-prompt", "Do it.", "--dry-run")
        self.start("--title", "data load", "--first-prompt", "Do it.", "--json")
        self.assertFalse(self.board_file.exists())

    def test_a_watchdog_is_not_registered(self):
        self.start("--title", "watchdog (proj:master)")
        self.assertFalse(self.board_file.exists())

    def test_the_work_prompt_has_the_talk_here_lines(self):
        p = wd.DONE_BLOCK.lower()
        for must in ("talk to the owner in this window", "dqueue add", "--owner", "your session id",
                     "watchdog.py note", "then stop", "one line", "done", "blocked"):
            self.assertIn(must, p)

    def test_the_prompt_names_the_session_id(self):
        r = self.start("--title", "data load", "--first-prompt", "Do it.", "--json")
        d = json.loads(r.stdout)
        self.assertIn(f"Your session id: {d['session']}", d["argv"][-1])

    def test_the_prompt_does_not_send_the_owner_to_the_watchdog(self):
        self.assertNotIn("dialog open", wd.DONE_BLOCK)


class TestWhatsupHasTheBoard(BoardBase):
    def test_whatsup_prints_the_board(self):
        self.note(SESSION, "--title", "data load", "--state", "done", "--result", "merged abc1234")
        r = self.run_("whatsup", extra={"WATCHDOG_AF": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("data load", r.stdout)
        self.assertIn("merged abc1234", r.stdout)


if __name__ == "__main__":
    unittest.main()
