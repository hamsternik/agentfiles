---
name: audit-dev-velocity
description: Audit the owner's Claude Code work over a time window, find the bottlenecks that slowed velocity, and propose concrete improvements. Flags: `-daily` (last 24 h) or `-weekly` (last 7 days, the default). Reads all session transcripts under ~/.claude/projects, git state and memory; writes .claude/docs/audits/velocity-audit-<date>-<daily|weekly>.md (evidence) + .html (2-page summary with charts) in the project root and a short chat summary. Use when he asks "audit my work", "what slowed me down", "velocity audit", "daily/weekly review", or when the Friday scheduled task fires.
argument-hint: "[-daily | -weekly] [--docs-root <path>]"
---

# audit-dev-velocity

Investigation only. Read transcripts, git and memory. Do not change settings, hooks, code or
sessions in this skill — the proposals are for the owner to approve. Write replies in ASD-STE100
Simplified Technical English (his global CLAUDE.md).

## 0. Scheduled run: no question, no approval wait

When the scheduled task `run-weekly-velocity-audit` starts the skill, or when the owner is not at the
keyboard, the run goes from the first step to the chat summary without a stop:

- Never call `AskUserQuestion`. Never start an interview, and never wait for an approval of a plan
  or of a proposal. The interview rule of the global CLAUDE.md is for a plan or a spec; the audit is
  a report. A proposal that needs a plan gets its plan only when the owner asks in a later session.
- Write every open decision as one numbered item in the "Open questions" section of the `.md` and
  the `.html`. Each item is a question that the owner answers on its own, later.
- The run never renames, archives, moves or deletes a file. The only step that touches a file of
  the repo is the write of the two audit files. Step 5.1 lists the obsolete-document candidates
  with their proposed first lines; the renames wait for the owner's confirmation, one file at a time,
  in a later session. If any other step would need such a manual check, list the files in the
  report and continue.
- On 2026-10-23 the Friday run asked 4 questions at 10:48 UTC and waited 5.2 h for the answers.
  That is the defect this section removes.

## 1. Mode, window and output place

Arguments: `$ARGUMENTS`

| Flag | Window | Collector option | File suffix |
|---|---|---|---|
| `-daily` (also `daily`, `24h`) | last 24 h | `--hours 24` | `-daily` |
| `-weekly` (also `weekly`, `7d`) or no flag | last 7 days | `--days 7` | `-weekly` |

- Any other flag → stop and tell the owner the two valid flags. Do not guess a window.
  The one extra option is `--docs-root <path>` (relative to the repo, for example `docs`): it names the
  docs folder, wins over the detection below, and goes to `obsolete_docs.py` too. A project prompt passes it
  when its docs live elsewhere (the project CLAUDE.md says where). Without it, the detection stays the default.
- Output root = the MAIN clone (`git rev-parse --git-common-dir`, its parent; fallback: the cwd). Folder: `.claude/docs/audits/`
  (created if missing); where the repo has no `.claude/docs/` but has `docs/audit/`, use that. With `--docs-root <root>`:
  `<root>/audits/`, or `<root>/audit/` when that folder exists already. Files:
  `.claude/docs/audits/velocity-audit-<YYYY-MM-DD>-<daily|weekly>.md` and `.html`. Use the local date
  of the window end. The suffix keeps a daily and a weekly audit of one day apart.
- Trend comparison (step 3.4) uses the previous audit of the same mode.
- Scratch files (JSON, PDF, PNG) go into the session scratchpad, never into `.claude/docs/audits/`.

## 2. Collect the numbers (one script)

```bash
python3 ~/.claude/skills/audit-dev-velocity/scripts/collect.py <--hours 24 | --days 7> --out <scratch>/audit.json
```

The JSON holds: `window`, `projects` (sums per project), `limit_blocked_wall_s` (wall-clock time
that usage limits blocked at least one session), `git` (commits in the window, uncommitted
files) and `sessions` (per transcript, sorted by active time). Key fields per session:

| Field | Meaning |
|---|---|
| `active_s` / `wall_s` | time with gaps ≤ 5 min / first to last record in the window |
| `human_wait` | gap from the last assistant output to the owner's next message (median, p90, ≥ 30 min) |
| `ask_user` | AskUserQuestion count and the time each one blocked the session |
| `notifications`, `monitors`, `sleep_cmds`, `wakeups` | background polling load |
| `tokens_by_trigger` | context tokens read in turns started by `human`, `notification`, `peer` |
| `max_context`, `prompt_too_long`, `compactions` | context pressure |
| `limit_hits` (+ `lost_s`) | session / weekly / model limit messages and the time to recovery |
| `tool_errors`, `error_samples`, `denials`, `denial_samples` | tool friction |
| `long_tools`, `idle_gaps`, `rereads`, `edit_churn` | slow calls, idle stretches, rework |

