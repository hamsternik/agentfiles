"""Shared helpers of the dqueue tests. Run all tests: python3 -m unittest discover -s tests (in tools/dqueue/skills/dqueue/scripts).

Use cases: shelf-crawl docs/local/decision-queue-tool-plan-20261202.md (the chat list of 2026-12-02, cases 1-37).
Every case runs the CLI bin/dqueue in a child process; the clock is DQUEUE_NOW."""
import os
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
BIN = TOOL / "bin" / "dqueue"
NOW = "2026-11-26T12:00:00Z"

HEAD_SHELF = ("| id | opened | item | rows / scope | default if no answer | owner | status |\n"
              "|---|---|---|---|---|---|---|\n")
HEAD_TEMPLATE = ("| id | opened | item | scope | default if no answer | owner | status |\n"
                 "|---|---|---|---|---|---|---|\n")
CLOSED = """
## Closed

| id | ref | opened | item | status |
|---|---|---|---|---|
| C03 | D40 | 2026-10-01 | x | dropped |
"""

SHELF = """# Decision queue

Rules text.

""" + HEAD_SHELF + """| D62 | 2026-11-18 | old open item | a | none: the owner decides | owner | open |
| D65 | 2026-11-10 | decided long ago | b | A | owner | decided 2026-11-12: A |
| D66 | 2026-11-24 | decided lately | c | A | owner | decided 2026-11-25: A |
""" + CLOSED


def row(rid, opened, item, default="A", status="open", scope="s", owner="owner"):
    return f"| {rid} | {opened} | {item} | {scope} | {default} | {owner} | {status} |\n"


def queue(*rows, head=HEAD_SHELF):
    """A queue file text with the given main-table rows and the Closed table of SHELF."""
    return "# Decision queue\n\nRules text.\n\n" + head + "".join(rows) + CLOSED


def run(*args, cwd, now=NOW, path_first=None, env=None):
    """bin/dqueue with args; DQUEUE_* of the caller are removed; path_first goes before PATH (stubs)."""
    e = {k: v for k, v in os.environ.items() if not k.startswith("DQUEUE_")}
    e["DQUEUE_NOW"] = now
    e["GIT_TERMINAL_PROMPT"] = "0"
    if path_first:
        e["PATH"] = str(path_first) + os.pathsep + e["PATH"]
    e.update(env or {})
    return subprocess.run([sys.executable, str(BIN), *args], text=True, capture_output=True, env=e, cwd=str(cwd),
                          timeout=120)
