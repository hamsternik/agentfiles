#!/usr/bin/env bash
# watchdog.py --frontend rex (the Rex launcher, scripts/launchers/rex.py; was rex-watchdog.sh). A fake `rex` on PATH
# logs every call and simulates the parts the launcher needs (window new / session new start a fake claude = a sleep
# with a sessions/<pid>.json entry; send + send-key enter apply /rename and /exit to that entry). watchdog.py runs
# for real on fixture folders. Use cases 23-32 (docs/plans/PLAN-watchdog-launchers.md; list given in chat).
# Run: make test   (uses /bin/bash, like a fresh Mac)
set -uo pipefail
export PYTHONDONTWRITEBYTECODE=1
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
skill="$repo/claude/skills/watchdog"
wd="$skill/scripts/watchdog.py"
fails=0
T="proj (watchdog-master)"
TRE="proj \(watchdog-master\)"   # T as an extended regex
PROJECT="/home/u/Developer/_work/proj"
OLD_ID="aaaaaaaa-1111-2222-3333-444444444444"
NEW_ID="bbbbbbbb-1111-2222-3333-444444444444"

check() {  # check <name> <command...>
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; echo "---- out:"; echo "$out"; echo "---- rex log:"; cat "$st/log" 2>/dev/null; fails=$((fails + 1)); fi
}
logged() { grep -qF -- "$1" "$st/log" 2>/dev/null; }
not_logged() { ! grep -qE -- "$1" "$st/log" 2>/dev/null; }
order() {  # order <pattern>...: the patterns appear in the log in this order
  local n=0 line p
  for p in "$@"; do
    line="$(tail -n +"$((n + 1))" "$st/log" | grep -nF -- "$p" | head -1 | cut -d: -f1)"
    [[ -n "$line" ]] || return 1
    n=$((n + line))
  done
}

