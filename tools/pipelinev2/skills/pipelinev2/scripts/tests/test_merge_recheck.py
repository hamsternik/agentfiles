"""merge after main moved (use cases 34-37, Nikita 2026-12-15): no overlap -> the tool merges main into the branch,
runs the repro and the suites again and merges with no new verifier run; an overlap -> a new independent verify."""
import json
import sys
import unittest

sys.path.insert(0, __file__.rsplit("/tests/", 1)[0] + "/tests")
from test_pipelinev2 import Repo, fp, git  # noqa: E402


class MergeRecheck(Repo):
    def main_commit(self, name, text):
        (self.root / name).write_text(text)
        git(self.root, "add", name)
        git(self.root, "commit", "-q", "-m", f"main: {name}")
        return git(self.root, "rev-parse", "main")

    def test_34_unrelated_main_commit_is_rechecked_and_merged(self):
        self.start_with_fix()
        self.assertEqual(self.verify().returncode, 0)
        self.main_commit("new.py", "N = 1\n")
        r = fp(self.root, "merge", "bug")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("re-check", r.stdout)
        self.assertIn("a + b", git(self.root, "show", "main:calc.py"))
        self.assertEqual(git(self.root, "show", "main:new.py"), "N = 1")
        st = json.loads(fp(self.root, "status", "bug", "--json").stdout)
        self.assertEqual(len(st["verdict"]["rechecks"]), 1)
        self.assertEqual(st["verdict"]["rechecks"][0]["files"], ["new.py"])
        self.assertEqual(st["verdict"]["verifier"], "verifier-1")       # the independent verdict is kept

    def test_35_main_commit_on_a_branch_file_needs_a_new_verify(self):
        self.start_with_fix()
        self.verify()
        main = self.main_commit("test_repro.py", "# main changed it\n")
        r = fp(self.root, "merge", "bug")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("test_repro.py", r.stderr)
        self.assertIn("verify again", r.stderr)
        self.assertEqual(git(self.root, "rev-parse", "main"), main)

    def test_36_a_recheck_failure_refuses_and_records_fail(self):
        self.start_with_fix()
        self.verify()
        main = self.main_commit("other.py", "OK = False\n")             # breaks the suite through another file
        r = fp(self.root, "merge", "bug")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(git(self.root, "rev-parse", "main"), main)
        st = json.loads(fp(self.root, "status", "bug", "--json").stdout)
        self.assertEqual(st["verdict"]["result"], "fail")
        self.assertIn("re-check", " ".join(st["verdict"]["reasons"]))

    def test_37_main_that_moves_on_every_recheck_is_refused_after_3(self):
        r = fp(self.root, "start", "bug", "--by", "builder-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        git(self.wt, "config", "user.email", "t@t")
        git(self.wt, "config", "user.name", "t")
        self.commit_wt("test_repro.py", "from calc import add\nassert add(2, 2) == 4\n", "repro")
        self.commit_wt("calc.py", "def add(a, b):\n    return a + b\n", "fix")
        fp(self.root, "repro", "bug", "--file", "test_repro.py", "--", sys.executable, "test_repro.py")
        mover = ("import subprocess; subprocess.run(['git', '-C', %r, 'commit', '-q', '--allow-empty', '-m', 'busy'],"
                 " check=True)" % str(self.root))
        fp(self.root, "suite", "bug", "--", sys.executable, "-c", mover)
        self.assertEqual(self.verify().returncode, 0)
        r = fp(self.root, "merge", "bug")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("3 re-checks", r.stderr)


if __name__ == "__main__":
    unittest.main()


class OverlapNames(Repo):
    def test_45_a_rename_on_the_branch_and_an_edit_of_the_old_path_on_main_overlap(self):
        (self.root / "data.txt").write_text("a\n")
        git(self.root, "add", "data.txt")
        git(self.root, "commit", "-q", "-m", "data.txt")
        self.start_with_fix()
        git(self.wt, "mv", "data.txt", "data_renamed.txt")
        git(self.wt, "commit", "-q", "-m", "rename data.txt")
        self.assertEqual(self.verify().returncode, 0)
        (self.root / "data.txt").write_text("a\nb\n")
        git(self.root, "commit", "-q", "-am", "main edits data.txt")
        r = fp(self.root, "merge", "bug")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("data.txt", r.stderr)

    def test_46_a_path_with_a_space_is_one_file(self):
        self.start_with_fix()
        (self.wt / "my notes.txt").write_text("branch\n")
        git(self.wt, "add", "my notes.txt")
        git(self.wt, "commit", "-q", "-m", "branch notes")
        self.assertEqual(self.verify().returncode, 0)
        (self.root / "my notes.txt").write_text("main\n")
        git(self.root, "add", "my notes.txt")
        git(self.root, "commit", "-q", "-m", "main notes")
        r = fp(self.root, "merge", "bug")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("my notes.txt", r.stderr)
