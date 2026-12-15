"""The `obsolete` status: `add --replaces D<nn>` closes an open row and opens its successor in one write.
Design: the watchdog chat of 2026-12-15, row D09 of the slave queue. There is no `obsolete` command and no `edit`:
a changed decision is a new row, and the old row says `obsolete <date>: replaced by D<new>`."""
import json
import unittest

from common import SHELF, queue, row
from test_fresh import Base as FreshBase
from test_table import Base

OLD = row("D10", "2026-11-20", "**pick a store** — which one?", status="open")
OBSOLETE = "obsolete 2026-11-26: replaced by D11"


class Replaces(Base):
    def setUp(self):
        super().setUp()
        self.q.write_text(queue(OLD, row("D12", "2026-11-20", "**done** — x", status="decided 2026-11-21: A")))

    def replace(self, rid="D10", *extra):
        return self.dq("add", "--title", "pick a store, redo", "--item", "Which store, with the new limit?",
                       "--default", "A", "--replaces", rid, *extra)

    def test_40_one_write_opens_the_successor_and_marks_the_old_row(self):
        r = self.replace()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "added D41")  # D40 is the ref of C03
        rows = self.by_id()
        self.assertEqual(rows["D10"]["status"], "obsolete 2026-11-26: replaced by D41")
        self.assertEqual(rows["D41"]["status"], "open")
        self.assertEqual(rows["D41"]["item"],
                         "**pick a store, redo** — Which store, with the new limit? (replaces D10)")

    def test_40_every_other_line_stays_byte_for_byte(self):
        before = self.q.read_text().splitlines()
        self.assertEqual(self.replace().returncode, 0)
        after = self.q.read_text().splitlines()
        self.assertEqual([x for x in after if not x.startswith(("| D10 ", "| D41 "))],
                         [x for x in before if not x.startswith("| D10 ")])

    def test_41_only_an_open_row_can_be_replaced(self):
        before = self.q.read_bytes()
        for rid, code in (("D12", 2), ("D99", 1)):  # decided, unknown
            with self.subTest(rid=rid):
                r = self.replace(rid)
                self.assertEqual(r.returncode, code, r.stderr)
                self.assert_unchanged(before)

    def test_41_an_obsolete_row_cannot_be_replaced_again(self):
        self.assertEqual(self.replace().returncode, 0)
        before = self.q.read_bytes()
        r = self.replace("D10")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("D10", r.stderr)
        self.assert_unchanged(before)

    def test_42_a_chain_works_the_same_way(self):
        self.assertEqual(self.replace("D10").returncode, 0)
        self.assertEqual(self.replace("D41").returncode, 0)
        rows = self.by_id()
        self.assertEqual(rows["D10"]["status"], "obsolete 2026-11-26: replaced by D41")
        self.assertEqual(rows["D41"]["status"], "obsolete 2026-11-26: replaced by D42")
        self.assertTrue(rows["D42"]["item"].endswith("(replaces D41)"))

    def test_42_a_bad_title_still_exits_64_and_writes_nothing(self):
        before = self.q.read_bytes()
        r = self.dq("add", "--title", "a | b", "--item", "x", "--default", "A", "--replaces", "D10")
        self.assertEqual(r.returncode, 64, r.stderr)
        self.assert_unchanged(before)

    def test_43_json_has_replaces_and_replaced_by(self):
        self.assertEqual(self.replace().returncode, 0)
        rows = {x["id"]: x for x in self.rows_json("--all")}
        self.assertEqual((rows["D10"]["replaces"], rows["D10"]["replaced_by"]), (None, "D41"))
        self.assertEqual((rows["D41"]["replaces"], rows["D41"]["replaced_by"]), ("D10", None))
        self.assertEqual((rows["D12"]["replaces"], rows["D12"]["replaced_by"]), (None, None))

    def test_44_list_hides_the_obsolete_row_and_names_the_old_one(self):
        self.assertEqual(self.replace().returncode, 0)
        lines = self.dq("list").stdout.splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(lines[0], "D41 (pick a store, redo; replaces D10)  open  0 h")

    def test_44_a_list_line_keeps_3_columns_for_shelf_crawl_status_py(self):
        """status.py splits a line on two spaces: first[0] is id + title, first[-1] is the age."""
        self.assertEqual(self.replace().returncode, 0)
        parts = self.dq("list").stdout.splitlines()[0].split("  ")
        self.assertEqual(parts, ["D41 (pick a store, redo; replaces D10)", "open", "0 h"])

    def test_44_the_title_never_takes_the_replaces_note(self):
        self.assertEqual(self.replace().returncode, 0)
        self.assertEqual(self.dq("ref", "D41").stdout, "D41 (pick a store, redo)\n")
        self.assertEqual({x["id"]: x["title"] for x in self.rows_json("--all")}["D41"], "pick a store, redo")

    def test_44_list_all_shows_the_obsolete_row_with_its_successor(self):
        self.assertEqual(self.replace().returncode, 0)
        lines = self.dq("list", "--all").stdout.splitlines()
        self.assertIn("D10 (pick a store)  obsolete 2026-11-26: replaced by D41  6 d", lines)

    def test_44_ref_of_an_obsolete_row_points_to_the_successor(self):
        self.assertEqual(self.replace().returncode, 0)
        self.assertEqual(self.dq("ref", "D10").stdout, "D10 (pick a store) → D41 (pick a store, redo)\n")
        self.assertEqual(self.dq("ref", "D41", "D12").stdout, "D41 (pick a store, redo), D12 (done)\n")

    def test_44_ref_of_a_chain_prints_every_step_to_the_open_row(self):
        self.assertEqual(self.replace("D10").returncode, 0)
        self.assertEqual(self.replace("D41").returncode, 0)
        self.assertEqual(self.dq("ref", "D10").stdout,
                         "D10 (pick a store) → D41 (pick a store, redo) → D42 (pick a store, redo)\n")
        self.assertEqual(self.dq("ref", "D41").stdout, "D41 (pick a store, redo) → D42 (pick a store, redo)\n")

    def test_45_decide_and_default_on_an_obsolete_row_name_the_successor(self):
        self.q.write_text(queue(row("D10", "2026-11-20", "**pick a store** — which one?", status=OBSOLETE),
                                row("D11", "2026-11-26", "**pick again** — x (replaces D10)")))
        before = self.q.read_bytes()
        for args in (("decide", "D10", "B"), ("default", "D10")):
            with self.subTest(cmd=args[0]):
                r = self.dq(*args)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("D10 is obsolete: use D11", r.stderr)
                self.assert_unchanged(before)

    def test_46_close_moves_an_obsolete_row_after_7_days(self):
        self.q.write_text(queue(
            row("D10", "2026-11-01", "**old** — a", status="obsolete 2026-11-10: replaced by D11"),
            row("D11", "2026-11-10", "**mid** — b (replaces D10)", status="obsolete 2026-11-24: replaced by D41"),
            row("D41", "2026-11-24", "**new** — c (replaces D11)")))
        r = self.dq("close")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "closed D10")  # D11 is 2 days old
        self.assertEqual([x["id"] for x in self.rows_json("--all")], ["D11", "D41"])
        self.assertIn("| C04 | D10 | 2026-11-01 | **old** — a | obsolete 2026-11-10: replaced by D11 |",
                      self.q.read_text())
        self.assertEqual(self.dq("ref", "D10").stdout, "D10 (old) → D11 (mid) → D41 (new)\n")


