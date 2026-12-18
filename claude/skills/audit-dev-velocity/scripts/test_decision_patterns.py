import datetime as dt
import unittest

import decision_patterns as dp

TODAY = dt.date(2026, 12, 17)


def row(i, title, status, opened="2026-12-15 10:00 UTC"):
    return {"id": i, "title": title, "item": "**%s** — x" % title, "status": status,
            "opened": opened, "default": "none"}


class KindTest(unittest.TestCase):
    def test_kinds(self):
        cases = {
            "Archive session 5a1b2c3d?": "archive",
            "Retire the watchdog tab": "archive",
            "Push the fix to origin?": "push-merge",
            "Merge fix/foo into main": "push-merge",
            "Commit the docs change?": "commit",
            "Install jq via brew": "install-tool",
            "Upgrade the tool to 2.1": "install-tool",
            "Add a rule to CLAUDE.md": "rule-text",
            "Start a session for the audit": "start-session",
            "Remove worktree wt-a": "worktree-cleanup",
            "Close the obsolete row": "close-row",
            "Something odd": "other",
        }
        for text, kind in cases.items():
            self.assertEqual(dp.kind_of(text), kind, text)


class InstallKindTest(unittest.TestCase):
    def test_app_install_on_a_device_is_not_a_tool_install(self):
        for text in ["yes, run the docs fix before the install",
                     "yes, install on the four projects after the merge",
                     "go ahead, install when the slot is free",
                     "ok, finish the grey band fix and install",
                     "yes, install on the iPhone Air",
                     "yes, install the build on the phone via xcrun devicectl",
                     "ok, upload to TestFlight and install the app",
                     "yes, install the build and check the version",
                     "yes, install it on the slave after the package is built",
                     "yes, install the release candidate version",
                     "install the project's package on the slave",
                     "install on the Mac the new version of the app",
                     "ok, install after the tool run finishes",
                     "yes, install and run the version check",
                     "yes, install the version 2 build on the slave",
                     "go ahead, install the cli app on the slave",
                     "install the package on the mac mini and run it",
                     "install the package after merge",
                     "upgrade the package on the slave then run the app",
                     "upgrade the version of the app",
                     "install the package version on the Apple Watch",
                     "install the tool on the watch",
                     "install the app via brew cask on the slave",
                     "brew install the app"]:
            self.assertNotEqual(dp.kind_of(text), "install-tool", text)

    def test_tool_installs_still_match(self):
        for text in ["Install jq via brew", "Upgrade the tool to 2.1", "yes, brew install shellcheck",
                     "install the cask for rex", "install the tool", "upgrade the cli"]:
            self.assertEqual(dp.kind_of(text), "install-tool", text)

    def test_the_five_chat_lines_do_not_make_a_proposal(self):
        lines = ["yes, run the docs fix before the install", "yes, install on the four projects after the merge",
                 "go ahead, install when the slot is free", "ok, finish the grey band fix and install",
                 "yes, install on the iPhone Air"]
        got = dp.from_chat([("2026-12-15", t) for t in lines])
        self.assertFalse([d for d in got if d["kind"] == "install-tool"])


class QueueHealthTest(unittest.TestCase):
    def rows(self):
        return [row("D01", "Push?", "decided 2026-12-15: yes"),
                row("D02", "Merge?", "default taken 2026-12-16 10:00 UTC: wait"),
                row("D03", "Open one", "open"),
                row("D04", "Old", "decided 2026-11-01: yes"),
                row("D05", "Dropped", "dropped")]

    def test_counts_per_project_in_the_window(self):
        got = dp.queue_health([("proj", "master", self.rows())], TODAY, 7)
        self.assertEqual(got["proj"]["decided"], 1)   # D04 is older than the window
        self.assertEqual(got["proj"]["default"], 1)
        self.assertEqual(got["proj"]["open"], 1)      # open counts at any age
        self.assertEqual(got["proj"]["machines"], ["master"])

    def test_two_machines_add_up_with_their_own_ids(self):
        master = [row("D01", "Push?", "decided 2026-12-15: yes")]
        slave = [row("D01", "Merge?", "decided 2026-12-16: yes"), row("D02", "x", "open")]
        got = dp.queue_health([("proj", "master", master), ("proj", "slave", slave)], TODAY, 7)
        self.assertEqual((got["proj"]["decided"], got["proj"]["open"]), (2, 1))
        self.assertEqual(got["proj"]["machines"], ["master", "slave"])

    def test_projects_stay_apart(self):
        got = dp.queue_health([("a", "master", self.rows()), ("b", "master", [])], TODAY, 7)
        self.assertEqual(got["b"], {"decided": 0, "default": 0, "open": 0, "machines": ["master"]})

    def test_same_rows_on_both_machines_count_once(self):
        r = self.rows()
        got = dp.queue_health([("proj", "master", r), ("proj", "slave", list(r))], TODAY, 7)
        self.assertEqual((got["proj"]["decided"], got["proj"]["default"], got["proj"]["open"]), (1, 1, 1))
        self.assertEqual(got["proj"]["machines"], ["master"])

    def test_build_carries_queue_health(self):
        r = dp.build([], TODAY, 7, [], queue_sources=[("proj", "master", self.rows())])
        self.assertEqual(r["queue_health"]["proj"]["open"], 1)