setup() {
  st="$(mktemp -d)"
  mkdir -p "$st/bin" "$st/projects" "$st/sessions" "$st/cache"
  slug="$(python3 -c 'import re,sys; print(re.sub(r"[^A-Za-z0-9-]", "-", sys.argv[1]))' "$PROJECT")"
  mkdir -p "$st/projects/$slug"
  : > "$st/log"; : > "$st/spawned"; : > "$st/pids"
  export FAKE_REX_DIR="$st" HANDOFF_PROJECTS_DIR="$st/projects" HANDOFF_SESSIONS_DIR="$st/sessions" \
    HANDOFF_CACHE_DIR="$st/cache" WATCHDOG_WAIT=5 WATCHDOG_VERIFY=3 WATCHDOG_EXIT_WAIT=3 FAKE_RENAME_ENTERS=1
  unset HANDOFF_WINDOW_TOKENS CLAUDE_CODE_MAX_CONTEXT_TOKENS REX_BLOCK REX_SERVER REX_SESSION
  cat > "$st/sim.py" <<'PY'
import json, os, signal, subprocess, sys
st = os.environ["FAKE_REX_DIR"]; sessions = os.environ["HANDOFF_SESSIONS_DIR"]
def entry_of_pid(pid):
    return os.path.join(sessions, f"{pid}.json")
def spawn(sid, name, cwd):
    p = subprocess.Popen(["sleep", "60"], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(entry_of_pid(p.pid), "w") as fh:
        json.dump({"pid": p.pid, "sessionId": sid, "name": name, "cwd": cwd, "status": "idle"}, fh)
    with open(os.path.join(st, "spawned"), "a") as fh:
        fh.write(f"{p.pid}\n")
    return p.pid
cmd = sys.argv[1]
if cmd == "start":                                  # start <cwd> <claude argv...>
    cwd, argv = sys.argv[2], sys.argv[3:]
    sid = argv[argv.index("--session-id") + 1] if "--session-id" in argv else argv[argv.index("--resume") + 1]
    spawn(sid, argv[argv.index("-n") + 1], cwd)
elif cmd == "spawn":                                # spawn <sid> <name> <cwd>: print the pid
    print(spawn(*sys.argv[2:5]))
elif cmd == "enter":                                # enter <block>
    b = sys.argv[2]
    pending = os.path.join(st, f"pending-{b}")
    if not os.path.exists(pending):
        sys.exit(0)
    text = open(pending).read()
    count_f = os.path.join(st, f"enters-{b}")
    n = int(open(count_f).read()) + 1 if os.path.exists(count_f) else 1
    need = int(os.environ.get("FAKE_RENAME_ENTERS", "1")) if text.startswith("/rename ") else 1
    if n < need:
        open(count_f, "w").write(str(n)); sys.exit(0)
    os.path.exists(count_f) and os.unlink(count_f)
    os.unlink(pending)
    open(os.path.join(st, "applied"), "a").write(text + "\n")
    pid = int([l.split()[1] for l in open(os.path.join(st, "pids")) if l.split()[0] == b][0])
    if text.startswith("/rename "):
        d = json.load(open(entry_of_pid(pid))); d["name"] = text[len("/rename "):]
        json.dump(d, open(entry_of_pid(pid), "w"))
    elif text == "/exit":
        os.kill(pid, signal.SIGTERM)
elif cmd == "type":                                 # type <block> <text>: append to the input box
    b, text = sys.argv[2], sys.argv[3]
    if text == "/exit":                             # the owner typed into the box just before
        text = os.environ.get("FAKE_OWNER_TYPES", "") + text
    open(os.path.join(st, f"pending-{b}"), "a").write(text)
elif cmd == "capture":                              # capture <block>: the screen of Claude Code, as --format=vt
    pending = os.path.join(st, f"pending-{sys.argv[2]}")
    text = open(pending).read() if os.path.exists(pending) else ""
    ghost = os.environ.get("FAKE_PLACEHOLDER", "")
    if not text and ghost:
        text = f"\x1b[0m\x1b[2m{ghost}\x1b[0m"
    rule = "\u2500" * 40
    text = text.replace(" ", "\x1b[1C")          # like Rex: a space can be a cursor move
    print(f"old output\r\n{rule} title \u2500\r\n\u276f\u00a0{text}\r\n{rule}\r\n  statusline\r")
PY
  cat > "$st/bin/rex" <<'SH'
#!/bin/bash
st="$FAKE_REX_DIR"
printf '%s\n' "$*" >> "$st/log"
start_cmd() {  # the part of `window new` / `session new` after -c DIR ... -- : start the fake claude
  while [ "$1" != "-c" ]; do shift; done; cwd="$2"
  while [ "$1" != "--" ]; do shift; done; shift
  [ "$1" = sh ] && shift 5   # the shell wrapper: sh -c SCRIPT sh SHELL, then the claude argv
  python3 "$st/sim.py" start "$cwd" "$@"
}
# like rex: -s takes a session id, its current label or the caller's block ($REX_BLOCK); an old label fails.
# A block of another Rex session is found only with -s <its session> (all test blocks are in session:s1).
blk=""; sess=""; last=""; prev=""
for a in "$@"; do
  [ "$prev" = "-b" ] && blk="$a"; [ "$prev" = "-s" ] && sess="$a"; prev="$a"; last="$a"
done
sid=""
if [ -n "$sess" ]; then
  if [ "$sess" = "${REX_BLOCK:-none}" ]; then sid="$(cat "$st/caller-session")"
  else sid="$(/usr/bin/jq -r --arg x "$sess" 'first(.sessions[] | select(.session_id == $x or .label == $x) | .session_id) // empty' "$st/rex-sessions.json")"
  fi
  [ -n "$sid" ] || { echo "session not found: $sess" >&2; exit 1; }
fi
case "$1" in block|send|send-key|capture)
  if [ "$blk" = "${REX_BLOCK:-none}" ]; then
    printf '{"child":{"pid":1,"argv0":"claude","cwd":"%s"}}\n' "$(cat "$st/caller-cwd")"; exit 0
  fi
  [ "$sid" = session:s1 ] || { echo "block target not found" >&2; exit 1; } ;;
esac
case "$1" in
  session)
    case "$2" in
      ls) cat "$st/rex-sessions.json" ;;
      rename) /usr/bin/jq -c --arg x "$3" --arg l "$4" '(.sessions[] | select(.session_id == $x or .label == $x) | .label) = $l' "$st/rex-sessions.json" > "$st/s.tmp"
              mv "$st/s.tmp" "$st/rex-sessions.json" ;;
      new) /usr/bin/jq -c --arg l "$3" '.sessions += [{session_id: "session:s9", label: $l}]' "$st/rex-sessions.json" > "$st/s.tmp"
           mv "$st/s.tmp" "$st/rex-sessions.json"; start_cmd "$@" ;;
    esac ;;
  window)
    case "$2" in
      ls) if [ "$sid" = session:s1 ]; then f="$st/rex-windows.json"; else f="$st/no-windows.json"; fi
          /usr/bin/jq -c --arg i "$sid" '. + {session_id: $i}' "$f" ;;
      new) start_cmd "$@" ;;
      rename) : ;;
    esac ;;
  block) pid="$(grep "^$blk " "$st/pids" | cut -d' ' -f2)"
         if [ -n "$pid" ]; then printf '{"child":{"pid":%s,"argv0":"claude"}}\n' "$pid"
         else printf '{"last_exit":{"exit_code":0}}\n'; fi ;;  # an ended pane: no child
  send) python3 "$st/sim.py" type "$blk" "$last" ;;
  capture) python3 "$st/sim.py" capture "$blk" ;;
  send-key) python3 "$st/sim.py" enter "$blk" ;;
