"""The guard of a watchdog: a PreToolUse hook, so a watchdog session does no file work inline (rules.md, rule 1).

In a session whose name is a watchdog title (context.is_watchdog_title), Edit, Write and NotebookEdit pass only on the watchdog's own files: the
project memory, the project part, hand-off files and route prompt files. Not the decision queue: a watchdog changes it
only with the `dqueue` CLI (Bash). Bash passes only as a read-only or routing command (bashguard.py). A sub-agent passes:
it does routed work. MCP file tools are not checked. Standard library only; no CLI (watchdog.py is the one entry point).
"""
import datetime
import fnmatch
import json
import os
from pathlib import Path

import bashguard
import context
import project

PATH_KEYS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
MATCHER = "|".join((*PATH_KEYS, "Bash"))
# A missing script must not block (exit 2 refuses the tool call). The uv shebang of watchdog.py picks the Python and
# finds uv with a short PATH.
HOOK_COMMAND = 'f="$HOME/.claude/skills/watchdog/scripts/watchdog.py"; [ ! -f "$f" ] || "$f" guard'
# The Stop hook of the question rows (stophook.py): a decision question of the watchdog needs a dqueue row.
STOP_COMMAND = 'f="$HOME/.claude/skills/watchdog/scripts/watchdog.py"; [ ! -f "$f" ] || "$f" dqueue record'
PROMPT_DIRS = (".claude/docs/prompts", "docs/prompts")  # where a project part lives

REFUSAL = """watchdog guard: {path} is not a file of the watchdog. A watchdog does no file work inline (rules.md, rule 1).
route it: sub-agent or `watchdog.py start --title "<title>" --model <m> --first-prompt "<task>" --frontend rex`
A watchdog writes only: the project memory, <project>-watchdog*.md, *handoff* files, *-prompt-*.md.
The decision queue: the `dqueue` CLI (skill dqueue)."""
BASH_REFUSAL = """watchdog guard: Bash refused: {why}
A watchdog runs read-only and routing commands only. Route the work to a work session (rules.md, rule 1).
route it: sub-agent or `watchdog.py start --title "<title>" --model <m> --first-prompt "<task>" --frontend rex"""


_roots = project.roots


def allowed(path, root, memory):
    """True when a resolved path is a file the watchdog may write."""
    if memory in path.parents:
        return True
    if root not in path.parents:
        return False
    name = path.name
    if "handoff" in name.lower() or fnmatch.fnmatchcase(name, "*-prompt-*.md"):
        return True
    return (path.parent.relative_to(root).as_posix() in PROMPT_DIRS
            and name.startswith(f"{project.name_of(root)}-watchdog") and name.endswith(".md"))


def refusal(data, session_name, env=os.environ):
    """The reason to refuse the tool call of the hook input `data`, or None to pass it.
    session_name(data) gives the name of the session; it runs only for a tool that writes a file."""
    if not isinstance(data, dict) or data.get("tool_name") not in (*PATH_KEYS, "Bash") or data.get("agent_id"):
        return None
    tool_input = data.get("tool_input")
    if data["tool_name"] == "Bash":
        return _bash_refusal(data, tool_input, session_name, env)
    target = tool_input.get(PATH_KEYS[data["tool_name"]]) if isinstance(tool_input, dict) else None
    if not target or not context.is_watchdog_title(session_name(data) or ""):
        return None
    cwd = data.get("cwd") or os.getcwd()
    root, main = _roots(env.get("CLAUDE_PROJECT_DIR") or cwd)
    path = Path(os.path.realpath(os.path.join(cwd, target)))  # follows links and "..": no way out of a folder
    memory = (context.projects_dir(env) / context.project_slug(main) / "memory").resolve()
    return None if allowed(path, root, memory) else REFUSAL.format(path=path)


