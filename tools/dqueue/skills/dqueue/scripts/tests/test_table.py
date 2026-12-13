"""Use cases 1-11: the parser and the writer of the queue file, through the CLI (no git repo: the freshness check
cannot run, so a write goes on with a warning; test_fresh.py covers the check)."""
import json
import tempfile
import unittest
from pathlib import Path

from common import HEAD_TEMPLATE, SHELF, queue, row, run


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.q = self.root / "queue.md"
        self.q.write_text(SHELF)

    def tearDown(self):
        self._td.cleanup()

    def dq(self, *args, **kw):
        return run("--file", str(self.q), *args, cwd=self.root, **kw)

    def rows_json(self, *flags):
        r = self.dq("list", "--json", *flags)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def by_id(self):
        return {x["id"]: x for x in self.rows_json("--all")}

    def assert_unchanged(self, before):
        self.assertEqual(self.q.read_bytes(), before)


class Headers(Base):
    def test_01_shelf_and_template_headers_read_the_same_scope(self):
        self.assertEqual(self.by_id()["D62"]["scope"], "a")
        self.q.write_text(queue(head=HEAD_TEMPLATE))
        r = self.dq("add", "--title", "pick one", "--item", "x", "--default", "y", "--scope", "s")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.by_id()["D41"]["scope"], "s")  # D40 is the ref of C03

    def test_02_an_escaped_pipe_keeps_the_row_listed(self):
        self.q.write_text(queue(row("D70", "2026-11-20", "item with a \\| pipe")))
        rows = self.rows_json()
        self.assertEqual([x["id"] for x in rows], ["D70"])
        self.assertEqual(rows[0]["item"], "item with a | pipe")


class Add(Base):
    def test_03_add_writes_one_row_and_keeps_every_other_line(self):
        r = self.dq("add", "--title", "push of SM main", "--item", "Push it now?", "--default", "A")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "added D67")
        new = self.by_id()["D67"]
        self.assertEqual((new["opened"], new["item"], new["default"], new["status"]),
                         ("2026-11-26 12:00 UTC", "**push of SM main** — Push it now?", "A", "open"))
        lines = self.q.read_text().splitlines()
        self.assertEqual([x for x in lines if not x.startswith("| D67 ")], SHELF.splitlines())
        self.assertLess(lines.index(next(x for x in lines if x.startswith("| D67 "))),
                        lines.index("## Closed"))

    def test_04_bad_titles_are_refused_with_exit_64(self):
        before = self.q.read_bytes()
        for title in ("", "   ", "a | b", "a|b", "line\nbreak", "carriage\rreturn", "bold ** inside",
                      "1 2 3 4 5 6 7 8 9"):
            with self.subTest(title=title):
                r = self.dq("add", "--title", title, "--item", "Pick", "--default", "A")
                self.assertEqual(r.returncode, 64, r.stderr)
                self.assertIn("title", r.stderr)
                self.assert_unchanged(before)

    def test_04_no_title_is_refused_and_8_words_pass(self):
        before = self.q.read_bytes()
        r = self.dq("add", "--item", "Pick", "--default", "A")
        self.assertEqual(r.returncode, 64, r.stderr)
        self.assert_unchanged(before)
        r = self.dq("add", "--title", "1 2 3 4 5 6 7 8", "--item", "Pick", "--default", "A")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.by_id()["D67"]["item"].startswith("**1 2 3 4 5 6 7 8** — Pick"))


