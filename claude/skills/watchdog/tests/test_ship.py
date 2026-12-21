#!/usr/bin/env python3
"""Tests of the commit and push of `watchdog.py archive --yes` (rules.md rule 10, the owner's choice A of 2026-12-21):
the work of the session itself (its edit tools, its own commits) and the queue file are committed and pushed before the
/exit; everything else refuses and is named. Never force, never --no-verify."""
import datetime
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_archive import WORK_ID, ArchiveBase, git, wd  # noqa: E402
import launchers.steps  # noqa: E402

OTHER_ID = "eeeeeeee-1111-2222-3333-444444444444"
NAME = "fix x #cccccccc"

CASES = """use cases of the commit and push in `archive --yes`:
  1 a file the session edited (changed, new, by its sub-agent), the queue file   -> committed, pushed, then /exit
  2 its own unpushed commit, a queue-only commit, a clean merge of main          -> pushed, then /exit
  3 a file it did not edit, edited by a shell, a failed edit, an old edit        -> refused, named, nothing changed
  4 a file that another session edited too                                       -> refused, named
  5 a commit of another session                                                  -> refused, named
  6 a hook that fails, a push that fails, origin/main with new commits           -> refused before the /exit, no force
  7 a pull request project, a feature branch, a linked worktree                  -> no commit, no push, as before
  8 the dry run                                                                  -> lists files, commits, target; changes nothing
  9 a busy session, --keep-worktree                                              -> no commit, no push
 10 its own file with changes of the owner: before its first edit, after its last, a shell rm, between check and commit
                                                                                 -> refused, named
 11 its own commit that holds a file its edit tools did not change               -> named in the dry run; refused when
                                                                                    another session changed that file
 12 a commit of another in the same seconds: a part of the subject, an id that a later command prints -> refused
 13 a merge in progress                                                          -> refused, named
 14 a change of the owner between two edits, a file that is not UTF-8, a name with glob characters
                                                                                 -> refused / refused / shipped
 15 --yes                                                                        -> prints the list before the push"""


def setUpModule():
    print(CASES)


def stamp(seconds=0):
    t = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


class ShipBase(ArchiveBase):
    def setUp(self):
        super().setUp()
        (self.main / ".dqueue").mkdir()
        self.q = self.main / ".dqueue" / "queue.md"
        self.q.write_text("| D1 |\n")
        git(self.main, "add", "-A")
        git(self.main, "commit", "-qm", "queue")
        git(self.main, "push", "-q", "origin", "main")
        for k, v in (("user.name", "t"), ("user.email", "t@t")):
            git(self.main, "config", k, v)
        self.entry(WORK_ID, NAME, self.main)
        self.records, self.n = {}, 0

    def tool(self, name, given, result="ok", session=WORK_ID, error=False, start=None, end=None, agent=False,
             done=None):
        """One tool call and its result in the transcript of session (agent: of its sub-agent)."""
        self.n += 1
        recs = self.records.setdefault((session, agent), [])
        recs += [{"type": "assistant", "timestamp": start or stamp(), "sessionId": session, "message": {"content": [
                     {"type": "tool_use", "id": f"t{self.n}", "name": name, "input": given}]}},
                 {"type": "user", "timestamp": end or stamp(), "sessionId": session, "message": {"content": [
                     {"type": "tool_result", "tool_use_id": f"t{self.n}", "is_error": error, "content": result}]},
                  **({"toolUseResult": done} if done is not None else {})}]
        p = self.dir / (f"{session}/subagents/agent-a1.jsonl" if agent else f"{session}.jsonl")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join(json.dumps(r) + "\n" for r in recs))

    def edit(self, rel, text="work\n", **kw):
        p = self.main / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if "done" not in kw:
            before = p.read_text() if p.exists() else None
            kw["done"] = {"type": "create" if before is None else "update", "originalFile": before}
        p.write_text(text)
        self.tool("Write", {"file_path": str(p), "content": text}, **kw)

    def commit(self, rel, message, session=WORK_ID, command=None):
        (self.main / rel).write_text(message + "\n")
        start = stamp()
        git(self.main, "add", "-A")
        git(self.main, "commit", "-qm", message)
        if session:
            self.tool("Bash", {"command": command or f'git commit -m "{message}"'}, session=session, start=start)
        return git(self.main, "rev-parse", "HEAD")

    def go(self, *extra, status="idle"):
        """archive --yes through a stubbed front-end; the /exit records what origin/main holds at that time."""
        stub = self.bin / "rex"
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
        self.exits = []

        def fake_retire(launcher, plan, yes, **kw):
            self.exits.append(self.remote())
            return 0
        for f in self.sessions.glob("*.json"):
            f.write_text(json.dumps({**json.loads(f.read_text()), "status": status}))
        self.err = self.root / "err.txt"
        with open(self.err, "w") as fh, mock.patch.object(launchers.steps, "retire", fake_retire), \
                mock.patch("launchers.get", return_value=mock.Mock(restore_label=lambda *_: None)), \
                mock.patch.object(sys, "stderr", fh), mock.patch.dict(os.environ, self.env):
            return wd.main(["archive", "--session", WORK_ID, "--project-dir", str(self.main), "--frontend", "rex",
                            "--yes", *extra])

    def remote(self):
        return git(self.origin, "rev-parse", "main")

    def show(self, rel):
        return git(self.origin, "show", f"main:{rel}")

    def assert_shipped(self):
        code = self.go()
        self.assertEqual(code, 0, self.err.read_text())
        self.assertEqual(self.exits, [git(self.main, "rev-parse", "HEAD")])  # pushed BEFORE the /exit
        self.assertEqual(git(self.main, "status", "--porcelain"), "")

    def assert_refused(self, *words):
        """Refused by the dry run and by --yes, with the words; no commit, no push, no /exit."""
        head, remote, status = git(self.main, "rev-parse", "HEAD"), self.remote(), git(self.main, "status", "--porcelain")
        r = self.archive()
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertEqual(self.go(), 2)
        for w in words:
            self.assertIn(w, r.stderr)
            self.assertIn(w, self.err.read_text())
        self.assertEqual((self.exits, git(self.main, "rev-parse", "HEAD"), self.remote(),
                          git(self.main, "status", "--porcelain")), ([], head, remote, status))


