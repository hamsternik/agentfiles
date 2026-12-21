---
name: handoff-session-context
description: Measure this session's own context size and hand off the essentials of the session to a new session before the context gets too big (at 50 % of the model's window the session tells the owner, finishes its active tasks, then hands off). Writes the hand-off file, starts the successor with the same model and title, marks the hand-off done, tells the watchdog or the owner. Use when the Stop hook says "Run the skill handoff-session-context", when the owner or a watchdog asks for a hand-off, at each wake-up of a loop session (check the size), or when the owner asks "how big is the context?". Starting, restoring and archiving (alias: retire) a watchdog is the skill `watchdog`.
---

# Hand off the session context

A session stays below about half of its context window: a big context costs more per turn and the model makes more
mistakes. At **50 %** of the window the session tells the owner one line (a work session: its watchdog): the context size and
the open tasks. It finishes its active tasks, then it hands off. There is no upper limit while tasks are active. (1 M window:
500 k; 200 k window: 100 k.) Decision D50 of the owner, 2026-11-23, changed 2026-12-11; skill since 2026-11-24.

Set-up: `C=${CLAUDE_SKILL_DIR}/scripts/context.py`, `W=~/.claude/skills/watchdog/scripts/watchdog.py` (the user-level skill `watchdog`).
This session's id is `${CLAUDE_SESSION_ID}`.
Install: per work project (a link in `<project>/.claude/skills/`, the hook in `<project>/.claude/settings.local.json`),
by the agentfiles watchdog step; not at user level.

## Check the size

`python3 $C size --session ${CLAUDE_SESSION_ID}` prints
`tokens=… window=… pct=… level=ok|handoff model=… source=cache|table|env|maxctx`.

- Tokens: input + cache write + cache read of the newest reply in this session's transcript.
- Window: the statusline cache (`~/.claude/context-window/<id>.json`), else the model table (Opus, Fable, Sonnet,
  Haiku 1 M; unknown 200 k). `HANDOFF_WINDOW_TOKENS`, `HANDOFF_AT_PCT` override.
- A loop session (chain watcher, OCR parent, watchdog) runs the check at each wake-up. At `handoff`: tell, finish the active tasks, then hand off.
- A watchdog may check a loop session of its machine with `--session <that id>` and ask it to run this skill.

The Stop hook (`context.py hook`, project `settings.local.json`) runs the same check after each turn. From 50 % it asks once, then reminds at each further 5 %
(55, 60, …); the text: tell the owner, finish the active tasks, then run this skill. After step 4 below it stays silent for this session.

## Hand off

1. **Finish the active tasks.** Start no new work. Stop the loop: delete this session's crons, set no new wake-up.
2. **Write the hand-off file** from `${CLAUDE_SKILL_DIR}/templates/handoff.md`. Place:
   - the session works with a `RUN.md` (a job, batch or chain folder): `HANDOFF.md` in that folder;
   - else: `python3 $C handoff-path --cwd "$PWD" --title "<session title>"` (`<main clone>/.claude/docs/handoffs/`, created if missing; the old `docs/local/` only when the main clone has no `.claude/docs/` but has `docs/local/`; else the cwd).
   With a kickoff (the session's prompt file), fill `## Kickoff steps`: each step done, or dropped with a reason; an
   unlisted step stays open and goes verbatim into the successor prompt (pass the kickoff as `--prompt-file`).
   Never overwrite a hand-off file. Write only the essentials: the successor works from this file and the project
   files, not from this chat. State, running processes with PIDs, open items, facts no file holds yet, next steps.
3. **Start the successor** on this machine with the same model. The successor's name is `<fixed title> #<its short
   id>`; the fixed title is the session title without a ` #xxxxxxxx` suffix. A watchdog
   passes `watchdog (<project>:<master|slave>)` instead, whatever its session title is.
   - `python3 $W handoff --title "<fixed title>" --handoff-file <file> --session ${CLAUDE_SESSION_ID} [--prompt-file <prompt>] --frontend rex`
     starts it in a Rex window, in the Rex session of the main repo: in a git worktree that is the main repo's
     session, not one named after the worktree folder (`--rex S` overrides it). In the Desktop app use `--frontend desktop` and call `start_session` with the printed
     arguments (skill `watchdog`, section A step 5). With no front-end, `--dry-run` prints the `claude` line: give it to
     the owner. (The terminal default runs `claude` in a plain terminal only; it refuses inside a session.)
     It refuses Fable without the owner's word (add `--owner-said-fable` only when he said so for this job).
4. **Mark it:** `python3 $C mark-done --session ${CLAUDE_SESSION_ID} --file <hand-off file>`.
5. **Tell, in one line:** a working session tells its watchdog; a watchdog tells the owner in chat. The line: the
   hand-off file and the successor's name and window.
6. **Stop.** Do no more work in this session. The successor archives it (next section); a session cannot rename itself.

## First steps of a successor (its first prompt says so)

1. `python3 $W ready --session ${CLAUDE_SESSION_ID}`, then read the hand-off file and set the wake-ups and crons again.
2. Archive the old session with the command of your first prompt (`retire` is its alias and still works):
   `python3 $W archive --session <old id> --caller ${CLAUDE_SESSION_ID} --frontend <F>` (dry run: check the plan),
   then the same with `--yes`. With `--frontend rex` it types `/rename deprecated <old name>` and `/exit` into the old pane, checks the new name,
   waits for the old process to end, and renames its window `archived-<label>`. It refuses without your `ready`. Exit 11:
   the old session is busy or its input box is not empty; do not clear the box, tell the owner, and run it again later.

## Watchdog CLI

`$W` is the CLI of the skill `watchdog` (`~/.claude/skills/watchdog/SKILL.md`: every command, the front-ends, restore,
archive (alias: retire), start, the decision queue). This skill uses `$W handoff`, `$W ready` and `$W archive`; the skill `watchdog` also has
`$W status`, `$W restore`, `$W start` and `python3 $W help`.

## Not in this skill

Auto-compact settings, the content of the project prompts, and the watchdog itself (skill `watchdog`).