If the collector fails, fix the parse error in `collect.py`, add a case to `test_collect.py`
(`python3 -m unittest test_collect.py` in `scripts/`), and run again.

## 3. Find the cause behind each number

The numbers show where time went. They do not show why. For the top items, read the evidence:

1. Pick at most 6 sessions: the top 2 by `active_s`, the top 2 by `ask_user.total_wait_s` +
   `human_wait.p90_s`, and the top 2 by `tool_errors + denials + prompt_too_long`.
2. For each one, read the transcript around the event: `ggrep -n` in the `.jsonl` for the
   timestamp, or `mcp__ccd_session_mgmt__list_events` (session id = `local_<uuid>`). Read only
   what the finding needs. Do not dump transcripts.
3. Read the auto-memory `MEMORY.md` of each active project. Collect the items that say
   "awaits", "decision", "blocked", "paused", "open". They are the decision queue.
4. Read the previous audit of the same mode in `.claude/docs/audits/` (or the old `docs/audit/`) (if any). Check which proposals
   were done.
5. Check settings that explain a number: `~/.claude/settings.json` (`autoCompactEnabled`,
   `permissions`, `hooks`), the project `.claude/settings*.json`.

Never copy secrets, tokens, keys or personal data from transcripts into the report. Quote at
most one short line per finding.

## 4. Classify the bottlenecks

Use these categories. One finding = one cause, with numbers and the sessions it hit.

| Code | Category | Typical evidence |
|---|---|---|
| H | Waiting on the owner | AskUserQuestion waits, human_wait ≥ 30 min, decision queue in memory |
| L | Usage limits and token burn | limit_hits, limit_blocked_wall_s, tokens_in, tokens_in_notification share |
| C | Context pressure | max_context ≥ 600k, prompt_too_long, manual compactions |
| B | Background polling | notifications, Monitor, sleep, wakeups per session |
| F | Tool and permission friction | tool_errors by tool, auto-mode blocks, denials, MCP failures |
| R | Rework | rereads, edit_churn, repeated defects, the same fix in many sessions |
| S | Unshipped work | no commits in the window, many uncommitted files |
| E | Environment | API connection errors, VPN/DNS, Mac sleep, browser start failures |

Rank by the time lost (hours), not by the count. If the time cannot be measured, say "not
measured" and give the count.

## 5. Proposals

At most 7. Each proposal has: the problem (with the number), the change (a concrete setting,
hook, skill, prompt rule, script or habit), the expected gain, the effort (S/M/L), and who
does it. Prefer changes that remove a cause for all future sessions over one-time fixes. Mark
a proposal that repeats an open proposal of the last audit as "repeat".

## 5.1 Obsolete documents (weekly mode only)

Rule "Obsolete documents" in `~/Developer/_work/CLAUDE.md`: this audit is the only place that finds
candidates. Never rename a file in the audit run itself.

1. Run `python3 scripts/obsolete_docs.py [--docs-root <root>] > <scratch>/obsolete.json` (read-only; scans `.claude/docs/**` and `docs/**` of
   every git repo directly under `~/Developer/_work`, or only `<root>` with the option; skips linked worktrees, `archived-*` files,
   `<docs>/archive/` and dated records). Each candidate has a `target`: `<docs>/archive/<type>/archived-<name>`. Signals: `replaced` and `self_marked` = strong; `unreferenced` alone = check.
2. Read each candidate: its first lines and, for `replaced`, the successor named in the evidence.
   Drop a false signal and say why in one line.
3. Write the section "Obsolete documents" in the `.md`: a table (repo/path, signal, evidence,
   proposed `target` path, proposed first line `> Archived <YYYY-MM-DD>: <reason>. Current: <path or link>.`).
4. On the owner's confirmation only (per file): move the file to its `target`
   `<docs>/archive/<type>/archived-<name>` (`git mv`, or `mv` for an untracked file; create the folder), add the first line (an HTML comment in `.html`),
   fix the path text of the links in the repo, and make one commit per repo
   ("Archive obsolete docs: …") after the repo's tests pass.

Tests of the script: `python3 -m unittest test_obsolete_docs.py` (in `scripts/`).

## 5.2 Standing rules (proposed)

The owner repeats the same choices. This step finds them. It applies nothing; the owner approves each rule.