def _bash_refusal(data, tool_input, session_name, env):
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not command.strip() or not context.is_watchdog_title(session_name(data) or ""):
        return None
    cwd = data.get("cwd") or os.getcwd()
    root, main = _roots(env.get("CLAUDE_PROJECT_DIR") or cwd)
    memory = (context.projects_dir(env) / context.project_slug(main) / "memory").resolve()

    def may_write(path):
        return allowed(Path(os.path.realpath(os.path.join(cwd, path))), root, memory)

    why = bashguard.check(command, may_write)
    return BASH_REFUSAL.format(why=why) if why else None


def _backup(settings, text, today):
    """Write text beside settings as <name>.bak-<date>, -2, -3 …: an older backup stays."""
    today = today or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
    p, n = settings.with_name(f"{settings.name}.bak-{today}"), 2
    while p.exists():
        p, n = settings.with_name(f"{settings.name}.bak-{today}-{n}"), n + 1
    p.write_text(text, encoding="utf-8")


def _is_guard(hook):
    """A guard hook of any version: its command runs watchdog.py with the argument guard."""
    c = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(c, str) and "watchdog.py" in c and c.rstrip().endswith(" guard")


def _is_old_stop(hook):
    """The Stop command of an older version: watchdog.py with the argument stop-hook (renamed to `dqueue record`)."""
    c = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(c, str) and "watchdog.py" in c and c.rstrip().endswith(" stop-hook")


def _add_stop(data):
    """Put the Stop hook in once and drop an older Stop command of ours. Returns (changed, replaced): the settings
    changed; an older command was dropped. A Stop value of another shape raises ValueError."""
    stop = data["hooks"].setdefault("Stop", [])
    if not isinstance(stop, list):
        raise ValueError("no JSON object with a hooks.Stop list")
    changed = replaced = False
    for g in list(stop):
        hooks = g.get("hooks", [])
        kept = [h for h in hooks if not _is_old_stop(h)]
        if len(kept) != len(hooks):
            changed = replaced = True
            g["hooks"] = kept
            if not kept:  # a group that held only the old command goes; an empty group of the user stays
                stop.remove(g)
    if not any(h.get("command") == STOP_COMMAND for g in stop for h in g.get("hooks", [])):
        stop.append({"matcher": "*", "hooks": [{"type": "command", "command": STOP_COMMAND, "timeout": 10}]})
        changed = True
    return changed, replaced


def install(settings, today=None):
    """Add the PreToolUse guard and the Stop hook to a settings.json once. Returns "added", "updated" (an older guard
    command replaced, never a second guard, or the Stop hook added to a file that has the guard) or "present".
    Backs up the old file. A file that is not a JSON object with the usual shape is left alone (ValueError)."""
    settings = Path(settings)
    text = settings.read_text(encoding="utf-8") if settings.exists() else ""
    data = json.loads(text) if text.strip() else {}
    hooks = data.setdefault("hooks", {}) if isinstance(data, dict) else None
    groups = hooks.setdefault("PreToolUse", []) if isinstance(hooks, dict) else None
    if not isinstance(groups, list):
        raise ValueError("no JSON object with a hooks.PreToolUse list")
    mine = [g for g in groups if any(_is_guard(h) for h in g.get("hooks", []))]
    has_guard = any(g.get("matcher") == MATCHER and any(h.get("command") == HOOK_COMMAND for h in g["hooks"])
                    for g in mine)
    stop_added, stop_replaced = _add_stop(data)
    if has_guard and not stop_added:
        return "present"
    if text:
        _backup(settings, text, today)
    for g in mine:  # an older guard: the new command and the new matcher, never a second guard
        g["matcher"] = MATCHER
        for h in g["hooks"]:
            if _is_guard(h):
                h["command"] = HOOK_COMMAND
    if not mine:
        groups.append({"matcher": MATCHER, "hooks": [{"type": "command", "command": HOOK_COMMAND, "timeout": 10}]})
    settings.parent.mkdir(parents=True, exist_ok=True)
    tmp = settings.with_name(f".{settings.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(settings)
    return "updated" if mine or stop_replaced else "added"
