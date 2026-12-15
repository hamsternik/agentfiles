#!/usr/bin/env bash
# The slave claude step (80) links claude/CLAUDE.host.md to ~/.claude/CLAUDE.host.md
# (the user-level CLAUDE.md imports it), is idempotent, leaves ~/.claude/CLAUDE.md
# alone, keeps a foreign host file, and changes nothing under --dry-run.
# Temp HOME/AF_HOME/AF_LOCAL.
# Run: make test   (uses /bin/bash, like a fresh Mac)
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fails=0
file=roles/slave/steps/80-claude.sh

setup() {
  tmp="$(mktemp -d)"
  mkdir -p "$tmp/home" "$tmp/af" "$tmp/local"
  : > "$tmp/local/machine.env"
}

step() {  # step [env...]; sets $out, $rc
  local r=0
  out="$(env AF_ROOT="$repo" HOME="$tmp/home" AF_HOME="$tmp/af" AF_LOCAL="$tmp/local" \
    PATH="/usr/bin:/bin:/usr/sbin:/sbin" "$@" /bin/bash "$repo/$file" 2>&1)" || r=$?
  rc=$r
}

check() {  # check <description> <command...>
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what (rc=$rc: $out)"; fails=$((fails + 1)); fi
}
no_claude_md_warning() { ! grep -q "CLAUDE.md exists" <<<"$out"; }
links_to() { [[ -L "$1" && "$(readlink "$1")" == "$2" ]]; }

host="$repo/claude/CLAUDE.host.md"

# Fresh home: the host file is linked, CLAUDE.md is not touched.
setup
step
check "exits 0"                                  [ "$rc" = 0 ]
check "links CLAUDE.host.md"                     links_to "$tmp/home/.claude/CLAUDE.host.md" "$host"
check "does not create CLAUDE.md"                [ ! -e "$tmp/home/.claude/CLAUDE.md" ]
step
check "a second run exits 0"                     [ "$rc" = 0 ]
check "a second run keeps the link"              links_to "$tmp/home/.claude/CLAUDE.host.md" "$host"
rm -rf "$tmp"

# The owner's CLAUDE.md (a link to the prompt repo) stays as it is.
setup
mkdir -p "$tmp/home/.claude" "$tmp/prompt"
: > "$tmp/prompt/README.txt"
ln -s "$tmp/prompt/README.txt" "$tmp/home/.claude/CLAUDE.md"
step
check "keeps the CLAUDE.md link"                 links_to "$tmp/home/.claude/CLAUDE.md" "$tmp/prompt/README.txt"
check "links CLAUDE.host.md beside it"           links_to "$tmp/home/.claude/CLAUDE.host.md" "$host"
check "no warning about CLAUDE.md"               no_claude_md_warning
rm -rf "$tmp"

# A foreign host file is kept, with a warning.
setup
mkdir -p "$tmp/home/.claude"
echo mine > "$tmp/home/.claude/CLAUDE.host.md"
step
check "a foreign host file is kept"              [ "$(cat "$tmp/home/.claude/CLAUDE.host.md")" = mine ]
check "... with a warning"                       grep -q "not ours" <<<"$out"
rm -rf "$tmp"

# --dry-run writes nothing.
setup
step AF_DRY_RUN=1
check "dry run exits 0"                          [ "$rc" = 0 ]
check "dry run links nothing"                    [ ! -e "$tmp/home/.claude/CLAUDE.host.md" ]
rm -rf "$tmp"

(( fails == 0 )) || { echo "$fails failure(s)"; exit 1; }
