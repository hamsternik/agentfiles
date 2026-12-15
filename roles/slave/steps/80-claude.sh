#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=../../../lib/common.sh
. "$AF_ROOT/lib/common.sh"
af_load_config

# Claude: host rules for this host, logins. The owner's ~/.claude/CLAUDE.md (his prompt
# repo) imports ~/.claude/CLAUDE.host.md; a missing import is skipped. We never touch CLAUDE.md.
target="$HOME/.claude/CLAUDE.host.md"
src="$AF_ROOT/claude/CLAUDE.host.md"
run mkdir -p "$HOME/.claude"
if [[ ! -e "$target" && ! -L "$target" ]]; then
  run ln -s "$src" "$target"
  ok "Linked $target -> $src"
elif [[ "$(readlink "$target" 2>/dev/null)" == "$src" ]]; then
  ok "$target already linked"
else
  warn "$target exists and is not ours; leaving it. Merge claude/CLAUDE.host.md by hand if wanted."
fi

have claude || warn "claude CLI not on PATH yet (open a new shell after step 20)"
manual "Sign in: run 'claude' once and log in; open the Claude desktop app and sign in."
manual "Set up remote access to Claude sessions on this host (check the current options in Claude Code / desktop docs)."
manual "GitHub: 'gh auth login' for each account agents use (personal and work; see docs/security.md, Identities)."
