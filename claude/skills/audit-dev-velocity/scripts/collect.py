#!/usr/bin/env python3
"""Collect velocity metrics from Claude Code transcripts in a time window.

Reads ~/.claude/projects/*/*.jsonl (main sessions) and */subagents/*.jsonl,
keeps only the records with a timestamp inside the window, and writes one JSON
file with per-session and per-project metrics plus a list of bottleneck events.

Usage:
  collect.py [--hours 24 | --days 7] [--until ISO] [--out FILE] [--root DIR]
"""
import argparse
import collections
import datetime as dt
import glob
import json
import os
import re
import statistics
import subprocess
import sys

ACTIVE_GAP_S = 300          # a gap up to 5 min counts as active work
IDLE_GAP_S = 1800           # a gap of 30 min or more inside a session is idle
LONG_TOOL_S = 120           # a tool call of 2 min or more is long
REREAD_MIN = 4              # 4 or more reads of one file = re-read hot spot
EDIT_CHURN_MIN = 6          # 6 or more edits of one file = churn hot spot

LIMIT_PAT = re.compile(r"session limit|weekly limit|reached your .* limit|usage limit", re.I)
TOO_LONG_PAT = re.compile(r"prompt is too long", re.I)
INTERRUPT_PAT = re.compile(r"\[Request interrupted")
SLEEP_PAT = re.compile(r"(^|[;&|\s])sleep\s+\d+|time\.sleep\(")


def parse_ts(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def project_name(dirname):
    # "-Users-<user>-Developer--work-example-app" -> "example-app"; the group is "work" or the user name
    name = dirname.rsplit("--", 1)[-1]
    parts = name.split("-", 1)
    return parts[1] if len(parts) == 2 and parts[0] in ("work", os.path.basename(os.path.expanduser("~"))) else name


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    out.append(b.get("text", ""))
                elif b.get("type") == "tool_result":
                    c = b.get("content")
                    out.append(c if isinstance(c, str) else json.dumps(c)[:2000])
        return "\n".join(out)
    return ""


def classify_user(rec):
    """human | notification | peer | tool_result | meta"""
    if rec.get("isMeta"):
        return "meta"
    content = rec.get("message", {}).get("content")
    if isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    ):
        return "tool_result"
    kind = (rec.get("origin") or {}).get("kind")
    if kind == "human" or rec.get("promptSource") == "typed":
        return "human"
    if kind == "task-notification":
        return "notification"
    if kind == "peer":
        return "peer"
    if kind is None and rec.get("promptSource") in (None, "sdk"):
        return "human" if rec.get("promptSource") is None else "sdk"
    return kind or "other"


def new_session(path, project, is_sub):
    return {
        "file": path, "project": project, "subagent": is_sub,
        "session_id": None, "title": None, "first": None, "last": None,
        "records": 0, "active_s": 0.0, "idle_gaps": [],
        "human_msgs": 0, "notifications": 0, "peer_msgs": 0,
        "human_wait_s": [], "turn_s": [],
        "ask_user": [], "tools": collections.Counter(),
        "tool_errors": collections.Counter(), "error_samples": [],
        "denials": collections.Counter(), "denial_samples": [],
        "api_conn_errors": 0, "limit_hits": [], "prompt_too_long": 0,
        "compactions": 0, "interrupts": 0,
        "long_tools": [], "sleep_cmds": 0, "monitors": 0, "wakeups": 0,
        "reads": collections.Counter(), "edits": collections.Counter(),
        "tokens_in": 0, "tokens_out": 0, "max_context": 0, "models": collections.Counter(),
        "cwd": None, "tokens_by_trigger": collections.Counter(), "limit_intervals": [],
    }


