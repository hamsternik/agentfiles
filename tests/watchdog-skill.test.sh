#!/usr/bin/env bash
# The watchdog skill: its Python tests pass, SKILL.md front matter matches the
# folder and names every CLI command, rules.md holds every watchdog lesson, and
# the skill folder stays generic (no session ids, no home paths, no old names).
# Use case 25 of PLAN-watchdog-skill.
# Run: make test   (uses /bin/bash, like a fresh Mac)
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
skill="$repo/claude/skills/watchdog"
fails=0

check() {  # check <name> <command...>
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; fails=$((fails + 1)); fi
}
holds() { grep -qF -- "$2" "$1" 2>/dev/null; }
lacks() { ! grep -rqE --exclude-dir=__pycache__ --exclude-dir=tests -- "$2" "$1" 2>/dev/null; }

check "Python tests pass"                       env -u CLAUDECODE python3 -m unittest discover -s "$skill/tests" -q
check "SKILL.md exists"                         [ -f "$skill/SKILL.md" ]
check "rules.md exists"                         [ -f "$skill/rules.md" ]
check "front matter starts the file"            [ "$(head -1 "$skill/SKILL.md" 2>/dev/null)" = "---" ]
check "front matter name = folder name"         holds "$skill/SKILL.md" "name: watchdog"
check "front matter has a description"          grep -qE '^description: .{80,}' "$skill/SKILL.md"
check "SKILL.md points to rules.md"             holds "$skill/SKILL.md" "rules.md"
check "watchdog.py is executable"               [ -x "$skill/scripts/watchdog.py" ]
# shellcheck disable=SC2016  # literal text in SKILL.md, not expanded
check "SKILL.md sets W"                         holds "$skill/SKILL.md" 'W=~/.claude/skills/watchdog/scripts/watchdog.py'
# shellcheck disable=SC2016
for cmd in '$W init' '$W public' '$W start' '$W status' '$W handoff' '$W ready' '$W archive' '$W restore' '$W whatsup' \
  '$W guard' '$W help' 'dqueue add --title' 'dqueue list' 'dqueue decide' 'dqueue default' 'dqueue close' 'dqueue ref'; do
  check "SKILL.md names $cmd"                   holds "$skill/SKILL.md" "$cmd"
done
# The decision queue left the watchdog (spec watchdog-dqueue-split D2-D4): the skill names the dqueue CLI only.
# shellcheck disable=SC2016  # literal text in SKILL.md, not expanded
check "SKILL.md: no \$W queue"                  lacks "$skill/SKILL.md" '\$W queue'
check "no watchdog.py queue in the skill"       lacks "$skill" 'watchdog\.py queue'
check "SKILL.md names the dqueue skill"         holds "$skill/SKILL.md" "skill \`dqueue\`"
check "SKILL.md: the Inbox item of a new row"   holds "$skill/SKILL.md" "inbox add --type decision"
check "SKILL.md: the Inbox answer"              holds "$skill/SKILL.md" "inbox answer"
check "SKILL.md: machine from the hostname"     holds "$skill/SKILL.md" "hostname"
check "no \"Ask for the commit\" in the skill"  lacks "$skill" 'Ask (for|the owner[a-z ]* for) the commit'
check "no commit gate on the owner's word"      lacks "$skill" "[Cc]ommit (the project part )?only on the owner's word"
check "no push-only-on-word rule"               lacks "$skill" 'push only on the owner.s word'
check "no queue template in the skill"          [ ! -e "$skill/templates/queue.md" ]
for fe in "--frontend rex" "--frontend desktop" "--dry-run" "detach_session" "start_session"; do
  check "SKILL.md names $fe"                    holds "$skill/SKILL.md" "$fe"
done

# One anchor per lesson of the watchdog, plus the org rules.
for anchor in \
  "AskUserQuestion" \
  "2 h" \
  "never a default" \
  "deletion" \
  "dqueue add" \
  "dqueue decide" \
  "dqueue default" \
  "ScheduleWakeup" \
  "CronCreate" \
  "Silent board, one work session at a time" \
  "one line only" \
  "write each D-id with its title" \
  "talks to that session directly" \
  "ONE table" \
  "watchdog.py note --state needs-you" \
  "Check before passing on" \
  "No polling" \
  "50 % of the context window" \
  "active tasks" \
  "watchdog (<project>:<master|slave>)" \
  "names the model" \
  "No Fable by default" \
  "master or slave" \
  "credential cache" \
  "A work session commits its own work without asking" \
  "It pushes per the project's push policy" \
  "with none, only on the owner's word" \
  "The word to merge is not the word to push" \
  "triage-inbox" \
  "Bulk AI jobs" \
  "Deleting files" \
  "HTML reports" \
  "Obsolete documents" \
  "ASD-STE100"; do
  check "rules.md: $anchor"                     holds "$skill/rules.md" "$anchor"
