"""pipelinev2: start → repro → verify (independent) → merge, on throwaway git repos (no network)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "bin" / "pipelinev2"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def fp(cwd, *args):
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=cwd, capture_output=True, text=True)


class Repo(unittest.TestCase):
    """A repo with a bug in calc.py (add subtracts), pushed to a bare origin."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(origin))
        self.root = self.tmp / "repo"
        git(self.tmp, "clone", "-q", str(origin), str(self.root))
        git(self.root, "checkout", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@t")
        git(self.root, "config", "user.name", "t")
        (self.root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        (self.root / "other.py").write_text("OK = True\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "init")
        git(self.root, "push", "-q", "-u", "origin", "main")

    def tearDown(self):
        subprocess.run(["rm", "-rf", str(self.tmp)])

    @property
    def wt(self):
        return self.root / ".claude" / "worktrees" / "bug"

    def commit_wt(self, name, text, msg):
        (self.wt / name).write_text(text)
        git(self.wt, "add", name)
        git(self.wt, "commit", "-q", "-m", msg)

    def start_with_fix(self, fix=True, repro_ok_on_main=False):
        r = fp(self.root, "start", "bug", "--by", "builder-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        git(self.wt, "config", "user.email", "t@t")
        git(self.wt, "config", "user.name", "t")
        check = "assert add(2, 2) == 4\n" if not repro_ok_on_main else "assert add(2, 2) is not None\n"
        self.commit_wt("test_repro.py", "from calc import add\n" + check, "repro")
        if fix:
            self.commit_wt("calc.py", "def add(a, b):\n    return a + b\n", "fix")
        r = fp(self.root, "repro", "bug", "--file", "test_repro.py", "--", sys.executable, "test_repro.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = fp(self.root, "suite", "bug", "--", sys.executable, "-c", "import other; assert other.OK")
        self.assertEqual(r.returncode, 0, r.stderr)

    def verify(self, who="verifier-1"):
        return fp(self.root, "verify", "bug", "--verifier", who, "--scenario", "add(2,2) gave 0")

    def verdict(self):
        r = fp(self.root, "status", "bug", "--json")
        return json.loads(r.stdout)["verdict"]


class Start(Repo):
    def test_1_new_slug_makes_a_worktree_on_a_fix_branch(self):
        r = fp(self.root, "start", "bug", "--by", "builder-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.wt.is_dir())
        self.assertEqual(git(self.wt, "rev-parse", "--abbrev-ref", "HEAD"), "fix/bug")
        self.assertEqual(git(self.wt, "rev-parse", "HEAD"), git(self.root, "rev-parse", "main"))
        state = json.loads(fp(self.root, "status", "bug", "--json").stdout)["state"]
        self.assertEqual(state["builder"], "builder-1")

    def test_2_same_slug_again_is_refused(self):
        fp(self.root, "start", "bug", "--by", "builder-1")
        head = git(self.wt, "rev-parse", "HEAD")
        r = fp(self.root, "start", "bug", "--by", "builder-2")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(git(self.wt, "rev-parse", "HEAD"), head)
        state = json.loads(fp(self.root, "status", "bug", "--json").stdout)["state"]
        self.assertEqual(state["builder"], "builder-1")


class Verify(Repo):
    def test_3_fix_passes(self):
        self.start_with_fix()
        r = self.verify()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        v = self.verdict()
        self.assertEqual(v["result"], "pass")
        self.assertNotEqual(v["repro"]["main_exit"], 0)
        self.assertEqual(v["repro"]["branch_exit"], 0)
        self.assertEqual(v["verifier"], "verifier-1")
        self.assertEqual(v["scenario"], "add(2,2) gave 0")

    def test_4_repro_that_passes_on_main_fails_the_verdict(self):
        self.start_with_fix(repro_ok_on_main=True)
        r = self.verify()
        self.assertNotEqual(r.returncode, 0)
        v = self.verdict()
        self.assertEqual(v["result"], "fail")
        self.assertIn("does not fail on main", " ".join(v["reasons"]))

    def test_5_repro_that_fails_on_the_branch_fails_the_verdict(self):
        self.start_with_fix(fix=False)
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertEqual(self.verdict()["result"], "fail")

    def test_6_failing_suite_fails_the_verdict(self):
        self.start_with_fix()
        self.commit_wt("other.py", "OK = False\n", "break other")
        self.assertNotEqual(self.verify().returncode, 0)
        v = self.verdict()
        self.assertEqual(v["result"], "fail")
        self.assertNotEqual(v["suites"][0]["exit"], 0)

    def test_7_uncommitted_edits_in_the_worktree_are_refused(self):
        self.start_with_fix()
        (self.wt / "calc.py").write_text("def add(a, b):\n    return 4\n")
        r = self.verify()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("uncommitted", r.stderr)
        self.assertIsNone(self.verdict())

    def test_8_verifier_equal_to_builder_is_refused(self):
        self.start_with_fix()
        r = self.verify(who="builder-1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("independent", r.stderr)
        self.assertIsNone(self.verdict())

    def test_9_local_edits_in_the_main_checkout_do_not_count(self):
        self.start_with_fix()
        (self.root / "calc.py").write_text("def add(a, b):\n    return a + b\n")   # a local "fix", not committed
        self.assertEqual(self.verify().returncode, 0)
        self.assertNotEqual(self.verdict()["repro"]["main_exit"], 0)


class Merge(Repo):
    def test_10_pass_merges_pushes_and_cleans_up(self):
        self.start_with_fix()
        self.assertEqual(self.verify().returncode, 0)
        r = fp(self.root, "merge", "bug")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(git(self.root, "log", "-1", "--format=%P", "main").split()), 2)   # --no-ff
        self.assertIn("a + b", (self.root / "calc.py").read_text())
        self.assertEqual(git(self.root, "rev-parse", "main"), git(self.root, "rev-parse", "origin/main"))
        git(self.root, "fetch", "-q")
        self.assertEqual(git(self.root, "rev-parse", "main"), git(self.root, "rev-parse", "origin/main"))
        self.assertFalse(self.wt.exists())
        self.assertEqual(git(self.root, "branch", "--list", "fix/bug"), "")

    def test_11_no_verdict_or_failed_verdict_is_refused(self):
        self.start_with_fix(fix=False)
        main = git(self.root, "rev-parse", "main")
        self.assertNotEqual(fp(self.root, "merge", "bug").returncode, 0)
        self.verify()
        self.assertNotEqual(fp(self.root, "merge", "bug").returncode, 0)
        self.assertEqual(git(self.root, "rev-parse", "main"), main)

    def test_12_branch_commit_after_the_verdict_is_refused(self):
        self.start_with_fix()
        self.verify()
        self.commit_wt("extra.py", "X = 1\n", "late change")
        main = git(self.root, "rev-parse", "main")
        r = fp(self.root, "merge", "bug")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(git(self.root, "rev-parse", "main"), main)

    def test_13_main_commit_after_the_verdict_on_a_branch_file_is_refused(self):
        # since use cases 34-37 (Nikita 2026-12-15): only a main commit that touches a file of the branch refuses;
        # an unrelated one is re-checked by the tool (tests/test_merge_recheck.py)
        self.start_with_fix()
        self.verify()
        (self.root / "test_repro.py").write_text("# main changed the repro file\n")
        git(self.root, "add", "test_repro.py")
        git(self.root, "commit", "-q", "-m", "main moved")
        main = git(self.root, "rev-parse", "main")
        r = fp(self.root, "merge", "bug")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("verify again", r.stderr)
        self.assertEqual(git(self.root, "rev-parse", "main"), main)


if __name__ == "__main__":
    unittest.main()