esac
SH
  chmod +x "$st/bin/rex"
  printf '{"windows":[]}\n' > "$st/rex-windows.json"  # a session with no windows (pair and 25b write their own)
  printf '{"sessions":[{"session_id":"session:s0","label":"other"},{"session_id":"session:s1","label":"proj"}]}\n' > "$st/rex-sessions.json"
  printf '{"windows":[]}\n' > "$st/no-windows.json"
  export PATH="$st/bin:$PATH"
}
teardown() {
  while read -r pid; do kill "$pid" 2>/dev/null; done < "$st/spawned"
  rm -rf "$st"
}
run() {  # run <args...>; sets $out, $rc
  local r=0
  out="$(python3 "$wd" "$@" 2>&1)" || r=$?
  rc=$r
}
transcript() {  # transcript <sid> <title> <last ts>
  python3 - "$st/projects/$slug/$1.jsonl" "$1" "$2" "$3" <<'PY'
import json, sys
p, sid, title, ts = sys.argv[1:]
recs = [{"type": "custom-title", "customTitle": title, "sessionId": sid},
        {"type": "user", "uuid": "u-" + sid, "timestamp": "2026-11-20T10:00:00Z", "sessionId": sid, "message": {"content": "hi"}},
        {"type": "permission-mode", "permissionMode": "auto", "sessionId": sid},
        {"type": "assistant", "uuid": "a-" + sid, "timestamp": ts, "sessionId": sid,
         "message": {"id": "m", "model": "claude-opus-5-5", "content": [], "usage": {"input_tokens": 100}}}]
open(p, "w").write("\n".join(json.dumps(r) for r in recs) + "\n")
PY
}
pair() {  # pair [ready]: live old (block B1, window W1) and live successor (block B2, window W2)
  old_pid="$(python3 "$st/sim.py" spawn "$OLD_ID" "$T #aaaaaaaa" "$PROJECT")"
  new_pid="$(python3 "$st/sim.py" spawn "$NEW_ID" "$T #bbbbbbbb" "$PROJECT")"
  printf 'block:B1 %s\nblock:B2 %s\n' "$old_pid" "$new_pid" > "$st/pids"
  cat > "$st/rex-windows.json" <<JSON
{"windows":[{"window_id":"window:W1","label":"watchdog-master-aaaaaaaa","layers":[{"blocks":[{"block_id":"block:B1"}]}]},
            {"window_id":"window:W2","label":"watchdog-master-bbbbbbbb","layers":[{"blocks":[{"block_id":"block:B2"}]}]}]}
JSON
  transcript "$OLD_ID" "$T #aaaaaaaa" "2026-11-24T10:00:00Z"
  if [ "${1:-}" = ready ]; then : > "$st/cache/$NEW_ID.ready"; fi
}
pid_gone() { ! kill -0 "$1" 2>/dev/null; }
relabel() {  # relabel <label>: session:s1 (the project session) gets another label, as `rex session rename` does
  /usr/bin/jq -c --arg l "$1" '(.sessions[] | select(.session_id == "session:s1") | .label) = $l' "$st/rex-sessions.json" > "$st/s.tmp"
  mv "$st/s.tmp" "$st/rex-sessions.json"
}
learn() {  # one start while the label is still `proj`: watchdog.py learns the session id; then clear the log
  run start --title "proj: first task" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
  : > "$st/log"
}
caller() {  # caller <session id> <cwd>: watchdog.py runs in a pane of that Rex session, in that folder
  export REX_BLOCK="block:CALLER"
  printf '%s' "$1" > "$st/caller-session"; printf '%s' "$2" > "$st/caller-cwd"
}

