"""No checkout has main (the shared checkout is on another branch): the pipeline still works (use cases 31-32).
2026-12-14 shelf-crawl: one session left the shared checkout on a branch, and start/verify/merge all refused."""
import sys
import unittest

sys.path.insert(0, __file__.rsplit("/tests/", 1)[0] + "/tests")
from test_pipelinev2 import Repo, fp, git  # noqa: E402


class NoMainCheckout(Repo):
    def leave_main(self):
        git(self.root, "checkout", "-q", "-b", "other-work")
        (self.root / "notes.txt").write_text("another session's uncommitted work\n")

    def test_31_start_verify_and_status_work_without_a_main_checkout(self):
        self.leave_main()
        self.start_with_fix()
        self.assertEqual(self.verify().returncode, 0)
        self.assertEqual(self.verdict()["result"], "pass")
        r = fp(self.root, "status", "bug")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_32_merge_uses_a_temporary_main_checkout_and_leaves_the_shared_one(self):
        self.start_with_fix()
        self.leave_main()
        other_head = git(self.root, "rev-parse", "HEAD")
        self.assertEqual(self.verify().returncode, 0)
        r = fp(self.root, "merge", "bug", "--push")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(git(self.root, "log", "-1", "--format=%P", "main").split()), 2)     # --no-ff on main
        self.assertIn("a + b", git(self.root, "show", "main:calc.py"))
        git(self.root, "fetch", "-q")
        self.assertEqual(git(self.root, "rev-parse", "main"), git(self.root, "rev-parse", "origin/main"))
        self.assertEqual(git(self.root, "rev-parse", "--abbrev-ref", "HEAD"), "other-work")       # shared checkout kept
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), other_head)
        self.assertEqual((self.root / "notes.txt").read_text(), "another session's uncommitted work\n")
        self.assertNotIn("refs/heads/main", git(self.root, "worktree", "list", "--porcelain"))   # temp checkout gone
        self.assertFalse(self.wt.exists())


if __name__ == "__main__":
    unittest.main()
