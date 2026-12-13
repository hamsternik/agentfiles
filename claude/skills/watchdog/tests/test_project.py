#!/usr/bin/env python3
"""Tests of the project commands of watchdog.py: init, public, and the machine role from the hostname. Use cases 11-13
of docs/local/PLAN-watchdog-skill.md. The decision queue left the watchdog (spec watchdog-dqueue-split: D2, D4);
the machine comes from the hostname, never from the prose of the project part (B10)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "watchdog.py"
sys.path.insert(0, str(HERE.parent / "scripts"))
import project  # noqa: E402

class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.proj = self.root / "myproj"
        self.proj.mkdir()
        subprocess.run(["git", "init", "-q", str(self.proj)], check=True)
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def tearDown(self):
        self._td.cleanup()

    def cli(self, *args, cwd=None):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_PROJECT_DIR")}
        env["PATH"] = f"{self.bin}:/usr/bin:/bin"
        return subprocess.run([sys.executable, str(SCRIPT), *args], text=True, capture_output=True, env=env,
                              cwd=cwd or self.proj)

    def part(self):
        return self.proj / ".claude/docs/prompts/myproj-watchdog.md"

    def exclude(self):
        return self.proj / ".git/info/exclude"


# 11. init never overwrites
class TestInit(Base):
    def test_init_creates_only_the_project_part(self):
        r = self.cli("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.part().is_file())
        self.assertFalse((self.proj / ".claude/docs/decisions").exists())  # the queue: `dqueue init`
        self.assertNotIn("queue", r.stdout)
        self.assertIn("created", r.stdout)
        text = self.part().read_text()
        self.assertNotIn("{{PROJECT}}", text)
        self.assertIn("myproj (watchdog)", text)

    def test_init_again_keeps_the_files(self):
        self.cli("init")
        self.part().write_text(self.part().read_text() + "owner text\n")
        before = self.part().read_bytes()
        r = self.cli("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("kept", r.stdout)
        self.assertEqual(self.part().read_bytes(), before)

    def test_init_refuses_a_folder_with_no_git(self):
        nogit = self.root / "nogit"
        nogit.mkdir()
        r = self.cli("init", "--project-dir", str(nogit))
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((nogit / ".claude").exists())

    def test_init_from_a_sub_folder_uses_the_git_root(self):
        (self.proj / "sub").mkdir()
        r = self.cli("init", cwd=self.proj / "sub")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.part().is_file())


# 12. init --local hides the files from git, once
class TestInitLocal(Base):
    def lines(self, path):
        return [x for x in path.read_text().splitlines() if x and not x.startswith("#")]

    def test_local_adds_the_part_once(self):
        self.cli("init", "--local")
        self.cli("init", "--local")
        lines = self.lines(self.exclude())
        self.assertEqual(lines.count("/.claude/docs/prompts/myproj-watchdog.md"), 1, lines)
        self.assertNotIn("/.claude/docs/decisions/queue.md", lines)
        st = subprocess.run(["git", "-C", str(self.proj), "status", "--porcelain"], text=True, capture_output=True)
        self.assertEqual(st.stdout.strip(), "")

    def test_without_local_no_exclude_line(self):
        self.cli("init")
        text = self.exclude().read_text() if self.exclude().exists() else ""
        self.assertNotIn("watchdog.md", text)

    def test_worktree_uses_the_exclude_file_git_names(self):
        subprocess.run(["git", "-C", str(self.proj), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", "init"], check=True)
        wt = self.root / "wt"
        subprocess.run(["git", "-C", str(self.proj), "worktree", "add", "-q", str(wt), "-b", "wt"], check=True,
                       capture_output=True)
        r = self.cli("init", "--local", cwd=wt)
        self.assertEqual(r.returncode, 0, r.stderr)
        named = subprocess.run(["git", "-C", str(wt), "rev-parse", "--path-format=absolute", "--git-path",
                                "info/exclude"], text=True, capture_output=True).stdout.strip()
        self.assertIn("/.claude/docs/prompts/wt-watchdog.md", Path(named).read_text())
        st = subprocess.run(["git", "-C", str(wt), "status", "--porcelain"], text=True, capture_output=True)
        self.assertEqual(st.stdout.strip(), "")


# 13. public through gh
class TestPublic(Base):
    def gh(self, body):
        p = self.bin / "gh"
        p.write_text("#!/bin/bash\n" + body + "\n")
        p.chmod(0o755)

    def test_public_private_unknown(self):
        for body, want in (("echo PUBLIC", "public"), ("echo PRIVATE", "private"), ("echo INTERNAL", "private"),
                           ("exit 1", "unknown")):
            self.gh(body)
            r = self.cli("public")
            self.assertEqual((r.returncode, r.stdout.strip()), (0, want), body)

    def test_no_gh_is_unknown(self):
        r = self.cli("public")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "unknown"))


# 14. the queue command is gone: `dqueue` owns the queue (spec D4)
class TestNoQueue(Base):
    def test_queue_is_a_usage_error(self):
        r = self.cli("queue", "next-id")
        self.assertEqual(r.returncode, 64, r.stdout)

    def test_help_names_no_queue_command(self):
        r = self.cli("help")
        self.assertNotIn("queue next-id", r.stdout)
        self.assertIn("dqueue", r.stdout)

    def test_project_has_no_queue_api(self):
        for name in ("queue_path", "machines", "QUEUE_LINE", "DEFAULT_QUEUE"):
            self.assertFalse(hasattr(project, name), name)


# 22. the machine role from the hostname (owner rule 2026-11-10, spec B10)
class TestMachine(Base):
    def test_hostname_rule(self):
        for name, want in (("Nikis-MacBook-Pro", "master"), ("agents-macbook-m1", "slave"), ("AGENT", "slave"),
                           ("box-masterslave", "slave"), ("MasterSlave", "slave"), ("ci-runner", "master")):
            with self.subTest(name=name):
                self.assertEqual(project.machine({"WATCHDOG_HOSTNAME": name}), want)

    def test_the_real_hostname_gives_a_role(self):  # scutil on macOS
        self.assertIn(project.machine({}), ("master", "slave"))

    def test_an_empty_hostname_is_an_error(self):
        with self.assertRaises(project.ProjectError) as e:
            project.machine({"WATCHDOG_HOSTNAME": ""})
        self.assertIn("--machine", str(e.exception))


if __name__ == "__main__":
    unittest.main()
