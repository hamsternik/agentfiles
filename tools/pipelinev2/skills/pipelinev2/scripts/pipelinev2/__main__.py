#!/usr/bin/env python3
"""Fix pipeline: a found defect → worktree fix → independent verify of the failing scenario → merge into main.

    pipelinev2 start  <slug> --by <builder>                 # .claude/worktrees/<slug> on branch fix/<slug> from main
    pipelinev2 repro  <slug> [--file P]... -- <cmd...>      # the scenario: must FAIL on main, PASS on the branch
                                                            # (exit 2, 4, 5, 126, 127 on main = cannot start: no pass)
    pipelinev2 suite  <slug> -- <cmd...>                     # a suite that must pass on the branch (repeatable)
    pipelinev2 verify <slug> --verifier <who> --scenario <text>   # run by an independent verifier, writes the verdict
    pipelinev2 merge  <slug> [--message M] [--push]         # only with a pass verdict for the current branch and main;
                                                            # local only: --push (on the owner's word) also pushes main
    pipelinev2 pr     <slug> [--message M]                  # same checks, then push the branch + gh pr create; main untouched
    pipelinev2 status [<slug>] [--json]

`merge` is the finish of a project that does not say otherwise. A project with `pipelinev2_finish: pr` in its
`.agent/project.yaml` (pull request for every change) finishes with `pr`: `merge` then does `pr`. `pr` always pushes the
fix branch (the pull request needs it) and never pushes main, also with --push. No other command pushes.

`--file P`: a file of the branch (a new test) that the repro needs; verify copies it into the main checkout.
Commands run in clean detached checkouts (never in the shared checkout); `{root}` in a command is that checkout.
State: <git common dir>/pipelinev2/<slug>/ (state.json, verdict.json, logs); never committed.
Standard library only, Python 3.9+, no project constants.
"""
import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


class Refused(Exception):
    pass


