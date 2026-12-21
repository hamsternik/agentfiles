#!/usr/bin/env python3
"""Tests of `watchdog.py archive --session ID [--yes]`: a watchdog archives a finished WORK session after a check
(the owner's rule): refuse a watchdog, a dirty worktree, an unmerged branch, a missing origin/main; with --yes type
/exit, wait for the pid, rename the window, remove the clean merged worktree and its branch (never --force), note the
session done on the board. Without --yes: the dry run lists what would go."""
import io
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_watchdog import Base, SCRIPT, wd  # noqa: E402
import board  # noqa: E402
import launchers.steps  # noqa: E402

WORK_ID = "cccccccc-1111-2222-3333-444444444444"
WATCHDOG_ID = "dddddddd-1111-2222-3333-444444444444"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], text=True,
                          capture_output=True, check=True).stdout.strip()


class ArchiveBase(Base):
    def setUp(self):
        super().setUp()
        self.main = self.root / "proj"
        self.origin = self.root / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.main)], check=True)
        (self.main / "a.txt").write_text("a\n")
        git(self.main, "add", ".")
        git(self.main, "commit", "-qm", "first")
        git(self.main, "remote", "add", "origin", str(self.origin))
        git(self.main, "push", "-q", "origin", "main")
        self.wt = self.root / "wt"

    def worktree(self, merged=True, dirty=False):
        """A linked worktree of branch fix/x; merged: its commit is on origin/main."""
        git(self.main, "worktree", "add", "-q", "-b", "fix/x", str(self.wt))
        (self.wt / "b.txt").write_text("b\n")
        git(self.wt, "add", ".")
        git(self.wt, "commit", "-qm", "work")
        if merged:
            git(self.wt, "push", "-q", "origin", "fix/x:main")
            git(self.main, "fetch", "-q", "origin")
            git(self.main, "merge", "-q", "--ff-only", "origin/main")  # the merge reached the main checkout too
        if dirty:
            (self.wt / "c.txt").write_text("c\n")

    def squash_merged(self):
        """The work of fix/x reached origin/main as ONE new commit (a squash merge), not as the branch commits."""
        self.worktree(merged=False)
        git(self.main, "merge", "-q", "--squash", "fix/x")
        git(self.main, "commit", "-qm", "work (#98)")
        git(self.main, "push", "-q", "origin", "main")

    def entry(self, sid, name, cwd, pid=None, proc_cwd=None):
        if pid is None:
            p = subprocess.Popen(["sleep", "60"], cwd=proc_cwd)
            self.procs.append(p)
            pid = p.pid
        (self.sessions / f"{pid}.json").write_text(json.dumps(
            {"pid": pid, "sessionId": sid, "cwd": str(cwd), "name": name, "status": "idle", "updatedAt": 1}))
        return pid

    def archive(self, *extra, session=WORK_ID):
        return self.cli("archive", "--session", session, "--project-dir", str(self.main), "--json", *extra)


class TestRefusals(ArchiveBase):
    def test_a_session_that_does_not_run(self):
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("not running", r.stderr)

    def test_a_watchdog_is_never_archived(self):
        self.entry(WATCHDOG_ID, "proj (watchdog-master) #dddddddd", self.main)
        r = self.archive(session=WATCHDOG_ID)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("watchdog", r.stderr)

    def test_a_dirty_worktree_is_named(self):
        self.worktree(dirty=True)
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(str(self.wt), r.stderr)
        self.assertIn("uncommitted", r.stderr)

    def test_an_unmerged_branch_is_named(self):
        self.worktree(merged=False)
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("fix/x", r.stderr)
        self.assertIn("not merged", r.stderr)

    def test_no_origin_main_is_a_refusal(self):
        git(self.main, "remote", "remove", "origin")
        self.entry(WORK_ID, "fix x #cccccccc", self.main)
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("origin/main", r.stderr)

    def test_ignored_files_would_be_lost_so_they_are_named(self):  # git worktree remove deletes them silently
        self.worktree()
        (self.main / ".git/info/exclude").write_text(".env\n")
        (self.wt / ".env").write_text("SECRET=1\n")
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(".env", r.stderr)
        self.assertIn("ignored", r.stderr)

    def test_ignored_files_in_the_main_checkout_do_not_matter(self):  # nothing is removed there
        (self.main / ".git/info/exclude").write_text(".env\n")
        (self.main / ".env").write_text("SECRET=1\n")
        self.entry(WORK_ID, "fix x #cccccccc", self.main)
        self.assertEqual(self.archive().returncode, 0)

    def test_another_live_session_in_the_same_worktree(self):
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        (self.wt / "sub").mkdir()
        self.entry("eeeeeeee-1111-2222-3333-444444444444", "other #eeeeeeee", self.wt / "sub")
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("eeeeeeee", r.stderr)

    def test_there_is_no_force(self):
        self.entry(WORK_ID, "fix x #cccccccc", self.main)
        self.assertEqual(self.archive("--force").returncode, 64)


