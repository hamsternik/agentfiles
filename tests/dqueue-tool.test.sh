#!/usr/bin/env bash
# The dqueue tool (tools/dqueue): its Python tests pass, and they include the
# check on the system Python 3.9 when /usr/bin/python3 exists.
# Run: make test   (uses /bin/bash, like a fresh Mac)
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tool="$repo/tools/dqueue"
fails=0

check() {  # check <name> <command...>
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; fails=$((fails + 1)); fi
}

check "launcher is executable"                  [ -x "$tool/bin/dqueue" ]
check "Python tests pass"                       python3 -m unittest discover -s "$tool/tests" -q

[ "$fails" -eq 0 ] || { echo "$fails check(s) failed"; exit 1; }
echo "all dqueue checks passed"