def git(cwd, *args, check=True):
    p = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    if check and p.returncode:
        raise Refused(f"git {' '.join(args)}: {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout.strip() if check else p


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class Repo:
    def __init__(self, cwd):
        common = Path(git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        self.common = common
        self.main_checkout = None
        for block in git(cwd, "worktree", "list", "--porcelain").split("\n\n"):
            lines = dict(l.split(" ", 1) for l in block.splitlines() if " " in l)
            if lines.get("branch") == "refs/heads/main":
                self.main_checkout = Path(lines["worktree"])
        # the folder of the repo (the first worktree): the base of .claude/worktrees/ and of the git commands. A
        # checkout on main is not needed: another session may have left the shared checkout on its own branch.
        self.root = Path(git(cwd, "worktree", "list", "--porcelain").split("\n", 1)[0].split(" ", 1)[1])

    def dir(self, slug):
        return self.common / "pipelinev2" / slug

    def worktree(self, slug):
        return self.root / ".claude" / "worktrees" / slug

    def load(self, slug, name="state.json"):
        p = self.dir(slug) / name
        return json.loads(p.read_text()) if p.exists() else None

    def save(self, slug, data, name="state.json"):
        self.dir(slug).mkdir(parents=True, exist_ok=True)
        (self.dir(slug) / name).write_text(json.dumps(data, indent=2) + "\n")

    def state(self, slug):
        s = self.load(slug)
        if s is None:
            raise Refused(f"no fix '{slug}': run start first")
        return s

    def sha(self, ref):
        return git(self.root, "rev-parse", ref)


def cmd_start(repo, a):
    branch = f"fix/{a.slug}"
    wt = repo.worktree(a.slug)
    if repo.load(a.slug) or wt.exists() or git(repo.root, "branch", "--list", branch):
        raise Refused(f"'{a.slug}' exists (state, folder {wt} or branch {branch})")
    base = repo.sha("main")
    git(repo.root, "worktree", "add", "-q", str(wt), "-b", branch, base)
    repo.save(a.slug, {"slug": a.slug, "branch": branch, "worktree": str(wt), "builder": a.by, "base": base,
                       "started": now(), "repro": None, "suites": []})
    print(f"started {a.slug}: {wt} on {branch} from main {base[:7]}")


def cmd_repro(repo, a):
    s = repo.state(a.slug)
    if not a.cmd:
        raise Refused("give the repro command after --")
    s["repro"] = {"files": a.file, "cmd": a.cmd}
    repo.save(a.slug, s)
    print(f"repro of {a.slug}: {' '.join(a.cmd)} (files: {', '.join(a.file) or 'none'})")


def cmd_suite(repo, a):
    s = repo.state(a.slug)
    if not a.cmd:
        raise Refused("give the suite command after --")
    s["suites"].append(a.cmd)
    repo.save(a.slug, s)
    print(f"suite {len(s['suites'])} of {a.slug}: {' '.join(a.cmd)}")


def run_in(checkout, cmd, log):
    argv = [c.replace("{root}", str(checkout)) for c in cmd]
    env = dict(os.environ, FIXPIPE_ROOT=str(checkout), PYTHONDONTWRITEBYTECODE="1")
    with open(log, "w") as fh:
        fh.write(f"$ {' '.join(argv)}  (cwd {checkout})\n")
        fh.flush()
        p = subprocess.run(argv, cwd=str(checkout), stdout=fh, stderr=subprocess.STDOUT, env=env)
    return p.returncode


def checkout(repo, slug, name, sha):
    path = repo.dir(slug) / name
    if path.exists():
        git(repo.root, "worktree", "remove", "--force", str(path), check=False)
        shutil.rmtree(path, ignore_errors=True)
    git(repo.root, "worktree", "add", "-q", "--detach", str(path), sha)
    return path


# Exit codes of a repro that did not run (Nikita 2026-12-18): 2 usage error (argparse, unittest, shell), 4 pytest
# usage error, 5 pytest found no tests, 126 not runnable, 127 command not found. They never count as "fails on main".
CANNOT_START = (2, 4, 5, 126, 127)


def run_checks(repo, s, slug, main_sha, branch_sha):
    """The checks of a verdict: the repro must FAIL on main and PASS on the branch, every suite must pass on the
    branch. Clean detached checkouts; the repro files of the branch are copied into the main checkout."""
    d = repo.dir(slug)
    reasons = []
    main_co = checkout(repo, slug, "run-main", main_sha)
    branch_co = checkout(repo, slug, "run-branch", branch_sha)
    try:
        for f in s["repro"]["files"]:
            blob = subprocess.run(["git", "show", f"{branch_sha}:{f}"], cwd=str(repo.root),
                                  capture_output=True, check=True).stdout
            (main_co / f).parent.mkdir(parents=True, exist_ok=True)
            (main_co / f).write_bytes(blob)
        main_exit = run_in(main_co, s["repro"]["cmd"], d / "repro-main.log")
        branch_exit = run_in(branch_co, s["repro"]["cmd"], d / "repro-branch.log")
        if main_exit == 0:
            reasons.append("the repro does not fail on main: it does not show the defect")
        elif main_exit in CANNOT_START:
            reasons.append(f"the repro cannot start on main (exit {main_exit}): a usage error, no tests or a command "
                           "that does not run is not the defect; see repro-main.log")
        if branch_exit != 0:
            reasons.append(f"the repro fails on the branch (exit {branch_exit})")
        suites = []
        for i, cmd in enumerate(s["suites"], 1):
            code = run_in(branch_co, cmd, d / f"suite-{i}.log")
            suites.append({"cmd": cmd, "exit": code, "log": str(d / f"suite-{i}.log")})
            if code:
                reasons.append(f"suite {i} fails on the branch (exit {code}): {' '.join(cmd)}")
    finally:
        for co in (main_co, branch_co):
            git(repo.root, "worktree", "remove", "--force", str(co), check=False)
    return reasons, main_exit, branch_exit, suites


def cmd_verify(repo, a):
    s = repo.state(a.slug)
    if not s["repro"]:
        raise Refused(f"no repro recorded for {a.slug}: run repro first")
    if a.verifier.strip() == s["builder"].strip():
        raise Refused(f"the verifier must be independent of the builder ({s['builder']})")
    wt = Path(s["worktree"])
    if wt.exists() and git(wt, "status", "--porcelain"):
        raise Refused(f"{wt} has uncommitted changes: commit them first (the verdict covers commits only)")
    main_sha, branch_sha = repo.sha("main"), repo.sha(s["branch"])
    reasons, main_exit, branch_exit, suites = run_checks(repo, s, a.slug, main_sha, branch_sha)
    d = repo.dir(a.slug)
    v = {"slug": a.slug, "result": "fail" if reasons else "pass", "reasons": reasons, "verifier": a.verifier,
         "verifier_session": os.environ.get("CLAUDE_CODE_SESSION_ID", ""), "builder": s["builder"],
         "scenario": a.scenario, "main_sha": main_sha, "branch_sha": branch_sha, "time": now(),
         "repro": {"cmd": s["repro"]["cmd"], "files": s["repro"]["files"], "main_exit": main_exit,
                   "branch_exit": branch_exit, "logs": [str(d / "repro-main.log"), str(d / "repro-branch.log")]},
         "suites": suites}
    repo.save(a.slug, v, "verdict.json")
    print(f"verdict {a.slug}: {v['result'].upper()} · repro main exit {main_exit}, branch exit {branch_exit} · "
          f"suites {sum(1 for x in suites if x['exit'] == 0)}/{len(suites)} pass · main {main_sha[:7]} branch {branch_sha[:7]}")
    for r in reasons:
        print(f"  - {r}")
    return 0 if not reasons else 1


TRAILER = re.compile(r"^[A-Za-z][A-Za-z0-9-]*: \S")


def with_verdict(message, verdict):
    """The verdict line goes before a last paragraph of git trailers (Co-Authored-By: ...), so the trailers stay
    at the end of the commit message; with no trailers it is the last paragraph."""
    paras = message.rstrip("\n").split("\n\n")
    last = paras[-1].splitlines()
    if len(paras) > 1 and last and all(TRAILER.match(l) for l in last):
        return "\n\n".join(paras[:-1] + [verdict, paras[-1]])
    return "\n\n".join(paras + [verdict])


def check_verdict(repo, s, slug, recheck_moved_main=False):
    """The refusals that merge and pr share: a pass verdict of an independent verifier for this branch and this main."""
    v = repo.load(slug, "verdict.json")
    if not v:
        raise Refused(f"no verdict for {slug}: an independent verifier runs verify first")
    if v["result"] != "pass":
        raise Refused(f"the verdict is {v['result']}: {'; '.join(v['reasons'])}")
    if v["verifier"].strip() == s["builder"].strip():
        raise Refused("the verdict is not independent (verifier = builder)")
    if repo.sha(s["branch"]) != v["branch_sha"]:
        raise Refused(f"{s['branch']} moved after the verdict: verify again")
    if repo.sha("main") != v["main_sha"]:
        if not recheck_moved_main:                   # pr: the base must be the verified one
            raise Refused("main moved after the verdict: rebase or merge main into the branch, then verify again")
        v = recheck(repo, s, slug, v)                # merge: use cases 34-37
    return v


RECHECKS = 3


def changed_files(repo, a, b):
    """The paths that differ between 2 commits: no rename pairing (a rename lists its old and its new path),
    NUL-separated (a path with a space or a non-ASCII name stays one path)."""
    out = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", a, b], cwd=str(repo.root),
                         capture_output=True, text=True, check=True).stdout
    return [x for x in out.split("\0") if x]


def recheck(repo, s, slug, v):
    """Main moved after a pass verdict (use cases 34-37, Nikita 2026-12-15). When the new main commits touch no
    file of the branch, merge main into the branch and run the checks again (no new verifier run); else refuse.
    Main that moves again during a re-check is re-checked again, at most RECHECKS times."""
    fix_files = set(changed_files(repo, v["main_sha"], v["branch_sha"]))
    wt = Path(s["worktree"])
    for _ in range(RECHECKS):
        main_now = repo.sha("main")
        if main_now == v["main_sha"]:
            return v
        new_files = sorted(set(changed_files(repo, v["main_sha"], main_now)))
        overlap = sorted(set(new_files) & fix_files)
        if overlap:
            raise Refused(f"main moved after the verdict and changed files of the branch ({', '.join(overlap)}): "
                          "merge main into the branch, then an independent verify again")
        if not wt.exists() or git(wt, "status", "--porcelain"):
            raise Refused(f"main moved after the verdict; the re-check needs the clean worktree {wt}: verify again")
        p = git(wt, "merge", "-q", "--no-edit", main_now, check=False)
        if p.returncode:
            git(wt, "merge", "--abort", check=False)
            raise Refused(f"main moved after the verdict and does not merge into the branch: verify again")
        branch_now = repo.sha(s["branch"])
        print(f"re-check {slug}: main moved to {main_now[:7]} ({len(new_files)} files, none of the branch); "
              f"the checks run again on {branch_now[:7]}")
        reasons, main_exit, branch_exit, suites = run_checks(repo, s, slug, main_now, branch_now)
        rc = {"time": now(), "main_sha": main_now, "branch_sha": branch_now, "files": new_files,
              "main_exit": main_exit, "branch_exit": branch_exit, "suites": [x["exit"] for x in suites]}
        v = dict(v, main_sha=main_now, branch_sha=branch_now, rechecks=v.get("rechecks", []) + [rc])
        if reasons:
            v.update(result="fail", reasons=[f"re-check after main {main_now[:7]}: {r}" for r in reasons])
            repo.save(slug, v, "verdict.json")
            raise Refused("the re-check failed: " + "; ".join(v["reasons"]))
        repo.save(slug, v, "verdict.json")
    if repo.sha("main") != v["main_sha"]:
        raise Refused(f"main moved during {RECHECKS} re-checks: merge again later")
    return v


def finish_mode(repo):
    """`pipelinev2_finish: pr|merge` in .agent/project.yaml (the file of the repo folder, else the one on main).
    No file or no key: merge."""
    p = repo.root / ".agent" / "project.yaml"
    if p.exists():
        text = p.read_text()
    else:
        q = git(repo.root, "show", "main:.agent/project.yaml", check=False)
        text = q.stdout if q.returncode == 0 else ""
    m = re.search(r"^pipelinev2_finish:\s*[\"']?([A-Za-z-]+)[\"']?\s*(#.*)?$", text, re.M)
    mode = m.group(1).lower() if m else "merge"
    if mode not in ("merge", "pr"):
        raise Refused(f"pipelinev2_finish: '{mode}' in .agent/project.yaml: use merge or pr")
    return mode


def cmd_pr(repo, a):
    s = repo.state(a.slug)
    v = check_verdict(repo, s, a.slug)
    up = git(repo.root, "rev-parse", "--abbrev-ref", "main@{upstream}", check=False)
    remote = up.stdout.strip().split("/", 1)[0] if up.returncode == 0 and up.stdout.strip() else "origin"
    p = git(repo.root, "push", "-q", "-u", remote, s["branch"], check=False)
    if p.returncode:
        print(f"pipelinev2: PUSH FAILED: {p.stderr.strip()}", file=sys.stderr)
        return 1
    verdict = (f"pipelinev2 verdict: pass by {v['verifier']} at {v['time']}; repro main exit {v['repro']['main_exit']},"
               f" branch exit 0; suites {len(v['suites'])}/{len(v['suites'])} pass.")
    body = f"{a.message or v['scenario']}\n\n{verdict}\n"
    title = a.message.splitlines()[0] if a.message else f"{a.slug}: {v['scenario']}"[:120]
    try:
        g = subprocess.run(["gh", "pr", "create", "--base", "main", "--head", s["branch"], "--title", title,
                            "--body", body], cwd=str(repo.root), capture_output=True, text=True)
    except FileNotFoundError:
        print("pipelinev2: gh is not installed (branch pushed, worktree kept): install gh, then run pr again",
              file=sys.stderr)
        return 1
    if g.returncode:
        print(f"pipelinev2: gh pr create failed (branch pushed, worktree kept): "
              f"{g.stderr.strip() or g.stdout.strip()}", file=sys.stderr)
        return 1
    url = g.stdout.strip().splitlines()[-1] if g.stdout.strip() else ""
    wt = Path(s["worktree"])
    removed = "kept"
    if wt.exists() and git(repo.root, "worktree", "remove", str(wt), check=False).returncode == 0:
        removed = "removed"                          # the branch stays: the PR needs it
    s.update({"pr": url, "pr_at": now()})
    repo.save(a.slug, s)
    print(f"pr {a.slug}: {url} · branch {s['branch']} pushed to {remote} · main untouched · worktree {removed}")
    return 0


def cmd_merge(repo, a):
    s = repo.state(a.slug)
    if finish_mode(repo) == "pr":
        return cmd_pr(repo, a)
    v = check_verdict(repo, s, a.slug, recheck_moved_main=True)
    temp = None
    mc = repo.main_checkout
    if mc is None:                                   # no checkout on main: merge in a temporary one, then remove it
        temp = repo.dir(a.slug) / "merge-main"
        if temp.exists():
            git(repo.root, "worktree", "remove", "--force", str(temp), check=False)
            shutil.rmtree(temp, ignore_errors=True)
        git(repo.root, "worktree", "add", "-q", str(temp), "main")
        mc = temp
    try:
        return merge_in(repo, a, s, v, mc)
    finally:
        if temp is not None:
            git(repo.root, "worktree", "remove", "--force", str(temp), check=False)


def merge_in(repo, a, s, v, mc):
    upstream = git(mc, "rev-parse", "--abbrev-ref", "main@{upstream}", check=False)
    upstream = upstream.stdout.strip() if upstream.returncode == 0 else ""
    if a.push and not upstream:
        raise Refused("--push: main has no upstream; set one, or merge without --push")
    if upstream:
        remote = upstream.split("/", 1)[0]
        git(mc, "fetch", "-q", remote)
        if git(mc, "merge-base", "--is-ancestor", upstream, "main", check=False).returncode:
            raise Refused(f"{upstream} has commits that main has not: pull main, then verify again")
    verdict = (f"pipelinev2 verdict: pass by {v['verifier']} at {v['time']}; repro main exit {v['repro']['main_exit']},"
               f" branch exit 0; suites {len(v['suites'])}/{len(v['suites'])} pass.")
    msg = with_verdict(a.message or f"Merge {s['branch']}: {v['scenario']}", verdict)
    if repo.sha("main") != v["main_sha"] or repo.sha(s["branch"]) != v["branch_sha"]:
        raise Refused("main or the branch moved during the merge step: merge again")
    p = git(mc, "merge", "--no-ff", "-q", s["branch"], "-m", msg, check=False)
    if p.returncode:
        git(mc, "merge", "--abort", check=False)
        raise Refused(f"the merge stopped (local changes or a conflict in {mc}): {p.stderr.strip() or p.stdout.strip()}")
    merged = repo.sha("main")
    pushed = "not pushed (main has no upstream)"
    if upstream and not a.push:                      # D18 A: a push needs the owner's word
        ahead = git(mc, "rev-list", "--count", f"{upstream}..main")
        pushed = (f"NOT pushed, {ahead} commit(s) ahead of {upstream}; on the owner's word: "
                  f"git -C {shlex.quote(str(repo.root))} push {remote} main")
    failed = False
    if a.push:
        p = git(mc, "push", "-q", remote, "main", check=False)
        failed = p.returncode != 0
        pushed = f"PUSH FAILED: {p.stderr.strip()}" if failed else "pushed"
    wt = Path(s["worktree"])
    removed = "kept"
    if wt.exists() and git(mc, "worktree", "remove", str(wt), check=False).returncode == 0:
        git(mc, "branch", "-d", "-q", s["branch"], check=False)
        removed = "removed"
    s.update({"merged": merged, "merged_at": now(), "push": pushed})
    repo.save(a.slug, s)
    print(f"merged {a.slug}: main {merged[:7]} · worktree {removed} · {pushed}")
    return 1 if failed else 0


def cmd_status(repo, a):
    slugs = [a.slug] if a.slug else sorted(p.name for p in (repo.common / "pipelinev2").glob("*") if p.is_dir())
    out = {x: {"state": repo.load(x), "verdict": repo.load(x, "verdict.json")} for x in slugs}
    if a.json:
        print(json.dumps(out[a.slug] if a.slug else out, indent=2))
        return 0
    for x, d in out.items():
        st, v = d["state"] or {}, d["verdict"]
        phase = "merged" if st.get("merged") else (f"verdict {v['result']}" if v else
                                                  ("repro set" if st.get("repro") else "building"))
        print(f"{x}: {phase} · {st.get('branch', '?')} · builder {st.get('builder', '?')}"
              + (f" · verifier {v['verifier']}" if v else ""))
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("start"); p.add_argument("slug"); p.add_argument("--by", required=True)
    p = sub.add_parser("repro"); p.add_argument("slug"); p.add_argument("--file", action="append", default=[])
    p = sub.add_parser("suite"); p.add_argument("slug")
    p = sub.add_parser("verify"); p.add_argument("slug"); p.add_argument("--verifier", required=True)
    p.add_argument("--scenario", required=True)
    p = sub.add_parser("merge"); p.add_argument("slug"); p.add_argument("--message")
    p.add_argument("--push", action="store_true", help="also push main (only on the owner's word)")
    p = sub.add_parser("pr"); p.add_argument("slug"); p.add_argument("--message")
    p = sub.add_parser("status"); p.add_argument("slug", nargs="?"); p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    a.cmd = cmd
    try:
        repo = Repo(Path.cwd())
        return {"start": cmd_start, "repro": cmd_repro, "suite": cmd_suite, "verify": cmd_verify,
                "merge": cmd_merge, "pr": cmd_pr, "status": cmd_status}[a.command](repo, a) or 0
    except Refused as e:
        print(f"pipelinev2: refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