class TestQueueFile(ArchiveBase):
    """The decision queue file belongs to the watchdog, not to the session: in the shared (main) checkout a change or an
    unpushed commit of only .dqueue/queue.md (or queue.local.md) does not refuse. Anything else still does."""

    CASES = """use cases of the queue file in `archive`:
  1 main checkout, only queue.md modified / staged / untracked / queue.local.md      -> archived
  2 main checkout, queue.md and another file dirty (also a rename, a look-alike)     -> refused
  3 main checkout, unpushed commits of queue.md only, also after a merge of main     -> archived
  4 main checkout, an unpushed commit of another path (also reverted, or in a merge) -> refused
  5 a linked worktree: queue.md dirty or unmerged                                    -> refused, as before
  6 a session in a subfolder of the main checkout                                    -> the same as at the top
  7 the names of the queue files come from the dqueue tool; no dqueue tool           -> strict"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        print(cls.CASES)

    def setUp(self):
        super().setUp()
        self.q = self.main / ".dqueue" / "queue.md"
        self.q.parent.mkdir()
        self.q.write_text("| D1 |\n")
        (self.q.parent / "config.toml").write_text("# dqueue\n")
        self.commit("queue")
        git(self.main, "push", "-q", "origin", "main")

    def commit(self, message, cwd=None):
        git(cwd or self.main, "add", "-A")
        git(cwd or self.main, "commit", "-qm", message)

    def add_row(self, n=2, cwd=None):
        with open((cwd or self.main) / ".dqueue" / "queue.md", "a") as f:
            f.write(f"| D{n} |\n")

    def assert_archived(self, cwd=None):
        self.entry(WORK_ID, "fix x #cccccccc", cwd or self.main)
        r = self.archive()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["archive"], {"remove_worktree": None, "delete_branch": None})

    def assert_refused(self, word, cwd=None, *flags):
        self.entry(WORK_ID, "fix x #cccccccc", cwd or self.main)
        r = self.archive(*flags)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(word, r.stderr)

    def test_a_modified_queue_does_not_refuse(self):  # shelf-crawl, 2026-12-21: only ` M .dqueue/queue.md`
        self.add_row()
        self.assert_archived()

    def test_a_staged_queue_does_not_refuse(self):
        self.add_row()
        git(self.main, "add", ".")
        self.assert_archived()

    def test_an_untracked_queue_does_not_refuse(self):
        git(self.main, "rm", "-rq", ".dqueue")
        self.commit("no queue")
        git(self.main, "push", "-q", "origin", "main")
        self.q.parent.mkdir(exist_ok=True)
        self.q.write_text("| D1 |\n")
        self.assert_archived()

    def test_a_local_queue_that_is_not_ignored_does_not_refuse(self):
        (self.q.parent / "queue.local.md").write_text("| D1 |\n")
        self.assert_archived()

    def test_a_session_in_a_subfolder(self):
        (self.main / "sub").mkdir()
        self.add_row()
        self.assert_archived(self.main / "sub")

    def test_another_dirty_file_outside_the_subfolder_refuses(self):
        (self.main / "sub").mkdir()
        (self.main / "a.txt").write_text("changed\n")
        self.assert_refused("uncommitted", self.main / "sub")

    def test_the_queue_and_another_file_refuse(self):
        self.add_row()
        (self.main / "a.txt").write_text("changed\n")
        self.assert_refused("uncommitted")

    def test_the_queue_and_an_untracked_file_refuse(self):
        self.add_row()
        (self.main / "new.txt").write_text("new\n")
        self.assert_refused("uncommitted")

    def test_another_file_in_the_queue_folder_refuses(self):
        (self.q.parent / "config.toml").write_text("# changed\n")
        self.assert_refused("uncommitted")

    def test_a_queue_file_in_another_folder_refuses(self):
        other = self.main / "docs" / ".dqueue"
        other.mkdir(parents=True)
        (other / "queue.md").write_text("x\n")
        self.assert_refused("uncommitted")

    def test_a_file_moved_onto_the_queue_refuses(self):
        git(self.main, "mv", "-f", "a.txt", ".dqueue/queue.md")
        self.assert_refused("uncommitted")

    def test_unpushed_queue_commits_do_not_refuse(self):
        for n in (2, 3):
            self.add_row(n)
            self.commit(f"queue D{n}")
        self.add_row(4)  # and a new row that is not committed
        self.assert_archived()

    def test_a_queue_commit_after_a_merge_of_origin_main_does_not_refuse(self):
        self.push_from_elsewhere()
        self.add_row()
        self.commit("queue D2")
        git(self.main, "merge", "-q", "--no-edit", "origin/main")
        self.assert_archived()

    def push_from_elsewhere(self):
        """origin/main gets a commit of another file that the local main does not have."""
        git(self.main, "worktree", "add", "-q", "--detach", str(self.wt))
        (self.wt / "other.txt").write_text("other\n")
        self.commit("other", self.wt)
        git(self.wt, "push", "-q", "origin", "HEAD:main")
        git(self.main, "fetch", "-q", "origin")

    def test_a_merge_that_holds_another_change_refuses(self):
        self.push_from_elsewhere()
        self.add_row()
        self.commit("queue D2")
        git(self.main, "merge", "-q", "--no-commit", "origin/main")
        (self.main / "a.txt").write_text("hidden in the merge\n")
        self.commit("merge")
        self.assert_refused("not merged")

    def test_an_unpushed_commit_of_another_path_refuses(self):
        self.add_row()
        self.commit("queue D2")
        (self.main / "a.txt").write_text("work\n")
        self.commit("work")
        self.assert_refused("not merged")

    def test_one_commit_of_the_queue_and_another_path_refuses(self):
        self.add_row()
        (self.main / "a.txt").write_text("work\n")
        self.commit("work and queue")
        self.assert_refused("not merged")

    def test_another_path_that_was_reverted_still_refuses(self):  # the commit is only here
        (self.main / "a.txt").write_text("work\n")
        self.commit("work")
        git(self.main, "revert", "--no-edit", "HEAD")
        self.add_row()
        self.commit("queue D2")
        self.assert_refused("not merged")

    def test_a_linked_worktree_with_a_dirty_queue_refuses(self):  # git worktree remove would refuse, after the /exit
        self.worktree()
        self.add_row(cwd=self.wt)
        self.assert_refused("uncommitted", self.wt)

    def test_a_linked_worktree_with_an_unmerged_queue_commit_refuses(self):  # its branch would be deleted
        self.worktree()
        self.add_row(cwd=self.wt)
        self.commit("queue D2", self.wt)
        self.assert_refused("not merged", self.wt)

    def test_remove_worktree_stays_strict(self):
        self.worktree()
        self.add_row(cwd=self.wt)
        self.assert_refused("tracked changes", self.wt, "--remove-worktree")
        self.commit("queue D2", self.wt)
        self.assert_refused("not merged", self.wt, "--remove-worktree")

    def test_the_names_come_from_the_dqueue_tool(self):
        import archive
        self.assertEqual(archive.queue_files(), (".dqueue/queue.md", ".dqueue/queue.local.md"))
        self.assertEqual(archive.queue_files(self.root / "no-dqueue.py"), ())

    def test_without_the_dqueue_tool_the_check_is_strict(self):
        import archive
        self.add_row()
        with mock.patch.object(archive, "queue_files", return_value=()):
            self.assertIn("uncommitted", archive.refusals(archive.git_state(self.main))[0])


class TestPlan(ArchiveBase):
    def test_a_session_in_the_main_checkout_removes_nothing(self):
        self.entry(WORK_ID, "fix x #cccccccc", self.main)
        r = self.archive()
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertEqual(plan["type"], ["/exit"])  # no /rename: the name stays
        self.assertEqual(plan["archive"], {"remove_worktree": None, "delete_branch": None})

    def test_a_clean_merged_worktree_is_listed_for_removal(self):
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.archive()
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertEqual(plan["archive"], {"remove_worktree": str(self.wt.resolve()), "delete_branch": "fix/x"})
        self.assertTrue(self.wt.exists())  # a plan changes nothing

    def test_the_text_dry_run_lists_what_would_go(self):
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("remove worktree", r.stdout)
        self.assertIn("delete branch fix/x", r.stdout)


class TestApply(ArchiveBase):
    def test_apply_removes_the_worktree_and_the_merged_branch(self):
        import archive
        self.worktree()
        state = archive.git_state(self.wt)
        self.assertEqual(archive.apply(archive.plan(state)), 0)
        self.assertFalse(self.wt.exists())
        self.assertNotIn("fix/x", git(self.main, "branch", "--list"))

    def test_apply_never_forces(self):
        import archive
        self.worktree()
        plan = archive.plan(archive.git_state(self.wt))
        (self.wt / "late.txt").write_text("x\n")  # it became dirty after the check: git refuses, nothing is forced
        self.assertNotEqual(archive.apply(plan), 0)
        self.assertTrue(self.wt.exists())


class TestSquashMerge(ArchiveBase):
    """A squash merge counts as merged (the owner's PR flow): same tree as a commit of origin/main, or no patch left."""

    def test_a_squash_with_the_same_tree_counts_as_merged(self):
        self.squash_merged()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.archive()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["archive"],
                         {"remove_worktree": str(self.wt.resolve()), "delete_branch": "fix/x"})

    def test_a_squash_that_main_changed_afterwards_counts_by_its_patch(self):
        self.worktree(merged=False)
        (self.wt / "b2.txt").write_text("b2\n")
        git(self.wt, "add", ".")
        git(self.wt, "commit", "-qm", "work 2")
        (self.main / "later.txt").write_text("later\n")  # main moves first: the picked commits get new ids
        git(self.main, "add", ".")
        git(self.main, "commit", "-qm", "later")
        git(self.main, "cherry-pick", "fix/x~1", "fix/x")  # the same patches, other commits
        git(self.main, "push", "-q", "origin", "main")
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        self.assertEqual(self.archive().returncode, 0)

    def test_a_squash_of_other_content_is_still_not_merged(self):
        self.worktree(merged=False)
        (self.main / "b.txt").write_text("other\n")  # main has a b.txt that is not the branch's
        git(self.main, "add", ".")
        git(self.main, "commit", "-qm", "other b")
        git(self.main, "push", "-q", "origin", "main")
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("not merged", r.stderr)

    def test_a_commit_made_after_the_check_is_never_lost(self):  # verifier gap 1: -D must not drop an unchecked commit
        import archive
        self.squash_merged()
        plan = archive.plan(archive.git_state(self.wt))
        (self.wt / "late.txt").write_text("late\n")
        git(self.wt, "add", ".")
        git(self.wt, "commit", "-qm", "late")
        self.assertNotEqual(archive.apply(plan), 0)
        self.assertTrue(self.wt.exists())
        self.assertIn("fix/x", git(self.main, "branch", "--list"))

    def test_apply_removes_a_squash_merged_worktree_and_its_branch(self):
        import archive
        self.squash_merged()
        self.assertEqual(archive.apply(archive.plan(archive.git_state(self.wt))), 0)
        self.assertFalse(self.wt.exists())
        self.assertNotIn("fix/x", git(self.main, "branch", "--list"))