class FindProjectsTest(unittest.TestCase):
    def test_two_levels_and_skips(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as t:
            for d in ["a/.dqueue", "grp/b/.dqueue", ".deprecated/old/.dqueue", "a/.worktrees/w/.dqueue", "c/.dqueue"]:
                os.makedirs(os.path.join(t, d))
            got = [os.path.relpath(x, t) for x in dp.find_projects([t])]
            self.assertEqual(got, ["a", "c", "grp/b"])


class AnswerTest(unittest.TestCase):
    def test_classes(self):
        self.assertEqual(dp.answer_class("decided 2026-12-15: yes, merge and push"), "yes")
        self.assertEqual(dp.answer_class("decided 2026-12-16: lgtm"), "yes")
        self.assertEqual(dp.answer_class("decided 2026-12-16: no, leave it"), "no")
        self.assertEqual(dp.answer_class("default taken 2026-12-16 10:00 UTC: wait"), "default")
        self.assertEqual(dp.answer_class("open"), None)
        self.assertEqual(dp.answer_class("dropped"), None)


class CollectTest(unittest.TestCase):
    def test_queue_rows(self):
        rows = [row("D01", "Push the fix?", "decided 2026-12-15: yes"),
                row("D02", "Open row", "open")]
        got = dp.from_queue(rows, "proj")
        self.assertEqual(len(got), 1)
        d = got[0]
        self.assertEqual((d["id"], d["kind"], d["answer"], d["date"], d["source"]),
                         ("proj/D01", "push-merge", "yes", "2026-12-15", "queue"))

    def test_chat_answer(self):
        recs = [("2026-12-16", "yes, archive 5a1b2c3d"), ("2026-12-16", "hello there how are you"),
                ("2026-12-16", "go ahead D06 push it"), ("2026-12-16", "x" * 500)]
        got = dp.from_chat(recs)
        self.assertEqual([(d["kind"], d["answer"]) for d in got],
                         [("archive", "yes"), ("push-merge", "yes")])
        self.assertTrue(all(d["source"] == "chat" for d in got))


def dec(i, kind, ans, date, key=None):
    return {"id": i, "kind": kind, "answer": ans, "date": date, "source": "queue",
            "key": key or kind, "text": "t " + i}


class GroupTest(unittest.TestCase):
    def test_proposal_needs_three_and_no_counter(self):
        ds = [dec("a", "archive", "yes", "2026-12-12"), dec("b", "archive", "yes", "2026-12-13"),
              dec("c", "archive", "yes", "2026-12-15")]
        r = dp.build(ds, TODAY, 7, [])
        self.assertEqual(len(r["proposals"]), 1)
        p = r["proposals"][0]
        self.assertEqual((p["kind"], p["answer"], p["count"], p["counter_examples"]), ("archive", "yes", 3, []))
        self.assertEqual(p["layer"], "memory")
        self.assertEqual(r["watch"], [])

    def test_counter_example_in_30_days_makes_watch(self):
        ds = [dec("a", "push-merge", "yes", "2026-12-12"), dec("b", "push-merge", "yes", "2026-12-13"),
              dec("c", "push-merge", "yes", "2026-12-15"), dec("z", "push-merge", "no", "2026-11-25")]
        r = dp.build(ds, TODAY, 7, [])
        self.assertEqual(r["proposals"], [])
        self.assertEqual(len(r["watch"]), 1)
        self.assertEqual(r["watch"][0]["counter_examples"], ["z"])

    def test_old_counter_example_ignored(self):
        ds = [dec("a", "commit", "yes", "2026-12-12"), dec("b", "commit", "yes", "2026-12-13"),
              dec("c", "commit", "yes", "2026-12-15"), dec("z", "commit", "no", "2026-10-01")]
        self.assertEqual(len(dp.build(ds, TODAY, 7, [])["proposals"]), 1)

    def test_two_is_watch_and_out_of_window_not_counted(self):
        ds = [dec("a", "commit", "yes", "2026-12-12"), dec("b", "commit", "yes", "2026-12-13"),
              dec("c", "commit", "yes", "2026-12-01")]
        r = dp.build(ds, TODAY, 7, [])
        self.assertEqual(r["proposals"], [])
        self.assertEqual(r["watch"][0]["count"], 2)

    def test_single_is_dropped(self):
        self.assertEqual(dp.build([dec("a", "commit", "yes", "2026-12-12")], TODAY, 7, [])["watch"], [])

    def test_other_kind_groups_by_key(self):
        ds = [dec("a", "other", "yes", "2026-12-12", "foo bar"), dec("b", "other", "yes", "2026-12-13", "foo bar"),
              dec("c", "other", "yes", "2026-12-14", "baz qux")]
        r = dp.build(ds, TODAY, 7, [])
        self.assertEqual(len(r["watch"]), 1)
        self.assertEqual(r["watch"][0]["key"], "foo bar")

    def test_possibly_covered_by_rule(self):
        ds = [dec("a", "archive", "yes", "2026-12-12"), dec("b", "archive", "yes", "2026-12-13"),
              dec("c", "archive", "yes", "2026-12-15")]
        r = dp.build(ds, TODAY, 7, ["- Always archive a done session after the merge."])
        self.assertEqual(r["proposals"][0]["covered_by"], ["- Always archive a done session after the merge."])


class KeyTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(dp.norm_key("Merge D12 5a1b2c3d fix/foo-bar now?"), dp.norm_key("Merge D99 aaaaaaaa fix/baz now?"))


if __name__ == "__main__":
    unittest.main()
