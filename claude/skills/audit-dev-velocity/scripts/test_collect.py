#!/usr/bin/env python3
"""Tests for collect.py. Run: python3 -m unittest test_collect.py (in this folder)."""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import collect  # noqa: E402

T = dt.datetime(2026, 10, 21, 10, 0, tzinfo=dt.timezone.utc)


def ts(minutes):
    return (T + dt.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def asst(m, content, usage=None, err=False):
    r = {"type": "assistant", "timestamp": ts(m), "sessionId": "s1", "cwd": "/nonexistent",
         "message": {"model": "claude-x", "content": content,
                     "usage": usage or {"input_tokens": 10, "cache_read_input_tokens": 90,
                                        "output_tokens": 5}}}
    if err:
        r["isApiErrorMessage"] = True
    return r


def user(m, text, kind="human"):
    return {"type": "user", "timestamp": ts(m), "sessionId": "s1", "origin": {"kind": kind},
            "message": {"content": text}}


def result(m, tool_id, text="ok", is_error=False):
    return {"type": "user", "timestamp": ts(m), "sessionId": "s1",
            "message": {"content": [{"type": "tool_result", "tool_use_id": tool_id,
                                     "content": text, "is_error": is_error}]}}


def tool(m, tool_id, name, inp):
    return asst(m, [{"type": "tool_use", "id": tool_id, "name": name, "input": inp}])


FIXTURE = [
    {"type": "custom-title", "customTitle": "Fixture session", "sessionId": "s1"},
    user(-120, "too old, outside the window"),
    user(0, "start the work"),
    tool(1, "t1", "AskUserQuestion", {"questions": []}),
    result(31, "t1", "answer"),                       # 30 min wait on the question
    tool(32, "t2", "Bash", {"command": "sleep 60; ls"}),
    result(35, "t2", "Exit code 1 boom", is_error=True),
    asst(36, [{"type": "text", "text": "done"}]),
    user(96, "next step"),                             # 60 min human wait
    asst(97, [{"type": "text", "text": "You've hit your session limit · resets 3am"}], err=True),
    asst(127, [{"type": "text", "text": "back"}]),     # 30 min lost to the limit
    user(128, "monitor event", kind="task-notification"),
    asst(129, [{"type": "text", "text": "noted"}],
         usage={"input_tokens": 1, "cache_read_input_tokens": 999, "output_tokens": 1}),
    {"type": "system", "subtype": "compact_boundary", "timestamp": ts(130), "sessionId": "s1"},
]


class CollectTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        proj = os.path.join(cls.tmp.name, "-Users-x-Developer--work-demo")
        os.makedirs(proj)
        with open(os.path.join(proj, "s1.jsonl"), "w") as f:
            for r in FIXTURE:
                f.write(json.dumps(r) + "\n")
        out = os.path.join(cls.tmp.name, "out.json")
        subprocess.run([sys.executable, os.path.join(HERE, "collect.py"), "--hours", "3",
                        "--until", ts(150), "--root", cls.tmp.name, "--out", out],
                       check=True, capture_output=True)
        cls.data = json.load(open(out))
        cls.s = cls.data["sessions"][0]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_project_name(self):
        self.assertEqual(collect.project_name("-Users-someone-Developer--work-example-app"), "example-app")
        user = os.path.basename(os.path.expanduser("~"))
        self.assertEqual(collect.project_name(f"-Users-{user}-Developer--{user}-example-app"), "example-app")
        self.assertIn("demo", self.data["projects"])

    def test_window_drops_old_records(self):
        self.assertEqual(self.s["human_msgs"], 2)
        self.assertEqual(self.s["title"], "Fixture session")

    def test_human_wait(self):
        self.assertEqual(self.s["human_wait"]["n"], 1)
        self.assertEqual(self.s["human_wait"]["median_s"], 3600)
        self.assertEqual(self.s["human_wait"]["over_30min"], 1)

    def test_ask_user_wait(self):
        self.assertEqual(self.s["ask_user"], {"n": 1, "total_wait_s": 1800, "max_wait_s": 1800})

    def test_errors_sleep_compaction(self):
        self.assertEqual(self.s["tool_errors"], {"Bash": 1})
        self.assertEqual(self.s["sleep_cmds"], 1)
        self.assertEqual(self.s["compactions"], 1)
        self.assertEqual(self.s["notifications"], 1)

    def test_limit_lost_time(self):
        self.assertEqual(len(self.s["limit_hits"]), 1)
        self.assertEqual(self.s["limit_hits"][0]["lost_s"], 1800)
        self.assertEqual(self.data["limit_blocked_wall_s"], 1800)

    def test_tokens_by_trigger(self):
        self.assertEqual(self.s["tokens_by_trigger"]["notification"], 1000)
        self.assertEqual(self.data["projects"]["demo"]["tokens_in_notification"], 1000)

    def test_union_seconds_counts_overlap_once(self):
        a = [(T, T + dt.timedelta(minutes=10)), (T + dt.timedelta(minutes=5), T + dt.timedelta(minutes=20)),
             (T + dt.timedelta(minutes=30), T + dt.timedelta(minutes=31))]
        self.assertEqual(collect.union_seconds(a), 21 * 60)


if __name__ == "__main__":
    unittest.main()
