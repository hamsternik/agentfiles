"""pipelinev2 verify: a repro that cannot start on main is not "fails on main" (use cases 47-50, Nikita 2026-12-18, B).

47. main exit 2 (usage error), branch exit 0 -> FAIL, reason "cannot start on main (exit 2)".
48. main exit 127 (command not found) -> FAIL, same reason.
49. main exit 4, 5, 126 (pytest usage error, no tests, not runnable) -> FAIL for each.
50. main exit 1 (a normal test failure) -> PASS, as before.
"""
import sys
import unittest

sys.path.insert(0, __file__.rsplit("/tests/", 1)[0])
from test_pipelinev2 import Repo, fp, git  # noqa: E402


class ReproExitOnMain(Repo):
    def start_with_main_exit(self, code):
        """The fix of calc.py, and a repro that exits `code` on main (add is wrong) and 0 on the branch."""
        r = fp(self.root, "start", "bug", "--by", "builder-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        git(self.wt, "config", "user.email", "t@t")
        git(self.wt, "config", "user.name", "t")
        self.commit_wt("repro.py", f"import sys\nfrom calc import add\nsys.exit(0 if add(2, 2) == 4 else {code})\n",
                       "repro")
        self.commit_wt("calc.py", "def add(a, b):\n    return a + b\n", "fix")
        r = fp(self.root, "repro", "bug", "--file", "repro.py", "--", sys.executable, "repro.py")
        self.assertEqual(r.returncode, 0, r.stderr)

    def assert_cannot_start(self, code):
        self.start_with_main_exit(code)
        self.assertNotEqual(self.verify().returncode, 0)
        v = self.verdict()
        self.assertEqual(v["result"], "fail")
        self.assertEqual(v["repro"]["main_exit"], code)
        self.assertIn(f"cannot start on main (exit {code})", " ".join(v["reasons"]))

    def test_47_usage_error_on_main_fails_the_verdict(self):
        self.assert_cannot_start(2)

    def test_48_command_not_found_on_main_fails_the_verdict(self):
        self.assert_cannot_start(127)

    def test_49_other_cannot_start_codes_fail_the_verdict(self):
        for code in (4, 5, 126):
            with self.subTest(code=code):
                self.tearDown()
                self.setUp()
                self.assert_cannot_start(code)

    def test_50_normal_failure_on_main_still_passes(self):
        self.start_with_main_exit(1)
        r = self.verify()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.verdict()["result"], "pass")


if __name__ == "__main__":
    unittest.main()