done

# Silent board (rule 2): one line only, at the end or when blocked. No session or sub-agent sends milestone lines.
check "no milestone lines in the skill"         lacks "$skill" 'per milestone|sends its milestone lines'
check "test_start brief: no milestone lines"    lacks "$skill/tests/test_start.py" 'per milestone|sends its milestone lines'

# Owner 2026-12-11: 50 % for every session; finish the active tasks, then hand off; no 40 % and no upper limit.
check "rules.md: no 40 % limit"                 lacks "$skill/rules.md" "40 %"
check "SKILL.md: no 40 % limit"                 lacks "$skill/SKILL.md" "40 %"
check "rules.md: no 70 % limit"                 lacks "$skill/rules.md" "70 %"

# Row titles (queue-titles prompt, use cases 20-21): rule 2 asks for them; every documented add has a title.
check "rules.md: D-id with its title"           holds "$skill/rules.md" "write each D-id with its title"
check "rules.md: dqueue ref"                    holds "$skill/rules.md" "dqueue ref"
check "rules.md: dqueue add has --title"        holds "$skill/rules.md" "dqueue add --title"

# Rule 1 against inline work (gaps G3, G4, G5). The phrases may wrap: compare them in one line, inside section 1.
rule1() {
  grep -qF -- "$1" <<<"$(sed -n '/^## 1\./,/^## 2\./p' "$skill/rules.md" | tr '\n' ' ' | tr -s ' ')"
}
for anchor in \
  "facts already in context" \
  "at most ~3 read-only commands" \
  "no file writes" \
  "scope and outcome fixed" \
  "recon, spike, research, pilot, plan, TDD" \
  "goal can change" \
  "When a follow-up turns an inline answer into work, stop and route the work with the context so far" \
  "In a watchdog, rule 1 overrides the working-session rules of the global and project rules files" \
  "inline work, test code, investigation, artifacts" \
  "the routed session follows them"; do
  check "rules.md rule 1: $anchor"              rule1 "$anchor"
done

# A one-line task needs no prompt file (gap G2, option A).
rule8() {
  grep -qF -- "$1" <<<"$(sed -n '/^## 8\./,/^## 9\./p' "$skill/rules.md" | tr '\n' ' ' | tr -s ' ')"
}
# shellcheck disable=SC2016  # literal text in SKILL.md, not expanded
start_row() { grep -qF -- "$1" <<<"$(grep -F -- '| `python3 $W start' "$skill/SKILL.md")"; }
check "rules.md rule 8: --first-prompt"         rule8 '--first-prompt "<one line>"'
check "rules.md rule 8: --prompt-file, long"    rule8 "for a long task"
check "SKILL.md start row: --first-prompt"      start_row "--first-prompt"
no_start_row() { ! start_row "$1"; }
check "SKILL.md start row: no --prompt-file"    no_start_row "--prompt-file"
no_rule8() { ! rule8 "$1"; }
check "rules.md rule 8: no start --prompt-file" no_rule8 "--prompt-file <prompt>\` in its place"
check "rules.md rule 8: successor = handoff"    rule8 "a successor of a session: \`watchdog.py handoff --prompt-file <kickoff>"

check "no session id in the skill"              lacks "$skill" '(local_)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
check "no home path in the skill"               lacks "$skill" '/Users/'
check "no old 500 k limit"                      lacks "$skill" '500 k'
check "no start-project-watchdog"               lacks "$skill" 'start-project-watchdog'
check "no watchdog.sh (SPW)"                    lacks "$skill" '(^|[^-])watchdog\.sh'
check "no owner's name"                         lacks "$skill" 'Nikita'
# Agent-specific project files live in .claude/docs/, not in the root docs/ (owner, 2026-11-12).
check "project part lives in .claude/docs"      holds "$skill/SKILL.md" ".claude/docs/prompts/<project>-watchdog.md"

# 30. No tracked file names the old skill or the old CLI path, except the removal code, its tests and the plans (history).
old_names='start-project-watchdog|handoff-session-context/scripts/watchdog\.py'
stale="$(git -C "$repo" grep -lE "$old_names" -- . ':!lib/common.sh' ':!tests/watchdog-step.test.sh' \
  ':!tests/watchdog-skill.test.sh' ':!docs/plans/' 2>/dev/null || true)"
check "no tracked file names the old names (${stale:-none})" [ -z "$stale" ]

(( fails == 0 )) || { echo "$fails failure(s)"; exit 1; }
