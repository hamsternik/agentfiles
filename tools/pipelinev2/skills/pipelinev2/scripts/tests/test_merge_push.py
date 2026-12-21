"""merge pushes only with --push (use cases 47-51, D18 A, Nikita 2026-12-21): merge alone never changes origin."""
import sys
import unittest

sys.path.insert(0, __file__.rsplit("/tests/", 1)[0] + "/tests")
from test_pipelinev2 import Repo, fp, git  # noqa: E402


def origin_main(root):
    return git(root, "ls-remote", "origin", "refs/heads/main").split()[0]


class MergePush(Repo):
    def verified(self):
        self.start_with_fix()
        self.assertEqual(self.verify().returncode, 0)
        return origin_main(self.root)

    def test_47_merge_alone_leaves_origin_unchanged_and_names_the_push_command(self):
        before = self.verified()
        r = fp(self.root, "merge", "bug")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(origin_main(self.root), before)
        self.assertNotEqual(git(self.root, "rev-parse", "main"), before)      # merged locally
        self.assertIn("a + b", (self.root / "calc.py").read_text())
        self.assertIn("NOT pushed", r.stdout)
        self.assertIn(f"git -C {self.root.resolve()} push origin main", r.stdout)
        self.assertFalse(self.wt.exists())

    def test_48_merge_with_push_pushes_main(self):
        before = self.verified()
        r = fp(self.root, "merge", "bug", "--push")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotEqual(origin_main(self.root), before)
        self.assertEqual(origin_main(self.root), git(self.root, "rev-parse", "main"))
        self.assertNotIn("NOT pushed", r.stdout)

    def test_49_push_with_no_upstream_is_refused_before_the_merge(self):
        self.verified()
        git(self.root, "branch", "--unset-upstream", "main")
        main = git(self.root, "rev-parse", "main")
        r = fp(self.root, "merge", "bug", "--push")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("no upstream", r.stderr)
        self.assertEqual(git(self.root, "rev-parse", "main"), main)
        self.assertTrue(self.wt.exists())

    def test_50_a_push_that_fails_exits_1_and_keeps_the_local_merge(self):
        before = self.verified()
        hook = self.tmp / "origin.git" / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        r = fp(self.root, "merge", "bug", "--push")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("PUSH FAILED", r.stdout)
        self.assertEqual(origin_main(self.root), before)
        self.assertNotEqual(git(self.root, "rev-parse", "main"), before)

    def test_51_a_recheck_after_main_moved_does_not_push(self):
        before = self.verified()
        (self.root / "new.py").write_text("N = 1\n")
        git(self.root, "add", "new.py")
        git(self.root, "commit", "-q", "-m", "main moved")
        r = fp(self.root, "merge", "bug")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("re-check", r.stdout)
        self.assertEqual(origin_main(self.root), before)


if __name__ == "__main__":
    unittest.main()
