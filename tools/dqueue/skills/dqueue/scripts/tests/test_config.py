"""The project directory .dqueue/ and `dqueue init` (spec dotfiles .claude/docs/specs/watchdog-dqueue-split.md, 6a).

.dqueue/config.toml (tracked, no keys now), .dqueue/.gitignore (tracked, `*.local.*`), and one queue per clone:
queue.md (tracked, `dqueue init`) or queue.local.md (ignored, `dqueue init --local-only`).
Queue discovery: --file > the one queue in .dqueue/ at the git root > error with the fix. No silent default."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from common import SHELF, TOOL, run

DIR = ".dqueue"


class Repo(unittest.TestCase):
    """A temp git repo."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve() / "proj"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.d = self.root / DIR
        self.exclude = self.root / ".git" / "info" / "exclude"

    def tearDown(self):
        self._td.cleanup()

    def make(self, queue="queue.md", config="# dqueue\n", text=SHELF):
        self.d.mkdir(exist_ok=True)
        if config is not None:
            (self.d / "config.toml").write_text(config)
        if queue:
            (self.d / queue).write_text(text)

    def git_status(self, *flags):
        return subprocess.run(["git", "-C", str(self.root), "status", "--porcelain", "--untracked-files=all", *flags],
                              text=True, capture_output=True).stdout


class Discovery(Repo):
    def test_a_tracked_queue(self):
        self.make("queue.md")
        r = run("next-id", cwd=self.root)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "D67"), r.stderr)

    def test_a_local_queue(self):
        self.make("queue.local.md")
        r = run("next-id", cwd=self.root)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "D67"), r.stderr)

    def test_found_from_a_subfolder(self):
        self.make()
        sub = self.root / "a" / "b"
        sub.mkdir(parents=True)
        r = run("list", cwd=sub)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("D62", r.stdout)

    def test_two_queues_is_exit_1(self):
        self.make("queue.md")
        self.make("queue.local.md")
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("two queues in .dqueue/: keep one", r.stderr)

    def test_no_dqueue_dir_is_exit_1_with_the_fix(self):
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"no .dqueue/ in {self.root}", r.stderr)
        self.assertIn("dqueue init", r.stderr)
        self.assertIn("--local-only", r.stderr)

    def test_an_old_dqueue_toml_names_the_move(self):
        (self.root / ".dqueue.toml").write_text('file = "docs/q.md"\n')
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn(".dqueue.toml is the old config", r.stderr)

    def test_no_queue_in_the_dir_is_exit_1(self):
        self.make(queue=None)
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no queue in .dqueue/", r.stderr)

    def test_no_config_is_exit_1(self):
        self.make(config=None)
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no .dqueue/config.toml", r.stderr)
        self.assertIn("dqueue init", r.stderr)

    def test_file_flag_wins(self):
        self.make("queue.md", text="no table\n")
        other = self.root / "other.md"
        other.write_text(SHELF)
        r = run("--file", str(other), "next-id", cwd=self.root)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "D67"), r.stderr)

    def test_file_flag_works_with_no_repo(self):
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "q.md"
            q.write_text(SHELF)
            r = run("--file", str(q), "next-id", cwd=d)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_repo_and_no_file_flag_is_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            r = run("list", cwd=d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not in a git repo", r.stderr)
        self.assertIn("--file", r.stderr)

    def test_config_with_comments_only_is_ok(self):
        self.make(config="# a comment\n\n")
        self.assertEqual(run("list", cwd=self.root).returncode, 0)

    def test_toml_syntax_error_is_exit_1(self):
        self.make(config='x = "open\n')
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn(".dqueue/config.toml:", r.stderr)

    def test_every_key_is_unknown_now(self):
        for text, key in (('file = "q.md"\n', "file"), ('owner = "me"\n', "owner")):
            with self.subTest(key=key):
                self.make(config=text)
                r = run("list", cwd=self.root)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f'.dqueue/config.toml: unknown key "{key}"', r.stderr)


