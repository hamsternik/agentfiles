#!/usr/bin/env python3
"""Tests of `watchdog.py start` (the title from the project folder and the machine from the hostname rule) and of the
removed `new`. Use cases 1-4 and 10 of docs/local/PLAN-watchdog-skill.md. The classes TestWorkSession and below: the
work-session cases 1-7 of gap G2, option A (the owner chose it, 2026-11-27)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_frontends import FrontBase  # noqa: E402
from test_watchdog import Base, OLD_ID, PROJECT, wd  # noqa: E402

WORK = "data load"
BRIEF = "Fix the queue test. Send proj (watchdog) one line only: at the end or when blocked."

MACHINES = ("## Machines\n\n| Machine | Checkout | Reach | Notes |\n|---|---|---|---|\n"
            "| master | ~/x | ssh | |\n| slave | ~/x | ssh | |\n\n## Report\n")


class StartBase(FrontBase):
    def setUp(self):
        super().setUp()
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.proj)], check=True)  # the watchdog form needs a git root
        self.part = self.proj / ".claude/docs/prompts/proj-watchdog.md"
        self.part.parent.mkdir(parents=True)
        self.part.write_text("# proj (watchdog)\n\n## Machines\n\n| Machine | Checkout | Reach | Notes |\n"
                             "|---|---|---|---|\n| <master or slave> | | | |\n\n## Report\n")

    def start(self, *extra):
        return self.cli("start", "--model", "claude-opus-5-5", "--project-dir", str(self.proj), "--json", *extra)


# 1. one machine: "watchdog (<project>:<machine>) #<id>", ALWAYS with the machine (owner 2026-12-11)
ONE = ("## Machines\n\n| Machine | Checkout | Reach | Notes |\n|---|---|---|---|\n| slave | ~/x | ssh | |\n\n## Report\n")


class TestOneMachine(StartBase):
    def host(self, name, *extra):
        r = self.cli("start", "--model", "claude-opus-5-5", "--project-dir", str(self.proj), "--json", *extra,
                     extra={"WATCHDOG_HOSTNAME": name})
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        return d["name"].rsplit(" #", 1)[0]

    def test_title_and_name_with_the_machine_given(self):
        r = self.start("--machine", "master")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertRegex(d["name"], r"^watchdog \(proj:master\) #[0-9a-f]{8}$")
        self.assertEqual(d["name"], f"watchdog (proj:master) #{d['session'][:8]}")
        self.assertEqual(d["window_label"], f"watchdog (proj:master) #{d['session'][:8]}")

    # the hostname rule (owner 2026-11-10, spec B10): "agent" or "masterslave" in the name, any case, is the slave
    def test_hostname_rule(self):
        for name, machine in (("Nikis-MacBook-Pro", "master"), ("test-mac", "master"), ("agents-macbook-m1", "slave"),
                              ("AGENT-mini", "slave"), ("my-MasterSlave-box", "slave"), ("master", "master")):
            with self.subTest(name=name):
                self.assertEqual(self.host(name), f"watchdog (proj:{machine})")

    def test_machine_flag_wins_over_the_hostname(self):
        self.assertEqual(self.host("agents-macbook-m1", "--machine", "master"), "watchdog (proj:master)")
        self.assertEqual(self.host("Nikis-MacBook-Pro", "--machine", "slave"), "watchdog (proj:slave)")

    def test_the_machines_table_of_the_prompt_is_not_read(self):  # prose is not data (spec section 1)
        text = self.part.read_text()
        self.part.write_text(text[:text.index("## Machines")] + ONE)  # lists only the slave
        self.assertEqual(self.host("Nikis-MacBook-Pro"), "watchdog (proj:master)")
        self.part.write_text(text[:text.index("## Machines")] + MACHINES)  # lists two machines
        self.assertEqual(self.host("Nikis-MacBook-Pro"), "watchdog (proj:master)")

    def test_no_prompt_file_still_starts(self):
        self.part.unlink()
        self.assertEqual(self.host("agents-macbook-m1"), "watchdog (proj:slave)")

    def test_unknown_machine_is_usage(self):
        r = self.start("--machine", "laptop")
        self.assertEqual(r.returncode, 64)
        self.assertIn("master or slave", r.stderr)

    def test_bad_machine_name_is_usage(self):
        self.assertEqual(self.start("--machine", "a b").returncode, 64)

    def test_first_prompt_runs_the_project_part(self):
        d = json.loads(self.start("--machine", "master").stdout)
        self.assertTrue(d["argv"][-1].startswith("Run .claude/docs/prompts/proj-watchdog.md."), d["argv"][-1])

    def test_first_prompt_wins(self):  # start has no --prompt-file (D160): a prompt file goes in by name
        d = json.loads(self.start("--machine", "master", "--first-prompt", "Read docs/x.md first.").stdout)
        self.assertTrue(d["argv"][-1].startswith("Read docs/x.md first."), d["argv"][-1])


# 3. a live session of the title: refused
class TestRefused(StartBase):
    def test_live_title_exit_2(self):
        self.live("cccccccc-1111-2222-3333-444444444444", "watchdog (proj:master) #cccccccc")
        r = self.start("--machine", "master")
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertEqual(self.execs(), [])

    # 4. Fable only on the owner's word
    def test_fable_exit_4(self):
        r = self.cli("start", "--model", "claude-fable-5-2", "--project-dir", str(self.proj), "--json", "--machine", "master")
        self.assertEqual(r.returncode, 4)
        r = self.cli("start", "--model", "claude-fable-5-2", "--project-dir", str(self.proj), "--json",
                     "--machine", "master", "--owner-said-fable")
        self.assertEqual(r.returncode, 0, r.stderr)


# Regression 2026-11-27: `start --frontend rex --dry-run` started a real Rex session in the wrong folder.
class TestDryRunNeverActs(StartBase):
    def test_rex_dry_run_makes_no_rex_call(self):
        log = self.root / "rex.log"
        stub = self.bin / "rex"
        stub.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\necho '{{}}'\n")
        stub.chmod(0o755)
        for fe in ("rex", "desktop", "terminal"):
            r = self.cli("start", "--model", "claude-opus-5-5", "--project-dir", str(self.proj), "--frontend", fe,
                         "--machine", "master", "--dry-run", claudecode="1")
            self.assertEqual(r.returncode, 0, f"{fe}: {r.stderr}")
            self.assertIn("claude --session-id", r.stdout, fe)
        self.assertFalse(log.exists(), log.read_text() if log.exists() else "")
        self.assertEqual(self.execs(), [])


class TestProjectFromCwd(StartBase):
    def test_no_project_dir_is_the_git_root_of_the_cwd(self):
        """The parent folder has transcripts (old default: the nearest folder with transcripts) and
        CLAUDE_PROJECT_DIR names another project: start still takes the git root of the cwd."""
        import subprocess
        from test_watchdog import context
        subprocess.run(["git", "init", "-q", str(self.proj)], check=True)
        (self.projects / context.project_slug(str(self.root))).mkdir(parents=True, exist_ok=True)
        (self.proj / "sub").mkdir()
        r = self.cli("start", "--model", "claude-opus-5-5", "--json", "--machine", "slave", cwd=self.proj / "sub",
                     extra={"CLAUDE_PROJECT_DIR": str(self.root / "elsewhere"), "PWD": str(self.proj / "sub")})
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(Path(d["project_dir"]).resolve(), self.proj.resolve())
        self.assertTrue(d["name"].startswith("watchdog (proj:slave) #"), d["name"])


# Guard (owner, 2026-11-27): the watchdog form of start runs only in the git root of a project.
class TestGitRootGuard(StartBase):
    def test_a_parent_folder_with_no_git_is_refused(self):
        """Like ~/Developer/_work: no repo, but it holds the project folders (and transcripts)."""
        from test_watchdog import context
        (self.projects / context.project_slug(str(self.root))).mkdir(parents=True, exist_ok=True)
        r = self.cli("start", "--model", "claude-opus-5-5", cwd=self.root, extra={"PWD": str(self.root)})
        self.assertEqual(r.returncode, 64, r.stdout + r.stderr)
        self.assertIn("git root", r.stderr)
        self.assertEqual(self.execs(), [])

    def test_a_sub_folder_given_as_project_dir_is_refused(self):
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.proj)], check=True)
        (self.proj / "sub").mkdir()
        r = self.cli("start", "--model", "claude-opus-5-5", "--project-dir", str(self.proj / "sub"), "--json")
        self.assertEqual(r.returncode, 64)
        self.assertIn("git root", r.stderr)

    def test_the_git_root_is_accepted(self):
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.proj)], check=True)
        r = self.cli("start", "--model", "claude-opus-5-5", "--json", "--machine", "master", cwd=self.proj,
                     extra={"PWD": str(self.proj)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(json.loads(r.stdout)["project_dir"]).resolve(), self.proj.resolve())


# G2 1, 2: a work session gets only its prompt; "watchdog" in a title marks a watchdog, as in retire
class TestWorkSession(StartBase):
    def prompt(self, *extra):
        r = self.start("--title", WORK, *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["argv"][-1]

    def test_the_first_prompt_and_the_done_block(self):
        p = self.prompt("--first-prompt", BRIEF)
        self.assertTrue(p.startswith(BRIEF + "\n\n"), p)
        self.assertTrue(p.endswith(wd.DONE_BLOCK), p)

    def test_the_prompt_file_and_the_done_block(self):
        p = self.prompt("--first-prompt", "Read docs/x.md first.")
        self.assertTrue(p.startswith("Read docs/x.md first.\n\n"), p)
        self.assertTrue(p.endswith(wd.DONE_BLOCK), p)

    def test_no_prompt_stays_empty(self):
        r = self.start("--title", WORK)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(wd.DONE_BLOCK, json.loads(r.stdout)["argv"][-1])

    def test_done_block_text(self):
        """The commit is part of the job; the push follows the project's push policy (owner 2026-12-15)."""
        b = wd.DONE_BLOCK
        for must in ("Done =", "make test", "make lint", "commit", "without asking", "push policy", "CLAUDE.md",
                     "only on the owner's word", "its `--push` needs the same word", "force-push", "--no-verify",
                     "domain or requirement gap", "database write", "site request", "delete", "budget number"):
            self.assertIn(must, b)
        self.assertNotIn("Ask for the commit", b)
        self.assertNotIn("no commit", b.lower())