# 23. new → rex window new with the suffixed label and the claude --session-id line, then the name wait
setup
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "23 new: exits 0"                         [ "$rc" = 0 ]
check "23 new: one window new with -c and --keep-open" grep -qE "^window new -s session:s1 watchdog-master #[0-9a-f]{8} -c $PROJECT --keep-open -- sh -c .* sh /[^ ]+ claude --session-id [0-9a-f-]{36} --model claude-opus-5-5 -n $TRE #[0-9a-f]{8} --remote-control $TRE #" "$st/log"
check "23 new: the prompt keeps the Rex session label"  logged "Keep the Rex session label \`proj\`: do not run \`rex session rename\`."
check "23 new: label suffix = name suffix"     python3 -c 'import re,sys; l=open(sys.argv[1]).read(); a=re.search(r"watchdog-master #([0-9a-f]{8})",l).group(1); b=re.search(r" #([0-9a-f]{8}) --remote",l).group(1); c=re.search(r"--session-id ([0-9a-f]{8})",l).group(1); sys.exit(0 if a==b==c else 1)' "$st/log"
check "23 new: reports the started name"       grep -qE "started $TRE #[0-9a-f]{8}" <<< "$out"
teardown

# 23b. --rex S overrides the project session: window new -s S, no session lookup
setup
printf '{"sessions":[{"session_id":"session:s1","label":"proj"},{"session_id":"session:s2","label":"S"}]}\n' > "$st/rex-sessions.json"
run start --title "$T" --model claude-opus-5-5 --frontend rex --rex S --project-dir "$PROJECT"
check "23b --rex: window new with the id of S"  grep -qE "^window new -s session:s2 watchdog-master #" "$st/log"
check "23b --rex: never renames that session"   not_logged "^session rename"
teardown

# 32. no Rex session named after the project → one session new that also starts the watchdog
setup
printf '{"sessions":[{"session_id":"session:s0","label":"other"}]}\n' > "$st/rex-sessions.json"
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "32 session new: exits 0"                 [ "$rc" = 0 ]
check "32 session new: one call with the window" grep -qE "^session new proj --window watchdog-master #[0-9a-f]{8} -c $PROJECT --keep-open -- sh -c .* sh /[^ ]+ claude --session-id " "$st/log"
check "32 session new: no window new"           not_logged "^window new"
check "32 session new: never in the caller's"   not_logged " -s (other|session:s0) "
teardown

# 24. new while T is live → no Rex call, exit 2
setup
python3 "$st/sim.py" spawn "$OLD_ID" "$T #aaaaaaaa" "$PROJECT" > /dev/null
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "24 new while live: exit 2"               [ "$rc" = 2 ]
check "24 new while live: no Rex call"          [ ! -s "$st/log" ]
teardown

# 25. restore → rex window new with claude --resume; while live → no Rex call
setup
transcript "$OLD_ID" "$T #aaaaaaaa" "2026-11-24T10:00:00Z"
run restore --title "$T" --frontend rex --project-dir "$PROJECT"
check "25 restore: exits 0"                     [ "$rc" = 0 ]
check "25 restore: window new with --resume"    grep -qE "^window new -s session:s1 watchdog-master #aaaaaaaa -c $PROJECT --keep-open -- sh -c .* sh /[^ ]+ claude --resume $OLD_ID -n $TRE #aaaaaaaa" "$st/log"
: > "$st/log"
run restore --title "$T" --frontend rex --project-dir "$PROJECT"
check "25 restore while live: exit 2"           [ "$rc" = 2 ]
check "25 restore while live: no Rex call"      [ ! -s "$st/log" ]
teardown

# 25b. restore with an ended window of the same label in proj → that window is archived before the new one starts
setup
transcript "$OLD_ID" "$T #aaaaaaaa" "2026-11-24T10:00:00Z"
cat > "$st/rex-windows.json" <<JSON
{"windows":[{"window_id":"window:W9","label":"watchdog-master #aaaaaaaa","layers":[{"blocks":[{"block_id":"block:B9"}]}]}]}
JSON
run restore --title "$T" --frontend rex --project-dir "$PROJECT"
check "25b restore: exits 0"                    [ "$rc" = 0 ]
check "25b restore: archives the ended window first" order "window rename -s session:s1 window:W9 archived-watchdog-master #aaaaaaaa" "window new -s session:s1 watchdog-master #aaaaaaaa"
teardown

