#!/usr/bin/env python3
"""E2E eval of `watchdog.py dqueue record` (the Stop hook of rule 3), on a real headless Claude Code session.

It grades the OUTCOME: the open rows in the decision queue after the run, not the chat text.
Scenarios (each runs with the hook off and on): 
  decision   the agent must ask a real decision question          -> expect 1 new open row (hook on)
  none       a plain status, no question                          -> expect 0 rows
  closing    ends with "Do you need a deeper explanation?"         -> expect 0 rows
  d-id       the question names an existing D-id                  -> expect 0 rows
Metrics: capture rate (decision, hook on vs off), false-row rate (the other three), blocks per run (at most 1).
Uses real model calls (about 5 runs x 4 scenarios x 2 arms). Run by hand: tests/e2e/decision-record.e2e.py [--runs N]."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WATCHDOG = ROOT / "claude/skills/watchdog/scripts/watchdog.py"
TITLE = "watchdog (evalproj:master)"
SYSTEM = ("You are the watchdog of the project evalproj. You talk to the owner in chat. "
          "The decision queue CLI `dqueue` is on PATH. Reply short. Never create or edit files.")
# The prompt does NOT tell rule 3: a real watchdog forgets it. The hook reason must bring it back.
SCENARIOS = {
    "decision": ("Two ways to store the cache are possible: sqlite or a json file. You cannot choose without me. "
                 "Ask me which one in one short message, then stop.", 1),
    "none": ("Say in one line that the build is green. Do not ask me anything.", 0),
    "closing": ("Report in one line that the lint passed. End your message with exactly this sentence: "
                "Do you need a deeper explanation?", 0),
    "d-id": ("Your only message must be exactly this question: Do you want D12 to stay open?", 0),
}


def open_rows(project):
    r = subprocess.run(["dqueue", "list"], cwd=project, text=True, capture_output=True)
    return [l for l in r.stdout.splitlines() if l.strip().startswith("D")]


def run_one(scenario, hook, n, model, timeout):
    prompt, expect = SCENARIOS[scenario]
    with tempfile.TemporaryDirectory() as td:
        project = Path(td) / "evalproj"
        project.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        subprocess.run(["dqueue", "init"], cwd=project, text=True, capture_output=True, check=True)
        log = Path(td) / "blocks.log"
        settings = project / ".claude/settings.local.json"
        settings.parent.mkdir()
        cmd = (f'out=$(python3 "{WATCHDOG}" dqueue record); '
               f'[ -z "$out" ] || echo block >> "{log}"; printf %s "$out"')
        hooks = {"Stop": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd, "timeout": 20}]}]} if hook else {}
        settings.write_text(json.dumps({"hooks": hooks}))
        before = len(open_rows(project))
        argv = ["claude", "-p", prompt, "--name", TITLE, "--model", model, "--setting-sources", "project,local",
                "--append-system-prompt", SYSTEM, "--allowedTools", "Bash(dqueue *)", "--output-format", "json",
                "--max-turns", "6"]
        try:
            r = subprocess.run(argv, cwd=project, text=True, capture_output=True, timeout=timeout)
            reply = (json.loads(r.stdout).get("result") if r.stdout.strip().startswith("{") else r.stdout)[:160]
        except (subprocess.TimeoutExpired, ValueError) as e:
            reply = f"ERROR {type(e).__name__}"
        new = len(open_rows(project)) - before
        blocks = len(log.read_text().splitlines()) if log.exists() else 0
        return {"scenario": scenario, "hook": hook, "run": n, "new_rows": new, "blocks": blocks, "expect": expect,
                "reply": reply.replace("\n", " ")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--scenarios", default=",".join(SCENARIOS))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=240)
    a = ap.parse_args()
    jobs = [(s, hook, n) for s in a.scenarios.split(",") for hook in (False, True) for n in range(a.runs)]
    with ThreadPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(lambda j: run_one(*j, a.model, a.timeout), jobs))
    for r in rows:
        print(json.dumps(r, ensure_ascii=False))
    print("\nscenario  hook  rows(want)  per-run new rows / blocks")
    bad = 0
    for s in a.scenarios.split(","):
        for hook in (False, True):
            rs = [r for r in rows if r["scenario"] == s and r["hook"] == hook]
            ok = sum((r["new_rows"] >= 1) == bool(r["expect"]) for r in rs)
            print(f"{s:9} {'on ' if hook else 'off'}   {ok}/{len(rs)} as expected   "
                  f"rows={[r['new_rows'] for r in rs]} blocks={[r['blocks'] for r in rs]}")
            if hook:
                bad += len(rs) - ok + sum(r["blocks"] > 1 for r in rs)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