class Edges(Base):
    """Cases that a hand-written or odd queue can hold."""

    def test_48_a_cyclic_chain_does_not_loop(self):
        self.q.write_text(queue(
            row("D10", "2026-11-20", "**a** — x", status="obsolete 2026-11-21: replaced by D11"),
            row("D11", "2026-11-20", "**b** — y", status="obsolete 2026-11-22: replaced by D10")))
        self.assertEqual(self.dq("ref", "D10").stdout, "D10 (a) → D11 (b)\n")
        self.assertEqual(self.dq("list").stdout, "")
        self.assertEqual(len(self.dq("list", "--all").stdout.splitlines()), 2)

    def test_49_ref_from_a_closed_row_follows_a_chain_that_is_closed_too(self):
        self.q.write_text(queue(row("D41", "2026-11-25", "**c** — z (replaces D11)")).replace(
            "| C03 | D40 | 2026-10-01 | x | dropped |\n",
            "| C03 | D40 | 2026-10-01 | x | dropped |\n"
            "| C04 | D10 | 2026-11-01 | **a** — x | obsolete 2026-11-02: replaced by D11 |\n"
            "| C05 | D11 | 2026-11-02 | **b** — y (replaces D10) | obsolete 2026-11-03: replaced by D41 |\n"))
        self.assertEqual(self.dq("ref", "D10").stdout, "D10 (a) → D11 (b) → D41 (c)\n")

    def test_50_a_pipe_in_the_item_survives_add_replaces(self):
        self.q.write_text(queue(OLD))
        r = self.dq("add", "--title", "redo", "--item", "pick a | b", "--default", "A", "--replaces", "D10")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = self.by_id()
        self.assertEqual(rows["D41"]["item"], "**redo** — pick a | b (replaces D10)")
        self.assertEqual(rows["D10"]["status"], "obsolete 2026-11-26: replaced by D41")
        self.assertEqual(len(self.q.read_text().splitlines()), len(queue(OLD).splitlines()) + 1)

    def test_51_a_plain_add_cannot_fake_a_replaces_note(self):
        """An item that itself ends in "(replaces D10)" would link two rows with no obsolete status."""
        self.q.write_text(queue(OLD))
        before = self.q.read_bytes()
        r = self.dq("add", "--title", "fake", "--item", "x (replaces D10)", "--default", "A")
        self.assertEqual(r.returncode, 64, r.stderr)
        self.assertIn("--replaces", r.stderr)
        self.assert_unchanged(before)

    def test_53_with_replaces_the_real_note_is_the_last_one(self):
        self.q.write_text(queue(OLD, row("D11", "2026-11-20", "**other** — y")))
        r = self.dq("add", "--title", "redo", "--item", "x (replaces D11)", "--default", "A", "--replaces", "D10")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = self.by_id()
        self.assertEqual(rows["D10"]["status"], "obsolete 2026-11-26: replaced by D41")
        self.assertEqual(rows["D11"]["status"], "open")
        self.assertEqual({x["id"]: x["replaces"] for x in self.rows_json("--all")}["D41"], "D10")

    def test_52_a_dangling_successor_ends_the_chain(self):
        self.q.write_text(queue(row("D10", "2026-11-20", "**a** — x", status="obsolete 2026-11-21: replaced by D99")))
        r = self.dq("ref", "D10")
        self.assertEqual((r.returncode, r.stdout), (0, "D10 (a)\n"), r.stderr)
        self.assertEqual(self.dq("list").stdout, "")
        self.assertIn("D10 is obsolete: use D99", self.dq("decide", "D10", "B").stderr)


class ReplacesFresh(FreshBase):
    def test_47_an_outdated_file_is_refused_like_any_write(self):
        self.newer_upstream()
        before = self.q.read_bytes()
        r = self.dq("add", "--title", "redo", "--item", "x", "--default", "A", "--replaces", "D10")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("outdated", r.stderr)
        self.assertEqual(self.q.read_bytes(), before)

    def test_47_an_up_to_date_file_is_written(self):
        r = self.dq("add", "--title", "redo", "--item", "x", "--default", "A", "--replaces", "D10")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("replaced by D41", self.q.read_text())


if __name__ == "__main__":
    unittest.main()
