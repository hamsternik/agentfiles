"""The order of the steps of a start and a retire, for any launcher (no front-end knowledge, no CLI).

Exit codes (those of rex-watchdog.sh): 0 ok, 5 no session got the name in time, 7 rename not seen, 8 the old process
did not exit, 9 no pane has the pid, 10 the old session shows the background-work menu and retire may not answer it,
11 the old session is busy or its input box does not hold what retire expects, 12 the pane does not run the session,
13 `claude stop` of a background session failed (its windows get their labels back).
"""
import sys
import time

NEEDED_TO_RETIRE = frozenset({"find_pane", "send", "rename"})
IDLE = (None, "idle", "shell")  # session statuses that take input ("shell": a background shell runs)
# /exit with background tasks: "1 Exit and stop tasks / 2 Move to background and exit / 3 Stay" (seen 2026-11-27)
BACKGROUND_MENU = "Background work is running"
ARCHIVED = "archived-"


def archived_label(label):
    """The label of an archived window: archived-<label>; a label that already starts so stays as it is."""
    return label if label.startswith(ARCHIVED) else ARCHIVED + label


def start(launcher, plan, name, wait_name, timeout=60, out=None, err=None, match=None):
    """Start plan through the launcher; when it really starts a session, wait until a live session has `name`.
    match(label): the labels of this session's old windows; an ended one is renamed archived-<label> first, so the
    new window is the only one with its label."""
    out, err = out or sys.stdout, err or sys.stderr
    if match is not None and "find_ended" in launcher.caps:
        for pane in launcher.find_ended(plan, match):
            launcher.rename_window(pane, archived_label(pane.label))
            print(f"archived the ended window {pane.label!r} ({pane.window})", file=out)
    started = launcher.start(plan)
    if "start" not in launcher.caps:
        return 0
    if not wait_name(name, timeout):
        print(f"watchdog.py: the window {started.window_label!r} started in {started.where}, but no live session is "
              f"named {name!r} after {timeout:g} s", file=err)
        return 5
    print(f"started {name} in {launcher.name} window {started.window_label!r} (session {started.where})", file=out)
    return 0


def _box_shows(launcher, pane, text, sleep, tries):
    """True when the input box holds `text` ("" = empty) within `tries` reads. Spaces are ignored: the box wraps."""
    want = "".join(text.split())
    for n in range(max(tries, 1)):
        if n:
            sleep(1)
        box = launcher.input_box(pane)
        if box is not None and "".join(box.split()) == want:
            return True
    return False


def _blocked(launcher, pane, status):
    """Why retire must not type now, or None."""
    state = status() if status else None
    if state not in IDLE:
        return f"the session is {state}"
    if "capture" not in launcher.caps:
        return None
    box = launcher.input_box(pane)
    if box is None:
        return "no input box is on the screen (a dialog or a menu is open)"
    return "the input box holds text (it can be unsent words: retire does not clear it)" if box else None


def _type(launcher, pane, line, sleep, tries, err):
    """Type line into an empty input box and press Enter only when the box holds exactly the line."""
    if "capture" not in launcher.caps:
        launcher.send_line(pane, line)
        return True
    if not _box_shows(launcher, pane, "", sleep, tries):
        print(f"watchdog.py: the input box of pane {pane.block} is not empty: `{line}` not typed", file=err)
        return False
    launcher.send_text(pane, line)
    if not _box_shows(launcher, pane, line, sleep, tries):
        print(f"watchdog.py: the input box of pane {pane.block} does not hold exactly `{line}`: Enter not sent; "
              f"check the box, then run retire again", file=err)
        return False
    launcher.send_line(pane, "")
    return True


def _not_target(entry, pid, session):
    """Why the pid does not run the session now (its sessions entry, read now), or None. entry(pid): the live entry."""
    if entry is None:
        return None
    e = entry(pid)
    if e is None:
        return f"pid {pid} has no live sessions entry"
    if e.get("parkedJobId"):
        return f"pid {pid} parked its conversation in the background job {e['parkedJobId']}"
    if e.get("sessionId") != session:
        return f"pid {pid} runs the session {e.get('sessionId')}, not {session}"
    return None


def _retire_background(launcher, plan, yes, alive, sleep, exit_wait, out, err, status, stop, match, sessions):
    """A `claude --bg` session: claude cannot rename it. Rename its own windows (match(label), no block runs a live
    session of another id; sessions(): {pid: session id}) archived-<label>, then stop(job) and wait for its pid."""
    pid, job = plan["pid"], plan["job"]
    state = status() if status else None
    blocked = f"the session is {state}" if state not in IDLE else None
    windows = launcher.find_windows(match) if match and "find_windows" in launcher.caps else []
    live = sessions() if sessions else {}
    own, other = [], []
    for pane, pids in windows:
        (other if any(live.get(p) not in (None, plan["session"]) for p in pids) else own).append(pane)
    if not yes:
        if blocked:
            print(f"note: --yes would stop now: {blocked}", file=out)
        print(f"plan (dry run; add --yes to act) for the background session {plan['name']!r} (pid {pid}):", file=out)
        for pane in own:
            print(f"  rename the window {pane.label!r} ({pane.window}) to {archived_label(pane.label)!r}", file=out)
        for pane in other:
            print(f"  keep the window {pane.label!r} ({pane.window}): another session runs in it", file=out)
        print(f"  run `claude stop {job}`   (then wait for pid {pid} to end)", file=out)
        return 0
    if blocked:
        print(f"watchdog.py: the background session {job}: {blocked}: nothing changed; run retire again when it is "
              f"idle", file=err)
        return 11
    for pane in own:
        launcher.rename_window(pane, archived_label(pane.label))
    for pane in other:
        print(f"window {pane.label!r} ({pane.window}) not renamed: another session runs in it", file=out)
    code = stop(job)
    if code:
        for pane in own:  # nothing changed: the next retire finds the window by its label again
            launcher.rename_window(pane, pane.label)
        print(f"watchdog.py: `claude stop {job}` failed (exit {code}): the background session still runs; "
              f"window labels set back", file=err)
        return 13
    waited = 0
    while alive(pid):
        waited += 1
        if waited > exit_wait:
            print(f"watchdog.py: `claude stop {job}`: pid {pid} did not exit", file=err)
            return 8
        sleep(1)
    names = ", ".join(repr(archived_label(p.label)) for p in own) or "no window renamed"
    print(f"retired {plan['name']} (background job {job} stopped, pid {pid}); {names}", file=out)
    return 0


