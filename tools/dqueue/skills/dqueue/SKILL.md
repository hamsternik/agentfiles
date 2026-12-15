---
name: dqueue
description: The decision queue of a project — one markdown table of the owner's open decisions, each with a default, an owner and a date — read and changed only with the `dqueue` CLI (agentfiles tools/dqueue). Use when a session must ask the owner a decision and wants it recorded, when the owner answers a D-id, when a decision is 2 h old with no answer, when somebody says "decision queue", "queue", "D<nn>", "open decisions", or when a watchdog needs the open rows. Any agent and any human can use it; it is not tied to the watchdog.
---

# dqueue: the decision queue

The queue is a markdown file in the project. Read and write it only with the `dqueue` CLI, never with Edit or Write:
the CLI checks the format, takes the next id, and refuses to write over a newer copy on the other machine.

Reference: agentfiles `tools/dqueue/README.md` (commands, flags, file format, freshness check).

## Find the queue

`dqueue` finds the queue by itself in `.dqueue/` at the git root: `queue.md` (shared, tracked) or `queue.local.md`
(this clone only, ignored by `.dqueue/.gitignore`). `--file PATH` (before the command) overrides it.
If it stops with `no .dqueue/`, run `dqueue init` (a shared queue) or `dqueue init --local-only` (this clone only).
`dqueue init` never overwrites a file. Never both queue files in one clone.

## Commands

| Need | Command |
|---|---|
| open rows | `dqueue list` (`--all`, `--json`, `--oldest-first`); `dqueue --fresh list` reads the newest copy (git upstream, then ssh) |
| next free id | `dqueue next-id` |
| ask the owner | `dqueue add --title "<at most 8 words>" --item "<details>" --default "<decision after 2 h>"` (`"none: <why>"` = never a default) |
| record the answer | `dqueue decide D<nn> "<answer>"` |
| change a decision (the old row ends, a new row opens, one write) | `dqueue add --title … --item … --default … --replaces D<nn>` |
| take the default (2 h, not none) | `dqueue default D<nn>` |
| ids with titles for a message | `dqueue ref D<nn> D<mm>` |
| move old rows to "Closed" | `dqueue close` |

Exit codes: 0 ok, 1 not found or file error, 2 refused, 64 usage. On 2, read the message: the local copy is outdated,
the row is not open, or the default is not due.

## Change a decision

A decision that is in the queue is not edited. If a requirement or a fact changes it, run `dqueue add … --replaces D<nn>`.
The old row gets `obsolete <YYYY-MM-DD>: replaced by D<new>`; the new item ends with `(replaces D<nn>)`. Only an open row can
be replaced (exit 2 otherwise). `list` hides obsolete rows and writes `D<new> (title; replaces D<old>)`; `list --all` shows
them; `ref D<old>` prints the chain to the open row (`D11 (a) → D22 (b)`). `decide` and `default` on an obsolete row exit 2
and name the successor. `dqueue close` moves an obsolete row after 7 days, like a decided one.

## Rules

- In a message to the owner, write each D-id with its title (`dqueue ref`).
- Never a default for a deletion, a plan or spec, a rule text, a commit or push, or a write to a shared or external system:
  give `--default "none: <why>"`.
