#!/usr/bin/env python3
"""Find standing-rule candidates in the owner's decisions of a window.

Read-only. Inputs: the decision queues (dqueue JSON) and the owner's own chat answers.
Output: JSON with `proposals` (>= 3 identical answers in the window, 0 counter-examples
in the last 30 days) and `watch` (the rest with >= 2). It applies nothing.
Usage: decision_patterns.py [--days 7] [--ssh HOST] [--out FILE] [--root DIR ...]
"""
import argparse
import collections
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys

MIN_COUNT = 3
COUNTER_DAYS = 30
CHAT_MAX_LEN = 200

# Order matters: the first match wins.
KINDS = [
    ("worktree-cleanup", r"worktree|\.worktrees|clean[- ]?up"),
    ("close-row", r"obsolete|close (the )?(row|decision)|drop (the )?row"),
    ("rule-text", r"claude\.md|\brules?\b|standing|memory (file|rule)"),
    # A tool install only: a bare "install" is mostly an app install on a device (precision first).
    ("install-tool", r"\bbrew\b|\bcask\b|\bformula\b|\bhomebrew\b"
                     r"|\b(?:install|upgrade)\w*\s+(?:the\s+)?(?:tool|cli)\b"),
    ("push-merge", r"\bpush|\bmerge"),
    ("commit", r"\bcommit"),
    ("archive", r"archiv|\bretire"),
    ("start-session", r"start (a |the )?(new )?session|new session|\bspawn"),
]
KIND_RE = [(k, re.compile(p, re.I)) for k, p in KINDS]
DEVICE = re.compile(r"devicectl|testflight|\b(?:iphone|ipad|phone|device|simulator|watch|app|build|slave|master|mac)\b", re.I)
LAYER = {
    "archive": ("memory", "memory file archive-removes-worktree style note"),
    "worktree-cleanup": ("code/test", "the archive script plus a stub test"),
    "close-row": ("code/test", "dqueue plus a stub test"),
    "commit": ("rule text", "~/.claude/CLAUDE.md"),
    "push-merge": ("rule text", "project CLAUDE.md (push policy)"),
    "install-tool": ("rule text", "project CLAUDE.md (install source)"),
    "rule-text": ("rule text", "~/.claude/CLAUDE.md"),
    "start-session": ("rule text", "watchdog rules.md"),
    "other": ("memory", "project memory file"),
}
YES = re.compile(r"^\W*(yes|yep|yeah|ok|okay|sure|lgtm|approved?|go ahead|do it|go\b|agreed)", re.I)
NO = re.compile(r"^\W*(no\b|nope|don'?t|do not|never|refuse|reject|leave (it|as is))", re.I)
STOP = set("the a an to of for in on and or is it this that with now please again".split())


def kind_of(text):
    for k, rx in KIND_RE:
        if k == "install-tool" and DEVICE.search(text or ""):
            continue
        if rx.search(text or ""):
            return k
    return "other"


def answer_class(status):
    s = (status or "").strip()
    if s.startswith("default taken"):
        return "default"
    m = re.match(r"decided [0-9-]+:\s*(.*)", s, re.S)
    if not m:
        return None
    a = m.group(1)
    if NO.search(a):
        return "no"
    if YES.search(a):
        return "yes"
    return "other"


def norm_key(text):
    t = re.sub(r"\bD\d+\b|\bC\d+\b|\b[0-9a-f]{7,}\b|[\w./-]*/[\w./-]+", " ", text or "", flags=re.I)
    words = [w for w in re.findall(r"[a-z]+", t.lower()) if w not in STOP]
    return " ".join(words[:3])


def from_queue(rows, project):
    out = []
    for r in rows:
        ans = answer_class(r.get("status"))
        if ans is None:
            continue
        m = re.search(r"(\d{4}-\d{2}-\d{2})", r.get("status", ""))
        date = m.group(1) if m else (r.get("opened") or "")[:10]
        title = r.get("title") or ""
        kind = kind_of(title)
        out.append({"id": "%s/%s" % (project, r.get("id")), "kind": kind, "answer": ans, "date": date,
                    "source": "queue", "key": kind if kind != "other" else norm_key(title),
                    "text": "%s: %s" % (title, r.get("status", ""))[:200]})
    return out