def retire(launcher, plan, yes, verified, alive, sleep=time.sleep, verify_tries=10, exit_wait=30, out=None, err=None,
           descends=None, status=None, entry=None, stop=None, match=None, sessions=None):
    """Type only when status() is idle and the input box is empty (else exit 11, nothing typed). Rename the old session to plan["new_name"], wait for the new name, /exit it, wait for its process to end, then
    rename its window archived-<label>. plan: the JSON of `watchdog.py retire`.
    If /exit shows the background-work menu, answer "1 Exit and stop tasks" only when descends(successor pid, old pid)
    is False (stopping the old tasks cannot stop the successor); else choose nothing and stop (exit 10)."""
    out, err = out or sys.stdout, err or sys.stderr
    pid = plan["pid"]
    if plan.get("background"):
        return _retire_background(launcher, plan, yes, alive, sleep, exit_wait, out, err, status, stop, match,
                                  sessions)
    if not NEEDED_TO_RETIRE <= launcher.caps:
        print(f"retire {plan['name']} (pid {pid}): the {launcher.name} front-end cannot type; type these lines into "
              f"its pane, each with Enter:", file=out)
        for line in plan["type"]:
            print(f"  {line}", file=out)
        return 0
    pane = launcher.find_pane(pid)
    if pane is None:
        print(f"watchdog.py: no {launcher.name} pane runs pid {pid} (session {plan['session']}): nothing sent", file=err)
        return 9
    wrong = _not_target(entry, pid, plan["session"])
    if wrong:
        print(f"watchdog.py: pane {pane.block}: {wrong}: nothing typed", file=err)
        return 12
    blocked = _blocked(launcher, pane, status)
    if not yes:
        if blocked:
            print(f"note: --yes would stop now: {blocked}", file=out)
        print(f"plan (dry run; add --yes to act) for pid {pid} in window {pane.label!r} ({pane.window}), "
              f"pane {pane.block}:", file=out)
        if len(plan["type"]) > 1:
            print(f"  type `/rename {plan['new_name']}`, Enter   (then check the new name)", file=out)
        print(f"  type `/exit`, Enter   (then wait for pid {pid} to end)", file=out)
        print(f"  rename the window to {archived_label(pane.label)!r}", file=out)
        return 0
    if blocked:
        print(f"watchdog.py: pane {pane.block}: {blocked}: nothing typed; run retire again when it is free", file=err)
        return 11
    rename = f"/rename {plan['new_name']}"
    wrong = _not_target(entry, pid, plan["session"])  # read again just before the first typed line
    if wrong:
        print(f"watchdog.py: pane {pane.block}: {wrong}: nothing typed", file=err)
        return 12
    if len(plan["type"]) > 1 and not _type(launcher, pane, rename, sleep, verify_tries, err):
        return 11
    tries, extra = 0, False
    while not verified():
        tries += 1
        if tries >= verify_tries:
            print(f"watchdog.py: the name of pid {pid} did not change to {plan['new_name']!r}: /exit not sent", file=err)
            return 7
        if not extra:  # 11-23: the first Enter did not arrive
            extra = True
            if "capture" not in launcher.caps or _box_shows(launcher, pane, rename, sleep, 1):
                launcher.send_line(pane, "")
        sleep(1)
    wrong = _not_target(entry, pid, plan["session"])
    if wrong:
        print(f"watchdog.py: pane {pane.block}: {wrong}: /exit not sent", file=err)
        return 12
    if not _type(launcher, pane, "/exit", sleep, verify_tries, err):
        return 11
    waited, answered = 0, False
    while alive(pid):
        if not answered and "capture" in launcher.caps and BACKGROUND_MENU in (launcher.capture(pane) or ""):
            succ = plan.get("successor_pid")
            if not succ or descends is None or descends(succ, pid):
                why = f"the successor (pid {succ}) is a child of it" if succ and descends else "no successor pid"
                print(f"watchdog.py: pid {pid} shows \"{BACKGROUND_MENU}\" and {why}: chose nothing, window not "
                      f"renamed; answer the menu in pane {pane.block}", file=err)
                return 10
            launcher.send_line(pane, "1")
            answered = True
            print(f"pid {pid} showed \"{BACKGROUND_MENU}\": chose 1 Exit and stop tasks (the successor, pid {succ}, "
                  f"is not a child of it)", file=out)
        waited += 1
        if waited > exit_wait:
            print(f"watchdog.py: pid {pid} did not exit: window not renamed", file=err)
            return 8
        sleep(1)
    launcher.rename_window(pane, archived_label(pane.label))
    print(f"retired {plan['new_name']} (pid {pid}); window {pane.window} is now {archived_label(pane.label)!r}", file=out)
    return 0