def scan_file(path, project, is_sub, t0, t1):
    s = new_session(path, project, is_sub)
    pending = {}            # tool_use_id -> (name, ts, input)
    prev_ts = None
    last_assistant_ts = None
    turn_start = None
    limit_open = None
    trigger = "start"       # what started the current turn: human | notification | peer | start
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None
    with fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = rec.get("type")
            if typ == "custom-title":
                s["title"] = rec.get("customTitle")
                continue
            if typ == "agent-name" and not s["title"]:
                s["title"] = rec.get("agentName")
            ts = parse_ts(rec.get("timestamp"))
            if ts is None or ts < t0 or ts > t1:
                continue
            s["records"] += 1
            s["session_id"] = s["session_id"] or rec.get("sessionId")
            s["cwd"] = s["cwd"] or rec.get("cwd")
            s["first"] = s["first"] or ts
            s["last"] = ts
            if prev_ts is not None:
                gap = (ts - prev_ts).total_seconds()
                if gap <= ACTIVE_GAP_S:
                    s["active_s"] += gap
                elif gap >= IDLE_GAP_S:
                    s["idle_gaps"].append((prev_ts.isoformat(), round(gap)))
            prev_ts = ts

            if typ == "system":
                st = rec.get("subtype")
                if st == "api_error":
                    s["api_conn_errors"] += 1
                elif st == "compact_boundary":
                    s["compactions"] += 1
                continue

            if typ == "assistant":
                msg = rec.get("message", {})
                if rec.get("isApiErrorMessage"):
                    txt = text_of(msg.get("content"))
                    if LIMIT_PAT.search(txt):
                        s["limit_hits"].append({"ts": ts.isoformat(), "text": txt[:120], "lost_s": None})
                        limit_open = (ts, len(s["limit_hits"]) - 1)
                    elif TOO_LONG_PAT.search(txt):
                        s["prompt_too_long"] += 1
                    continue
                if limit_open:
                    s["limit_hits"][limit_open[1]]["lost_s"] = round((ts - limit_open[0]).total_seconds())
                    s["limit_intervals"].append((limit_open[0], ts))
                    limit_open = None
                last_assistant_ts = ts
                s["models"][msg.get("model", "?")] += 1
                u = msg.get("usage") or {}
                ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) \
                    + (u.get("cache_creation_input_tokens") or 0)
                s["tokens_in"] += ctx
                s["tokens_out"] += u.get("output_tokens") or 0
                s["max_context"] = max(s["max_context"], ctx)
                s["tokens_by_trigger"][trigger] += ctx
                for b in msg.get("content") or []:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    name, inp = b.get("name", "?"), b.get("input") or {}
                    s["tools"][name] += 1
                    pending[b.get("id")] = (name, ts, inp)
                    if name == "Bash" and SLEEP_PAT.search(inp.get("command", "")):
                        s["sleep_cmds"] += 1
                    elif name == "Monitor":
                        s["monitors"] += 1
                    elif name == "ScheduleWakeup":
                        s["wakeups"] += 1
                    elif name == "Read" and inp.get("file_path"):
                        s["reads"][inp["file_path"]] += 1
                    elif name in ("Edit", "Write", "NotebookEdit") and inp.get("file_path"):
                        s["edits"][inp["file_path"]] += 1
                continue

            if typ != "user":
                continue
            kind = classify_user(rec)
            content = rec.get("message", {}).get("content")
            if kind == "tool_result":
                for b in content:
                    if not isinstance(b, dict) or b.get("type") != "tool_result":
                        continue
                    name, uts, inp = pending.pop(b.get("tool_use_id"), ("?", None, {}))
                    if uts is not None:
                        dur = (ts - uts).total_seconds()
                        if name == "AskUserQuestion":
                            s["ask_user"].append(round(dur))
                        elif dur >= LONG_TOOL_S:
                            hint = inp.get("command") or inp.get("description") or inp.get("prompt") or ""
                            s["long_tools"].append({"tool": name, "s": round(dur), "hint": str(hint)[:100]})
                    if b.get("is_error"):
                        s["tool_errors"][name] += 1
                        if len(s["error_samples"]) < 12:
                            s["error_samples"].append({"tool": name, "ts": ts.isoformat(),
                                                       "text": text_of([b])[:160].replace("\n", " ")})
                if rec.get("toolDenialKind"):
                    s["denials"][rec["toolDenialKind"]] += 1
                    if len(s["denial_samples"]) < 8:
                        s["denial_samples"].append({"kind": rec["toolDenialKind"],
                                                    "text": str(rec.get("toolUseResult"))[:160]})
                continue
            txt = text_of(content)
            if INTERRUPT_PAT.search(txt):
                s["interrupts"] += 1
                continue
            if kind in ("human", "notification", "peer"):
                trigger = kind
            if kind == "human":
                s["human_msgs"] += 1
                if last_assistant_ts is not None:
                    s["human_wait_s"].append(round((ts - last_assistant_ts).total_seconds()))
                if turn_start is not None and last_assistant_ts is not None and last_assistant_ts > turn_start:
                    s["turn_s"].append(round((last_assistant_ts - turn_start).total_seconds()))
                turn_start = ts
            elif kind == "notification":
                s["notifications"] += 1
            elif kind == "peer":
                s["peer_msgs"] += 1
    if turn_start is not None and last_assistant_ts is not None and last_assistant_ts > turn_start:
        s["turn_s"].append(round((last_assistant_ts - turn_start).total_seconds()))
    if s["records"] == 0:
        return None
    return s


def git_summary(cwd, t0, t1):
    if not cwd or not os.path.isdir(cwd):
        return None
    def run(*args):
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    if run("rev-parse", "--is-inside-work-tree") is None:
        return None
    log = run("log", f"--since={t0.isoformat()}", f"--until={t1.isoformat()}", "--format=%h %aI %s") or ""
    status = run("status", "--porcelain") or ""
    lines = [l for l in status.splitlines() if l.strip()]
    return {
        "commits": [l for l in log.splitlines() if l.strip()],
        "uncommitted_modified": sum(1 for l in lines if not l.startswith("??")),
        "untracked": sum(1 for l in lines if l.startswith("??")),
    }


