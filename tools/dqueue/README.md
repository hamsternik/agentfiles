# dqueue

The decision queue file of a project: parse it, change its rows, and check that the local copy is the newest one
when two machines share it through git. Standard library only. The launcher runs through `uv` on the Python that its
header pins (`requires-python = "==3.15.*"`); uv downloads that Python when it is missing.

Users: any human or agent through the CLI (skill `dqueue`, agentfiles `claude/skills/dqueue`), the watchdog skill, and
shelf-crawl `status.py` (the CLI, `--file … --fresh [--ssh HOST] list --oldest-first`).

The global flags `--file`, `--fresh`, `--no-fresh` and `--ssh` come before the command:
`dqueue --file F --fresh list`, not `dqueue --file F list --fresh` (that one is a usage error, exit 64).

## Queue file

`--file F` (before the command) names the queue file. Without it, dqueue reads `.dqueue.toml` at the git root of the
current folder:

```toml
# Path of the queue file, relative to the git root.
file = ".claude/docs/queue.md"
```

Strict: `file` is required, a relative path that stays in the project; another key is an error. A missing or bad config
is exit 1 with the fix; there is no silent default.

`dqueue init [--file PATH] [--local-only]` writes `.dqueue.toml` (default `file = ".claude/docs/queue.md"`) and the
queue from `templates/queue.md`. It never overwrites: each file is `created` or `kept`. An existing config with another
`file` than `--file` is exit 1. `--local-only` also adds `/.dqueue.toml` to `.git/info/exclude` (once), also on an
existing config; the queue file is never excluded. Without the flag, `init` does not touch git.

## Run

```
tools/dqueue/bin/dqueue init --local-only --file docs/decisions/queue.md
tools/dqueue/bin/dqueue list                                           # open rows: D<nn> (title)  status  age
tools/dqueue/bin/dqueue --file docs/decisions/queue.md list            # the same, with an explicit file
tools/dqueue/bin/dqueue --file … --fresh [--ssh HOST] list --oldest-first
tools/dqueue/bin/dqueue --file … list --all | --json
tools/dqueue/bin/dqueue --file … ref D80 D84                           # D80 (title), D84 (title)
tools/dqueue/bin/dqueue --file … next-id
tools/dqueue/bin/dqueue --file … add --title "<at most 8 words>" --item TEXT --default TEXT [--scope S] [--owner O]
tools/dqueue/bin/dqueue --file … decide D80 "answer"
tools/dqueue/bin/dqueue --file … default D80                           # refused before 2 h or with a "none" default
tools/dqueue/bin/dqueue --file … close                                 # rows done > 7 days ago go to "## Closed"
```

The launcher finds its package by its own path; a link to it works. Library: put `tools/dqueue` on `sys.path`, then
`import dqueue` (`$DQUEUE_HOME` in watchdog.py).

- Exit codes: 0 ok, 1 not found or file error, 2 refused, 64 usage.
- Age: `<n> h` under 24 h, `<n> d` from 24 h (rounded down), `?` for no date.
- `--fresh` (reads): `git fetch`, then `git show <upstream>:<file>`; local edits and local commits that are not pushed
  win; ssh `cat ~/<same path>` when the fetch fails. One `queue: <note>` line on stderr. The working tree and HEAD
  do not change.
- Writes: the same check runs first. A local file that is outdated is not written (exit 2); a check that cannot run
  (no upstream, fetch and ssh fail) gives a `queue:` warning and the write goes on. `--no-fresh` skips the check.
- `$DQUEUE_TIMEOUT`: seconds for each git or ssh call (default 30). `$DQUEUE_NOW`: the clock (tests).

## File format

The main table is the first table with a "default" column: id, opened, item, scope (or "rows / scope"), default if no
answer, owner, status. The Closed table is the first table after `## Closed`: id, ref, opened, item, status. A cell may
hold an escaped pipe (`\|`). A write changes only its own row; every other line stays byte for byte. The item starts
with the short title: `**<title>** — <details>`; an older row gets its title from the start of the item.

## Tests

`uv run --no-project --python 3.15 python -m unittest discover -s tests` in this folder (or `make test` in the repo root). Use cases: the plan
`docs/local/decision-queue-tool-plan-20261202.md` of shelf-crawl (cases 1–37).
