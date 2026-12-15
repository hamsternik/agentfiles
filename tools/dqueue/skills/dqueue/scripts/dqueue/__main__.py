"""The dqueue CLI. Exit codes: 0 ok, 1 not found or file error, 2 refused, 64 usage. The clock is $DQUEUE_NOW (ISO,
tests) or now in UTC."""
import argparse
import datetime
import json
import os
import sys

from . import config, fresh, table

HELP_EPILOG = """queue file: --file, else the one queue in .dqueue/ at the git root: queue.md (shared, tracked)
            or queue.local.md (this clone only, ignored); dqueue init [--local-only] writes .dqueue/.
reads: list and ref read the local file; --fresh reads the newest text (git upstream, ssh fallback).
change: add --replaces D<nn> ends an open row (status "obsolete <date>: replaced by D<new>") and opens the new one.
writes: add, decide, default and close check first that the local file is not outdated (exit 2 if it is);
        --no-fresh skips the check.
age: "<n> h" under 24 h, "<n> d" from 24 h, "?" for no date."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # a usage error is exit 64 (2 is "refused")
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(64)


def _parser():
    ap = _Parser(prog="dqueue", description="The decision queue file: init, list, ref, next-id, add, decide, "
                 "default, close.", epilog=HELP_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", help="the queue file; default: the queue in .dqueue/ at the git root")
    ap.add_argument("--fresh", action="store_true", help="list, ref: read the newest text (git upstream, ssh)")
    ap.add_argument("--no-fresh", action="store_true", help="add, decide, default, close: skip the freshness check")
    ap.add_argument("--ssh", metavar="HOST", help="the other machine: its file is read over ssh when the fetch fails")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="{init,list,ref,next-id,add,decide,default,close}",
                            parser_class=_Parser)
    p = sub.add_parser("init", help="write .dqueue/ at the git root: config, ignore rule, queue (never overwrites)")
    p.add_argument("--local-only", action="store_true",
                   help="a queue for this clone only: .dqueue/queue.local.md, ignored by .dqueue/.gitignore")
    p = sub.add_parser("list", help="open rows: D<nn> (title)  status  age")
    p.add_argument("--all", action="store_true", help="every row of the main table")
    p.add_argument("--json", action="store_true", help="the rows as JSON, with the title")
    p.add_argument("--oldest-first", action="store_true", help="the earliest row first, no date last")
    p = sub.add_parser("ref", help="paste-ready D<nn> (title) of each id")
    p.add_argument("ids", nargs="+", metavar="D<nn>")
    sub.add_parser("next-id", help="the next free D-id")
    p = sub.add_parser("add", help="add one open row (--replaces: and end an open row as obsolete); prints the new id")
    p.add_argument("--title", required=True, help="the short name of the decision, at most 8 words")
    p.add_argument("--item", required=True)
    p.add_argument("--default", required=True, help='the decision after 2 h; "none: <why>" = never a default')
    p.add_argument("--scope", default="")
    p.add_argument("--owner", default="owner")
    p.add_argument("--replaces", metavar="D<nn>",
                   help="close this open row as obsolete and open the new row in its place (one write)")
    p = sub.add_parser("decide", help="write the owner's answer into an open row")
    p.add_argument("id")
    p.add_argument("answer")
    p = sub.add_parser("default", help="take the default of an open row (2 h old, not none)")
    p.add_argument("id")
    sub.add_parser("close", help="move rows decided more than 7 days ago to the Closed table")
    return ap


def _now():
    if os.environ.get("DQUEUE_NOW"):
        t = datetime.datetime.fromisoformat(os.environ["DQUEUE_NOW"].replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)
    return datetime.datetime.now(datetime.timezone.utc)


def _err(msg, code):
    print(f"dqueue: {msg}", file=sys.stderr)
    return code


def _line(r, now):
    old = table.replaces(r)
    return f"{r['id']} ({table.row_title(r)}{f'; replaces {old}' if old else ''})  {r.get('status', '')}  {table.age_text(r, now)}"


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def _write(path, q):
    with open(path, "w", encoding="utf-8") as f:
        f.write(q.text())


def _chain(q, rid):
    """The row of rid, then each successor of an obsolete row, up to the open one (a loop ends the chain)."""
    out, seen = [q.find(rid)], {rid}
    while table.replaced_by(out[-1]) and table.replaced_by(out[-1]) not in seen:
        seen.add(table.replaced_by(out[-1]))
        try:
            out.append(q.find(table.replaced_by(out[-1])))
        except table.QueueError:
            break
    return out


def _read_cmd(a, path, now):
    if a.fresh:
        text, note = fresh.read_fresh(path, a.ssh)
        print(f"queue: {note}", file=sys.stderr)
    else:
        text = _read(path)
    q = table.Queue(text)
    if a.cmd == "next-id":
        print(table.next_id(text))
    elif a.cmd == "list":
        rows = [r for r in q.rows() if a.all or r.get("status") == "open"]
        if a.oldest_first:
            rows = table.oldest_first(rows)
        if a.json:
            print(json.dumps([dict({k: v for k, v in r.items() if not k.startswith("_")}, title=table.row_title(r),
                                   replaces=table.replaces(r), replaced_by=table.replaced_by(r))
                              for r in rows], ensure_ascii=False))
        else:
            for r in rows:
                print(_line(r, now))
    else:  # ref: every id is found before the one line is printed
        print(", ".join([" → ".join(f"{r['id'] if 'ref' not in r else r['ref']} ({table.row_title(r)})"
                                    for r in _chain(q, i)) for i in a.ids]))
    return 0


def _write_cmd(a, path, now):
    if a.cmd == "add":
        why = table.title_refusal(a.title)
        if why:
            return _err(f"--title: {why}", 64)
        if not a.replaces and table.replaces({"item": a.item}):
            return _err(f"--item ends with a replaces note ({table.replaces({'item': a.item})}): use --replaces", 64)
    if not a.no_fresh:
        why, warning = fresh.write_refusal(path, a.ssh)
        if why:
            return _err(why, 2)
        if warning:
            print(f"queue: {warning}", file=sys.stderr)
    q = table.Queue(_read(path))  # read again just before the write
    if a.cmd == "add":
        details = a.item
        if a.replaces:
            old = q.row(a.replaces)
            why = table.obsolete_refusal(old)
            if why or old.get("status") != "open":
                return _err(why or f"{a.replaces} is not open ({old.get('status')})", 2)
            details = f"{a.item} (replaces {a.replaces})"
        rid = table.next_id(q.text())
        q.add({"id": rid, "opened": now.strftime("%Y-%m-%d %H:%M UTC"), "item": table.item_with_title(a.title, details),
               "scope": a.scope, "default": a.default, "owner": a.owner, "status": "open"})
        if a.replaces:
            q.set(a.replaces, "status", f"obsolete {now:%Y-%m-%d}: replaced by {rid}")
        _write(path, q)
        print(f"added {rid}")
    elif a.cmd == "decide":
        row = q.row(a.id)
        if table.obsolete_refusal(row):
            return _err(table.obsolete_refusal(row), 2)
        if row.get("status") != "open":
            return _err(f"{a.id} is not open ({row.get('status')})", 2)
        q.set(a.id, "status", f"decided {now:%Y-%m-%d}: {a.answer}")
        _write(path, q)
        print(f"decided {a.id}")
    elif a.cmd == "default":
        row = q.row(a.id)
        why = table.default_refusal(row, now)
        if why:
            return _err(why, 2)
        status = f"default taken {now:%Y-%m-%d %H:%M} UTC: {row['default']}"
        q.set(a.id, "status", status)
        _write(path, q)
        print(f"{a.id}: {status}")
    else:  # close
        moved = q.close(now)
        if moved:
            _write(path, q)
        print("closed " + (", ".join(moved) if moved else "nothing"))
    return 0


def _init(a):
    if a.file:
        return _err("init takes no --file: the queue is .dqueue/queue.md (dqueue init) or "
                    ".dqueue/queue.local.md (dqueue init --local-only)", 64)
    try:
        lines = config.init(os.getcwd(), a.local_only)
    except (config.ConfigError, OSError) as e:
        return _err(str(e), 1)
    print("\n".join(lines))
    return 0


def main(argv=None):
    a = _parser().parse_args(argv)
    if a.cmd == "init":
        return _init(a)
    if a.file:
        path = os.path.abspath(a.file)
    else:
        try:
            path = str(config.queue_path(os.getcwd()))
        except config.ConfigError as e:
            return _err(str(e), 1)
    if not os.path.isfile(path):
        return _err(f"no queue file {path}", 1)
    now = _now()
    try:
        if a.cmd in ("list", "ref", "next-id"):
            return _read_cmd(a, path, now)
        return _write_cmd(a, path, now)
    except table.QueueError as e:
        return _err(str(e), e.code)
    except OSError as e:
        return _err(f"{path}: {e}", 1)


if __name__ == "__main__":
    sys.exit(main())
