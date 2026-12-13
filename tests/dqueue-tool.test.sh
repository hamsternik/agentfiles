#!/usr/bin/env bash
# The dqueue tool (tools/dqueue): its Python tests pass on the Python that the
# launcher pins (uv, spec B1), and uv is there to run it.
# Run: make test   (uses /bin/bash, like a fresh Mac)
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
plugin="$repo/tools/dqueue"                  # the plugin layout (spec 7): README, .gitignore, skills/dqueue/
skill_dir="$plugin/skills/dqueue"
tool="$skill_dir/scripts"                   # the CLI code: bin/, the package, tests/
fails=0

check() {  # check <name> <command...>
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; fails=$((fails + 1)); fi
}

py="$(sed -n 's/^# requires-python = "==\(.*\)\.\*"$/\1/p' "$tool/bin/dqueue")"
check "launcher is executable"                  [ -x "$tool/bin/dqueue" ]
check "launcher pins a Python"                  [ -n "$py" ]
check "uv is installed"                         command -v uv
check "runs with a short PATH (launchd, cron)"   env -i HOME="$HOME" PATH=/usr/bin:/bin "$tool/bin/dqueue" --help
check "Python tests pass (Python $py)"          uv run --no-project --quiet --python "$py" python -m unittest discover -s "$tool/tests" -q

# The skill (tools/dqueue/skills/dqueue/SKILL.md) must not drift from the CLI: every
# `dqueue <command>` and every --flag that it names is in the CLI help.
skill="${DQUEUE_SKILL:-$skill_dir/SKILL.md}"
cli_help() {
  local c
  "$tool/bin/dqueue" --help
  for c in init list ref next-id add decide default close; do "$tool/bin/dqueue" "$c" --help; done
}
in_help() {  # in_help <word>: the word is a command or a flag of the CLI
  grep -qE -- "(^|[[:space:],{])$1([[:space:],}=]|$)" <<<"$help"
}
skill_matches_cli() {
  local w missing=""
  for w in $(grep -oE '`dqueue [a-z][a-z-]*' "$skill" | sed 's/^`dqueue //' | sort -u) \
           $(grep -oE -- '--[a-z][a-z-]*' "$skill" | sort -u); do
    in_help "$w" || missing="$missing $w"
  done
  [ -z "$missing" ] || { echo "     not in the CLI help:$missing"; return 1; }
}
help="$(cli_help 2>&1)"
check "the skill exists"                        [ -f "$skill" ]
# The queue template is tool text: it names the dqueue CLI, never the old `watchdog.py queue` (removed 2026-12-13).
names_no_watchdog() { ! grep -q 'watchdog\.py' "$1"; }
check "the queue template names no watchdog.py" names_no_watchdog "$skill_dir/templates/queue.md"
check "the queue template names dqueue add"     grep -q "dqueue add" "$skill_dir/templates/queue.md"
check "the plugin has its README"              [ -f "$plugin/README.md" ]
check "the plugin has its .gitignore"          grep -qx "__pycache__/" "$plugin/.gitignore"
check "no old skill folder"                     [ ! -e "$repo/claude/skills/dqueue" ]
check "the skill names only real commands and flags" skill_matches_cli

[ "$fails" -eq 0 ] || { echo "$fails check(s) failed"; exit 1; }
echo "all dqueue checks passed"