class TestShips(ShipBase):
    def test_a_file_the_session_changed(self):
        self.edit("a.txt")
        self.assert_shipped()
        self.assertEqual(self.show("a.txt"), "work")
        self.assertIn("fix x", git(self.origin, "log", "-1", "--format=%s", "main"))

    def test_a_new_file_with_a_strange_name(self):
        self.edit("docs/a b é.txt")
        self.assert_shipped()
        self.assertEqual(self.show("docs/a b é.txt"), "work")

    def test_a_file_that_its_sub_agent_changed(self):
        self.edit("a.txt", agent=True)
        self.assert_shipped()

    def test_the_queue_file_and_the_work_are_two_commits(self):
        self.edit("a.txt")
        self.q.write_text("| D1 |\n| D2 |\n")
        self.assert_shipped()
        self.assertEqual(self.show(".dqueue/queue.md"), "| D1 |\n| D2 |")
        self.assertEqual(git(self.origin, "show", "--format=", "--name-only", "main"), ".dqueue/queue.md")
        self.assertEqual(git(self.origin, "show", "--format=", "--name-only", "main~1"), "a.txt")

    def test_only_the_queue_file(self):
        self.q.write_text("| D1 |\n| D2 |\n")
        self.assert_shipped()

    def test_its_own_commit(self):
        self.commit("a.txt", "work of the session")
        self.assert_shipped()

    def test_its_own_commit_by_the_id_in_the_output(self):
        (self.main / "a.txt").write_text("x\n")
        start = stamp()
        git(self.main, "commit", "-qam", "message from a file")
        sha = git(self.main, "rev-parse", "HEAD")
        self.tool("Bash", {"command": "git commit -F msg.txt"}, f"[main {sha[:7]}] message", start=start)
        self.assert_shipped()

    def test_a_queue_commit_of_anybody(self):
        self.q.write_text("| D1 |\n| D2 |\n")
        self.commit("a.txt", "work of the session")  # git add -A took the queue too: still its own commit
        self.q.write_text("| D3 |\n")
        git(self.main, "commit", "-qam", "queue D3")
        self.assert_shipped()

    def test_a_clean_merge_of_origin_main(self):
        self.commit("a.txt", "work of the session")
        self.push_other()
        git(self.main, "fetch", "-q", "origin")
        git(self.main, "merge", "-q", "--no-edit", "origin/main")
        self.assert_shipped()
        self.assertEqual(self.show("other.txt"), "other")

    def push_other(self):
        git(self.main, "worktree", "add", "-q", "--detach", str(self.wt), "origin/main")
        (self.wt / "other.txt").write_text("other\n")
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-qm", "other")
        git(self.wt, "push", "-q", str(self.origin), "HEAD:main")  # by path: origin/main here does not move

    def test_new_commits_on_origin_main_refuse_and_nothing_is_forced(self):
        self.edit("a.txt")
        self.push_other()
        remote, head = self.remote(), git(self.main, "rev-parse", "HEAD")
        self.assertEqual(self.go(), 2)
        self.assertIn("origin/main has commits", self.err.read_text())
        self.assertEqual((self.exits, self.remote(), git(self.main, "rev-parse", "HEAD")), ([], remote, head))

    def hook(self, name, folder=None):
        h = (folder or self.main / ".git") / "hooks" / name
        h.parent.mkdir(exist_ok=True)
        h.write_text("#!/bin/sh\necho 'the hook says no' >&2\nexit 1\n")
        h.chmod(0o755)

    def test_a_failed_commit_hook_stops_before_the_exit(self):
        self.edit("new.txt")
        self.hook("pre-commit")
        head = git(self.main, "rev-parse", "HEAD")
        self.assertEqual(self.go(), 2)
        self.assertIn("the hook says no", self.err.read_text())
        self.assertEqual((self.exits, git(self.main, "rev-parse", "HEAD")), ([], head))
        self.assertEqual(git(self.main, "status", "--porcelain"), "?? new.txt")  # the index is as it was

    def test_a_refused_push_stops_before_the_exit(self):
        for folder, name in ((None, "pre-push"), (self.origin, "pre-receive")):
            with self.subTest(name):
                self.edit("a.txt", name)
                self.hook(name, folder)
                remote = self.remote()
                self.assertEqual(self.go(), 2)
                self.assertIn("the hook says no", self.err.read_text())
                self.assertEqual((self.exits, self.remote()), ([], remote))
                (self.main / ".git/hooks/pre-push").unlink(missing_ok=True)

    def test_a_retry_after_a_failed_push_works(self):  # the commit that archive made is the session's own
        self.edit("a.txt")
        self.hook("pre-push")
        self.assertEqual(self.go(), 2)
        (self.main / ".git/hooks/pre-push").unlink()
        self.assert_shipped()

    def test_a_busy_session_ships_nothing(self):
        self.edit("a.txt")
        remote = self.remote()
        self.assertEqual(self.go(status="busy"), 11)
        self.assertEqual((self.exits, self.remote()), ([], remote))
        self.assertIn("a.txt", git(self.main, "status", "--porcelain"))

    def test_keep_worktree_ships_nothing(self):
        self.edit("a.txt")
        remote = self.remote()
        self.assertEqual(self.go("--keep-worktree"), 0)
        self.assertEqual(self.remote(), remote)
        self.assertIn("a.txt", git(self.main, "status", "--porcelain"))


