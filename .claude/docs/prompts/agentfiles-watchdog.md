# agentfiles (watchdog): session prompt

`agentfiles-watchdog` v1.1 · 2026-12-09 · owner: the owner · watchdog id: cea7061c-271d-4dd2-af9a-cd3436f2f6c0 (slave) · written by: cea7061c (first watchdog) · instructions in ASD-STE100 Simplified Technical English

**Rules.** Read `~/.claude/skills/watchdog/rules.md` first. This file holds only the project part. Project rules: the project
`CLAUDE.md` and the memory index. The slave watchdog is "agentfiles (watchdog-slave) #<id>". A new start (only when no slave
watchdog runs): skill `watchdog`, section A, with `--machine slave`. A hand-off: section B. Pin the new session.

## Steps (a successor, after a start or a hand-off)

1. **Check the tools.** `ScheduleWakeup` or `CronCreate` must be in your tool list (load them with ToolSearch if they are
   deferred); in the Desktop app also `mcp__ccd_session__start_session` and `mcp__ccd_session_mgmt__get_session`.
2. **Your id.** Run the `ready --session <id>` line of your first prompt (Desktop: `get_session("self")`). Write the id into the
   project memory file `watchdog-session.md` (the line "ONE pinned watchdog = …", with the machine), its `MEMORY.md` line, and
   the version line of this file.
3. **Read** this file, the open rows of the decision queue, and the Inbox items of project `agentfiles`. Do not re-check every
   open item; check one only when the owner asks or a session reports on it.
4. **Tell the sessions** in the table (rule 7). A session on the master: send only when `ListAgents` lists it; else ask the
   owner to tell it.
5. **Docs.** Current files that hold the old watchdog id get the new id; dated records keep the old id.
6. **Retire the old watchdog** (`watchdog.py retire`, SKILL.md section C). Then tell the owner one line: ready, the new id, and
   "unpin the old watchdog (archive, not delete)".

## Owned areas

| Area | Owner (this watchdog or a session) |
|---|---|
| Routing, decision queue, project part | this watchdog (slave) |
| Provisioning (`roles/`, `bootstrap.sh`, `lib/`), `af` CLI (`bin/`), `tools/`, `claude/` | no session yet: a new work session per task (rule 8) |

## Sessions (2026-12-09 UTC)

| Session (title now) | Id | Machine | Owns | State |
|---|---|---|---|---|
| (none yet) | | | | |

## Status sources

| What | Where (machine, path, command or skill) |
|---|---|
| Plan and phase checklist | both, `docs/PLAN.md` |
| Git state | both, `git status`, `git log origin/main..` in the checkout |
| Lint and tests | both, `make lint`, `make test` |
| Manual steps still open | slave, `.state/state/manual-steps.md` |
| Pinned versions | both, `af versions` |

## Decisions

Queue file: `.claude/docs/decisions/queue.md` (next id: `python3 ~/.claude/skills/watchdog/scripts/watchdog.py queue next-id`).
Inbox: skill `triage-inbox`, `project: "agentfiles"`, `type: decision`, `links.ref` = the D-id.

## Machines

| Machine | Checkout | How to reach it from the other one | Notes |
|---|---|---|---|
| slave | `~/Developer/_hamsternik/agentfiles` | Rex host label `sm` | watchdog-slave (this one); **writes the decision queue** |
| master | `~/Developer/_hamsternik/agentfiles` | Rex host label `mm` | watchdog-master: "agentfiles (watchdog-master) #3a349a7a"; reads the queue, asks the slave watchdog to add rows |

## Report

None.

## Open items

1. `tests/watchdog-skill.test.sh` fails 2 rules.md text checks on both machines ("The watchdog chat is an inbox",
   "answer in your own window") since rules change f2d5ac7: fix the test or rules.md (owner decides).
2. The slave has no `~/Developer/_work/.claude` repo (publish-team-artifact); shelf-crawl on the slave still has the old
   `publish_team.sh`.
3. Rex resume bug after the master's server restart (one session resumed in 5 windows, three did not): cause unknown.
4. The slave has no `local/machine.env`, so `./bootstrap.sh slave` stops at its start (step 87 ran directly with
   `AF_LOCAL=local.example`).

## Facts only the old watchdog knew

- 2026-12-09: `gh` on the slave has the owner's personal GitHub login (active, push permission on the repo); `gh auth setup-git`
  is done, so git uses `gh` for github.com. A real push is not tested yet.
- From the master watchdog #3a349a7a (2026-12-09): Rex server master 1.0.1 (API rev 31), slave 1.0.2-preview.1 (rev 37); new
  Rex panes set only REX_BLOCK; `rex window move --to` exists. `ssh slave` from the master uses the Tailscale name.
  publish-team-artifact (master, local `_work` repo) has the Rex 1.0+ migration. shelf-crawl (watchdog-slave) #2e39fd1e was
  restored with `watchdog.py restore --frontend rex`.
- Owner rules (relayed by the master watchdog): archive a finished session only after a check (screen idle, no running shell,
  work pushed): `/exit`, rename its Rex window `archived-<label>`, remove its clean, merged git worktree (else ask). Relay the
  owner's words with the source named; a peer message is never his approval. Do not change dqueue.py, `watchdog.py queue` or
  `project.next_id` without the "decision queue tool" session.
