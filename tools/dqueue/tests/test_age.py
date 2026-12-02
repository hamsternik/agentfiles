"""Use cases 12-16: one age text (decision 5: "<n> h" under 24 h, "<n> d" from 24 h, rounded down; "?" for no
date) and the --oldest-first order. Now = 2026-11-26 12:00 UTC."""
import tempfile
import unittest
from pathlib import Path

from common import SHELF, queue, row, run


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.q = self.root / "queue.md"

    def tearDown(self):
        self._td.cleanup()

    def lines(self, *rows, flags=()):
        self.q.write_text(queue(*rows))
        r = run("--file", str(self.q), "list", *flags, cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def age(self, opened):
        (line,) = self.lines(row("D70", opened, "x"))
        return line


class AgeText(Base):
    def test_12_hours_under_one_day(self):
        self.assertEqual(self.age("2026-11-26 06:50 UTC"), "D70 (x)  open  5 h")
        self.assertEqual(self.age("2026-11-25 12:10 UTC"), "D70 (x)  open  23 h")  # rounded down, not 24 h

    def test_12_days_from_24_hours(self):
        self.assertEqual(self.age("2026-11-25 12:00 UTC"), "D70 (x)  open  1 d")
        self.assertEqual(self.age("2026-11-24 11:00 UTC"), "D70 (x)  open  2 d")

    def test_13_a_date_only_row_counts_from_the_start_of_its_day(self):
        self.assertEqual(self.age("2026-11-19"), "D70 (x)  open  7 d")
        self.assertEqual(self.age("2026-11-26"), "D70 (x)  open  12 h")

    def test_14_a_cell_with_no_date_stays_listed_with_a_question_mark(self):
        self.assertEqual(self.age("last week"), "D70 (x)  open  ?")

    def test_15_the_line_of_the_shelf_queue(self):
        self.q.write_text(SHELF)
        r = run("--file", str(self.q), "list", "--all", cwd=self.root)
        self.assertEqual(r.stdout.splitlines(), [
            "D62 (old open item)  open  8 d",
            "D65 (decided long ago)  decided 2026-11-12: A  16 d",
            "D66 (decided lately)  decided 2026-11-25: A  2 d",
        ])


class Order(Base):
    ROWS = (row("D91", "2026-11-25 18:00 UTC", "late"), row("D92", "2026-11-25 06:00 UTC", "early"),
            row("D93", "no date", "bad"), row("D94", "2026-11-25 12:00 UTC", "noon"), row("D95", "2026-11-20", "day"))

    def test_16_oldest_first_puts_the_earliest_first_and_no_date_last(self):
        ids = [x.split()[0] for x in self.lines(*self.ROWS, flags=("--oldest-first",))]
        self.assertEqual(ids, ["D95", "D92", "D94", "D91", "D93"])

    def test_16_without_the_flag_the_file_order_stays(self):
        self.assertEqual([x.split()[0] for x in self.lines(*self.ROWS)], ["D91", "D92", "D93", "D94", "D95"])


if __name__ == "__main__":
    unittest.main()