def from_chat(recs):
    out = []
    for date, text in recs:
        t = (text or "").strip()
        if not t or len(t) > CHAT_MAX_LEN:
            continue
        ans = "no" if NO.search(t) else "yes" if YES.search(t) else None
        kind = kind_of(t)
        if ans is None or kind == "other":
            continue
        out.append({"id": "chat/%s/%d" % (date, len(out)), "kind": kind, "answer": ans, "date": date,
                    "source": "chat", "key": kind, "text": t})
    return out


def queue_health(sources, today, window_days):
    """sources: [(project, machine, rows)]. Per project: decided and default (status date in the window),
    open (any age), and the machines whose rows add something new. A row that is identical on two
    machines (a shared queue) counts once; rows of two local queues add up (their ids may repeat)."""
    win_start = (today - dt.timedelta(days=window_days)).isoformat()
    out, seen = {}, {}
    for project, machine, rows in sources:
        h = out.setdefault(project, {"decided": 0, "default": 0, "open": 0, "machines": []})
        keys = seen.setdefault(project, set())
        added = False
        for r in rows:
            key = (r.get("id"), r.get("title"), r.get("status"))
            if key in keys:
                continue
            keys.add(key)
            added = True
            st = (r.get("status") or "").strip()
            if st == "open":
                h["open"] += 1
                continue
            ans = answer_class(st)
            m = re.search(r"(\d{4}-\d{2}-\d{2})", st)
            if ans is None or not m or m.group(1) <= win_start:
                continue
            h["default" if ans == "default" else "decided"] += 1
        if added or not rows:
            h["machines"].append(machine)
    return out


def build(decisions, today, window_days, rule_lines, queue_sources=None):
    win_start = (today - dt.timedelta(days=window_days)).isoformat()
    cnt_start = (today - dt.timedelta(days=COUNTER_DAYS)).isoformat()
    groups = collections.defaultdict(list)
    for d in decisions:
        groups[d["key"]].append(d)
    proposals, watch = [], []
    for key, ds in sorted(groups.items()):
        by_ans = collections.defaultdict(list)
        for d in ds:
            if d["date"] > win_start:
                by_ans[d["answer"]].append(d)
        for ans, in_win in by_ans.items():
            if ans == "other" or len(in_win) < 2:
                continue
            counters = sorted({d["id"] for d in ds if d["date"] >= cnt_start and d["answer"] not in (ans, "default")})
            kind = in_win[0]["kind"]
            layer, where = LAYER.get(kind, LAYER["other"])
            rx = dict(KIND_RE).get(kind)
            covered = [l for l in rule_lines if rx and rx.search(l) and re.search(r"always|never|only|must|do not", l, re.I)]
            item = {
                "key": key, "kind": kind, "answer": ans, "count": len(in_win), "counter_examples": counters,
                "evidence": [{"id": d["id"], "date": d["date"], "source": d["source"], "quote": d["text"][:120]}
                             for d in sorted(in_win, key=lambda d: d["date"])],
                "layer": layer, "where": where, "covered_by": covered[:3],
                "rule": "Do not ask the owner about %s. The answer is always %s." % (key, ans),
            }
            if len(in_win) >= MIN_COUNT and not counters:
                item["confidence"] = "high" if len(in_win) >= 5 and not covered else "medium"
                proposals.append(item)
            else:
                item["confidence"] = "watch"
                watch.append(item)
    return {"window_days": window_days, "today": today.isoformat(), "proposals": proposals, "watch": watch,
            "decisions_seen": len(decisions),
            "queue_health": queue_health(queue_sources or [], today, window_days)}