class TestRefuses(ShipBase):
    def test_a_file_the_session_did_not_change(self):
        self.edit("a.txt")
        (self.main / "foreign.txt").write_text("x\n")
        self.assert_refused("uncommitted", "foreign.txt")

    def test_a_shell_change_is_not_seen_so_it_refuses(self):
        (self.main / "a.txt").write_text("x\n")
        self.tool("Bash", {"command": "echo x > a.txt"})
        self.assert_refused("uncommitted", "a.txt")

    def test_a_failed_edit_is_no_change(self):
        self.edit("a.txt", error=True)
        self.assert_refused("uncommitted", "a.txt")

    def test_an_edit_older_than_the_last_commit_of_the_file(self):  # that edit is committed: the new change is not its
        self.edit("a.txt", start=stamp(-3600), end=stamp(-3600))
        self.assert_refused("uncommitted", "a.txt")

    def test_a_file_that_another_session_changed_too(self):
        self.edit("a.txt")
        self.edit("a.txt", session=OTHER_ID)
        self.assert_refused("a.txt", "eeeeeeee")

    def test_a_commit_of_another_session(self):
        self.commit("a.txt", "work of another", session=OTHER_ID)
        self.assert_refused("not merged", "work of another")

    def test_a_commit_that_it_only_looked_at(self):
        sha = self.commit("a.txt", "work of another", session=None)
        self.tool("Bash", {"command": "git log --oneline"}, f"{sha[:7]} work of another")
        self.assert_refused("not merged", "work of another")

    def test_its_commit_and_a_foreign_one(self):
        self.commit("a.txt", "mine")
        self.commit("b.txt", "foreign", session=None)
        self.assert_refused("not merged", "foreign")

    def test_a_merge_that_drops_work_of_main(self):
        self.push_and_drop()
        self.assert_refused("not merged")

    def push_and_drop(self):
        git(self.main, "worktree", "add", "-q", "--detach", str(self.wt))
        (self.wt / "other.txt").write_text("other\n")
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-qm", "other")
        git(self.wt, "push", "-q", "origin", "HEAD:main")
        self.commit("a.txt", "mine")
        git(self.main, "fetch", "-q", "origin")
        git(self.main, "merge", "-q", "-s", "ours", "--no-edit", "origin/main")

    def test_a_pull_request_project_gets_no_push_to_main(self):
        self.edit(".agent/project.yaml", "pipelinev2_finish: pr\n")
        self.assert_refused("pull request")

    def test_a_feature_branch_in_the_main_checkout(self):
        git(self.main, "checkout", "-qb", "fix/y")
        self.commit("a.txt", "mine")
        self.assert_refused("not merged", "fix/y")

    def test_a_linked_worktree_stays_strict(self):
        self.worktree()
        (self.wt / "b.txt").write_text("changed\n")
        self.tool("Write", {"file_path": str(self.wt / "b.txt")})
        for f in self.sessions.glob("*.json"):
            f.write_text(json.dumps({**json.loads(f.read_text()), "cwd": str(self.wt)}))
        self.assert_refused("uncommitted")


