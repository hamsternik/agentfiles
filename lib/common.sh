#!/usr/bin/env bash
# Shared helpers. Source this file; do not execute it.
# shellcheck disable=SC2034

AF_ROOT="${AF_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
AF_LOCAL="${AF_LOCAL:-$AF_ROOT/local}"
AF_HOME="${AF_HOME:-$AF_ROOT/.state}"            # runtime state: inside the clone, git-ignored; never in ~
AF_STATE="$AF_HOME/state"
AF_LOGS="$AF_HOME/logs"
AF_DRY_RUN="${AF_DRY_RUN:-0}"

if [[ -t 2 ]]; then
  _c_info=$'\033[34m'; _c_ok=$'\033[32m'; _c_warn=$'\033[33m'; _c_err=$'\033[31m'; _c_off=$'\033[0m'
else
  _c_info=""; _c_ok=""; _c_warn=""; _c_err=""; _c_off=""
fi

log()  { printf '%s==>%s %s\n' "$_c_info" "$_c_off" "$*" >&2; }
ok()   { printf '%s ok%s %s\n'  "$_c_ok"   "$_c_off" "$*" >&2; }
warn() { printf '%s !!%s %s\n'  "$_c_warn" "$_c_off" "$*" >&2; }
die()  { printf '%s xx%s %s\n'  "$_c_err"  "$_c_off" "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

# Manual steps are collected and printed at the end of bootstrap.
# A dry-run only prints them.
manual() {
  if [[ "$AF_DRY_RUN" != 1 ]]; then
    mkdir -p "$AF_STATE"
    printf -- '- %s\n' "$*" >> "$AF_STATE/manual-steps.md"
  fi
  warn "MANUAL: $*"
}

# A precondition that stops a real run. A dry-run warns and goes on, so it
# shows everything that would happen (and every missing precondition).
die_or_warn() {
  if [[ "$AF_DRY_RUN" == 1 ]]; then warn "[dry-run] would stop here: $*"; else die "$*"; fi
}

# Run a command, or just print it in dry-run mode.
run() {
  if [[ "$AF_DRY_RUN" == 1 ]]; then
    printf '   [dry-run] %s\n' "$*" >&2
  else
    "$@"
  fi
}

is_macos() { [[ "$(uname -s)" == "Darwin" ]]; }

# version_ge 2.10.1 2.9 -> true. Numeric dotted versions; bash 3.2 safe.
version_ge() {
  local IFS=. i a b
  read -r -a a <<<"$1"; read -r -a b <<<"$2"
  for ((i = 0; i < ${#a[@]} || i < ${#b[@]}; i++)); do
    (( 10#${a[i]:-0} > 10#${b[i]:-0} )) && return 0
    (( 10#${a[i]:-0} < 10#${b[i]:-0} )) && return 1
  done
  return 0
}

# A Sharing service is on: its launchd override is "enabled", or its port answers.
# No sudo needed (systemsetup needs Full Disk Access and exits 0 when it refuses).
service_on() {  # service_on <launchd label> <port>
  launchctl print-disabled system 2>/dev/null | grep -q "\"$1\" => enabled" \
    || nc -z -G 2 127.0.0.1 "$2" 2>/dev/null
}
require_macos() { is_macos || die "This step only runs on macOS."; }

# Load config: repo defaults first, then machine-local overrides.
af_load_config() {
  # shellcheck source=/dev/null
  [[ -f "$AF_ROOT/config/limits.env" ]] && . "$AF_ROOT/config/limits.env"
  # shellcheck source=/dev/null
  [[ -f "$AF_ROOT/config/versions.env" ]] && . "$AF_ROOT/config/versions.env"
  # shellcheck source=/dev/null
  [[ -f "$AF_LOCAL/machine.env" ]] && . "$AF_LOCAL/machine.env"
  # shellcheck source=/dev/null
  [[ -f "$AF_LOCAL/limits.env" ]] && . "$AF_LOCAL/limits.env"
  [[ "$AF_DRY_RUN" == 1 ]] || mkdir -p "$AF_STATE" "$AF_LOGS"
}

# (Re)load a LaunchAgent in the GUI session. Without a GUI login (e.g. over SSH
# before the FileVault unlock) gui/<uid> does not exist; launchd loads the plist
# from ~/Library/LaunchAgents at the next login anyway. After a bootout the job
# stays visible for a moment, and a bootstrap meanwhile fails with error 5.
load_launch_agent() {  # load_launch_agent <label> <plist>
  local label="$1" plist="$2" uid _
  uid="$(id -u)"
  if ! launchctl print "gui/$uid" >/dev/null 2>&1; then
    warn "No GUI session: $label loads at the next login."
    return 0
  fi
  if launchctl print "gui/$uid/$label" >/dev/null 2>&1; then
    run launchctl bootout "gui/$uid/$label" || true
    if [[ "$AF_DRY_RUN" != 1 ]]; then
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        launchctl print "gui/$uid/$label" >/dev/null 2>&1 || break
        sleep 0.5
      done
    fi
  fi
  run launchctl enable "gui/$uid/$label"
  run launchctl bootstrap "gui/$uid" "$plist" \
    || { sleep 1; run launchctl bootstrap "gui/$uid" "$plist"; }
  [[ "$AF_DRY_RUN" == 1 ]] || ok "loaded $label"
}

# Casks whose app was installed by hand (present in /Applications, unknown to
# Homebrew) make `brew bundle` stop with "already an App". Adopt them first.
adopt_casks() {  # adopt_casks <Brewfile...>
  local apps="${AF_APPLICATIONS_DIR:-/Applications}" f cask app
  have brew || return 0    # fresh Mac in a dry-run: Homebrew not installed yet
  for f in "$@"; do
    # brew gets </dev/null so it cannot eat the list on stdin.
    while IFS= read -r cask; do
      brew list --cask "$cask" </dev/null >/dev/null 2>&1 && continue
      app="$(brew info --cask --json=v2 "$cask" </dev/null 2>/dev/null \
        | jq -r '[.casks[0].artifacts[]? | .app? // empty | .[0] | strings] | first // empty' || true)"
      if [[ -n "$app" && -d "$apps/$app" ]]; then
        log "adopting hand-installed $app into Homebrew (cask $cask)"
        run brew install --cask --adopt "$cask" </dev/null
      fi
    done < <(grep -oE '^cask "[^"]+"' "$f" | cut -d'"' -f2)
  done
}

# Project folders by group (local/projects.yaml `group:`): work -> AF_WORK_DIR
# (~/Developer/_work), personal or none -> AF_PERSONAL_DIR (~/Developer/_hamsternik).
group_dir() {  # group_dir <group>
  case "${1:-personal}" in
    personal) echo "${AF_PERSONAL_DIR:?set AF_PERSONAL_DIR in local/machine.env}" ;;
    work)     echo "${AF_WORK_DIR:?set AF_WORK_DIR in local/machine.env}" ;;
    *) die "Unknown group '$1' in local/projects.yaml (use personal or work)" ;;
  esac
}
project_dir() {  # project_dir <name>; needs yq and local/projects.yaml
  local g
  g="$(yq -r ".projects[] | select(.name == \"$1\") | .group // \"personal\"" "$AF_LOCAL/projects.yaml" 2>/dev/null | head -1 || true)"
  echo "$(group_dir "${g:-personal}")/$1"
}

# Render a template by replacing {{VAR}} with the value of $VAR.
render_template() {
  local src="$1" dst="$2" content var
  content="$(cat "$src")"
  for var in $(grep -o '{{[A-Z_][A-Z0-9_]*}}' "$src" | sort -u | tr -d '{}'); do
    [[ -n "${!var+x}" ]] || die "Template $src needs \$$var"
    content="${content//\{\{$var\}\}/${!var}}"
  done
  run mkdir -p "$(dirname "$dst")"
  if [[ "$AF_DRY_RUN" == 1 ]]; then
    printf '   [dry-run] render %s -> %s\n' "$src" "$dst" >&2
  else
    printf '%s\n' "$content" > "$dst"
  fi
}

# Link <src> to <target> unless something else already lives at <target>.
link_ours() {  # link_ours <src> <target>
  local src="$1" target="$2"
  if [[ ! -e "$target" && ! -L "$target" ]]; then
    run ln -s "$src" "$target"
    [[ "$AF_DRY_RUN" == 1 ]] || ok "Linked $target -> $src"
  elif [[ "$(readlink "$target" 2>/dev/null)" == "$src" ]]; then
    ok "$target already linked"
  else
    warn "$target exists and is not ours; leaving it."
  fi
}

# Claude Inbox on this machine: the triage-inbox skill, ~/.claude/inbox and an
# `af` link there, so the skill finds `af inbox` without PATH (docs/inbox.md).
install_inbox() {
  local skills="$HOME/.claude/skills" box="$HOME/.claude/inbox"
  run mkdir -p "$skills" "$box"
  link_ours "$AF_ROOT/claude/skills/triage-inbox" "$skills/triage-inbox"
  link_ours "$AF_ROOT/bin/af" "$box/af"
  if [[ ! -s "$box/url" ]]; then
    manual "Claude Inbox: set the page address on this machine: ~/.claude/inbox/af inbox url <https://claude.ai/artifact/...> (docs/inbox.md)."
  fi
}

# Session sync between seats: the sync-sessions-to-seat skill (`af sessions`).
install_session_sync() {
  local skills="$HOME/.claude/skills"
  run mkdir -p "$skills"
  link_ours "$AF_ROOT/claude/skills/sync-sessions-to-seat" "$skills/sync-sessions-to-seat"
}

# Project watchdogs: the watchdog skill (rules, the watchdog.py CLI). The old
# start-project-watchdog link goes when it points into this clone.
install_watchdog_skill() {
  local skills="$HOME/.claude/skills" old="$HOME/.claude/skills/start-project-watchdog"
  run mkdir -p "$skills"
  link_ours "$AF_ROOT/claude/skills/watchdog" "$skills/watchdog"
  link_ours "$AF_ROOT/claude/skills/audit-dev-velocity" "$skills/audit-dev-velocity"
  if [[ -L "$old" && "$(readlink "$old")" == "$AF_ROOT/claude/skills/start-project-watchdog" ]]; then
    run rm "$old"
    [[ "$AF_DRY_RUN" == 1 ]] || ok "Removed the old link $old (skill watchdog replaces start-project-watchdog)"
  elif [[ -e "$old" || -L "$old" ]]; then
    warn "$old exists and is not ours; leaving it."
  fi
  # The decision queue (tools/dqueue, plugin layout): its skill and the `dqueue`
  # CLI on PATH, only when this clone has them; else skip with no error. A link
  # to the path before the plugin layout (2026-12-13) is replaced.
  local dq="$AF_ROOT/tools/dqueue/skills/dqueue"
  if [[ -d "$dq" ]]; then
    relink_old "$AF_ROOT/claude/skills/dqueue" "$skills/dqueue"
    link_ours "$dq" "$skills/dqueue"
  fi
  if [[ -x "$dq/scripts/bin/dqueue" ]]; then
    run mkdir -p "$HOME/.local/bin"
    relink_old "$AF_ROOT/tools/dqueue/bin/dqueue" "$HOME/.local/bin/dqueue"
    link_ours "$dq/scripts/bin/dqueue" "$HOME/.local/bin/dqueue"
  fi
  # The fix pipeline (tools/pipelinev2, same layout): its skill and the `pipelinev2` CLI.
  local pv="$AF_ROOT/tools/pipelinev2/skills/pipelinev2"
  if [[ -d "$pv" ]]; then
    link_ours "$pv" "$skills/pipelinev2"
  fi
  if [[ -x "$pv/scripts/bin/pipelinev2" ]]; then
    run mkdir -p "$HOME/.local/bin"
    link_ours "$pv/scripts/bin/pipelinev2" "$HOME/.local/bin/pipelinev2"
  fi
}

# Remove <target> when it is a link to <old src> (a path of this clone that
# moved); link_ours then makes the new link. Any other file stays.
relink_old() {  # relink_old <old src> <target>
  local old="$1" target="$2"
  if [[ -L "$target" && "$(readlink "$target")" == "$old" ]]; then
    run rm "$target"
    [[ "$AF_DRY_RUN" == 1 ]] || ok "Removed the old link $target -> $old"
  fi
}

# Work skills: installed per work project, never in ~/.claude/skills (Nikita,
# 2026-11-24). A work project = a git repo or worktree directly in $AF_WORK_ROOT.
WORK_SKILLS=(handoff-session-context)

# exclude_local <project dir> <path>: add /path to the git exclude file of the
# repo (local, never the shared .gitignore) once, unless git already ignores it.
exclude_local() {
  local project="$1" path="$2" exclude
  exclude="$(git -C "$project" rev-parse --path-format=absolute --git-path info/exclude 2>/dev/null || true)"
  [[ -n "$exclude" ]] || return 0
  grep -qxF "$path" "$exclude" 2>/dev/null && return 0
  git -C "$project" check-ignore -q --no-index "${path#/}" 2>/dev/null && return 0
  if [[ "$AF_DRY_RUN" == 1 ]]; then
    printf '   [dry-run] add %s to %s\n' "$path" "$exclude" >&2
  else
    mkdir -p "$(dirname "$exclude")"
    printf '%s\n' "$path" >> "$exclude"
  fi
}

# install_project_skill <skill> <project dir>: link the skill into
# <project>/.claude/skills/, hide the link from git (.git/info/exclude, local),
# then run the skill's own scripts/project-install.sh <project dir> if it has one.
install_project_skill() {
  local skill="$1" project="$2" src="$AF_ROOT/claude/skills/$1"
  local target="$project/.claude/skills/$skill"
  [[ -d "$src" ]] || { warn "no such skill: $src"; return 0; }
  run mkdir -p "$project/.claude/skills"
  link_ours "$src" "$target"
  [[ "$(readlink "$target" 2>/dev/null)" == "$src" || "$AF_DRY_RUN" == 1 ]] || return 0
  # a worktree has a .git file: git names the exclude file it reads
  exclude_local "$project" "/.claude/skills/$skill"
  if [[ -x "$src/scripts/project-install.sh" ]]; then
    if [[ "$AF_DRY_RUN" == 1 ]]; then
      printf '   [dry-run] %s %s\n' "$src/scripts/project-install.sh" "$project" >&2
    else
      ok "$(basename "$project"): $("$src/scripts/project-install.sh" "$project")"
    fi
  fi
}

# install_work_skills: every skill of WORK_SKILLS into every work project.
install_work_skills() {
  local root="${AF_WORK_ROOT:-$HOME/Developer/_work}" project skill
  [[ -d "$root" ]] || { warn "no work root $root: work skills not installed"; return 0; }
  for project in "$root"/*/; do
    project="${project%/}"
    [[ -e "$project/.git" ]] || continue
    for skill in "${WORK_SKILLS[@]}"; do
      install_project_skill "$skill" "$project"
    done
    # the owner's own files in a work repo: local notes and settings (never in a shared .gitignore)
    exclude_local "$project" /CLAUDE.local.md
    exclude_local "$project" /.claude/settings.local.json
  done
}

# The watchdog guard (skill watchdog, rules.md rule 1): a PreToolUse hook in the
# .claude/settings.local.json of each work project, so a watchdog session does no
# file work inline. Run it after install_work_skills: both back up that file.
install_watchdog_guard() {
  local root="${AF_WORK_ROOT:-$HOME/Developer/_work}" project settings result
  local cli="$AF_ROOT/claude/skills/watchdog/scripts/watchdog.py"
  [[ -d "$root" ]] || return 0  # install_work_skills warns
  for project in "$root"/*/; do
    project="${project%/}"
    [[ -e "$project/.git" ]] || continue
    settings="$project/.claude/settings.local.json"
    exclude_local "$project" /.claude/settings.local.json
    exclude_local "$project" '/.claude/settings.local.json.bak-*'
    if [[ "$AF_DRY_RUN" == 1 ]]; then
      printf '   [dry-run] %s guard --install --settings %s\n' "$cli" "$settings" >&2
    elif result="$(python3 "$cli" guard --install --settings "$settings" 2>&1)"; then
      ok "$(basename "$project"): watchdog guard $result"
    else
      warn "watchdog guard: $settings left alone ($result)"
    fi
  done
}

# install_statusline: claude/statusline.sh (directory, model, short session id,
# context %, HAND OFF) in ~/.claude/settings.json; it also records the window
# size for handoff-session-context. A statusline of another script is left alone.
install_statusline() {
  local ctx="$AF_ROOT/claude/skills/handoff-session-context/scripts/context.py"
  local settings="$HOME/.claude/settings.json" cmd result
  cmd="sh \"$AF_ROOT/claude/statusline.sh\""
  if [[ "$AF_DRY_RUN" == 1 ]]; then
    printf '   [dry-run] %s install-statusline --settings %s\n' "$ctx" "$settings" >&2
    return 0
  fi
  result="$(python3 "$ctx" install-statusline --settings "$settings" --command "$cmd")" \
    || { warn "statusline: $settings is not valid JSON; left alone"; return 0; }
  case "$result" in
    foreign)
      if ! grep -qs "context.py record" "$HOME/.claude/statusline-command.sh"; then
        manual "Hand-off skill: add to your statusline script, after input=\$(cat): printf '%s' \"\$input\" | python3 $ctx record"
      fi ;;
    *) ok "statusline $result in $settings" ;;
  esac
}