class TestKeepWorktree(ArchiveBase):
    """--keep-worktree: the session ends, the tab is renamed, the board says done; no git check, no worktree action."""

    def dirty_unmerged(self):
        self.worktree(merged=False, dirty=True)
        (self.wt / "docs").mkdir()
        (self.wt / "docs/note.md").write_text("n\n")
        (self.main / ".git/info/exclude").write_text("DerivedData/\n")
        (self.wt / "DerivedData").mkdir()
        (self.wt / "DerivedData/x.o").write_text("o\n")
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)

    def test_without_the_flag_the_same_worktree_is_refused(self):
        self.dirty_unmerged()
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stderr)
        for word in ("uncommitted", "ignored", "not merged"):
            self.assertIn(word, r.stderr)

    def test_with_the_flag_nothing_in_git_matters(self):
        self.dirty_unmerged()
        r = self.archive("--keep-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertEqual(plan["type"], ["/exit"])
        self.assertEqual(plan["archive"], {"remove_worktree": None, "delete_branch": None})

    def test_the_dry_run_says_the_worktree_stays(self):
        self.dirty_unmerged()
        r = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main), "--keep-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("worktree stays", r.stdout)
        self.assertNotIn("remove worktree", r.stdout)

    def test_a_second_live_session_in_the_worktree_does_not_matter(self):
        self.dirty_unmerged()
        (self.wt / "sub").mkdir()
        self.entry("eeeeeeee-1111-2222-3333-444444444444", "other #eeeeeeee", self.wt / "sub")
        self.assertEqual(self.archive("--keep-worktree").returncode, 0)

    def test_a_clean_merged_worktree_also_stays(self):
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        plan = json.loads(self.archive("--keep-worktree").stdout)
        self.assertEqual(plan["archive"], {"remove_worktree": None, "delete_branch": None})

    def test_a_watchdog_has_no_worktree_to_keep(self):
        self.entry(WATCHDOG_ID, "proj (watchdog-master) #dddddddd", self.main)
        r = self.archive("--keep-worktree", session=WATCHDOG_ID)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("work session", r.stderr)

    def test_the_help_names_the_flag(self):
        self.assertIn("--keep-worktree", self.cli("help").stdout)