class TestMixedWork(ShipBase):
    """The gaps that the verifier of 2026-12-21 found: work of the owner inside the files and commits of the session."""

    def test_the_file_held_another_change_before_the_first_edit(self):
        (self.main / "a.txt").write_text("a\nowner\n")
        self.edit("a.txt", "a\nowner\nsession\n")
        self.assert_refused("uncommitted", "a.txt (it held other changes before the first edit)")

    def test_a_new_file_that_was_there_before_the_first_edit(self):
        (self.main / "new.txt").write_text("owner\n")
        self.edit("new.txt", "owner\nsession\n")
        self.assert_refused("new.txt (it held other changes before the first edit)")

    def test_an_edit_that_keeps_no_original_refuses(self):
        self.edit("a.txt", done={"filePath": "a.txt"})
        self.assert_refused("a.txt (it held other changes before the first edit)")

    def test_two_edits_of_the_session_are_its_work(self):
        self.edit("a.txt", "one\n")
        self.edit("a.txt", "two\n", agent=True)
        self.edit("new.txt", "one\n")
        self.edit("new.txt", "two\n")
        self.assert_shipped()

    def test_a_change_after_the_last_edit(self):
        self.edit("a.txt")
        (self.main / "a.txt").write_text("work\nowner\n")
        later = datetime.datetime.now().timestamp() + 60
        os.utime(self.main / "a.txt", (later, later))
        self.assert_refused("a.txt (changed after its last edit)")

    def test_a_shell_rm_of_its_own_file(self):
        self.edit("a.txt")
        (self.main / "a.txt").unlink()
        self.assert_refused("a.txt (changed after its last edit)")

    def test_a_change_between_the_check_and_the_commit(self):
        import archive
        import ship
        self.edit("a.txt")
        p, why = ship.plan(archive.git_state(self.main), WORK_ID)
        self.assertEqual(why, [])
        (self.main / "a.txt").write_text("work\nowner\n")  # the same dirty list, other content
        head = git(self.main, "rev-parse", "HEAD")
        self.assertIn("changed after the check", ship.run(p, "fix x"))
        self.assertEqual(git(self.main, "rev-parse", "HEAD"), head)

    def test_its_commit_with_a_file_that_another_session_changed(self):  # git add -A took it
        self.edit("a.txt", session=OTHER_ID)
        self.commit("b.txt", "mine")
        self.assert_refused("not merged", "mine", "a.txt changed by session eeeeeeee")

    def test_its_commit_after_a_committed_change_of_another_session(self):  # that change is not in this commit
        self.edit("a.txt", "other\n", session=OTHER_ID, start=stamp(-3600), end=stamp(-3600))
        self.commit("a.txt", "mine")
        self.assert_shipped()

    def test_its_commit_of_a_file_it_edited_is_not_marked(self):
        self.edit("a.txt")
        start = stamp()
        git(self.main, "commit", "-qam", "mine")
        self.tool("Bash", {"command": "git commit -qam 'mine'"}, start=start)
        push = json.loads(self.archive().stdout)["ship"]["push"]
        self.assertEqual([p.split(" ", 1)[1] for p in push], ["mine"])

    def test_a_subject_that_is_only_a_part_of_the_command(self):
        self.commit("b.txt", "a", command='git commit -m "add stuff"')
        self.assert_refused("not merged")

    def test_an_id_that_a_later_command_prints(self):
        (self.main / "a.txt").write_text("x\n")
        start = stamp()
        git(self.main, "commit", "-qam", "of the owner")
        sha = git(self.main, "rev-parse", "HEAD")
        self.tool("Bash", {"command": "git commit -F msg; git log --oneline"}, f"{sha[:7]} of the owner", start=start)
        self.assert_refused("not merged", "of the owner")

    def test_a_subject_in_a_here_document(self):
        self.commit("a.txt", "mine: x", command="git commit -F - <<'E'\nmine: x\n\nbody\nE")
        self.assert_shipped()

    def test_a_merge_in_progress(self):
        git(self.main, "worktree", "add", "-q", "--detach", str(self.wt))
        (self.wt / "other.txt").write_text("other\n")
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-qm", "other")
        git(self.main, "merge", "-q", "--no-ff", "--no-commit", git(self.wt, "rev-parse", "HEAD"))
        self.edit("a.txt")
        self.assert_refused("merge is in progress")