# 26. handoff → starts the successor; nothing is sent to the old pane
setup
old_pid="$(python3 "$st/sim.py" spawn "$OLD_ID" "$T #aaaaaaaa" "$PROJECT")"
transcript "$OLD_ID" "$T #aaaaaaaa" "2026-11-24T10:00:00Z"
run handoff --title "$T" --handoff-file docs/local/h.md --frontend rex --project-dir "$PROJECT"
check "26 handoff: exits 0"                     [ "$rc" = 0 ]
check "26 handoff: window new with --session-id" grep -qE "^window new .* -- sh -c .* sh /[^ ]+ claude --session-id " "$st/log"
check "26 handoff: no send to any pane"         not_logged "^(send|send-key) "
check "26 handoff: the old session still runs"  kill -0 "$old_pid"
teardown

# 26b. handoff --session X passes X on: with 2 live sessions it hands off X
setup
python3 "$st/sim.py" spawn "$OLD_ID" "$T #aaaaaaaa" "$PROJECT" > /dev/null
python3 "$st/sim.py" spawn "$NEW_ID" "$T #bbbbbbbb" "$PROJECT" > /dev/null
transcript "$NEW_ID" "$T #bbbbbbbb" "2026-11-25T10:00:00Z"
run handoff --title "$T" --session "$NEW_ID" --handoff-file h.md --frontend rex --project-dir "$PROJECT"
check "26b handoff --session: exits 0"          [ "$rc" = 0 ]
check "26b handoff --session: prompt names X"   logged "archive --session $NEW_ID"
teardown

# 27. retire without --yes → the plan only
setup; pair ready
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex
check "27 retire dry run: exits 0"              [ "$rc" = 0 ]
check "27 retire dry run: prints the plan"      grep -qF "/rename deprecated $T #aaaaaaaa" <<< "$out"
check "27 retire dry run: names the pane"       grep -qF "block:B1" <<< "$out"
check "27 retire dry run: no send/rename"       not_logged "^(send|send-key|window rename) "
teardown

# 28. retire --yes → rename text, Enter, verify, /exit, Enter, pid gone, window rename archived-<label>
setup; pair ready
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "28 retire: exits 0"                      [ "$rc" = 0 ]
check "28 retire: the order of the Rex calls"   order "send -s session:s1 -b block:B1 /rename deprecated $T #aaaaaaaa" "send-key -s session:s1 -b block:B1 enter" "send -s session:s1 -b block:B1 /exit" "send-key -s session:s1 -b block:B1 enter" "window rename -s session:s1 window:W1 archived-watchdog-master-aaaaaaaa"
check "28 retire: the old pid is gone"          pid_gone "$old_pid"
check "28 retire: the successor still runs"     kill -0 "$new_pid"
teardown

# 29. the first Enter does nothing → one more Enter, then on; never applied → stop before /exit
setup; pair ready
export FAKE_RENAME_ENTERS=2
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "29 second Enter: exits 0"                [ "$rc" = 0 ]
check "29 second Enter: 2 Enters before /exit"  [ "$(sed -n '/\/exit/q;p' "$st/log" | grep -c '^send-key -s session:s1 -b block:B1 enter')" = 2 ]
teardown
setup; pair ready
export FAKE_RENAME_ENTERS=99
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "29 rename never applied: exit 7"         [ "$rc" = 7 ]
check "29 rename never applied: no /exit sent"  not_logged "^send -s session:s1 -b block:B1 /exit"
check "29 rename never applied: old pid runs"   kill -0 "$old_pid"
teardown

# 30. no pane has the target pid → stop, no send
setup; pair ready
printf 'block:B1 99999999\nblock:B2 %s\n' "$new_pid" > "$st/pids"
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "30 pane not found: exit 9"               [ "$rc" = 9 ]
check "30 pane not found: no send"              not_logged "^(send|send-key) "
teardown

# a failed watchdog.py check (successor not ready) → no Rex call at all
setup; pair
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "retire not ready: exit 2"                [ "$rc" = 2 ]
check "retire not ready: no Rex call"           [ ! -s "$st/log" ]
teardown

