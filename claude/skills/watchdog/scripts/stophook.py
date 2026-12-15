"""The Stop hook of a watchdog: each decision question to the owner becomes a dqueue row (rules.md, rule 3).

In a session whose name is a watchdog title, a turn that ends with a decision question and holds no `dqueue add`,
`dqueue decide` or `dqueue default` call and no SendMessage (the hand-off to the queue writer) is blocked once.
The same holds for a work session that `start` registered on the board (board.py): its turn must hold a `dqueue add`
call (with --owner <its id>) or `watchdog.py note --state needs-you` (the queue can be on the other machine); a
SendMessage does not count there. A session that is on no board passes.
The detector is simple on purpose: a false negative is better than a block on every turn. Standard library only."""
import json
import re
from pathlib import Path

import context

# the last paragraph starts with one of these forms and ends with "?"
FORM = re.compile(r"(do you (want|approve|accept|agree|confirm|prefer)|should (i|we|the|this|that|it)|shall i|would you like|may i|can i|which)\b",
                  re.IGNORECASE)
DQUEUE_CALL = re.compile(r"(^|[\s/;&|(])dqueue\s+(add|decide|default)\b")
NOTE_CALL = re.compile(r"watchdog\.py\s+note\b[^\n;&|]*--state[ =]needs-you\b")
DID = re.compile(r"\bD\d{2,}\b")  # an existing D-id: the question has its row
REASON = ("Your last message asks the owner a decision question, and this turn made no dqueue call. Record the question "
          "with `dqueue add` now (rules.md rule 3), then stop. If this machine has no queue, send the row to the queue "
          "writer with SendMessage.")
WORK_REASON = ("Your last message asks the owner a decision question, and this turn recorded nothing. Record it now, "
               "then stop: `dqueue add --title \"<at most 8 words>\" --item \"<question>\" --default \"<default>\" "
               "--owner <your session id>` (rule 3), or, when the queue is on the other machine, `watchdog.py note "
               "--session <your session id> --state needs-you --question \"<question>\"`.")


def is_question(message):
    """True when the last paragraph of the message asks a decision question that has no D-id yet."""
    if not isinstance(message, str) or DID.search(message):
        return False
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", message) if p.strip()]
    if not paragraphs:
        return False
    last = re.sub(r"^[\s>*_#-]+", "", paragraphs[-1])
    if not last.rstrip("*_ )\"'`").endswith("?") or "deeper explanation" in last.lower():
        return False
    return bool(FORM.match(last))


def _entries(transcript):
    for line in Path(transcript).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and not e.get("isSidechain"):
            yield e


def _blocks(e):
    content = (e.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _is_owner_message(e):
    return e.get("type") == "user" and any(b.get("type") != "tool_result" for b in _blocks(e))


def last_turn(transcript):
    """(the last assistant text, the tool_use blocks) of the turn after the last owner message."""
    turn = []
    for e in _entries(transcript):
        if _is_owner_message(e):
            turn = []
        else:
            turn.append(e)
    text, tools = "", []
    for e in turn:
        if e.get("type") != "assistant":
            continue
        blocks = _blocks(e)
        tools += [b for b in blocks if b.get("type") == "tool_use"]
        parts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
        if parts:
            text = "\n".join(parts)
    return text, tools


def recorded(tools, work=False):
    """True when the turn wrote the row (a dqueue call) or handed it to the queue writer (SendMessage). A work
    session may instead run `watchdog.py note --state needs-you`; for it a SendMessage does not count."""
    for t in tools:
        if t.get("name") == "SendMessage" and not work:
            return True
        command = (t.get("input") or {}).get("command")
        if t.get("name") == "Bash" and isinstance(command, str) and (
                DQUEUE_CALL.search(command) or (work and NOTE_CALL.search(command))):
            return True
    return False


def block(data, session_name, on_board=None):
    """The JSON text that blocks the stop of the hook input `data`, or "" to let it pass. on_board(data) is True for a
    work session that is on the board of the project."""
    if not isinstance(data, dict) or data.get("stop_hook_active") or data.get("agent_id"):
        return ""
    transcript = data.get("transcript_path")
    if not transcript or not Path(transcript).is_file():
        return ""
    watchdog = context.is_watchdog_title(session_name(data) or "")
    work = not watchdog and bool(on_board and on_board(data))
    if not (watchdog or work):
        return ""
    message, tools = last_turn(transcript)
    if not is_question(message) or recorded(tools, work):
        return ""
    return json.dumps({"decision": "block", "reason": WORK_REASON if work else REASON})
