#!/usr/bin/env python3
"""A successor prompt carries the open kickoff steps (D157, D160; shelf-crawl audit
dg-pilot-nf-ing-skip-root-cause-20261221, causes 8 and 10).

Use cases:
 K1 handoff --prompt-file K --handoff-file H: the prompt says "The kickoff K is the task; H is the state." and copies
    each open step of K verbatim (with its indented lines).
 K2 a step that the "## Kickoff steps" section of H marks "done" is not copied; one that it does not name is open.
 K3 a step marked "dropped: <reason>" is named in the prompt as "dropped: <reason>", never left out silently.
 K4 "dropped" with no reason is refused (exit 2): a step is never dropped silently.
 K5 H has no "## Kickoff steps" section: every step of K is open.
 K6 K has no "Steps:" list: the prompt says so and gives K as the task.
 K7 the --prompt-file of handoff cannot be read: refused (exit 1), no successor.
 K8 no successor prompt says "for the rules".
 K9 handoff with no --prompt-file: the prompt is as before (no kickoff line).
 S1 start --prompt-file is a usage error (exit 64) that names --first-prompt and `watchdog.py handoff`.
 S2 start --first-prompt that names a HANDOFF file is refused (exit 2) and names `watchdog.py handoff`.
 S3 start --first-prompt "Read <prompt file> first." still starts.
 K10 blank lines between steps, a non-indented sub-bullet, an indented list, indented numbered sub-items: no step lost.
 K11 the hand-off file cannot be read (with a kickoff): refused (exit 1); done steps never come back as open silently.
 S4 a prompt file whose name only contains "handoff" (x-handoff-y.md) still starts.
 K12 after the first step every line belongs to the last step; only a heading outside a code fence ends the list
     (a code fence, 3A., 1.1., "+ " bullets, a "# comment" in a fence lose no step).
 K13 two steps with the same number (Markdown "1. 1. 1."): refused (exit 2), the state cannot match them.
 K14 the list starts at "## Steps (in order)", "**Steps:**", "steps:"; "1)" numbering; an intro line before step 1.
 K15 only a CommonMark heading (0-3 spaces, 1-6 "#", a space) ends the list: "       # comment" and "#42 is" do not.
 K16 two steps lists in one kickoff: refused (exit 2). A "Steps:" line in a code fence does not start the list.
 K17 tabs count as 4 spaces of indent.
 K18 the hand-off names a step that the kickoff does not have: refused (exit 2).
 K19 the prompt names the done steps by id.
 S5 <HANDOFF.md> and [HANDOFF.md] are refused.
 K20 the kickoff has no steps list, but the hand-off names steps: refused (exit 2), not "do all of it".
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_start import StartBase, WORK  # noqa: E402
from test_watchdog import Base, OLD_ID, PROJECT  # noqa: E402

KICKOFF = """# Kickoff: a pilot

Task: the full catalog of one store.

Steps:
1. Confirm the profile.
2. Run the check. Continue only on PASS.
3. Read robots.txt.
3a. Count pass: load page 1 of each department.
   Then run `count` and record the budget.
4. Read catalog tiles. Open product pages for NF and ingredients.
5. Harvest.
Report to the watchdog: products read.

Cost rules: batch the calls.
"""

STATE = """# Hand-off: pilot

## State

- Git: clean.

## Kickoff steps

- 1: done
- 2: done
- 3: done
- 5: dropped: the owner moved the harvest to the load session (D99)

## Next steps