# 33-39: the project session is addressed by its stable id; a changed label is restored with no warning (bug 2026-12-09)
# 33. the first use of the project session stores its id
setup
learn
check "33 learn: the id is stored"               grep -rqx "session:s1" "$st/cache"
teardown

# 34. the label changed → start still uses the same session and restores the label, with no warning line
setup
learn; relabel ci-test-workflow
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "34 renamed start: exits 0"                [ "$rc" = 0 ]
check "34 renamed start: window new by id"       grep -qE "^window new -s session:s1 watchdog-master #" "$st/log"
check "34 renamed start: no second session"      not_logged "^session new"
check "34 renamed start: restores the label"     logged "session rename session:s1 proj"
check "34 renamed start: no warning line"        [ -z "$(grep -F ci-test-workflow <<< "$out")" ]
: > "$st/log"
run start --title "proj: second task" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "34 label right again: no rename"          not_logged "^session rename"
teardown

# 35. --rex <project name> after the rename → the stored id
setup
learn; relabel ci-test-workflow
run start --title "$T" --model claude-opus-5-5 --frontend rex --rex proj --project-dir "$PROJECT"
check "35 renamed --rex: exits 0"                [ "$rc" = 0 ]
check "35 renamed --rex: window new by id"       grep -qE "^window new -s session:s1 watchdog-master #" "$st/log"
teardown

# 36. restore after the rename → archives the ended window and starts, both by id
setup
learn; relabel ci-test-workflow
transcript "$OLD_ID" "$T #aaaaaaaa" "2026-11-24T10:00:00Z"
printf '{"windows":[{"window_id":"window:W9","label":"watchdog-master #aaaaaaaa","layers":[{"blocks":[{"block_id":"block:B9"}]}]}]}\n' > "$st/rex-windows.json"
run restore --title "$T" --frontend rex --project-dir "$PROJECT"
check "36 renamed restore: exits 0"              [ "$rc" = 0 ]
check "36 renamed restore: restores the label"   logged "session rename session:s1 proj"
check "36 renamed restore: by id, in order"      order "window rename -s session:s1 window:W9 archived-" "window new -s session:s1 watchdog-master #aaaaaaaa"
teardown

# 37. no stored id and a changed label → the session of the caller's pane, when that pane works in this project
setup
relabel ci-test-workflow; caller session:s1 "$PROJECT"
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "37 caller block: window new by id"        grep -qE "^window new -s session:s1 watchdog-master #" "$st/log"
check "37 caller block: no second session"       not_logged "^session new"
check "37 caller block: restores the label"      logged "session rename session:s1 proj"
teardown
# 37b. a caller that works in another project does not give its session away
setup
relabel other-name; caller session:s0 "/home/u/Developer/_work/elsewhere"
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "37b other caller: a new proj session"     grep -qE "^session new proj --window " "$st/log"
check "37b other caller: stores the new id"      grep -rqx "session:s9" "$st/cache"
check "37b other caller: renames nothing"        not_logged "^session rename"
teardown

# 37c. a session that is stored for another project is never taken (and so never renamed) through the caller's pane
setup
mkdir -p "$st/other-repo"
printf '{"sessions":[{"session_id":"session:s1","label":"other-repo"}]}\n' > "$st/rex-sessions.json"
run start --title "other-repo: task" --model claude-opus-5-5 --frontend rex --project-dir "$st/other-repo"
: > "$st/log"; caller session:s1 "$PROJECT"
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "37c shared caller: a new proj session"    grep -qE "^session new proj --window " "$st/log"
check "37c shared caller: renames nothing"       not_logged "^session rename"
teardown

# 38. the stored session is gone → the label match again
setup
learn
printf '{"sessions":[{"session_id":"session:s2","label":"proj"}]}\n' > "$st/rex-sessions.json"
run start --title "$T" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
check "38 stale id: window new by the new id"    grep -qE "^window new -s session:s2 watchdog-master #" "$st/log"
teardown