1. Run `python3 scripts/decision_patterns.py --days 7 --out <scratch>/patterns.json` (`--days 1` in daily mode).
   Inputs (read-only): every project queue (`dqueue list --all --json`; `--fresh --ssh slave` first, for the
   queue that lives on the slave), the owner's plain chat answers in the transcripts ("yes, archive X";
   user turns only, at most 200 characters), and the existing rules (`~/.claude/CLAUDE.md`, project
   `CLAUDE.md` files, watchdog `rules.md`, memory files).
2. The script groups decisions by a fixed kind (archive, commit, push-merge, install-tool, rule-text,
   start-session, worktree-cleanup, close-row; found by keywords). The rest group by a normalized title head.
3. Threshold: at least 3 identical answers in the window and 0 counter-examples (other yes/no answer to the same
   kind) in the last 30 days = a proposal. At least 2 answers, or a counter-example = "watch". A default
   taken is not an owner answer and never counts as a counter-example.
4. Read each proposal. Check its counter-examples and its `covered_by` lines (a rule may exist already).
   Drop a false match with one line of reason.
5. Write the section "Standing rules (proposed)" in the `.md`: per proposal the rule text (one line, ASD-STE100),
   the evidence (D-ids, dated quotes), the count, the counter-examples (0), the confidence, the layer
   (test, lint/CI, rule text, memory; the inverse pyramid) and the file where it would go. Then a list
   "Watch". The `.html` gets a short block: the count and at most 3 rules.

The JSON also has `queue_health`: per project, the decisions you answered, the defaults taken (a question
waited 2 h) and the rows still open, counted over both machines. A shared queue (`queue.md`) counts once (the
newest copy); local queues (`queue.local.md`) add up per machine. The report shows it as three rows of the
"Where the time went" table.

Tests: `python3 -m unittest test_decision_patterns.py` (in `scripts/`).

## 6. Write the files

**Markdown** (`.md`): the full evidence. Sections: Verdict, Window and totals (table), Findings
by category (table each: number, sessions, cause), Proposals (table), Trend vs last audit,
Method and limits, Obsolete documents (weekly only, step 5.1), Standing rules (step 5.2), Open questions. No length limit.

**HTML** (`.html`): the 2-page summary. Obey the org report rules of
`~/Developer/_work/CLAUDE.md` when the project is under `_work` (draft: max 2 A4 pages, max
1,400 words, print CSS `@page { size: A4; margin: 15mm }`, font ≥ 10 pt, verdict on the first
screen, a 1–2 sentence TL;DR at the top of each section, open questions as a numbered list
at the end, `<title>` = H1 = "Velocity Audit" with no date; the date and the window go in the
caption under the H1). Content:

- Verdict line + 4 stat tiles (active hours, hours blocked on the owner, hours blocked by limits,
  share of tokens in notification turns).
- Chart 1: time lost by category (horizontal bars, inline SVG).
- Chart 2: tokens by trigger per day or per top session (stacked bars, inline SVG).
- Top bottlenecks table, proposals table, open questions, footer link to the `.md`.

Inline SVG and inline CSS only. Colours as `:root` tokens with a dark-mode block. No
external scripts.

Check the length: find a Python with playwright (`python3 -c 'import playwright'`, else
the `.venv` Python of any project that has playwright) and run
`scripts/pdfcheck.py <report.html> <scratch>/report.pdf`. More than 2 pages or 1,400 words →
cut text, not font size. Look at the phone PNG: no horizontal overflow.

Do not publish the HTML as an artifact unless the owner asks. Offer it in one line.

## 7. Chat summary

At most 8 lines: the verdict, the top 3 bottlenecks with hours, the top 3 proposals, the two
file links. Weekly: one more line "N obsolete-document candidates (S strong); confirm to archive". When the scheduled task runs it, also send the `.html` with SendUserFile
(status `proactive`) when that tool is available.

## 8. Slack: send the summary to the owner

After the chat summary, send the same text as one Slack direct message to the owner's own Slack user,
automatically, in every run (scheduled or by hand):

- Tool: the Slack connector's `slack_send_message` with `channel_id` = the logged-in user's own
  user id (the tool description names it; `slack_search_users` confirms it). A DM to oneself; never
  a channel, never another person.
- Text: the lines of step 7 (verdict, top 3 bottlenecks with hours, top 3 proposals, the obsolete-
  document count) plus the two file paths and the first open question. Slack markdown, 5,000
  characters or less. No secrets, no transcript quotes.
- If the tool is deferred, load it with ToolSearch first. If the connector is not available, say
  "Slack: not sent (connector unavailable)" as the last line of the chat summary and continue.
- The HTML file is not attached; the paths are enough (the file pane and `.claude/docs/audits/` hold it).