def find_projects(roots):
    """Folders with a .dqueue, one or two levels under each root; worktree and .deprecated folders are skipped."""
    out = []
    for root in roots:
        root = os.path.expanduser(root)
        for pat in ("*/.dqueue", "*/*/.dqueue"):
            for q in glob.glob(os.path.join(root, pat)):
                d = os.path.dirname(q)
                rel = os.path.relpath(d, root).split(os.sep)
                if any(x.startswith(".") for x in rel):
                    continue
                out.append(d)
    return sorted(set(out))


def queue_sources(path, ssh, local="master", remote="slave"):
    """Rows of the project queue on both machines. A shared queue (queue.md) is one queue: the newest
    copy wins. Local-only queues (queue.local.md) are separate files, one per machine."""
    shared = os.path.exists(os.path.join(path, ".dqueue", "queue.md"))
    # --file only where the folder is not a git root (dqueue finds the queue there itself, also over ssh)
    fa = [] if os.path.exists(os.path.join(path, ".git")) else \
        ["--file", os.path.join(path, ".dqueue", "queue.md" if shared else "queue.local.md")]
    def run(extra):
        p = subprocess.run(["dqueue"] + fa + extra + ["list", "--all", "--json"], cwd=path, capture_output=True, text=True)
        try:
            return json.loads(p.stdout) if p.returncode == 0 else None
        except ValueError:
            return None
    name = os.path.basename(path)
    if shared:
        rows = (run(["--fresh", "--ssh", ssh]) if ssh else None) or run([]) or []
        return [(name, "shared", rows)]
    out = [(name, local, run([]) or [])]
    other = run(["--fresh", "--ssh", ssh]) if ssh else None
    if other:
        out.append((name, remote, other))
    return out


def queue_rows(path, ssh):
    for args in ([["--fresh", "--ssh", ssh]] if ssh else []) + [[]]:
        p = subprocess.run(["dqueue"] + args + ["list", "--all", "--json"],
                           cwd=path, capture_output=True, text=True)
        if p.returncode == 0:
            try:
                return json.loads(p.stdout)
            except ValueError:
                pass
    return []


def chat_records(since):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import collect
    out = []
    for f in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")):
        if os.path.getmtime(f) < dt.datetime.fromisoformat(since).timestamp():
            continue
        with open(f, errors="replace") as fh:
            for line in fh:
                if '"user"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("type") != "user" or collect.classify_user(rec) != "human":
                    continue
                ts = (rec.get("timestamp") or "")[:10]
                if ts >= since:
                    out.append((ts, collect.text_of(rec.get("message", {}).get("content"))))
    return out


def rule_lines():
    files = [os.path.expanduser("~/.claude/CLAUDE.md")]
    files += glob.glob(os.path.expanduser("~/Developer/*/*/CLAUDE.md"))
    files += glob.glob(os.path.expanduser("~/.claude/skills/watchdog/**/rules.md"), recursive=True)
    files += glob.glob(os.path.expanduser("~/.claude/projects/*/memory/*.md"))
    out = []
    for f in files:
        try:
            out += [l.strip() for l in open(f, errors="replace") if l.strip()]
        except OSError:
            pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--ssh", default="slave")
    ap.add_argument("--out")
    ap.add_argument("--root", action="append", default=["~/Developer/_hamsternik", "~/Developer/_work"])
    a = ap.parse_args()
    today = dt.date.today()
    since = (today - dt.timedelta(days=COUNTER_DAYS)).isoformat()
    ds, qs = [], []
    for p in find_projects(a.root):
        src = queue_sources(p, a.ssh)
        qs += src
        for name, _machine, rows in src:
            ds += from_queue(rows, name)
    ds += from_chat(chat_records(since))
    res = build(ds, today, a.days, rule_lines(), queue_sources=qs)
    txt = json.dumps(res, indent=1)
    if a.out:
        open(a.out, "w").write(txt)
    else:
        print(txt)


if __name__ == "__main__":
    main()
