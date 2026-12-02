# dqueue

The decision queue file of a project: parse it, change its rows, and check that the local copy is the newest one
when two machines share it through git. Standard library only; it runs on the system Python 3.9 (`/usr/bin/python3`).

Users: the watchdog skill (`watchdog.py queue …` imports the package and adds the Inbox and the wake-up lines), and
shelf-crawl `status.py` (the CLI, `--file … --fresh [--ssh HOST] list --oldest-first`).

The global flags `--file`, `--fresh`, `--no-fresh` and `--ssh` come before the command:
`dqueue --file F --fresh list`, not `dqueue --file F list --fresh` (that one is a usage error, exit 64).

## Run

```
tools/dqueue/bin/dqueue --file docs/decisions/queue.md list            # open rows: D<nn> (title)  status  age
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

`python3 -m unittest discover -s tests` in this folder (or `make test` in the repo root). Use cases: the plan
`docs/local/decision-queue-tool-plan-20261202.md` of shelf-crawl (cases 1–37).