class TestRoundTwo(ShipBase):
    """The gaps of the second check of 2026-12-21."""

    def test_a_change_of_the_owner_between_two_edits(self):
        self.edit("a.txt", "one\n")
        (self.main / "a.txt").write_text("one\nowner\n")
        self.edit("a.txt", "one\nowner\ntwo\n")
        self.assert_refused("a.txt (it changed between its edits)")

    def test_an_edit_call_is_followed_through(self):
        self.edit("a.txt", "one\ntwo\n")
        p = self.main / "a.txt"
        p.write_text("one\nTWO\n")
        self.tool("Edit", {"file_path": str(p), "old_string": "two", "new_string": "TWO"},
                  done={"originalFile": "one\ntwo\n"})
        self.assert_shipped()

    def test_a_file_that_is_not_utf8(self):
        (self.main / "l.txt").write_bytes(b"caf\xe9\n")
        git(self.main, "add", "-A")
        git(self.main, "commit", "-qm", "latin")
        git(self.main, "push", "-q", "origin", "main")
        self.edit("l.txt", "cafe\n", done={"type": "update", "originalFile": "caf\ufffd\n"})
        self.assert_refused("l.txt (it held other changes before the first edit)")

    def test_a_new_file_with_glob_characters(self):
        self.edit("[gl*ob].txt")
        self.assert_shipped()

    def test_yes_prints_the_list_before_the_push(self):
        self.commit("b.txt", "mine")
        self.edit("a.txt")
        self.assert_shipped()
        err = self.err.read_text()
        self.assertLess(err.index("not by its edit tools: b.txt"), err.index("committed and pushed"))
        self.assertIn("commit a.txt", err)


class TestDryRun(ShipBase):
    def test_it_lists_the_files_the_commits_and_the_target_and_changes_nothing(self):
        sha = self.commit("b.txt", "mine")
        self.edit("a.txt")
        self.q.write_text("| D2 |\n")
        remote, status = self.remote(), git(self.main, "status", "--porcelain")
        r = self.archive()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["ship"], {
            "commit": [["a.txt"], [".dqueue/queue.md"]], "push": [f"{sha[:7]} mine (not by its edit tools: b.txt)"], "to": "origin/main"})
        text = self.cli("archive", "--session", WORK_ID, "--project-dir", str(self.main)).stdout
        for word in ("commit a.txt", "commit .dqueue/queue.md", "mine", "push to origin/main"):
            self.assertIn(word, text)
        self.assertEqual((self.remote(), git(self.main, "status", "--porcelain"),
                          git(self.main, "rev-parse", "HEAD")), (remote, status, sha))

    def test_nothing_to_ship(self):
        self.assertIsNone(json.loads(self.archive().stdout)["ship"])


class TestProse(unittest.TestCase):
    def test_rule_10_the_skill_and_the_help_say_it(self):
        skill = Path(__file__).resolve().parent.parent
        self.assertIn("The owner's word to archive a session is also his word to commit and push that session's own work and "
                      "the queue file: `archive --yes` does it, and its dry run lists it first. It refuses anything else.",
                      (skill / "rules.md").read_text())
        self.assertIn("commits and pushes", (skill / "SKILL.md").read_text())
        self.assertIn("commits and pushes", wd.HELP)


if __name__ == "__main__":
    unittest.main()