# G2 3, 6: a watchdog keeps the successor text (retire waits for its `ready`)
class TestWatchdogKeepsTheText(StartBase):
    def test_each_watchdog_title(self):
        titles = (["--machine", "master"], ["--title", "x (watchdog)"], ["--title", "x (watchdog-slave)"],
                  ["--title", "watchdog (x:master)"])
        for title in titles:
            with self.subTest(title=title):
                r = self.start(*title, "--first-prompt", BRIEF)
                self.assertEqual(r.returncode, 0, r.stderr)
                d = json.loads(r.stdout)
                self.assertTrue(d["argv"][-1].startswith(BRIEF), d["argv"][-1])
                self.assertIn(f"ready --session {d['session']}", d["argv"][-1])
                self.assertIn("wake-ups", d["argv"][-1])

    def test_a_named_watchdog_with_no_prompt_runs_the_project_part(self):
        d = json.loads(self.start("--title", "x (watchdog)").stdout)
        self.assertTrue(d["argv"][-1].startswith("Run .claude/docs/prompts/proj-watchdog.md."), d["argv"][-1])
        self.assertIn("ready --session", d["argv"][-1])


# G2 4: a hand-off keeps the text, also for a work session
class TestWorkHandoff(Base):
    def test_successor_of_a_work_session(self):
        self.session(OLD_ID, "u1", "2026-11-24T10:00:00Z", title=f"{WORK} #aaaaaaaa", model="claude-sonnet-5-5")
        self.live(OLD_ID, f"{WORK} #aaaaaaaa")
        r = self.cli("handoff", "--title", WORK, "--handoff-file", "h.md", "--project-dir", PROJECT, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        new = json.loads(r.stdout)["new"]
        for part in ("Read h.md first", f"ready --session {new['session']}", f"archive --session {OLD_ID}"):
            self.assertIn(part, new["argv"][-1])


# G2 5: Desktop gets the same short prompt
class TestWorkDesktop(StartBase):
    def desktop(self, *extra):
        return self.cli("start", "--model", "claude-opus-5-5", "--project-dir", str(self.proj), "--title", WORK,
                        "--frontend", "desktop", *extra, claudecode="1")

    def test_prompt_gets_the_done_block_only(self):
        r = self.desktop("--first-prompt", BRIEF)
        self.assertEqual(r.returncode, 0, r.stderr)
        p = json.loads(r.stdout)["prompt"]
        self.assertTrue(p.startswith(f"{BRIEF}\n\nYour session id: "), p)
        self.assertTrue(p.endswith(f"\n\n{wd.DONE_BLOCK}"), p)

    # G2 7: Desktop cannot start a session with no prompt
    def test_no_prompt_is_refused(self):
        r = self.desktop()
        self.assertEqual((r.returncode, r.stdout), (64, ""), r.stderr)
        self.assertIn("--first-prompt", r.stderr)


# G2 7: a work session with no prompt starts empty (never with the watchdog's project part)
class TestWorkNoPrompt(StartBase):
    def line(self, d, *more):
        return ["claude", "--session-id", d["session"], "--model", "claude-opus-5-5", "-n", d["name"],
                "--remote-control", d["name"], *more]

    def test_no_prompt_argument(self):
        for extra in ([], ["--first-prompt", "  "]):
            with self.subTest(extra=extra):
                r = self.start("--title", WORK, *extra)
                self.assertEqual(r.returncode, 0, r.stderr)
                d = json.loads(r.stdout)
                self.assertEqual(d["argv"], self.line(d))

    def test_the_flags_stay(self):
        d = json.loads(self.start("--title", WORK, "--effort", "high").stdout)
        self.assertEqual(d["argv"], self.line(d, "--effort", "high"))

    def test_the_terminal_runs_claude_with_no_prompt(self):
        r = self.cli("start", "--model", "claude-opus-5-5", "--project-dir", str(self.proj), "--title", WORK)
        self.assertEqual(r.returncode, 0, r.stderr)
        argv = self.execs()[0]["argv"]
        self.assertEqual(argv[-2], "--remote-control", argv)


# 10. `new` is gone: usage with a hint
class TestNewRemoved(StartBase):
    def test_new_is_usage_with_a_hint(self):
        r = self.cli("new", "--title", "x (watchdog)", "--model", "claude-opus-5-5")
        self.assertEqual(r.returncode, 64)
        self.assertIn("start", r.stderr)


if __name__ == "__main__":
    unittest.main()