1. The other leaves.
"""


class HandoffBase(Base):
    def handoff(self, kickoff=KICKOFF, state=STATE, *extra):
        self.session(OLD_ID, "u1", "2026-11-24T10:00:00Z", title=f"{WORK} #aaaaaaaa", model="claude-sonnet-5-5")
        for f in self.sessions.glob("*.json"):  # one live old session also across sub-tests
            f.unlink()
        self.live(OLD_ID, f"{WORK} #aaaaaaaa")
        k, h = self.root / "kickoff.md", self.root / "HANDOFF.md"
        if kickoff is not None:
            k.write_text(kickoff)
        if state is not None:
            h.write_text(state)
        return self.cli("handoff", "--title", WORK, "--handoff-file", str(h), "--prompt-file", str(k),
                        "--project-dir", PROJECT, "--json", *extra), k, h

    def prompt(self, *a):
        r, k, h = self.handoff(*a)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["new"]["argv"][-1], k, h


class TestKickoffSteps(HandoffBase):
    def test_k1_the_kickoff_is_the_task(self):
        p, k, h = self.prompt()
        self.assertIn(f"The kickoff {k} is the task; {h} is the state.", p)
        self.assertIn("Open kickoff steps", p)
        self.assertIn("3a. Count pass: load page 1 of each department.\n   Then run `count` and record the budget.", p)
        self.assertIn("4. Read catalog tiles. Open product pages for NF and ingredients.", p)

    def test_k2_done_steps_are_not_copied_unnamed_are_open(self):
        p, _, _ = self.prompt()
        for done in ("1. Confirm the profile.", "2. Run the check.", "3. Read robots.txt."):
            self.assertNotIn(done, p)
        self.assertNotIn("Report to the watchdog: products read.", p)  # not a step: the list ends there

    def test_k3_dropped_is_named_with_its_reason(self):
        p, _, _ = self.prompt()
        self.assertIn("dropped: 5 (Harvest.): the owner moved the harvest to the load session (D99)", p)
        self.assertNotIn("\n5. Harvest.", p)

    def test_k4_dropped_with_no_reason_is_refused(self):
        r, _, _ = self.handoff(KICKOFF, STATE.replace("- 5: dropped: the owner moved the harvest to the load session "
                                                      "(D99)", "- 5: dropped"))
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn("5", r.stderr)
        self.assertIn("reason", r.stderr)
        self.assertFalse((self.cache / f"{OLD_ID}.successor").exists())

    def test_k5_no_section_every_step_is_open(self):
        p, _, _ = self.prompt(KICKOFF, "# Hand-off\n\n## State\n\n- clean\n")
        for step in ("1. Confirm the profile.", "2. Run the check. Continue only on PASS.", "3. Read robots.txt.",
                     "3a. Count pass", "4. Read catalog tiles.", "5. Harvest."):
            self.assertIn(step, p)
        self.assertNotIn("Dropped by an earlier session", p)

    def test_k6_no_steps_list(self):
        p, k, _ = self.prompt("# Kickoff\n\nTask: do the load.\n", "# Hand-off\n\n## State\n\n- clean\n")
        self.assertIn(f"The kickoff {k} is the task", p)
        self.assertIn("no numbered steps under \"Steps:\"", p)

    def test_k7_kickoff_cannot_be_read(self):
        r, k, _ = self.handoff(None, STATE)
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
        self.assertIn(str(k), r.stderr)
        self.assertFalse((self.cache / f"{OLD_ID}.successor").exists())

    def test_k8_never_for_the_rules(self):
        for state in (STATE, "", "## Kickoff steps\n\n- 1: done\n"):
            with self.subTest(state=state):
                p, _, _ = self.prompt(KICKOFF, state)
                self.assertNotIn("for the rules", p)

    def test_k9_no_prompt_file_as_before(self):
        self.session(OLD_ID, "u1", "2026-11-24T10:00:00Z", title=f"{WORK} #aaaaaaaa", model="claude-sonnet-5-5")
        self.live(OLD_ID, f"{WORK} #aaaaaaaa")
        r = self.cli("handoff", "--title", WORK, "--handoff-file", "h.md", "--project-dir", PROJECT, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        p = json.loads(r.stdout)["new"]["argv"][-1]
        self.assertTrue(p.startswith(f"Read h.md first. You continue the work of session {OLD_ID}"), p)
        self.assertNotIn("The kickoff", p)
        self.assertNotIn("Open kickoff steps", p)


class TestStepLists(HandoffBase):
    def steps(self, kickoff):
        p, _, _ = self.prompt(kickoff, "## Kickoff steps\n\n- 1: done\n")
        return p

    def test_k10_blank_lines_between_steps(self):
        p = self.steps("## Steps\n\n1. Confirm.\n\n2. Run the check.\n\n3. Harvest.\n\n## Rules\n\nCost rules: none.\n")
        self.assertIn("2. Run the check.", p)
        self.assertIn("3. Harvest.", p)
        self.assertNotIn("Cost rules", p)  # a heading ends the list

    def test_k10_a_sub_bullet_stays_with_its_step(self):
        p = self.steps("Steps:\n1. a\n- sub of 1\n2. b\n- sub of 2\n3. c\n")
        self.assertIn("2. b\n- sub of 2", p)
        self.assertIn("3. c", p)

    def test_k10_an_indented_list(self):
        p = self.steps("Steps:\n  1. a\n  2. b\n  3. c\n")
        self.assertIn("2. b", p)
        self.assertIn("3. c", p)
        self.assertNotIn("do all of it", p)

    def test_k10_indented_numbered_sub_items(self):
        p = self.steps("Steps:\n1. Do X:\n   1. x one\n   2. x two\n2. Do Y.\n")
        self.assertNotIn("x one", p)  # a part of step 1 (done)
        self.assertIn("2. Do Y.", p)

    def test_k12_no_line_ends_the_list_but_a_heading(self):
        for kickoff, want in (("Steps:\n1. Run:\n```\nmake test\n# a comment\n```\n2. Harvest.\n3. Report.\n",
                               ("2. Harvest.", "3. Report.")),
                              ("Steps:\n1. a\n3A. b\n4. c\n", ("3A. b", "4. c")),
                              ("Steps:\n1. a\n1.1. sub\n2. c\n", ("2. c",)),
                              ("Steps:\n1. a\n+ sub\n2. b\n", ("2. b",)),
                              ("Steps:\n1. a\nA text line.\n2. b\n", ("2. b",))):
            with self.subTest(kickoff=kickoff):
                p = self.steps(kickoff)
                for w in want:
                    self.assertIn(w, p)
                self.assertNotIn("none (all done or dropped)", p)

    def test_k13_the_same_number_twice_is_refused(self):
        r, _, _ = self.handoff("Steps:\n1. a\n1. b\n1. c\n", "## Kickoff steps\n\n- 1: done\n")
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn("1", r.stderr)
        self.assertFalse((self.cache / f"{OLD_ID}.successor").exists())

    def test_k14_list_starts(self):
        for head in ("## Steps (in order)", "**Steps:**", "steps:", "Steps:\nDo them in order:"):
            with self.subTest(head=head):
                p = self.steps(f"# K\n\n{head}\n1. a\n2. b\n")
                self.assertIn("2. b", p)
        p = self.steps("Steps:\n1) a\n2) b\n")
        self.assertIn("2) b", p)
        self.assertNotIn("1) a", p)  # done

    def test_k15_only_a_commonmark_heading_ends_the_list(self):
        for kickoff in ("Steps:\n1. Run:\n\n       # set up the venv\n       make\n2. Harvest.\n3. Report.\n",
                        "Steps:\n1. a\n#42 is the issue.\n2. Harvest.\n3. Report.\n"):
            with self.subTest(kickoff=kickoff):
                p = self.steps(kickoff)
                self.assertIn("2. Harvest.", p)
                self.assertIn("3. Report.", p)

    def test_k16_two_lists_are_refused(self):
        r, _, _ = self.handoff("## Steps to reproduce\n1. open\n2. click\n## Fix steps\n1. write test\n2. fix\n",
                               "## Kickoff steps\n\n- 1: done\n")
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn("steps list", r.stderr)

    def test_k16_a_steps_line_in_a_fence_does_not_start(self):
        p = self.steps("```\nSteps:\n1. example\n```\n## Steps\n1. real a\n2. real b\n")
        self.assertIn("2. real b", p)

    def test_k17_tabs(self):
        p, _, _ = self.prompt("Steps:\n\t1. a\n    2. b\n", "## Kickoff steps\n\n- 1: done\n")
        self.assertIn("2. b", p)

    def test_k18_an_unknown_step_in_the_handoff_is_refused(self):
        r, _, _ = self.handoff("Steps:\n1. a\n   2. b\n", "## Kickoff steps\n\n- 1: done\n- 2: open\n")
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertIn("2", r.stderr)
        self.assertFalse((self.cache / f"{OLD_ID}.successor").exists())

    def test_k19_done_steps_are_named(self):
        p, _, _ = self.prompt()
        self.assertIn("Done (by the hand-off file): 1, 2, 3.", p)

    def test_k20_no_steps_list_but_named_steps_is_refused(self):
        r, _, _ = self.handoff("# K\n\n1. a\n2. b\n", "## Kickoff steps\n\n- 1: done\n- 2: done\n")
        self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
        self.assertFalse((self.cache / f"{OLD_ID}.successor").exists())

    def test_k11_handoff_file_cannot_be_read(self):
        r, _, h = self.handoff(KICKOFF, None)
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
        self.assertIn(str(h), r.stderr)
        self.assertFalse((self.cache / f"{OLD_ID}.successor").exists())


class TestStartIsNotForSuccessors(StartBase):
    def test_s1_prompt_file_is_a_usage_error(self):
        r = self.start("--title", WORK, "--prompt-file", "docs/x.md")
        self.assertEqual((r.returncode, r.stdout), (64, ""), r.stderr)
        self.assertIn("--first-prompt", r.stderr)
        self.assertIn("watchdog.py handoff", r.stderr)

    def test_s2_a_handoff_file_in_the_prompt_is_refused(self):
        for text in ("Read crawlrun/x/HANDOFF.md and continue the pilot.",
                     "Read crawlrun/x/HANDOFF-c95afda1.md, then go on.",
                     "Read .claude/docs/handoffs/pilot-20261221.md first.",
                     "read handoff-load-20261210.md"):
            with self.subTest(text=text):
                r = self.start("--title", WORK, "--first-prompt", text)
                self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)
                self.assertIn("watchdog.py handoff", r.stderr)

    def test_s5_bracketed_names_are_refused(self):
        for text in ("Read <HANDOFF.md> first.", "Read [HANDOFF.md](x) first."):
            with self.subTest(text=text):
                r = self.start("--title", WORK, "--first-prompt", text)
                self.assertEqual((r.returncode, r.stdout), (2, ""), r.stderr)

    def test_s4_a_name_that_only_contains_handoff_still_starts(self):
        r = self.start("--title", WORK, "--first-prompt",
                       "Read .claude/docs/prompts/foodmaxx-full-harvest-handoff-20261214.md first.")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_s3_a_prompt_file_by_name_still_starts(self):
        r = self.start("--title", WORK, "--first-prompt", "Read .claude/docs/prompts/agentfiles-prompt-x.md first.")
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
