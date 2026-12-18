#!/usr/bin/env python3
"""Find obsolete-document candidates under docs/ and .claude/docs/ of every git repo directly under a root folder.

Read-only. Prints JSON. Signals per document (rule "Obsolete documents" in ~/Developer/_work/CLAUDE.md):
  replaced      another current document says it moved from / replaces this path, or its own
                prompt name (`<file stem>` vX.Y in the first lines) has a higher version
                elsewhere                                                                     -> strong
  self_marked   a first line that starts with "Status: done", "Superseded", "Replaced by" or
                "Moved to", or says "this plan/document/… is superseded/replaced/moved"         -> strong
  unreferenced  not changed for --old-days and no current document, root .md file (CLAUDE.md,
                README.md, PROMPT.md) or memory file names it                                  -> check
Each candidate has a `target`: <docs>/archive/<type>/archived-<name> (the archive rule).
Skipped: linked worktrees (.git is a file), `archived-*` files, <docs>/archive/, dated records (a date in the file
name, or <docs>/audit/ or <docs>/audits/), files other than .md/.html. Archived files and dated records are not
references either.

Usage:
  obsolete_docs.py [--root ~/Developer/_work] [--old-days 14] [--memory-dir DIR ...] [--docs-root DIR ...]
  --docs-root: a docs folder relative to each repo (for example `docs`); it replaces the default
  detection (`docs` and `.claude/docs`).
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys

EXTS = (".md", ".html")
HEAD_LINES = 15
DOCS_ROOTS = ("docs", os.path.join(".claude", "docs"))
DATED = re.compile(r"(?:19|20)\d\d-?[01]\d-?[0-3]\d")
# The mark must refer to the document: a line that starts with it (after markdown markers), or
# "this <plan|document|…> is superseded/replaced/moved". A superseded section or a fact in the text does not count.
SELF_MARK = re.compile(
    r"^[\s#>*_-]*(?:status:\s*done\b|superseded\b|replaced by\b|moved to\b)"
    r"|\bthis (?:document|file|plan|prompt|report|page|spec|runbook|note)\s+(?:is|was|has been)\s+"
    r"(?:superseded|replaced|moved)\b", re.I | re.M)
REPLACE_WORDS = r"(?:moved from|replaces|replaced|supersedes)"
VERSION = re.compile(r"`([A-Za-z0-9_.-]+)`\s+v(\d+)\.(\d+)")


def repos_under(root):
    out = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if os.path.isdir(os.path.join(d, ".git")):  # a linked worktree has a .git file: skip it
            out.append(name)
    return out


def is_skipped(rel, roots=DOCS_ROOTS):
    base = os.path.basename(rel)
    skip = tuple(f"{r}/{sub}/" for r in roots for sub in ("audit", "audits", "archive"))
    return (base.startswith("archived-") or not base.endswith(EXTS) or bool(DATED.search(base))
            or rel.startswith(skip))


def archive_target(rel, roots=DOCS_ROOTS):
    """<docs>/<type>/x.md -> <docs>/archive/<type>/archived-x.md; <docs>/x.md -> <docs>/archive/archived-x.md."""
    for r in sorted(roots, key=len, reverse=True):
        if rel.startswith(r + "/"):
            sub = os.path.dirname(os.path.relpath(rel, r))
            return os.path.join(r, "archive", sub, "archived-" + os.path.basename(rel)) if sub else \
                os.path.join(r, "archive", "archived-" + os.path.basename(rel))
    return os.path.join(os.path.dirname(rel), "archived-" + os.path.basename(rel))


def doc_files(repo_dir, roots=DOCS_ROOTS):
    """All files under the docs roots, as repo-relative paths (sorted)."""
    out = []
    for top in roots:
        for dirpath, dirnames, filenames in os.walk(os.path.join(repo_dir, top)):
            dirnames[:] = sorted(d for d in dirnames if d not in (".git", "node_modules"))
            for f in sorted(filenames):
                out.append(os.path.relpath(os.path.join(dirpath, f), repo_dir))
    return out


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def head_text(path, text):
    if path.endswith(".html"):
        text = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", text)
        text = re.sub(r"<[^>]+>", "\n", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines[:HEAD_LINES])


def last_change(repo_dir, rel):
    try:
        out = subprocess.run(["git", "-C", repo_dir, "log", "-1", "--format=%cI", "--", rel],
                             capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    if out:
        return dt.datetime.fromisoformat(out).astimezone(dt.timezone.utc)
    return dt.datetime.fromtimestamp(os.path.getmtime(os.path.join(repo_dir, rel)), dt.timezone.utc)


def scan(root, memory_dirs=(), old_days=14, now=None, docs_roots=None):
    roots = tuple(docs_roots) if docs_roots else DOCS_ROOTS
    now = now or dt.datetime.now(dt.timezone.utc)
    repos = repos_under(root)
    docs = []    # (repo, rel, abs) of the current documents: the scan targets
    corpus = []  # (label, text) of everything that may name or replace a document
    for r in repos:
        rd = os.path.join(root, r)
        for rel in doc_files(rd, roots):
            if is_skipped(rel, roots):
                continue
            p = os.path.join(rd, rel)
            docs.append((r, rel, p))
            corpus.append((f"{r}/{rel}", read(p)))
        for f in sorted(glob.glob(os.path.join(rd, "*.md"))):
            corpus.append((f"{r}/{os.path.basename(f)}", read(f)))
    for md in memory_dirs:
        for f in sorted(glob.glob(os.path.join(md, "*.md"))):
            corpus.append((f"memory/{os.path.basename(f)}", read(f)))

    versions = {}  # prompt name -> [(version tuple, label)]
    for label, text in corpus:
        for m in VERSION.finditer("\n".join(text.splitlines()[:10])):
            versions.setdefault(m.group(1), []).append(((int(m.group(2)), int(m.group(3))), label))

    cands = []
    for r, rel, p in docs:
        me = f"{r}/{rel}"
        text = read(p)
        base = os.path.basename(rel)
        signals, evidence = [], []
        others = [(lb, tx) for lb, tx in corpus if lb != me]

        for lb, tx in others:
            m = re.search(REPLACE_WORDS + r"[^\n]{0,80}?" + re.escape(rel), tx, re.I)
            if m:
                signals.append("replaced")
                evidence.append(f"{lb}: \"{m.group(0).strip()[:160]}\"")
                break
        for m in VERSION.finditer("\n".join(text.splitlines()[:10])):
            if m.group(1) != os.path.splitext(base)[0]:
                continue  # the version line names another document (for example `PROMPT.md` v1.16)
            v = (int(m.group(2)), int(m.group(3)))
            newer = [(ov, lb) for ov, lb in versions.get(m.group(1), []) if ov > v and lb != me]
            if newer:
                ov, lb = max(newer)
                if "replaced" not in signals:
                    signals.append("replaced")
                evidence.append(f"`{m.group(1)}` v{v[0]}.{v[1]} here; v{ov[0]}.{ov[1]} in {lb}")

        m = SELF_MARK.search(head_text(p, text))
        if m:
            signals.append("self_marked")
            evidence.append(f"first lines: \"{m.group(0)}\"")

        changed = last_change(os.path.join(root, r), rel)
        if (now - changed).days >= old_days and not signals:
            named = any(rel in tx or base in tx for _, tx in others)
            if not named:
                signals.append("unreferenced")
                evidence.append(f"no change for {(now - changed).days} days; no current document, "
                                "root .md file or memory file names it")

        if signals:
            cands.append({"repo": r, "path": rel, "target": archive_target(rel, roots), "signals": signals, "evidence": evidence,
                          "strength": "check" if signals == ["unreferenced"] else "strong",
                          "last_change": changed.isoformat(timespec="seconds")})
    return {"generated": now.isoformat(timespec="seconds"), "root": root, "old_days": old_days,
            "repos": repos, "candidates": cands}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.path.expanduser("~/Developer/_work"))
    ap.add_argument("--old-days", type=int, default=14)
    ap.add_argument("--memory-dir", action="append",
                    help="memory folder(s) with .md files (default: ~/.claude/projects/*/memory)")
    ap.add_argument("--docs-root", action="append",
                    help="docs folder relative to each repo; replaces the default detection (docs, .claude/docs)")
    a = ap.parse_args(argv)
    mem = a.memory_dir if a.memory_dir is not None else sorted(
        glob.glob(os.path.expanduser("~/.claude/projects/*/memory")))
    json.dump(scan(a.root, mem, a.old_days, docs_roots=a.docs_root), sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
