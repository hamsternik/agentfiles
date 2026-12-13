#!/usr/bin/env python3
"""Tests of `watchdog.py whatsup`: the watchdog sessions, the git state, the Inbox outbox. No decision queue: the
agent runs `dqueue list` itself (spec D2, B12).
Use case 24 of docs/local/PLAN-watchdog-skill.md."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_frontends import FrontBase  # noqa: E402

def git(*args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


class TestWhatsup(FrontBase):
    def setUp(self):
        super().setUp()
        git("init", "-q", str(self.proj))
        git("-C", str(self.proj), "commit", "-q", "--allow-empty", "-m", "one")
        remote = self.root / "remote.git"
        git("init", "-q", "--bare", str(remote))
        git("-C", str(self.proj), "remote", "add", "origin", str(remote))
        git("-C", str(self.proj), "push", "-q", "-u", "origin", "HEAD")
        git("-C", str(self.proj), "commit", "-q", "--allow-empty", "-m", "two, not pushed")
        (self.proj / "dirty.txt").write_text("x")
        self.restorable()  # a stopped watchdog session of proj
        self.af = self.root / "af"
        self.af.write_text("#!/bin/sh\nprintf 'role=master\\nurl=u\\noutbox=2\\noutbox_oldest=-\\nsending=0\\n'\n")
        self.af.chmod(0o755)

    def whatsup(self):
        return self.cli("whatsup", "--project-dir", str(self.proj),
                        extra={"WATCHDOG_AF": str(self.af), "WATCHDOG_NOW": "2026-11-26T12:00:00Z"})

    def test_all_parts(self):
        r = self.whatsup()
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("proj (watchdog-master) #aaaaaaaa", out)      # the sessions
        self.assertIn("not running", out)
        self.assertNotIn("Queue", out)                               # no queue part (dqueue list)
        self.assertIn("1 commit not pushed", out)                    # git
        self.assertIn("1 file changed", out)                         # dirty.txt
        self.assertIn("Inbox: 2 changes wait in the outbox", out)    # the Inbox

    def test_a_queue_file_is_not_read(self):
        q = self.proj / ".claude/docs/decisions/queue.md"
        q.parent.mkdir(parents=True)
        q.write_text("| id | opened | item | scope | default if no answer | owner | status |\n|---|---|---|---|---|---|---|\n"
                     "| D01 | 2026-11-26 08:00 UTC | first open | a | A | owner | open |\n")
        r = self.whatsup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("D01", r.stdout)


if __name__ == "__main__":
    unittest.main()
