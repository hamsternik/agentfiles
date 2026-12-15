# dqueue

The decision queue file of a project: parse it, change its rows, and check that the local copy is the newest one
when two machines share it through git. Standard library only. The launcher runs through `uv` on the Python that its
header pins (`requires-python = "==3.15.*"`); uv downloads that Python when it is missing.

Users: any human or agent through the CLI (skill `dqueue`, `skills/dqueue/SKILL.md` here), the watchdog skill, and
shelf-crawl `status.py` (the CLI, `--file … --fresh [--ssh HOST] list --oldest-first`).

The global flags `--file`, `--fresh`, `--no-fresh` and `--ssh` come before the command:
`dqueue --file F --fresh list`, not `dqueue --file F list --fresh` (that one is a usage error, exit 64).

## Layout

```
tools/dqueue/
├── README.md               # this file
├── .gitignore
└── skills/dqueue/
    ├── SKILL.md            # the skill (linked to ~/.claude/skills/dqueue by install_watchdog_skill)
    ├── templates/queue.md  # the queue that `dqueue init` writes
    └── scripts/            # the CLI: bin/dqueue (linked to ~/.local/bin/dqueue), the package dqueue/, tests/
```

## Queue file

`--file F` (before the command) names the queue file. Without it, dqueue uses the one queue in `.dqueue/` at the git
root of the current folder:

```
.dqueue/
├── config.toml        # tracked; no keys now (strict: every key is an error)
├── .gitignore         # tracked; `*.local.*`: every clone ignores the local files, no setup
└── queue.md           # `dqueue init`: tracked, shared through git
    queue.local.md     # `dqueue init --local-only`: ignored; this clone owns it
```

One queue per clone: `queue.md` or `queue.local.md`, never both (both: exit 1). A missing directory, config or queue is
exit 1 with the fix; there is no silent default.

`dqueue init [--local-only]` writes the directory: the config, the ignore rule (added when an existing `.gitignore` has no
`*.local.*` line) and the queue from `templates/queue.md`. It never overwrites: each file is `created`, `kept` or
`updated` (the ignore rule). `init` never touches `.git/info/exclude`; it has no `--file`.

A local-only queue has no upstream: a write never compares, and `--fresh` reads the local file, or with `--ssh HOST`
the copy on HOST (`cat ~/<same path>`: the other machine's own queue).

## Run

```
dqueue init [--local-only]                            # .dqueue/ at the git root
dqueue list                                           # open rows: D<nn> (title)  status  age
dqueue --file docs/decisions/queue.md list            # the same, with an explicit file
dqueue --file … --fresh [--ssh HOST] list --oldest-first
dqueue --file … list --all | --json
dqueue --file … ref D80 D84                           # D80 (title), D84 (title); an obsolete row: D80 (a) → D90 (b)
dqueue --file … next-id
dqueue --file … add --title "<at most 8 words>" --item TEXT --default TEXT [--scope S] [--owner O]
dqueue --file … add … --replaces D80                  # D80 becomes `obsolete <date>: replaced by D<new>`; one write
dqueue --file … decide D80 "answer"
dqueue --file … default D80                           # refused before 2 h or with a "none" default
dqueue --file … close                                 # rows done > 7 days ago go to "## Closed"
```

The launcher finds its package by its own path; a link to it works. Library: put `tools/dqueue/skills/dqueue/scripts` on `sys.path`, then
`import dqueue`. shelf-crawl `status.py` runs the CLI: `$DQUEUE_HOME/bin/dqueue` (tests), else `dqueue` on PATH.

- `obsolete` status: `add --replaces D<nn>` takes the next id for the new row, ends the old open row with
  `obsolete <YYYY-MM-DD>: replaced by D<new>` and adds `(replaces D<nn>)` to the end of the new item, in one write
  (the freshness check runs first). A row that is not open: exit 2. `list` hides obsolete rows and writes
  `D<new> (title; replaces D<old>)` in the first column (the list line keeps 3 columns for `status.py`); `--json` has
  `replaces` and `replaced_by` (null when absent); `ref` follows the chain to the open row; `decide` and `default`
  on an obsolete row: exit 2, `D<old> is obsolete: use D<new>`; `close` moves it after 7 days.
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

`uv run --no-project --python 3.15 python -m unittest discover -s skills/dqueue/scripts/tests` in this folder (or `make test` in the repo root). Use cases: the plan
`docs/local/decision-queue-tool-plan-20261202.md` of shelf-crawl (cases 1–37).
