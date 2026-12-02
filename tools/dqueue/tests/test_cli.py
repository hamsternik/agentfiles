"""Use cases 32-35: the JSON form, the usage and file errors, the package API that watchdog.py uses, and the
system Python 3.9 of SM."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from common import BIN, SHELF, TOOL, run

SYSTEM_PYTHON = "/usr/bin/python3"


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.q = self.root / "queue.md"
        self.q.write_text(SHELF)

    def tearDown(self):
        self._td.cleanup()


class Json(Base):
    def test_32_the_full_item_and_the_title_with_no_internal_keys(self):
        self.q.write_text(SHELF.replace("| old open item |", "| **short one** — the long details · Inbox I-20261127-1a2b |"))
        r = run("--file", str(self.q), "list", "--json", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        (d,) = json.loads(r.stdout)
        self.assertEqual(d["title"], "short one")
        self.assertEqual(d["item"], "**short one** — the long details · Inbox I-20261127-1a2b")
        self.assertEqual([k for k in d if k.startswith("_")], [])


class Errors(Base):
    def test_33_usage_errors_are_exit_64(self):
        for args in ((), ("--file", str(self.q)), ("--file", str(self.q), "nonsense"), ("list",)):
            with self.subTest(args=args):
                self.assertEqual(run(*args, cwd=self.root).returncode, 64)

    def test_33_a_missing_file_is_exit_1_with_its_path(self):
        missing = self.root / "nope.md"
        r = run("--file", str(missing), "list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn(str(missing), r.stderr)

    def test_33_a_file_with_no_main_table_is_exit_1(self):
        self.q.write_text("# Decision queue\n\nNo table here.\n")
        r = run("--file", str(self.q), "list", cwd=self.root)
        self.assertEqual(r.returncode, 1)
        self.assertIn("table", r.stderr)


class Api(unittest.TestCase):
    NAMES = ("Queue", "QueueError", "row_title", "age_text", "age_hours", "default_refusal", "title_refusal",
             "item_with_title", "parse_time", "next_id", "read_fresh", "write_refusal", "INBOX_ID",
             "DEFAULT_AFTER_HOURS", "CLOSED_AFTER_DAYS")

    def test_34_the_package_gives_every_name_that_watchdog_py_uses(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import dqueue; "
                "print(' '.join(n for n in sys.argv[2:] if not hasattr(dqueue, n)))")
        r = subprocess.run([sys.executable, "-c", code, str(TOOL), *self.NAMES], text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "", "missing names")


@unittest.skipUnless(os.access(SYSTEM_PYTHON, os.X_OK), "no /usr/bin/python3 on this machine")
class PythonFloor(unittest.TestCase):
    def test_35_every_file_compiles_on_the_system_python(self):
        files = sorted(str(p) for p in (TOOL / "dqueue").rglob("*.py")) + [str(BIN)]
        self.assertIn(str(TOOL / "dqueue" / "__init__.py"), files)
        code = "import sys\nfor f in sys.argv[1:]: compile(open(f, encoding='utf-8').read(), f, 'exec')"
        r = subprocess.run([SYSTEM_PYTHON, "-c", code, *files], text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_35_help_runs_on_the_system_python(self):
        r = subprocess.run([SYSTEM_PYTHON, str(BIN), "--help"], text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        for word in ("--file", "--fresh", "--no-fresh", "--ssh", "list", "ref", "next-id", "add", "decide",
                     "default", "close"):
            self.assertIn(word, r.stdout)


if __name__ == "__main__":
    unittest.main()