# 39. retire --rex <project name> after the rename → the pid decides; every call goes by id
setup; pair ready; relabel ci-test-workflow
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --rex proj --yes
check "39 renamed retire: exits 0"               [ "$rc" = 0 ]
check "39 renamed retire: sends by id"           logged "send -s session:s1 -b block:B1 /exit"
check "39 renamed retire: renames the window"    logged "window rename -s session:s1 window:W1 archived-"
teardown
# 39b. retire after the rename restores the label only with --yes: a dry run changes nothing
setup
pair ready; cp "$st/pids" "$st/pids.keep"
run start --title "proj: first task" --model claude-opus-5-5 --frontend rex --project-dir "$PROJECT"
cp "$st/pids.keep" "$st/pids"; : > "$st/log"; relabel ci-test-workflow
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --project-dir "$PROJECT"
check "39b dry run: exits 0"                     [ "$rc" = 0 ]
check "39b dry run: no rename of any kind"       not_logged "^(session|window) rename "
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --project-dir "$PROJECT" --yes
check "39b --yes: restores the label"            logged "session rename session:s1 proj"
teardown

# 40-41: the hand-off from a session with any title, and its retire (the record old id -> new id)
NT="watchdog (proj:master)"
NTRE="watchdog \(proj:master\)"
any_old() {  # any_old <name>: a live old session with this name in block B1, window W1
  old_pid="$(python3 "$st/sim.py" spawn "$OLD_ID" "$1" "$PROJECT")"
  printf 'block:B1 %s\n' "$old_pid" > "$st/pids"
  printf '{"windows":[{"window_id":"window:W1","label":"old-label","layers":[{"blocks":[{"block_id":"block:B1"}]}]}]}\n' > "$st/rex-windows.json"
  transcript "$OLD_ID" "$1" "2026-11-24T10:00:00Z"
}
successor_id() { sed -n 's/.*--session-id \([0-9a-f-]*\) .*/\1/p' "$st/log" | head -1; }
handed_off() {  # handed_off <old name>: hand-off through watchdog.py, the successor ready; sets $new_id
  any_old "$1"
  run handoff --title "$NT" --session "$OLD_ID" --handoff-file h.md --frontend rex --project-dir "$PROJECT"
  new_id="$(successor_id)"
  run ready --session "$new_id"
  : > "$st/log"
}
status_of_old() {  # status_of_old <status>
  /usr/bin/jq -c --arg s "$1" '.status = $s' "$HANDOFF_SESSIONS_DIR/$old_pid.json" > "$st/e.tmp"
  mv "$st/e.tmp" "$HANDOFF_SESSIONS_DIR/$old_pid.json"
}

setup
any_old "my old thing #aaaaaaaa"
run handoff --title "$NT" --session "$OLD_ID" --handoff-file h.md --frontend rex --project-dir "$PROJECT"
check "40 any-title handoff: exits 0"           [ "$rc" = 0 ]
check "40 any-title handoff: the new title"     grep -qE " -n $NTRE #[0-9a-f]{8} " "$st/log"
check "40 any-title handoff: records old -> new" grep -qxF "$(successor_id)" "$st/cache/$OLD_ID.successor"
teardown

setup
any_old "$T #aaaaaaaa"
run handoff --title "$T" --session "$OLD_ID" --handoff-file h.md --frontend rex --project-dir "$PROJECT"
check "40b old-form title: the successor gets the new title" grep -qE " -n $NTRE #[0-9a-f]{8} " "$st/log"
teardown

setup
any_old "proj: a task #aaaaaaaa"
run handoff --title "proj: a task" --session "$OLD_ID" --handoff-file h.md --frontend rex --project-dir "$PROJECT"
check "40c work session: keeps its title"       grep -qE " -n proj: a task #[0-9a-f]{8} " "$st/log"
teardown

setup
any_old "my old thing"
run handoff --title "$NT" --session "$OLD_ID" --handoff-file h.md --frontend rex --project-dir "$PROJECT" --dry-run
check "40d dry run: exits 0"                    [ "$rc" = 0 ]
check "40d dry run: no record"                  [ ! -e "$st/cache/$OLD_ID.successor" ]
teardown

setup; handed_off "my old thing"
run retire --session "$OLD_ID" --caller "$new_id" --frontend rex --project-dir "$PROJECT" --yes
check "41 any-title retire: exits 0"            [ "$rc" = 0 ]
check "41 any-title retire: deprecated rename"  logged "/rename deprecated my old thing"
check "41 any-title retire: the old pid is gone" pid_gone "$old_pid"
check "41 any-title retire: archives the window" logged "window rename -s session:s1 window:W1 archived-old-label"
teardown