class TestRemoveWorktree(ArchiveBase):
    """--remove-worktree: the owner's clean-up step (rules.md rule 12). The archive as today, then the worktree folder
    goes to ~/.Trash/<project>-worktrees-<date>/<name> (never rm), `git worktree prune`, `git branch -d` when merged."""

    def setUp(self):
        super().setUp()
        self.trash = self.root / "trash"
        self.env.update(WATCHDOG_TRASH=str(self.trash), WATCHDOG_NOW="2026-12-17T10:00:00Z")

    def leftovers(self):
        (self.wt / "docs").mkdir()
        (self.wt / "docs/note.md").write_text("n\n")
        (self.main / ".git/info/exclude").write_text("DerivedData/\n")
        (self.wt / "DerivedData").mkdir()
        (self.wt / "DerivedData/x.o").write_text("o\n")

    def ready(self, **kw):
        self.worktree(**kw)
        self.entry(WORK_ID, "fix x #cccccccc", self.wt, proc_cwd=self.wt)  # the session itself runs in the worktree

    def dest(self):
        return self.trash / "proj-worktrees-20261217" / "wt"

    def test_the_dry_run_lists_everything_and_changes_nothing(self):
        self.ready()
        self.leftovers()
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = json.loads(r.stdout)["cleanup"]
        self.assertEqual((c["worktree"], c["branch"], c["merged_by"]), (str(self.wt.resolve()), "fix/x", "ancestor"))
        self.assertEqual(c["tracked"], [])
        self.assertIn("docs/", c["untracked"])
        self.assertTrue(any("DerivedData" in x for x in c["ignored"]), c["ignored"])
        self.assertEqual(c["users"], [])  # the session itself is the allowed user
        self.assertEqual(c["trash"], str(self.dest()))
        self.assertTrue(self.wt.exists())
        self.assertFalse(self.trash.exists())

    def test_the_text_dry_run_says_where_it_goes(self):
        self.ready()
        r = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main), "--remove-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("move worktree", r.stdout)
        self.assertIn(str(self.dest()), r.stdout)
        self.assertIn("delete branch fix/x", r.stdout)

    def test_a_squash_merge_counts(self):
        self.squash_merged()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt, proc_cwd=self.wt)
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["cleanup"]["merged_by"], "tree")

    def test_a_tracked_change_is_refused(self):
        self.ready()
        (self.wt / "b.txt").write_text("changed\n")
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("tracked", r.stderr)
        self.assertIn("b.txt", r.stderr)

    def test_an_unmerged_branch_is_refused(self):
        self.ready(merged=False)
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("not merged", r.stderr)

    def test_any_other_process_in_the_folder_is_refused_whatever_its_name(self):
        self.ready()
        other = subprocess.Popen(["sleep", "60"], cwd=self.wt / "docs" if (self.wt / "docs").exists() else self.wt)
        self.procs.append(other)
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(str(other.pid), r.stderr)
        self.assertIn("sleep", r.stderr)

    def test_an_open_file_in_the_folder_is_a_use_too(self):
        self.ready()
        f = open(self.wt / "b.txt")
        self.addCleanup(f.close)
        holder = subprocess.Popen(["tail", "-f", str(self.wt / "b.txt")])
        self.procs.append(holder)
        time.sleep(0.5)
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn(str(holder.pid), r.stderr)

    def test_the_shell_of_the_retired_tab_is_the_one_allowed_user(self):
        self.worktree()
        shell = subprocess.Popen(["sh", "-c", "sleep 60; true"], cwd=self.wt)
        self.procs.append(shell)
        time.sleep(0.5)
        child = int(subprocess.run(["pgrep", "-P", str(shell.pid)], text=True, capture_output=True).stdout.split()[0])
        self.addCleanup(lambda: subprocess.run(["kill", "-9", str(child)], capture_output=True))
        self.entry(WORK_ID, "fix x #cccccccc", self.wt, pid=child)
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["cleanup"]["users"], [])

    def test_a_refusal_changes_nothing(self):
        self.ready(merged=False)
        self.archive("--remove-worktree", "--yes")
        self.assertTrue(self.wt.exists())
        self.assertFalse(self.trash.exists())
        self.assertIn("fix/x", git(self.main, "branch", "--list"))

    def test_the_main_checkout_is_not_a_worktree_to_remove(self):
        self.entry(WORK_ID, "fix x #cccccccc", self.main)
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("linked worktree", r.stderr)

    def test_the_two_flags_together_are_a_usage_error(self):
        self.ready()
        self.assertEqual(self.archive("--remove-worktree", "--keep-worktree").returncode, 64)

    def test_a_watchdog_has_no_worktree_to_remove(self):
        self.entry(WATCHDOG_ID, "proj (watchdog-master) #dddddddd", self.main)
        r = self.archive("--remove-worktree", session=WATCHDOG_ID)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("work session", r.stderr)

    def test_apply_moves_the_folder_to_the_trash_and_prunes(self):
        import archive
        self.worktree()
        self.leftovers()
        plan = archive.plan(archive.git_state(self.wt), trash=(str(self.trash), "proj", "20261217"))
        self.assertEqual(archive.apply(plan), 0)
        self.assertFalse(self.wt.exists())
        self.assertEqual((self.dest() / "b.txt").read_text(), "b\n")
        self.assertEqual((self.dest() / "docs/note.md").read_text(), "n\n")  # the leftovers are in the Trash too
        self.assertNotIn(str(self.wt), git(self.main, "worktree", "list"))
        self.assertNotIn("fix/x", git(self.main, "branch", "--list"))

    def test_apply_does_not_overwrite_an_older_folder_of_the_same_name(self):
        import archive
        self.worktree()
        self.dest().mkdir(parents=True)
        (self.dest() / "old.txt").write_text("old\n")
        plan = archive.plan(archive.git_state(self.wt), trash=(str(self.trash), "proj", "20261217"))
        self.assertEqual(archive.apply(plan), 0)
        self.assertEqual((self.dest() / "old.txt").read_text(), "old\n")
        self.assertEqual((self.trash / "proj-worktrees-20261217" / "wt-2" / "b.txt").read_text(), "b\n")

    def test_apply_checks_the_users_again_after_the_exit(self):
        import archive
        self.worktree()
        plan = archive.plan(archive.git_state(self.wt), trash=(str(self.trash), "proj", "20261217"))
        late = subprocess.Popen(["sleep", "60"], cwd=self.wt)
        self.procs.append(late)
        self.assertNotEqual(archive.apply(plan), 0)
        self.assertTrue(self.wt.exists())
        self.assertIn("fix/x", git(self.main, "branch", "--list"))

    def test_a_locked_worktree_is_refused(self):  # verifier gap 2: git worktree remove refuses it too
        self.ready()
        git(self.main, "worktree", "lock", str(self.wt))
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("locked", r.stderr)

    def test_a_locked_sibling_does_not_lock_this_worktree(self):  # follow-up 1: exact path, not a prefix (wt vs wt2)
        self.ready()
        git(self.main, "worktree", "add", "-q", "-b", "fix/y", str(self.root / "wt2"))
        git(self.main, "worktree", "lock", str(self.root / "wt2"))
        r = self.archive("--remove-worktree")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_trash_that_cannot_be_written_is_refused_before_the_exit(self):  # follow-up 2
        self.ready()
        ro = self.root / "ro"
        ro.mkdir()
        ro.chmod(0o500)
        self.addCleanup(lambda: ro.chmod(0o700) if ro.exists() else None)
        for trash in (ro / "Trash", self.root / "afile" / "Trash"):
            (self.root / "afile").write_text("x\n")
            self.env["WATCHDOG_TRASH"] = str(trash)
            for extra in ((), ("--yes",)):
                with self.subTest(trash=str(trash), extra=extra):
                    r = self.archive("--remove-worktree", *extra)
                    self.assertEqual(r.returncode, 2, r.stderr)
                    self.assertIn("Trash", r.stderr)
                    self.assertTrue(self.wt.exists())
        self.assertFalse((ro / "Trash").exists())

    def test_a_trash_that_does_not_exist_yet_is_fine_when_its_parent_is_writable(self):
        self.ready()
        self.assertEqual(self.archive("--remove-worktree").returncode, 0)
        self.assertFalse(self.trash.exists())  # the check creates nothing

    def test_a_branch_that_the_local_main_does_not_know_as_merged_is_kept_with_a_note(self):  # verifier gap 1
        import archive
        self.worktree(merged=False)
        git(self.wt, "push", "-q", "origin", "fix/x:main")  # origin/main has the work, the local main is behind
        plan = archive.plan(archive.git_state(self.wt), trash=(str(self.trash), "proj", "20261217"))
        err = io.StringIO()
        self.assertEqual(archive.apply(plan, err), 0)  # the folder is moved: that part is done
        self.assertFalse(self.wt.exists())
        self.assertIn("fix/x", git(self.main, "branch", "--list"))
        self.assertIn("branch fix/x kept", err.getvalue())

    def test_a_failed_move_leaves_no_empty_folders(self):  # verifier gap 4
        import archive
        self.worktree()
        plan = archive.plan(archive.git_state(self.wt), trash=(str(self.wt / "trash"), "proj", "20261217"))
        self.assertNotEqual(archive.apply(plan), 0)  # the Trash inside the folder cannot hold it
        self.assertFalse((self.wt / "trash").exists())
        self.assertTrue(self.wt.exists())

    def test_apply_never_deletes_a_branch_that_moved(self):
        import archive
        self.worktree()
        plan = archive.plan(archive.git_state(self.wt), trash=(str(self.trash), "proj", "20261217"))
        (self.wt / "late.txt").write_text("late\n")
        git(self.wt, "add", ".")
        git(self.wt, "commit", "-qm", "late")
        self.assertNotEqual(archive.apply(plan), 0)
        self.assertTrue(self.wt.exists())

    def test_the_flow_ends_the_session_then_clears_the_worktree(self):
        self.worktree()
        self.leftovers()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        stub = self.bin / "rex"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        order = []

        def fake_retire(launcher, plan, yes, **kw):
            order.append(("exit", self.wt.exists()))
            return 0

        with mock.patch.object(launchers.steps, "retire", fake_retire), \
                mock.patch("launchers.get", return_value=mock.Mock(restore_label=lambda *_: None)), \
                mock.patch.dict(os.environ, self.env):
            code = wd.main(["archive", "--session", WORK_ID, "--project-dir", str(self.main), "--frontend", "rex",
                            "--yes", "--remove-worktree"])
        self.assertEqual((code, order), (0, [("exit", True)]))  # the worktree was still there at the exit
        self.assertFalse(self.wt.exists())
        self.assertTrue((self.dest() / "docs/note.md").exists())
        self.assertEqual(json.loads(board.path(self.main).read_text())["sessions"][WORK_ID]["state"], "done")

    def test_a_busy_session_keeps_the_worktree(self):
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        stub = self.bin / "rex"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        with mock.patch.object(launchers.steps, "retire", lambda *a, **k: 11), \
                mock.patch("launchers.get", return_value=mock.Mock(restore_label=lambda *_: None)), \
                mock.patch.dict(os.environ, self.env):
            code = wd.main(["archive", "--session", WORK_ID, "--project-dir", str(self.main), "--frontend", "rex",
                            "--yes", "--remove-worktree"])
        self.assertEqual(code, 11)
        self.assertTrue(self.wt.exists())

    def test_the_help_and_the_skill_say_it_is_the_owners_clean_up_step(self):
        out = self.cli("help").stdout
        self.assertIn("--remove-worktree", out)
        self.assertRegex(out, r"(?s)--remove-worktree.{0,900}clean up")
        skill = (Path(__file__).resolve().parent.parent / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(skill, r"(?s)--remove-worktree.{0,900}clean up")
        self.assertIn("rule 12", skill)


class TestFlow(ArchiveBase):
    """--yes through the rex front-end with a stub for the typing steps: what runs after a good /exit."""

    def run_main(self, retire_code, *extra):
        stub = self.bin / "rex"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        calls = []

        def fake_retire(launcher, plan, yes, **kw):
            calls.append((plan["type"], yes))
            return retire_code

        fake_launcher = mock.Mock(restore_label=lambda *_: None)
        with mock.patch.object(launchers.steps, "retire", fake_retire), \
                mock.patch("launchers.get", return_value=fake_launcher), \
                mock.patch.dict(os.environ, {**self.env, "WATCHDOG_NOW": "2026-12-15T10:00:00Z"}):
            code = wd.main(["archive", "--session", WORK_ID, "--project-dir", str(self.main), "--frontend", "rex",
                            "--yes", *extra])
        return code, calls

    def test_a_good_exit_removes_the_worktree_and_notes_done(self):
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        code, calls = self.run_main(0)
        self.assertEqual((code, calls), (0, [(["/exit"], True)]))
        self.assertFalse(self.wt.exists())
        self.assertNotIn("fix/x", git(self.main, "branch", "--list"))
        noted = json.loads(board.path(self.main).read_text())
        self.assertEqual(noted["sessions"][WORK_ID]["state"], "done")

    def test_keep_worktree_exits_and_notes_done_but_removes_nothing(self):
        self.worktree(merged=False, dirty=True)
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        code, calls = self.run_main(0, "--keep-worktree")
        self.assertEqual((code, calls), (0, [(["/exit"], True)]))
        self.assertTrue(self.wt.exists())
        self.assertIn("fix/x", git(self.main, "branch", "--list"))
        self.assertEqual(json.loads(board.path(self.main).read_text())["sessions"][WORK_ID]["state"], "done")

    def test_the_work_path_checks_that_the_pane_runs_the_session(self):  # Bug 2 of the retire fix, 2026-12-14
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        seen = {}

        def fake_retire(launcher, plan, yes, **kw):
            seen["entry"] = kw.get("entry")
            seen["pid"] = plan["pid"]
            return 11  # stop before the git side

        stub = self.bin / "rex"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        with mock.patch.object(launchers.steps, "retire", fake_retire), \
                mock.patch("launchers.get", return_value=mock.Mock(restore_label=lambda *_: None)), \
                mock.patch.dict(os.environ, {**self.env, "WATCHDOG_NOW": "2026-12-15T10:00:00Z"}):
            wd.main(["archive", "--session", WORK_ID, "--project-dir", str(self.main), "--frontend", "rex", "--yes"])
            self.assertIsNotNone(seen.get("entry"), "the work path must pass entry= (the check before each typed line)")
            self.assertEqual(seen["entry"](seen["pid"])["sessionId"], WORK_ID)

    def test_a_busy_session_keeps_everything(self):
        self.worktree()
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        code, _ = self.run_main(11)
        self.assertEqual(code, 11)
        self.assertTrue(self.wt.exists())
        self.assertIn("fix/x", git(self.main, "branch", "--list"))


class TestOneCommand(ArchiveBase):
    """`archive` is the one command; `retire` is a silent alias. A watchdog keeps the hand-off steps."""

    def pair(self):
        self.live("aaaaaaaa-1111-2222-3333-444444444444", "proj (watchdog-master) #aaaaaaaa")
        self.live("bbbbbbbb-1111-2222-3333-444444444444", "proj (watchdog-master) #bbbbbbbb")
        self.assertEqual(self.cli("ready", "--session", "bbbbbbbb-1111-2222-3333-444444444444").returncode, 0)

    def test_archive_of_a_watchdog_is_the_hand_off_retire(self):
        self.pair()
        r = self.cli("archive", "--session", "aaaaaaaa-1111-2222-3333-444444444444", "--caller",
                     "bbbbbbbb-1111-2222-3333-444444444444", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertEqual(plan["type"][0], "/rename deprecated proj (watchdog-master) #aaaaaaaa")
        self.assertEqual(plan["type"][-1], "/exit")
        self.assertNotIn("archive", plan)  # no git side for a watchdog

    def test_retire_is_the_same_command(self):
        self.pair()
        args = ("--session", "aaaaaaaa-1111-2222-3333-444444444444", "--caller", "bbbbbbbb-1111-2222-3333-444444444444",
                "--json")
        a = self.cli("archive", *args)
        b = self.cli("retire", *args)
        self.assertEqual((a.returncode, b.returncode), (0, 0), a.stderr + b.stderr)
        self.assertEqual(json.loads(a.stdout)["type"], json.loads(b.stdout)["type"])

    def test_retire_of_a_work_session_runs_the_git_checks(self):
        self.worktree(dirty=True)
        self.entry(WORK_ID, "fix x #cccccccc", self.wt)
        r = self.cli("retire", "--session", WORK_ID, "--project-dir", str(self.main), "--json")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("uncommitted", r.stderr)

    def test_a_caller_means_a_hand_off(self):  # an unrelated session with --caller is refused, never archived as work
        self.entry(WORK_ID, "an unrelated session", self.main)
        r = self.cli("archive", "--session", WORK_ID, "--caller", "bbbbbbbb-1111-2222-3333-444444444444", "--json")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_a_work_session_with_watchdog_in_its_name_is_work(self):  # the watchdog, 2026-12-15: strict matcher only
        for name in ("proj: watchdog hand-off at 50 % #cccccccc", "agentfiles: watchdog bash guard #cccccccc",
                     "agentfiles: watchdog board model #cccccccc"):
            self.entry(WORK_ID, name, self.main)
            r = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main), "--json")
            self.assertEqual(r.returncode, 0, f"{name}: {r.stderr}")
            self.assertEqual(json.loads(r.stdout)["type"], ["/exit"], name)
            for f in self.sessions.glob("*.json"):
                f.unlink()

    def test_the_strict_watchdog_titles_stay_a_hand_off(self):  # both forms; no successor: refused
        for name in ("proj (watchdog-master) #cccccccc", "watchdog (proj:master) #cccccccc"):
            self.entry(WORK_ID, name, self.main)
            r = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main), "--json")
            self.assertEqual(r.returncode, 2, f"{name}: {r.stderr}")
            for f in self.sessions.glob("*.json"):
                f.unlink()

    def test_a_short_id_names_the_session(self):  # the board and note accept it; archive must too
        self.entry(WORK_ID, "agentfiles: watchdog bash guard #cccccccc", self.main)
        r = self.cli("archive", "--session", "cccccccc", "--project-dir", str(self.main), "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["session"], WORK_ID)
        self.assertEqual(self.cli("retire", "--session", "cccccccc", "--json").returncode, 0)

    def test_a_short_id_that_fits_two_sessions_is_refused(self):
        self.entry(WORK_ID, "one #cccccccc", self.main)
        self.entry("cccccccc-9999-2222-3333-444444444444", "two #cccccccc", self.main)
        r = self.cli("archive", "--session", "cccccccc", "--json")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("ambiguous", r.stderr)

    def test_an_unknown_short_id_is_not_running(self):
        r = self.cli("archive", "--session", "ffffffff", "--json")
        self.assertEqual(r.returncode, 2)
        self.assertIn("not running", r.stderr)

    def test_a_short_caller_id_works_in_a_hand_off(self):
        self.pair()
        r = self.cli("archive", "--session", "aaaaaaaa", "--caller", "bbbbbbbb", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_unnamed_session_is_never_archived_as_work(self):  # the verifier of 2026-12-15, gap 1
        self.entry(WORK_ID, "", self.main)
        r = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main), "--json")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_a_capitalized_deprecated_or_moved_name_is_a_hand_off_name(self):  # gap 3
        for name in ("Deprecated data load #cccccccc", "Moved to rex: data load"):
            self.entry(WORK_ID, name, self.main)
            r = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main), "--json")
            self.assertEqual(r.returncode, 2, f"{name}: {r.stderr}")
            for f in self.sessions.glob("*.json"):
                f.unlink()

    def test_verify_works_under_both_names(self):
        self.pair()
        for name in ("archive", "retire"):
            self.assertEqual(self.cli(name, "--session", "aaaaaaaa-1111-2222-3333-444444444444", "--verify").returncode,
                             6, name)

    def test_the_help_names_archive(self):
        out = self.cli("help").stdout
        self.assertRegex(out, r"(?m)^  archive ")


if __name__ == "__main__":
    unittest.main()
