#!/usr/bin/env bash
# The fix pipeline tool (tools/pipelinev2): the launcher starts, its Python tests pass
# on the Python that the launcher pins (uv), and the skill names only real commands.
# Run: make test   (uses /bin/bash, like a fresh Mac)
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
plugin="$repo/tools/pipelinev2"
skill_dir="$plugin/skills/pipelinev2"
tool="$skill_dir/scripts"
fails=0

check() {  # check <name> <command...>
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; fails=$((fails + 1)); fi
}

py="$(sed -n 's/^# requires-python = "==\(.*\)\.\*"$/\1/p' "$tool/bin/pipelinev2")"
check "launcher is executable"                  [ -x "$tool/bin/pipelinev2" ]
check "launcher pins a Python"                  [ -n "$py" ]
check "uv is installed"                         command -v uv
check "runs with a short PATH (launchd, cron)"   env -i HOME="$HOME" PATH=/usr/bin:/bin "$tool/bin/pipelinev2" --help
check "Python tests pass (Python $py)"          uv run --no-project --quiet --python "$py" python -m unittest discover -s "$tool/tests" -q

skill="$skill_dir/SKILL.md"
help="$("$tool/bin/pipelinev2" --help 2>&1)"
skill_matches_cli() {
  local w missing=""
  while IFS= read -r w; do
    grep -qE -- "[{,]${w}[,}]" <<<"$help" || missing="$missing $w"
  done < <(grep -oE '`pipelinev2 [a-z][a-z-]*' "$skill" | sed 's/^`pipelinev2 //' | sort -u)
  [ -z "$missing" ] || { echo "     not in the CLI help:$missing"; return 1; }
}
check "the skill exists"                        [ -f "$skill" ]
check "the plugin has its README"               [ -f "$plugin/README.md" ]
check "the plugin has its .gitignore"           grep -qx "__pycache__/" "$plugin/.gitignore"
check "the skill names only real commands"      skill_matches_cli

[ "$fails" -eq 0 ] || { echo "$fails check(s) failed"; exit 1; }
echo "all pipelinev2 checks passed"
