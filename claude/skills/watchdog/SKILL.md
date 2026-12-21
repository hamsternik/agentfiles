---
name: watchdog
description: The ONE pinned watchdog session of a project ("watchdog (<project>:<master|slave>) #<id>"; the old form "<project> (watchdog[-<machine>]) #<id>" stays until the next hand-off) on the master or the slave Mac, and its tools in one CLI, watchdog.py. Start, replace, hand off, restore and archive (alias: retire) a watchdog (front-ends terminal, Rex, Claude Desktop), "what's up" (sessions, open decisions, git, Inbox), and the owner's decisions through the decision queue (skill `dqueue`, with the Inbox item and the 2 h wake-up). Carries the full watchdog rule set (rules.md). Use when the owner says "start a watchdog for this project", "make the <project> watchdog", "replace / hand off / restore the watchdog", "what's up", "add a decision", "take the default of D<nn>", or when a watchdog wake-up says `dqueue default D<nn>`.
---

# Watchdog

A project has ONE pinned watchdog session: the owner's inbox and router. Every other session of the project is a working
session and reports only to it. The rules are in `rules.md` (this folder; read it first). The project facts are in the
project part `.claude/docs/prompts/<project>-watchdog.md` (older projects: `docs/prompts/<project>-watchdog.md`).

Set-up: `W=~/.claude/skills/watchdog/scripts/watchdog.py` (agentfiles links this folder on the master and the slave).
`python3 $W help` lists every command with its flags and exit codes.

## Commands