class OldRowTitle(Base):
    def title(self, item, rid="D62"):
        self.q.write_text(SHELF.replace("| D62 | 2026-11-18 | old open item |", f"| {rid} | 2026-11-18 | {item} |"))
        return self.rows_json()[0]["title"]

    def test_05_the_title_stops_at_a_colon_or_a_parenthesis(self):
        self.assertEqual(self.title("Batch phase 2: restart it?"), "Batch phase 2")
        self.assertEqual(self.title("API key 2 (in the playbook) is full"), "API key 2")

    def test_05_a_clock_time_does_not_cut(self):
        self.assertEqual(self.title("Gate at 21:14 UTC got HTTP 429: stopped"), "Gate at 21:14 UTC got HTTP 429")

    def test_05_a_hand_written_prefix_with_the_own_id(self):
        self.assertEqual(self.title("D62 (push of SM main to origin): the queue commit"), "push of SM main to origin")
        self.assertEqual(self.title("D62 (push (SM main) to origin): the queue commit"), "push (SM main) to origin")

    def test_05_an_empty_start_takes_the_first_60_characters(self):
        self.assertEqual(
            self.title("(first written as D25; that id is also the other stage-2 row, so renumbered) More text"),
            "(first written as D25; that id is also the other stage-2")

    def test_05_another_id_is_part_of_the_title(self):
        self.assertEqual(self.title("D40 follow-up (a note): pick"), "D40 follow-up")

    def test_05_a_long_start_is_cut_at_a_word_and_a_word_that_ends_at_60_stays(self):
        self.assertEqual(
            self.title("Review the open questions of the audit and decide which of them need a new plan"),
            "Review the open questions of the audit and decide which of")
        sixty = "aaaaaaaaa " * 5 + "bbbbbbbbbb"
        self.assertEqual(self.title(sixty + " ccc"), sixty)

    def test_05_the_inbox_id_is_not_part_of_the_title(self):
        self.assertEqual(self.title("Load the Hy-Vee rows · Inbox I-20261127-1a2b"), "Load the Hy-Vee rows")

    def test_06_a_list_does_not_write(self):
        before = self.q.read_bytes()
        self.assertIn("D62 (old open item)", self.dq("list").stdout)
        self.assertIn("D62 (old open item)", self.dq("list", "--all", "--oldest-first").stdout)
        self.assert_unchanged(before)


class Ref(Base):
    def test_07_ids_in_the_given_order(self):
        r = self.dq("ref", "D66", "D62")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "D66 (decided lately), D62 (old open item)\n")

    def test_07_a_closed_row_by_its_ref(self):
        self.assertEqual(self.dq("ref", "D40", "D62").stdout, "D40 (x), D62 (old open item)\n")

    def test_07_unknown_id_exit_1_no_output(self):
        r = self.dq("ref", "D62", "D99")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertIn("D99", r.stderr)


class NextId(Base):
    def test_08_the_highest_d_number_plus_one(self):
        self.assertEqual(self.dq("next-id").stdout, "D67\n")

    def test_08_a_closed_ref_and_a_mention_in_an_item_count(self):
        self.q.write_text(queue(row("D03", "2026-11-20", "see D80 first")))
        self.assertEqual(self.dq("next-id").stdout, "D81\n")
        self.q.write_text(queue())
        self.assertEqual(self.dq("next-id").stdout, "D41\n")  # C03 has ref D40


class Decide(Base):
    def test_09_an_open_row_is_decided(self):
        r = self.dq("decide", "D62", "B")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "decided D62")
        self.assertEqual(self.by_id()["D62"]["status"], "decided 2026-11-26: B")

    def test_09_a_decided_row_is_refused_with_exit_2(self):
        before = self.q.read_bytes()
        r = self.dq("decide", "D66", "B")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assert_unchanged(before)

    def test_09_an_unknown_id_is_exit_1(self):
        before = self.q.read_bytes()
        r = self.dq("decide", "D99", "B")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("D99", r.stderr)
        self.assert_unchanged(before)


class Default(Base):
    def test_10_a_none_default_is_never_taken(self):
        before = self.q.read_bytes()
        self.assertEqual(self.dq("default", "D62").returncode, 2)
        self.assert_unchanged(before)

    def test_10_under_2_h_is_refused_and_3_h_is_taken(self):
        self.q.write_text(queue(row("D70", "2026-11-26 11:00 UTC", "young"), row("D71", "2026-11-26 09:00 UTC", "old")))
        before = self.q.read_bytes()
        self.assertEqual(self.dq("default", "D70").returncode, 2)
        self.assert_unchanged(before)
        r = self.dq("default", "D71")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.by_id()["D71"]["status"], "default taken 2026-11-26 12:00 UTC: A")

    def test_10_a_date_only_row_counts_from_the_end_of_its_day(self):
        self.q.write_text(queue(row("D70", "2026-11-26", "today"), row("D71", "2026-11-25", "yesterday")))
        self.assertEqual(self.dq("default", "D70").returncode, 2)
        self.assertEqual(self.dq("default", "D71").returncode, 0)


class Close(Base):
    def test_11_only_rows_decided_over_7_days_ago_move(self):
        self.q.write_text(SHELF.replace("| decided long ago |", "| **old one** — decided long ago |"))
        r = self.dq("close")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([x["id"] for x in self.rows_json("--all")], ["D62", "D66"])
        text = self.q.read_text()
        self.assertIn("| C04 | D65 | 2026-11-10 | **old one** — decided long ago | decided 2026-11-12: A |", text)
        self.assertIn("Rules text.", text)
        self.assertEqual(self.dq("ref", "D65").stdout, "D65 (old one)\n")


if __name__ == "__main__":
    unittest.main()
