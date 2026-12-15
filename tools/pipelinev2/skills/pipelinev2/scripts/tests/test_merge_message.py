"""pipelinev2 merge: the verdict line and the commit trailers (use cases 19-21)."""
import subprocess
import sys
import unittest

sys.path.insert(0, __file__.rsplit("/tests/", 1)[0])
from test_pipelinev2 import Repo, fp, git  # noqa: E402


class MergeMessage(Repo):
    def merged_message(self, *extra):
        self.start_with_fix()
        self.assertEqual(self.verify().returncode, 0)
        r = fp(self.root, "merge", "bug", *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return git(self.root, "log", "-1", "--format=%B", "main")

    def test_19_trailers_stay_at_the_end(self):
        msg = self.merged_message("--message", "Merge fix/bug: add\n\nCo-Authored-By: A <a@b>\nClaude-Session: https://x/y")
        lines = msg.splitlines()
        self.assertEqual(lines[-2:], ["Co-Authored-By: A <a@b>", "Claude-Session: https://x/y"])
        self.assertIn("pipelinev2 verdict: pass", msg)
        self.assertLess(msg.index("pipelinev2 verdict"), msg.index("Co-Authored-By"))
        trailers = subprocess.run(["git", "interpret-trailers", "--parse"], input=msg, capture_output=True,
                                  text=True).stdout
        self.assertIn("Co-Authored-By: A <a@b>", trailers)

    def test_20_no_trailers_puts_the_verdict_at_the_end(self):
        msg = self.merged_message("--message", "Merge fix/bug: add")
        self.assertTrue(msg.splitlines()[-1].startswith("pipelinev2 verdict: pass"), msg)

    def test_21_default_message_then_the_verdict(self):
        msg = self.merged_message()
        self.assertTrue(msg.startswith("Merge fix/bug: add(2,2) gave 0"), msg)
        self.assertTrue(msg.splitlines()[-1].startswith("pipelinev2 verdict: pass"), msg)


if __name__ == "__main__":
    unittest.main()
