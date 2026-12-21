"""PR mode: a project that says `pipelinev2_finish: pr` in .agent/project.yaml (or the command `pr`) ends a fix with a
pull request, never with a push to main (use cases 33-40). A stub `gh` on PATH and a bare origin: no network."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, __file__.rsplit("/tests/", 1)[0] + "/tests")
from test_pipelinev2 import TOOL, Repo, git  # noqa: E402

GH = """#!/bin/sh
echo "$@" | tr '\n' ' ' >> "$GH_LOG"; echo >> "$GH_LOG"
[ -n "$GH_FAIL" ] && { echo "gh: boom" >&2; exit 1; }
echo "https://example.invalid/o/r/pull/7"
"""


class PrMode(Repo):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        gh = self.bin / "gh"
        gh.write_text(GH)
        gh.chmod(0o755)
        self.gh_log = self.tmp / "gh.log"
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", GH_LOG=str(self.gh_log))

    def run_tool(self, *args, fail=False):
        env = dict(self.env, **({"GH_FAIL": "1"} if fail else {}))
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=self.root, capture_output=True, text=True,
                              env=env)

    def gh_calls(self):
        return self.gh_log.read_text().splitlines() if self.gh_log.exists() else []

    def set_mode(self, value):
        (self.root / ".agent").mkdir(exist_ok=True)
        (self.root / ".agent" / "project.yaml").write_text(f"name: x\npipelinev2_finish: {value}\n")
        git(self.root, "add", ".agent")
        git(self.root, "commit", "-q", "-m", "mode")
        git(self.root, "push", "-q", "origin", "main")

    def verified(self):
        self.start_with_fix()
        self.assertEqual(self.verify().returncode, 0)

    def origin_heads(self):
        return git(self.root, "ls-remote", "--heads", "origin")

    def test_33_pr_pushes_the_branch_opens_a_pr_and_leaves_main(self):
        self.verified()
        main_before = git(self.root, "rev-parse", "main")
        r = self.run_tool("pr", "bug")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(self.root, "rev-parse", "main"), main_before)
        self.assertEqual(git(self.root, "rev-parse", "origin/main"), main_before)
        self.assertIn("refs/heads/fix/bug", self.origin_heads())
        (call,) = self.gh_calls()
        self.assertTrue(call.startswith("pr create"), call)
        self.assertIn("--base main", call)
        self.assertIn("--head fix/bug", call)
        self.assertIn("pipelinev2 verdict: pass by verifier-1", call)
        self.assertIn("https://example.invalid/o/r/pull/7", r.stdout)
        self.assertFalse(self.wt.exists())                                       # removed after the PR exists

    def test_34_gh_failure_keeps_the_worktree_and_reports_failure(self):
        self.verified()
        r = self.run_tool("pr", "bug", fail=True)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("gh: boom", r.stdout + r.stderr)
        self.assertTrue(self.wt.exists())

    def test_35_no_verdict_is_refused_and_nothing_is_pushed(self):
        self.start_with_fix()
        r = self.run_tool("pr", "bug")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.gh_calls(), [])
        self.assertNotIn("fix/bug", self.origin_heads())

    def test_36_failed_verdict_is_refused(self):
        self.start_with_fix(fix=False)
        self.verify()
        r = self.run_tool("pr", "bug")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.gh_calls(), [])

    def test_37_branch_moved_after_the_verdict_is_refused(self):
        self.verified()
        self.commit_wt("other.py", "OK = True  # moved\n", "moved")
        r = self.run_tool("pr", "bug")
        self.assertEqual(r.returncode, 2)
        self.assertIn("moved", r.stderr)
        self.assertEqual(self.gh_calls(), [])

    def test_38_base_moved_after_the_verdict_is_refused(self):
        self.verified()
        (self.root / "n.txt").write_text("x\n")
        git(self.root, "add", "n.txt")
        git(self.root, "commit", "-q", "-m", "main moved")
        r = self.run_tool("pr", "bug")
        self.assertEqual(r.returncode, 2)
        self.assertIn("main moved", r.stderr)
        self.assertEqual(self.gh_calls(), [])

    def test_39_merge_in_a_pr_project_opens_a_pr_instead(self):
        self.set_mode("pr")
        self.verified()
        main_before = git(self.root, "rev-parse", "main")
        r = self.run_tool("merge", "bug")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(self.root, "rev-parse", "main"), main_before)
        self.assertEqual(len(self.gh_calls()), 1)

    def test_40_merge_stays_the_default_and_merge_mode_merges(self):
        for mode in (None, "merge"):
            with self.subTest(mode=mode):
                self.tearDown()
                self.setUp()
                if mode:
                    self.set_mode(mode)
                self.verified()
                r = self.run_tool("merge", "bug")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(len(git(self.root, "log", "-1", "--format=%P", "main").split()), 2)
                self.assertEqual(self.gh_calls(), [])

    def test_52_merge_in_a_pr_project_never_pushes_main(self):
        for flags in ((), ("--push",)):
            with self.subTest(flags=flags):
                self.tearDown()
                self.setUp()
                self.set_mode("pr")
                self.verified()
                main_before = git(self.root, "rev-parse", "main")
                r = self.run_tool("merge", "bug", *flags)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(git(self.root, "rev-parse", "main"), main_before)
                self.assertIn(f"{main_before}\trefs/heads/main", self.origin_heads())
                self.assertIn("refs/heads/fix/bug", self.origin_heads())
                self.assertEqual(len(self.gh_calls()), 1)

    def test_41_missing_gh_exits_1_and_keeps_the_worktree(self):
        self.verified()
        nogh = self.tmp / "nogh"
        nogh.mkdir()
        (nogh / "git").symlink_to(subprocess.check_output(["which", "git"], text=True).strip())
        env = dict(self.env, PATH=str(nogh))
        r = subprocess.run([sys.executable, str(TOOL), "pr", "bug"], cwd=self.root, capture_output=True, text=True,
                           env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("gh", r.stderr)
        self.assertTrue(self.wt.exists())

    def test_42_unknown_finish_value_is_refused(self):
        self.set_mode("squash")
        self.verified()
        r = self.run_tool("merge", "bug")
        self.assertEqual(r.returncode, 2)
        self.assertIn("pipelinev2_finish", r.stderr)
        self.assertEqual(self.gh_calls(), [])


if __name__ == "__main__":
    unittest.main()
