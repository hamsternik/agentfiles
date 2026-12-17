#!/usr/bin/env python3
"""Tests for obsolete_docs.py. Run: python3 -m unittest test_obsolete_docs.py (in this folder)."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import obsolete_docs  # noqa: E402

DAY = 86400


def write(path, text, age_days=0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if age_days:
        t = time.time() - age_days * DAY
        os.utime(path, (t, t))


def git(repo, *args, env=None):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True,
                   env={**os.environ, **(env or {})})


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "_work")
        self.mem = os.path.join(self.tmp.name, "memory")
        os.makedirs(self.mem)
        self.a = os.path.join(self.root, "repo-a")
        os.makedirs(self.a)
        git(self.a, "init", "-q")

    def tearDown(self):
        self.tmp.cleanup()

    def scan(self):
        res = obsolete_docs.scan(self.root, memory_dirs=[self.mem], old_days=14)
        return {(c["repo"], c["path"]): c for c in res["candidates"]}

    def test_replaced_by_moved_from_line(self):
        write(os.path.join(self.a, "docs/prompts/crawl-store.md"), "# Old\n\n`crawl-store` v1.0\n")
        write(os.path.join(self.a, "PROMPT.md"),
              "# New\n\nChanges in v1.7: the file moved from `docs/prompts/crawl-store.md` to `PROMPT.md`.\n")
        c = self.scan()[("repo-a", "docs/prompts/crawl-store.md")]
        self.assertIn("replaced", c["signals"])
        self.assertEqual(c["strength"], "strong")
        self.assertTrue(any("PROMPT.md" in e for e in c["evidence"]))

    def test_replaced_by_higher_version_of_the_same_prompt(self):
        b = os.path.join(self.root, "repo-b")
        os.makedirs(b)
        git(b, "init", "-q")
        write(os.path.join(self.a, "docs/prompts/crawl-store.md"), "# P\n\n`crawl-store` v1.0 · 2026-10-08\n")
        write(os.path.join(b, "PROMPT.md"), "# P\n\n`crawl-store` v1.24 · 2026-10-23\n")
        c = self.scan()[("repo-a", "docs/prompts/crawl-store.md")]
        self.assertIn("replaced", c["signals"])
        self.assertTrue(any("v1.24" in e for e in c["evidence"]))

    def test_the_highest_version_is_not_a_candidate(self):
        write(os.path.join(self.a, "docs/plans/kick.md"), "`kick` v1.2\n")
        write(os.path.join(self.a, "docs/prompts/kick.md"), "`kick` v1.10\n")
        got = self.scan()
        self.assertIn(("repo-a", "docs/plans/kick.md"), got)
        self.assertNotIn(("repo-a", "docs/prompts/kick.md"), got)

    def test_version_of_another_document_named_in_the_head_does_not_count(self):
        # a plan that names "`PROMPT.md` v1.16" in its first lines is not an old copy of PROMPT.md
        write(os.path.join(self.a, "docs/plans/captcha.md"), "# Plan\n\nChanges `PROMPT.md` v1.16 D2a.\n")
        write(os.path.join(self.a, "docs/plans/costco.md"), "# Plan\n\nChanges `PROMPT.md` v1.21 F-CO.\n")
        self.assertEqual(self.scan(), {})

    def test_self_marked_in_the_first_lines(self):
        write(os.path.join(self.a, "docs/plans/done-plan.md"), "# Plan\n\nStatus: done (2026-10-20).\n")
        write(os.path.join(self.a, "docs/plans/moved.md"), "# X\n\nThis plan is superseded by `y.md`.\n")
        got = self.scan()
        self.assertIn("self_marked", got[("repo-a", "docs/plans/done-plan.md")]["signals"])
        self.assertIn("self_marked", got[("repo-a", "docs/plans/moved.md")]["signals"])

    def test_self_mark_must_refer_to_the_document(self):
        # a superseded section or a fact in the text is not a mark of the document (both found 2026-10-29)
        write(os.path.join(self.a, "docs/research/ca.md"),
              "# CA\n\n## Update\n\n## Verdict (2026-09-25, superseded by the update above)\n")
        write(os.path.join(self.a, "docs/research/ahold.md"),
              "# Ahold\n\n- All 5 banners run on Prism. Hannaford moved to Prism on 2025-10-28.\n")
        write(os.path.join(self.a, "docs/plans/moved-file.md"), "# Old\n\n> Moved to `docs/plans/new.md`.\n")
        got = self.scan()
        self.assertNotIn(("repo-a", "docs/research/ca.md"), got)
        self.assertNotIn(("repo-a", "docs/research/ahold.md"), got)
        self.assertIn("self_marked", got[("repo-a", "docs/plans/moved-file.md")]["signals"])

    def test_self_mark_late_in_the_file_does_not_count(self):
        write(os.path.join(self.a, "docs/plans/live.md"), "# Live\n" + "text\n" * 40 + "Status: done for step 1\n")
        self.assertNotIn(("repo-a", "docs/plans/live.md"), self.scan())

    def test_unreferenced_and_old_is_a_weak_check(self):
        write(os.path.join(self.a, "docs/research/orphan.md"), "# Orphan\n", age_days=30)
        c = self.scan()[("repo-a", "docs/research/orphan.md")]
        self.assertEqual(c["signals"], ["unreferenced"])
        self.assertEqual(c["strength"], "check")

    def test_claude_docs_is_scanned_and_its_audits_skipped(self):
        write(os.path.join(self.a, ".claude/docs/research/orphan.md"), "# Orphan\n", age_days=30)
        write(os.path.join(self.a, ".claude/docs/audits/velocity.md"), "# A\n", age_days=30)
        got = self.scan()
        self.assertIn(("repo-a", ".claude/docs/research/orphan.md"), got)
        self.assertNotIn(("repo-a", ".claude/docs/audits/velocity.md"), got)

    def test_recent_unreferenced_file_is_not_a_candidate(self):
        write(os.path.join(self.a, "docs/research/fresh.md"), "# Fresh\n", age_days=3)
        self.assertNotIn(("repo-a", "docs/research/fresh.md"), self.scan())

    def test_reference_from_claude_md_doc_or_memory_keeps_it(self):
        write(os.path.join(self.a, "docs/research/r1.md"), "# R1\n", age_days=30)
        write(os.path.join(self.a, "docs/research/r2.md"), "# R2\n", age_days=30)
        write(os.path.join(self.a, "docs/research/r3.md"), "# R3\n", age_days=30)
        write(os.path.join(self.a, "CLAUDE.md"), "See `docs/research/r1.md`.\n")
        write(os.path.join(self.a, "docs/plans/p.md"), "Evidence: docs/research/r2.md\n")
        write(os.path.join(self.mem, "note.md"), "file r3.md holds the trial\n")
        got = self.scan()
        for n in ("r1", "r2", "r3"):
            self.assertNotIn(("repo-a", f"docs/research/{n}.md"), got)

    def test_reference_from_an_archived_file_does_not_count(self):
        write(os.path.join(self.a, "docs/research/r.md"), "# R\n", age_days=30)
        write(os.path.join(self.a, "docs/plans/archived-old.md"), "uses docs/research/r.md\n")
        self.assertIn(("repo-a", "docs/research/r.md"), self.scan())

    def test_git_commit_date_counts_for_a_tracked_file(self):
        p = os.path.join(self.a, "docs/research/tracked.md")
        write(p, "# T\n")
        git(self.a, "add", "docs/research/tracked.md")
        old = "2026-09-01T10:00:00+00:00"
        git(self.a, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "t",
            env={"GIT_AUTHOR_DATE": old, "GIT_COMMITTER_DATE": old})
        os.utime(p, None)  # a fresh mtime must not hide the old commit
        c = self.scan()[("repo-a", "docs/research/tracked.md")]
        self.assertEqual(c["last_change"][:10], "2026-09-01")

    def test_skipped_files_and_folders(self):
        write(os.path.join(self.a, "docs/plans/archived-x.md"), "Status: done\n", age_days=30)
        write(os.path.join(self.a, "docs/audit/velocity-audit-2026-10-21-daily.md"), "# A\n", age_days=30)
        write(os.path.join(self.a, "docs/research/check-20261001.md"), "# dated\n", age_days=30)
        write(os.path.join(self.a, "docs/reports/data.csv"), "a,b\n", age_days=30)
        write(os.path.join(self.a, "notes/old.md"), "Status: done\n", age_days=30)
        wt = os.path.join(self.root, "repo-a-worktree")
        write(os.path.join(wt, ".git"), "gitdir: ../repo-a/.git/worktrees/x\n")
        write(os.path.join(wt, "docs/plans/p.md"), "Status: done\n", age_days=30)
        self.assertEqual(self.scan(), {})

    def test_candidate_has_the_archive_target(self):
        write(os.path.join(self.a, "docs/plans/old.md"), "Status: done\n", age_days=30)
        write(os.path.join(self.a, "docs/flat.md"), "Status: done\n", age_days=30)
        write(os.path.join(self.a, ".claude/docs/research/r.md"), "Status: done\n", age_days=30)
        got = self.scan()
        self.assertEqual(got[("repo-a", "docs/plans/old.md")]["target"], "docs/archive/plans/archived-old.md")
        self.assertEqual(got[("repo-a", "docs/flat.md")]["target"], "docs/archive/archived-flat.md")
        self.assertEqual(got[("repo-a", ".claude/docs/research/r.md")]["target"],
                         ".claude/docs/archive/research/archived-r.md")

    def test_archive_folder_is_skipped(self):
        write(os.path.join(self.a, "docs/archive/plans/archived-old.md"), "Status: done\n", age_days=30)
        write(os.path.join(self.a, ".claude/docs/archive/plans/old.md"), "Status: done\n", age_days=30)
        self.assertEqual(self.scan(), {})

    def test_docs_root_option_wins(self):
        write(os.path.join(self.a, "docs/plans/old.md"), "Status: done\n", age_days=30)
        write(os.path.join(self.a, ".claude/docs/research/r.md"), "Status: done\n", age_days=30)
        res = obsolete_docs.scan(self.root, memory_dirs=[self.mem], old_days=14, docs_roots=["docs"])
        self.assertEqual([c["path"] for c in res["candidates"]], ["docs/plans/old.md"])
        res = obsolete_docs.scan(self.root, memory_dirs=[self.mem], old_days=14, docs_roots=[".claude/docs"])
        self.assertEqual([c["path"] for c in res["candidates"]], [".claude/docs/research/r.md"])

    def test_docs_root_cli_option(self):
        write(os.path.join(self.a, "docs/plans/old.md"), "Status: done\n", age_days=30)
        write(os.path.join(self.a, ".claude/docs/research/r.md"), "Status: done\n", age_days=30)
        out = subprocess.run([sys.executable, os.path.join(HERE, "obsolete_docs.py"), "--root", self.root,
                              "--memory-dir", self.mem, "--docs-root", "docs"],
                             capture_output=True, text=True, check=True).stdout
        import json
        self.assertEqual([c["path"] for c in json.loads(out)["candidates"]], ["docs/plans/old.md"])

    def test_html_report_and_cli_json(self):
        write(os.path.join(self.a, "docs/reports/plan.html"),
              "<!doctype html><title>Plan</title><p>Status: done</p>\n")
        out = subprocess.run([sys.executable, os.path.join(HERE, "obsolete_docs.py"), "--root", self.root,
                              "--memory-dir", self.mem], capture_output=True, text=True, check=True).stdout
        import json
        res = json.loads(out)
        self.assertEqual([c["path"] for c in res["candidates"]], ["docs/reports/plan.html"])
        self.assertEqual(res["repos"], ["repo-a"])


if __name__ == "__main__":
    unittest.main()