setup; handed_off "my old thing"
python3 "$st/sim.py" spawn "$NEW_ID" "$NT #bbbbbbbb" "$PROJECT" > /dev/null; : > "$st/cache/$NEW_ID.ready"
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --project-dir "$PROJECT" --yes
check "41b not the recorded successor: exit 2"  [ "$rc" = 2 ]
check "41b not the recorded successor: no call" [ ! -s "$st/log" ]
run retire --session "$OLD_ID" --frontend rex --project-dir "$PROJECT" --yes
check "41b no --caller, any title: exit 2"      [ "$rc" = 2 ]
rm "$st/cache/$new_id.ready"
run retire --session "$OLD_ID" --caller "$new_id" --frontend rex --project-dir "$PROJECT" --yes
check "41b successor not ready: exit 2"         [ "$rc" = 2 ]
teardown

setup; handed_off "my old thing"
python3 "$st/sim.py" spawn "$NEW_ID" "an unrelated session" "$PROJECT" > /dev/null
run retire --session "$NEW_ID" --caller "$new_id" --frontend rex --project-dir "$PROJECT" --yes
check "41c unrelated session: exit 2"           [ "$rc" = 2 ]
check "41c unrelated session: no call"          [ ! -s "$st/log" ]
teardown

# 42: retire types only into an idle pane with an empty input box
setup; pair ready
printf 'f' > "$st/pending-block:B1"
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "42 text in the box: exit 11"             [ "$rc" = 11 ]
check "42 text in the box: says why"            grep -qF "input box" <<< "$out"
check "42 text in the box: nothing sent"        not_logged "^(send|send-key|window rename) "
check "42 text in the box: the text stays"      [ "$(cat "$st/pending-block:B1")" = f ]
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex
check "42 dry run: exits 0"                     [ "$rc" = 0 ]
check "42 dry run: names the block"             grep -qF "input box" <<< "$out"
teardown

setup; pair ready
status_of_old busy
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "42b busy: exit 11"                       [ "$rc" = 11 ]
check "42b busy: nothing sent"                  not_logged "^(send|send-key|window rename) "
teardown

setup; pair ready
export FAKE_OWNER_TYPES=f
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "42c f/exit: exit 11"                     [ "$rc" = 11 ]
check "42c f/exit: no Enter for it"             [ "$(grep -c '/exit' "$st/applied")" = 0 ]
check "42c f/exit: the old pid runs"            kill -0 "$old_pid"
unset FAKE_OWNER_TYPES; rm "$st/pending-block:B1"; : > "$st/log"
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "42c second retire: exits 0"              [ "$rc" = 0 ]
check "42c second retire: no second /rename"    not_logged "/rename"
check "42c second retire: the old pid is gone"  pid_gone "$old_pid"
check "42c second retire: archives the window"  logged "window rename -s session:s1 window:W1 archived-"
teardown

setup; pair ready
export FAKE_PLACEHOLDER="yes, commit it"
status_of_old shell
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --yes
check "42d dim suggestion is not text: exits 0" [ "$rc" = 0 ]
unset FAKE_PLACEHOLDER
teardown

# 43. no record (Desktop or --dry-run hand-off): the old-form watchdog's successor has the new title
setup; any_old "$T #aaaaaaaa"
python3 "$st/sim.py" spawn "$NEW_ID" "$NT #bbbbbbbb" "$PROJECT" > /dev/null; : > "$st/cache/$NEW_ID.ready"
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --project-dir "$PROJECT" --yes
check "43 new-title successor, no record: exits 0" [ "$rc" = 0 ]
check "43 new-title successor: the old pid is gone" pid_gone "$old_pid"
teardown
setup; any_old "$T #aaaaaaaa"
python3 "$st/sim.py" spawn "$NEW_ID" "watchdog (other:master) #bbbbbbbb" "$PROJECT" > /dev/null; : > "$st/cache/$NEW_ID.ready"
run retire --session "$OLD_ID" --caller "$NEW_ID" --frontend rex --project-dir "$PROJECT" --yes
check "43b another project's watchdog: exit 2"     [ "$rc" = 2 ]
teardown

# 31. help → every command that a front-end runs
setup
run help
check "31 help: exits 0"                        [ "$rc" = 0 ]
for c in start restore handoff archive help; do
  check "31 help: lists $c"                     grep -qE "^  $c +" <<< "$out"
done
teardown

if [ "$fails" = 0 ]; then echo "all ok"; else echo "$fails failed"; exit 1; fi