| Command | Does |
|---|---|
| `python3 $W init [--local]` | the project part from the template; never overwrites. `--local`: hide it in the git exclude file (a repo the owner does not own). The queue: `dqueue init` (section D) |
| `python3 $W public` | `public`, `private` or `unknown`: in a public repo the project part holds session titles and ids only |
| `python3 $W start --model M [--machine master\|slave] [--title T] [--first-prompt TEXT] [FRONT-END]` | a new watchdog (or, with `--title`, a work session: it gets only your prompt, or starts empty). A prompt file goes in by name (`--first-prompt "Read <file> first."`); a prompt that names a hand-off file is refused: use `handoff`. Refused while the title runs; Fable only with `--owner-said-fable` on the owner's word. The machine: `--machine`, else the hostname (a name with "agent" or "masterslave" is the slave) |
| `python3 $W status [--title T]` | the sessions of a title (or of every watchdog title): id, pid, name, context %, last activity |
| `python3 $W handoff --title T --handoff-file F --session ID [--prompt-file KICKOFF] [FRONT-END]` | the successor of a live session, same model (skill `handoff-session-context`). With `--prompt-file`, the prompt says "the kickoff is the task; F is the state" and copies the open kickoff steps (the `## Kickoff steps` section of F marks `done` or `dropped: <reason>`). The old session is found by `--session`, whatever its title is. A watchdog passes `--title "watchdog (<project>:<master\|slave>)"` (an old watchdog title becomes this form); no `/rename` first |
| `python3 $W ready --session ID` | a successor marks itself ready |
| `python3 $W archive --session ID [--caller NEW] [--keep-worktree \| --remove-worktree] [--yes] [FRONT-END]` | ONE command to archive a finished session; `retire` is the same command (an alias). A WORK session: refused when it is busy, its input box holds text, its worktree is dirty or holds ignored files, its branch is not merged into `origin/main` (a squash merge counts: the tip tree equals the tree of a commit of `origin/main`, or `git cherry` shows no patch left), or another live session shares the worktree (no `--force`; ask the owner). In the main checkout, changes and unpushed commits of only the decision queue file (`dqueue`) do not refuse. There, `--yes` commits and pushes the session's own work (the files that its edit tools changed, its own commits) and the queue file before the `/exit` (rule 10); the dry run lists them; any other file or commit, a shell change, a failed hook or push refuses (never force, never `--no-verify`). With `--keep-worktree`: only the session ends, with no git check: the worktree and the branch stay, the dry run says so. With `--remove-worktree` (the owner's explicit clean-up step, rules.md rule 12: run it only on his "clean up" for that worktree): the archive as below, then the worktree folder is moved (never `rm`) to `~/.Trash/<project>-worktrees-<YYYYMMDD>/<name>`, `git worktree prune`, `git branch -d` when merged; the dry run lists the path, the branch and its merge state, tracked changes, untracked and ignored leftovers and every process that uses the folder (any program; the archived tab's own shell is the one allowed user); it refuses on tracked changes, an unmerged branch or another process in the folder, and changes nothing; with `--keep-worktree` it is a usage error (exit 64). With `--yes`: types `/exit`, waits for the pid, renames the window `archived-<label>`, removes the clean merged worktree (`git worktree remove`) and its merged branch, notes the session `done`. A WATCHDOG session (or one with a recorded successor): the hand-off, `--caller NEW` and a ready successor are needed; it types `/rename deprecated …` first. Without `--yes`: the dry run lists all of it |
| `python3 $W restore --title T [FRONT-END]` | resume a session after an exit or a crash |
| `python3 $W whatsup [--ssh H] [--queue-ssh H]` | one screen: the watchdog sessions, git, the Inbox outbox, the board |
| `python3 $W board [--ssh H] [--queue-ssh H] [--json]` | ONE table of the work sessions: machine, state (working / needs you / done / blocked), open D-ids (dqueue rows with `--owner <session id>`), last result. `--ssh`: the board file of the other machine (read-only); `--queue-ssh`: the queue copy there |
| `python3 $W note --session ID --state S [--title T] [--result LINE] [--question Q]` | set the state of a work session on the board (`start` registers it as "working"); `needs-you` + `--question` is the signal when the queue is on the other machine |
| `python3 $W guard [--install --settings F]` | the PreToolUse hook of rule 1: a session with a watchdog title (the strict matcher of `context.py`) edits only its own files (project memory, project part, `*handoff*`, `*-prompt-*.md`) and runs only read-only and routing Bash commands (`scripts/bashguard.py`: `git status`, `git check-ignore`, an `awk` filter, `xcrun devicectl list devices`, `rtk <read command>`, a `$(…)` of an allowed command, `dqueue`, `rex session`, `watchdog.py start`, `ssh host '<read>'`; a `git pull`, `rm`, `ln` or a provisioning step is refused, and so is a compound command with one such part); its sub-agents pass. The queue: only with the `dqueue` CLI. The watchdog step adds it to each work project |
| `python3 $W dqueue record` | the Stop hook of rule 3 (`guard --install` adds it with the guard): in a session with a watchdog title, a turn that ends with a decision question ("Do you want…?", "Should I…?", "Which…?") and made no `dqueue add\|decide\|default` call and no SendMessage (the hand-off to the queue writer) is blocked once, with the reason to record the row; a question with a D-id, the rule 15 closing question and a second stop of the turn pass. A work session on the board is checked too: its turn needs `dqueue add` or `note --state needs-you` |

FRONT-END: `--frontend terminal` (the default) runs `claude` in this terminal: use it from a plain terminal only (it refuses
inside a Claude Code session). In a session use `--frontend rex` (a Rex window; the Rex session is named after the project
folder, found by its stored session id, and its label is set back when something renamed it; after `/exit` the window keeps the
user's login shell in the project folder; the first prompt tells the new session to keep the Rex session label) or `--frontend desktop` (it prints the `start_session` arguments as JSON). `--dry-run` or `--json` only print.

## A. Make or replace the watchdog

Run in a session whose folder is the project, on the machine where the watchdog must run.

1. **Find the old watchdog.** `python3 $W status`. This lists only this machine: ask the owner about a watchdog on the other
   machine. If an old watchdog exists, read its project part and memory: its sessions table, open items and facts go into the
   new project part.
2. **Interview.** Use `AskUserQuestion` only when this session is not a watchdog; a watchdog asks in chat (rules.md, rule 3). Ask
   only what is still open: owned areas; the sessions table; status sources; the machines (2 or more: one watchdog per machine,
   and which one writes the queue); the queue path (`dqueue init`, section D); a report; the model (default
   Opus; Fable only on the owner's word); does the owner own the repo (if not: `init --local`).
3. **Write the project part.** `python3 $W init [--local]`, then fill each section with Edit. The queue: `dqueue init --local-only`
   once in each clone (section D). `python3 $W public`: if `public`, write session titles and ids only (no
   employer, client or work names, no hostnames, no IPs, no emails). Show the owner the text and wait for his approval.
4. **Start.** In Rex: `python3 $W start --model <m> --frontend rex` (the machine comes from the hostname; `--machine` overrides it). In the Desktop app:
   `python3 $W start --model <m> [--machine …] --frontend desktop`, then call `mcp__ccd_session__start_session` with the printed
   `title`, `cwd`, `model`, `prompt`, `use_worktree: false`, `context: "fresh"` and `initiation: "user_asked"`; at once
   `mcp__ccd_session_mgmt__detach_session` with the new id (the watchdog is a top-level session, not nested under this one);
   check with `get_session` that `detached` is true. With neither: `--dry-run` prints the line; the owner runs it in a terminal
   in the project folder (`claude` starts there), on the right machine.
5. **Tell the owner** one line: the new session, its machine and model, and that its first steps (project part, "Steps") run
   there: its id, memory and docs, "report here only" to the live sessions, and the archive of the old watchdog.

## B. Hand-off

At 50 % of the context window (the Stop hook of `handoff-session-context` asks; tell the owner one line and finish the active tasks first), or when a new session has tools this one
lacks: write the state into the project part (sessions table with the time in UTC, open items, open D-rows, facts only this
session knows) and raise its version line. Then run the
hand-off of the skill `handoff-session-context` (`$W handoff …`, same machine, same model unless the owner says another; `--title`
is `watchdog (<project>:<master|slave>)`, even when this session has another name). The successor archives this session (`$W archive`).

## C. Restore and archive

- After an exit, an upgrade or a crash ("restore the watchdog"): `python3 $W restore --title "<title>" --frontend rex` (or the
  terminal default from a plain terminal; the Desktop cannot resume). It refuses while the old session runs or was active in the
  last 2 minutes; at level `handoff` or `over` it warns: hand off from a new session instead.
- `python3 $W archive --session <old> --caller <new> --frontend rex` is a dry run; add `--yes` to act. Terminal and Desktop
  print the 2 lines to type into the old session. In Rex, archive types only when the old session is idle and its input box is empty;
  else it stops with exit 11 and leaves the box as it is (it can hold the owner's unsent words). Run it again when the pane is free,
  also after a partial archive (a `deprecated …` name: only `/exit` is typed). It types nothing into a pane that does not run
  the old session id (a sessions file with a `parkedJobId`, or another session in the pane): exit 12.
- A background old session (`claude --bg`): claude cannot rename it. With `--yes` (Rex or Desktop) archive renames its own Rex
  window `archived-<label>` (when one has its label and runs no other session), then runs `claude stop <short id>`.

## D. Decision queue

Rules 3 and 4 of `rules.md`. The queue file belongs to the skill `dqueue` and its CLI, not to this skill: read and change it
only with `dqueue` (the guard refuses Edit and Write on it). `dqueue` finds the queue in `.dqueue/` at the git root;
if it stops with `no .dqueue/`, run `dqueue init --local-only` (this clone only) or `dqueue init` (shared through git). Exit codes: 0 ok, 1 not found, 2 refused, 64 usage.
`A=~/.claude/inbox/af` (the Inbox, skill `triage-inbox`); with no Inbox on this machine, the queue row is enough.

- **Ask the owner:** (1) `D=$(dqueue next-id)`. (2) `I=$($A inbox add --type decision --title "<title> — <question>" --ref $D
  --project <project> --default "<recommended decision>")`. (3) `dqueue add --title "<at most 8 words>" --item "<question> · Inbox $I"
  --default "<recommended decision>" [--scope S]`; it prints `added D<nn>` (the same id as `$D`). (4) The wake-up for 2 h later:
  `ScheduleWakeup` with `delaySeconds=7200` and prompt `dqueue default D<nn>` when it is in your tool list (it works outside
  `/loop`; checked 2026-11-26), else a one-shot `CronCreate` at that local time. For a deletion, a plan or spec, a rule text,
  a write to a shared or external system: `--default "none: <why>"` (no wake-up needed).
- **The owner answers:** `dqueue decide D<nn> "<answer>"`, then `$A inbox answer <I-id from the item> "<answer>"`.
- **A decision changes:** `dqueue add … --replaces D<nn>` (the old row becomes `obsolete …: replaced by D<new>`); then
  `$A inbox answer <old I-id> "obsolete: replaced by D<new>"` and a new Inbox item for the new row (the ask steps 1-2, with `--ref D<new>`).
- **The wake-up:** `dqueue default D<nn>`; it refuses (exit 2) when the row may not take its default. Then
  `$A inbox answer <I-id> "<the status line it printed>"`, and tell the owner in one line.
- `dqueue list [--all] [--json]`: the open rows as `D<nn> (<title>)  <status>  <age>`. `dqueue --fresh list`: the newest copy.
- `dqueue ref D<nn> …`: the form for a message, `D80 (<title>), D84 (<title>)`.
- `dqueue close`: the rows done more than 7 days ago go to "Closed".
- Before each write `dqueue` checks the upstream copy: a local file that another machine made outdated is not written
  (exit 2); pull first. Reference: skill `dqueue` and agentfiles `tools/dqueue/README.md`.

## E. What's up: the board

`python3 $W board` (add `--ssh slave --queue-ssh slave` when the project part names the other machine). It prints ONE table:
each work session with its machine, state, open D-ids and last result, and a line for each source it could not read. Show that
table, then the git state (`whatsup`) if the owner asks. A "needs you" row ends when the owner decides its dqueue row (the session asked after its note), or when a session or the watchdog runs `note --state working`. `--session` takes a full or a short id. The row shows the question.
Answer first; name what you did not check (rules.md, rule 5). Do not write milestone lines in the owner's chat.

## Not in this skill

The Inbox itself (skill `triage-inbox`), the context size and the Stop hook (skill `handoff-session-context`), status reports
of one project (a project skill), and the work of the working sessions.
