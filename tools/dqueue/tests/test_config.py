"""The project config .dqueue.toml and `dqueue init` (spec dotfiles .claude/docs/specs/watchdog-dqueue-split.md, sections 3-4).

Queue discovery: --file > .dqueue.toml in the git root of the cwd > error. No silent default."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from common import SHELF, TOOL, run

CONFIG = ".dqueue.toml"
DEFAULT_QUEUE = ".claude/docs/queue.md"


class Repo(unittest.TestCase):
    """A temp git repo with one queue file at docs/q.md."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve() / "proj"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.q = self.root / "docs" / "q.md"
        self.q.parent.mkdir()
        self.q.write_text(SHELF)
        self.exclude = self.root / ".git" / "info" / "exclude"

    def tearDown(self):
        self._td.cleanup()

    def config(self, text):
        (self.root / CONFIG).write_text(text)

    def excluded_lines(self):
        return self.exclude.read_text().splitlines() if self.exclude.exists() else []


class Discovery(Repo):
    def test_config_gives_the_queue_path(self):
        self.config('file = "docs/q.md"\n')
        r = run("next-id", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "D67")

    def test_config_is_found_from_a_subfolder(self):
        self.config('file = "docs/q.md"\n')
        sub = self.root / "a" / "b"
        sub.mkdir(parents=True)
        r = run("list", cwd=sub)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("D62", r.stdout)

    def test_file_flag_wins_over_the_config(self):
        self.config('file = "docs/missing.md"\n')
        r = run("--file", str(self.q), "next-id", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "D67")

    def test_file_flag_works_with_no_config_and_no_repo(self):
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "q.md"
            q.write_text(SHELF)
            r = run("--file", str(q), "next-id", cwd=d)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_config_is_exit_1_with_the_fix(self):
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"no {CONFIG} in {self.root}", r.stderr)
        self.assertIn("dqueue init --file", r.stderr)

    def test_no_repo_and_no_file_flag_is_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            r = run("list", cwd=d)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not in a git repo", r.stderr)
        self.assertIn("--file", r.stderr)

    def test_config_with_a_missing_queue_file_is_exit_1(self):
        self.config('file = "docs/missing.md"\n')
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no queue file", r.stderr)
        self.assertIn("docs/missing.md", r.stderr)

    def test_toml_syntax_error_is_exit_1(self):
        self.config('file = "docs/q.md\n')
        r = run("list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{CONFIG}:", r.stderr)

    def test_schema_errors_are_exit_1(self):
        cases = {
            "": '"file" is missing',
            "file = 3\n": '"file" must be a string',
            'file = ""\n': '"file" must not be empty',
            'file = "/abs/q.md"\n': '"file" must be relative',
            'file = "../q.md"\n': '"file" must stay in the project',
            'file = "docs/../../q.md"\n': '"file" must stay in the project',
            'file = "docs/q.md"\nowner = "me"\n': 'unknown key "owner"',
        }
        for text, why in cases.items():
            with self.subTest(text=text):
                self.config(text)
                r = run("list", cwd=self.root)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(f"{CONFIG}: {why}", r.stderr)


class Init(Repo):
    def setUp(self):
        super().setUp()
        self.q.unlink()

    def test_init_creates_the_config_and_the_queue_at_the_default_path(self):
        r = run("init", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / CONFIG).read_text().count(f'file = "{DEFAULT_QUEUE}"'), 1)
        queue = self.root / DEFAULT_QUEUE
        self.assertEqual(queue.read_text(), (TOOL / "templates" / "queue.md").read_text())
        self.assertIn(f"created  {self.root / CONFIG}", r.stdout)
        self.assertIn(f"created  {queue}", r.stdout)

    def test_init_queue_works_at_once(self):
        run("init", cwd=self.root)
        r = run("next-id", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "D01")

    def test_init_file_flag_sets_the_path(self):
        r = run("init", "--file", "docs/q.md", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('file = "docs/q.md"', (self.root / CONFIG).read_text())
        self.assertTrue(self.q.is_file())

    def test_init_keeps_an_existing_queue(self):
        self.q.write_text(SHELF)
        r = run("init", "--file", "docs/q.md", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.q.read_text(), SHELF)
        self.assertIn(f"kept     {self.q}", r.stdout)

    def test_init_twice_keeps_both_files(self):
        run("init", cwd=self.root)
        before = (self.root / CONFIG).read_text()
        r = run("init", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / CONFIG).read_text(), before)
        self.assertIn(f"kept     {self.root / CONFIG}", r.stdout)
        self.assertIn(f"kept     {self.root / DEFAULT_QUEUE}", r.stdout)

    def test_init_does_not_touch_git(self):
        before = self.excluded_lines()
        run("init", cwd=self.root)
        self.assertEqual(self.excluded_lines(), before)

    def test_init_local_only_excludes_the_config_once(self):
        run("init", "--local-only", cwd=self.root)
        r = run("init", "--local-only", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.excluded_lines().count(f"/{CONFIG}"), 1)
        self.assertNotIn(f"/{DEFAULT_QUEUE}", self.excluded_lines())
        out = subprocess.run(["git", "-C", str(self.root), "status", "--porcelain", "--untracked-files=all"],
                             text=True, capture_output=True).stdout
        self.assertNotIn(CONFIG, out)
        self.assertIn(DEFAULT_QUEUE, out)

    def test_init_then_local_only_keeps_the_config_and_excludes_it(self):
        run("init", "--file", "docs/q.md", cwd=self.root)
        before = (self.root / CONFIG).read_text()
        r = run("init", "--local-only", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / CONFIG).read_text(), before)
        self.assertIn(f"/{CONFIG}", self.excluded_lines())
        self.assertIn(f"excluded /{CONFIG}", r.stdout)

    def test_init_with_another_file_on_an_existing_config_is_exit_1(self):
        run("init", "--file", "docs/q.md", cwd=self.root)
        before = (self.root / CONFIG).read_text()
        r = run("init", "--file", "other/q.md", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{CONFIG} already names docs/q.md: edit it", r.stderr)
        self.assertEqual((self.root / CONFIG).read_text(), before)
        self.assertFalse((self.root / "other").exists())

    def test_init_from_a_subfolder_writes_at_the_git_root(self):
        sub = self.root / "a"
        sub.mkdir()
        r = run("init", cwd=sub)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.root / CONFIG).is_file())
        self.assertFalse((sub / CONFIG).exists())

    def test_init_file_flag_is_checked_like_the_config(self):
        r = run("init", "--file", "../q.md", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn('"file" must stay in the project', r.stderr)
        self.assertFalse((self.root / CONFIG).exists())

    def test_init_takes_its_own_file_flag_only(self):
        r = run("--file", "docs/q.md", "init", cwd=self.root)
        self.assertEqual(r.returncode, 64)
        self.assertIn("dqueue init --file", r.stderr)
        self.assertFalse((self.root / CONFIG).exists())

    def test_init_outside_a_repo_is_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            r = run("init", cwd=d)
            self.assertFalse((Path(d) / CONFIG).exists())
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
