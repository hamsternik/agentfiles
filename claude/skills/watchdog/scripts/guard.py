"""The guard of a watchdog: a PreToolUse hook, so a watchdog session does no file work inline (rules.md, rule 1).

In a session whose name is a watchdog title (context.is_watchdog_title), Edit, Write and NotebookEdit pass only on the watchdog's own files: the
project memory, the project part, hand-off files and route prompt files. Not the decision queue: a watchdog changes it
only with the `dqueue` CLI (Bash). A sub-agent passes: it
does routed work. Bash and MCP file tools are not checked. Standard library only; no CLI (watchdog.py is the one entry
point).
"""
import datetime
import fnmatch
import json
import os
from pathlib import Path

import context
import project

PATH_KEYS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
MATCHER = "|".join(PATH_KEYS)
# A missing script must not block (exit 2 refuses the tool call). The uv shebang of watchdog.py picks the Python and
# finds uv with a short PATH.
HOOK_COMMAND = 'f="$HOME/.claude/skills/watchdog/scripts/watchdog.py"; [ ! -f "$f" ] || "$f" guard'
# The Stop hook of the question rows (stophook.py): a decision question of the watchdog needs a dqueue row.
STOP_COMMAND = 'f="$HOME/.claude/skills/watchdog/scripts/watchdog.py"; [ ! -f "$f" ] || "$f" decision-capture'
PROMPT_DIRS = (".claude/docs/prompts", "docs/prompts")  # where a project part lives

REFUSAL = """watchdog guard: {path} is not a file of the watchdog. A watchdog does no file work inline (rules.md, rule 1).
route it: sub-agent or `watchdog.py start --title "<title>" --model <m> --first-prompt "<task>" --frontend rex`
A watchdog writes only: the project memory, <project>-watchdog*.md, *handoff* files, *-prompt-*.md.
The decision queue: the `dqueue` CLI (skill dqueue)."""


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
    if not isinstance(data, dict) or data.get("tool_name") not in PATH_KEYS or data.get("agent_id"):
        return None
    tool_input = data.get("tool_input")
    target = tool_input.get(PATH_KEYS[data["tool_name"]]) if isinstance(tool_input, dict) else None
    if not target or not context.is_watchdog_title(session_name(data) or ""):
        return None
    cwd = data.get("cwd") or os.getcwd()
    root, main = _roots(env.get("CLAUDE_PROJECT_DIR") or cwd)
    path = Path(os.path.realpath(os.path.join(cwd, target)))  # follows links and "..": no way out of a folder
    memory = (context.projects_dir(env) / context.project_slug(main) / "memory").resolve()
    return None if allowed(path, root, memory) else REFUSAL.format(path=path)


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


def _add_stop(data):
    """Add the Stop hook once. True when the settings changed. A Stop value of another shape raises ValueError."""
    stop = data["hooks"].setdefault("Stop", [])
    if not isinstance(stop, list):
        raise ValueError("no JSON object with a hooks.Stop list")
    if any(h.get("command") == STOP_COMMAND for g in stop for h in g.get("hooks", [])):
        return False
    stop.append({"matcher": "*", "hooks": [{"type": "command", "command": STOP_COMMAND, "timeout": 10}]})
    return True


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
    has_guard = any(h.get("command") == HOOK_COMMAND for g in groups for h in g.get("hooks", []))
    old = [] if has_guard else [h for g in groups for h in g.get("hooks", []) if _is_guard(h)]
    stop_added = _add_stop(data)
    if has_guard and not stop_added:
        return "present"
    if text:
        _backup(settings, text, today)
    for h in old:
        h["command"] = HOOK_COMMAND
    if not has_guard and not old:
        groups.append({"matcher": MATCHER, "hooks": [{"type": "command", "command": HOOK_COMMAND, "timeout": 10}]})
    settings.parent.mkdir(parents=True, exist_ok=True)
    tmp = settings.with_name(f".{settings.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(settings)
    return "updated" if old or (has_guard and stop_added) else "added"
