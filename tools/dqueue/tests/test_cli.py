"""Use cases 32-34: the JSON form, the usage and file errors, and the package API. Case 35 (the system Python 3.9)
is replaced by the uv pin (test_config.UvPin, spec B1)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from common import SHELF, TOOL, run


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
        for args in ((), ("--file", str(self.q)), ("--file", str(self.q), "nonsense")):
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


if __name__ == "__main__":
    unittest.main()
