#!/usr/bin/env bash
# The prose of the installed watchdog skills names the one command `archive`; the old name `retire` appears only
# as its alias ("archive (alias: retire)"). A line with `retire` and without "alias" is a stale name.
# Run: make test   (uses /bin/bash, like a fresh Mac)
set -uo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fails=0

check() {  # check <name> <command...>
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; fails=$((fails + 1)); fi
}
no_stale_retire() {  # no line of the files names retire without saying it is the alias
  ! grep -niE 'retir' "$@" 2>/dev/null | grep -viE 'alias' | grep .
}

help_block() {  # the text of `watchdog.py help`: the HELP string of the script
  sed -n '/^HELP = """/,/^"""$/p' "$repo/claude/skills/watchdog/scripts/watchdog.py"
}
help_file="$(mktemp)"
trap 'rm -f "$help_file"' EXIT
help_block > "$help_file"
watchdog="$repo/claude/skills/watchdog"
handoff="$repo/claude/skills/handoff-session-context"
check "watchdog SKILL.md: retire only as the alias"        no_stale_retire "$watchdog/SKILL.md" "$watchdog/rules.md" "$watchdog/templates/project-watchdog.md"
check "handoff SKILL.md: retire only as the alias"         no_stale_retire "$handoff/SKILL.md"
check "watchdog.py help text: retire only as the alias"    no_stale_retire "$help_file"
check "watchdog SKILL.md description names archive"        grep -qE '^description: .*archive \(alias: retire\)' "$watchdog/SKILL.md"
check "handoff SKILL.md step 2 says Archive"               grep -qF 'Archive the old session' "$handoff/SKILL.md"
check "handoff SKILL.md lists archive with its alias"      grep -qF 'archive (alias: retire)' "$handoff/SKILL.md"

[ "$fails" -eq 0 ] || { echo "$fails failure(s)"; exit 1; }