class Init(Repo):
    def test_init_writes_the_config_the_ignore_file_and_a_tracked_queue(self):
        r = run("init", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in ("config.toml", ".gitignore", "queue.md"):
            self.assertIn(f"created  {self.d / name}", r.stdout)
        self.assertEqual((self.d / ".gitignore").read_text(), "*.local.*\n")
        self.assertEqual((self.d / "queue.md").read_text(), (TOOL.parent / "templates" / "queue.md").read_text())
        status = self.git_status()
        for name in ("config.toml", ".gitignore", "queue.md"):
            self.assertIn(f"{DIR}/{name}", status)
        self.assertFalse(self.exclude.exists() and DIR in self.exclude.read_text())

    def test_init_local_only_writes_an_ignored_queue(self):
        r = run("init", "--local-only", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"created  {self.d / 'queue.local.md'}", r.stdout)
        self.assertFalse((self.d / "queue.md").exists())
        status = self.git_status()
        self.assertIn(f"{DIR}/config.toml", status)
        self.assertIn(f"{DIR}/.gitignore", status)
        self.assertNotIn("queue.local.md", status)
        self.assertIn(f"!! {DIR}/queue.local.md", self.git_status("--ignored"))
        self.assertFalse(self.exclude.exists() and DIR in self.exclude.read_text())

    def test_the_queue_works_at_once(self):
        for flags in ((), ("--local-only",)):
            with self.subTest(flags=flags):
                subprocess.run(["rm", "-rf", str(self.d)], check=True)
                run("init", *flags, cwd=self.root)
                r = run("next-id", cwd=self.root)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, "D01"), r.stderr)

    def test_init_twice_keeps_every_file(self):
        run("init", cwd=self.root)
        (self.d / "queue.md").write_text(SHELF)
        r = run("init", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in ("config.toml", ".gitignore", "queue.md"):
            self.assertIn(f"kept     {self.d / name}", r.stdout)
        self.assertEqual((self.d / "queue.md").read_text(), SHELF)

    def test_one_queue_per_clone(self):
        for first, second, there in ((), ("--local-only",), "queue.md"), (("--local-only",), (), "queue.local.md"):
            with self.subTest(first=first):
                subprocess.run(["rm", "-rf", str(self.d)], check=True)
                run("init", *first, cwd=self.root)
                r = run("init", *second, cwd=self.root)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"one queue per clone: .dqueue/{there} exists", r.stderr)
                self.assertEqual(sorted(p.name for p in self.d.glob("queue*")), [there])

    def test_an_ignore_file_without_the_rule_gets_it(self):
        self.d.mkdir()
        (self.d / ".gitignore").write_text("notes.txt\n")
        r = run("init", "--local-only", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.d / ".gitignore").read_text(), "notes.txt\n*.local.*\n")
        self.assertIn(f"updated  {self.d / '.gitignore'}", r.stdout)
        self.assertNotIn("queue.local.md", self.git_status())

    def test_init_from_a_subfolder_writes_at_the_git_root(self):
        sub = self.root / "a"
        sub.mkdir()
        r = run("init", cwd=sub)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.d / "config.toml").is_file())
        self.assertFalse((sub / DIR).exists())

    def test_init_has_no_file_flag(self):
        for args in (("--file", "q.md", "init"), ("init", "--file", "q.md")):
            with self.subTest(args=args):
                r = run(*args, cwd=self.root)
                self.assertEqual(r.returncode, 64, r.stdout)
                self.assertFalse(self.d.exists())

    def test_init_outside_a_repo_is_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            r = run("init", cwd=d)
            self.assertFalse((Path(d) / DIR).exists())
        self.assertEqual(r.returncode, 1)
        self.assertIn("not in a git repo", r.stderr)


class UvPin(unittest.TestCase):
    """The launcher runs through uv with a pinned Python (spec B1), not on the system Python."""

    def test_launcher_runs_through_uv_with_python_3_15(self):
        text = (TOOL / "bin" / "dqueue").read_text()
        first = text.splitlines()[0]
        self.assertTrue(first.startswith("#!/usr/bin/env -S ") and first.endswith(" uv run --script"), first)
        # a short PATH (launchd, cron, hooks) still finds a Homebrew or user uv
        for d in ("/opt/homebrew/bin", "/usr/local/bin", "${HOME}/.local/bin"):
            self.assertIn(d, first)
        self.assertIn("# /// script\n# requires-python = \"==3.15.*\"\n# dependencies = []\n# ///\n", text)


if __name__ == "__main__":
    unittest.main()