def union_seconds(intervals):
    """Wall-clock seconds covered by at least one interval (overlaps count once)."""
    total, end = 0.0, None
    for a, b in sorted(intervals):
        if end is None or a > end:
            total += (b - a).total_seconds()
            end = b
        elif b > end:
            total += (b - end).total_seconds()
            end = b
    return round(total)


def pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def finalize(s):
    out = dict(s)
    for k in ("first", "last"):
        out[k] = s[k].isoformat() if s[k] else None
    out["wall_s"] = round((s["last"] - s["first"]).total_seconds()) if s["first"] else 0
    out["active_s"] = round(s["active_s"])
    hw = s["human_wait_s"]
    out["human_wait"] = {"n": len(hw), "median_s": statistics.median(hw) if hw else None,
                         "p90_s": pct(hw, 0.9), "over_30min": sum(1 for x in hw if x >= 1800)}
    out["turn"] = {"n": len(s["turn_s"]), "median_s": statistics.median(s["turn_s"]) if s["turn_s"] else None,
                   "max_s": max(s["turn_s"]) if s["turn_s"] else None}
    out["ask_user"] = {"n": len(s["ask_user"]), "total_wait_s": sum(s["ask_user"]),
                       "max_wait_s": max(s["ask_user"]) if s["ask_user"] else None}
    out["rereads"] = {p: n for p, n in s["reads"].items() if n >= REREAD_MIN}
    out["edit_churn"] = {p: n for p, n in s["edits"].items() if n >= EDIT_CHURN_MIN}
    out["long_tools"] = sorted(s["long_tools"], key=lambda x: -x["s"])[:10]
    out["idle_gaps"] = sorted(s["idle_gaps"], key=lambda x: -x[1])[:10]
    for k in ("tools", "tool_errors", "denials", "models", "tokens_by_trigger"):
        out[k] = dict(s[k].most_common())
    for k in ("reads", "edits", "human_wait_s", "turn_s", "limit_intervals"):
        out.pop(k)
    return out


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--hours", type=float)
    g.add_argument("--days", type=float)
    ap.add_argument("--until", help="ISO end of the window (default: now)")
    ap.add_argument("--root", default=os.path.expanduser("~/.claude/projects"))
    ap.add_argument("--out", default="-")
    a = ap.parse_args()
    t1 = parse_ts(a.until) if a.until else dt.datetime.now(dt.timezone.utc)
    span = dt.timedelta(days=a.days) if a.days else dt.timedelta(hours=a.hours or 24)
    t0 = t1 - span

    sessions, intervals = [], []
    paths = [(p, False) for p in glob.glob(os.path.join(a.root, "*", "*.jsonl"))]
    paths += [(p, True) for p in glob.glob(os.path.join(a.root, "*", "*", "subagents", "*.jsonl"))]
    for p, is_sub in paths:
        try:
            if os.path.getmtime(p) < t0.timestamp():
                continue
        except OSError:
            continue
        rel = os.path.relpath(p, a.root)
        s = scan_file(p, project_name(rel.split(os.sep)[0]), is_sub, t0, t1)
        if s:
            intervals.extend(s["limit_intervals"])
            sessions.append(finalize(s))

    projects = collections.defaultdict(lambda: collections.Counter())
    cwds = {}
    for s in sessions:
        c = projects[s["project"]]
        c["sessions"] += 0 if s["subagent"] else 1
        c["subagents"] += 1 if s["subagent"] else 0
        for k in ("active_s", "human_msgs", "notifications", "peer_msgs", "api_conn_errors",
                  "prompt_too_long", "compactions", "interrupts", "sleep_cmds", "monitors",
                  "tokens_in", "tokens_out"):
            c[k] += s[k]
        c["limit_hits"] += len(s["limit_hits"])
        c["limit_lost_s"] += sum(h["lost_s"] or 0 for h in s["limit_hits"])
        for trig, n in s["tokens_by_trigger"].items():
            c["tokens_in_" + trig] += n
        c["tool_calls"] += sum(s["tools"].values())
        c["tool_errors"] += sum(s["tool_errors"].values())
        c["denials"] += sum(s["denials"].values())
        c["ask_user"] += s["ask_user"]["n"]
        c["ask_user_wait_s"] += s["ask_user"]["total_wait_s"]
        if s["cwd"] and not s["subagent"]:
            cwds.setdefault(s["project"], s["cwd"])

    result = {
        "window": {"from": t0.isoformat(), "to": t1.isoformat(), "hours": span.total_seconds() / 3600},
        "projects": {p: dict(c) for p, c in projects.items()},
        "limit_blocked_wall_s": union_seconds(intervals),
        "git": {p: git_summary(cwds.get(p), t0, t1) for p in projects},
        "sessions": sorted(sessions, key=lambda s: -s["active_s"]),
    }
    data = json.dumps(result, indent=1, default=str)
    if a.out == "-":
        sys.stdout.write(data + "\n")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            f.write(data)
        print(a.out)


if __name__ == "__main__":
    main()
