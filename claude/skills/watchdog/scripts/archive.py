"""The git side of `watchdog.py archive` (rules.md: archive a finished work session after a check).

git_state(cwd) reads the checkout of a session; refusals(state) says why it must not be archived; plan(state) says what
goes with it (a linked worktree and its merged branch); apply(plan) removes them with plain `git worktree remove` and
`git branch -d` (-D for a branch checked as squash merged): never --force. Standard library only."""
import subprocess
from pathlib import Path

DEFAULT = "origin/main"
KEEP = ("main", "master", "HEAD")  # a branch that stays
TREE_SCAN = 2000  # how many commits of `default` are compared with the tree of the branch tip (a squash merge)


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], text=True, capture_output=True)
    return r.returncode, r.stdout.strip()


def merged_by(cwd, default):
    """How the work of HEAD reached `default`: "ancestor" (a merge or a fast-forward), "tree" (the tip tree equals the
    tree of a commit of `default`: a squash merge), "patch" (`git cherry`: every patch is there) or None."""
    if _git(cwd, "merge-base", "--is-ancestor", "HEAD", default)[0] == 0:
        return "ancestor"
    _, tree = _git(cwd, "rev-parse", "HEAD^{tree}")
    _, trees = _git(cwd, "log", f"-n{TREE_SCAN}", "--format=%T", default)
    if tree and tree in trees.split():
        return "tree"
    code, cherry = _git(cwd, "cherry", default, "HEAD")
    if code == 0 and cherry and all(x.startswith("-") for x in cherry.splitlines()):
        return "patch"
    return None


def git_state(cwd, default=DEFAULT):
    """The checkout of cwd: top folder, branch, dirty, merged (the work is on `default`; how: merged_by), linked (a worktree, not the main
    checkout), main (the main checkout). None when cwd is no git checkout."""
    if not cwd or not Path(cwd).is_dir():
        return None
    code, top = _git(cwd, "rev-parse", "--show-toplevel")
    if code:
        return None
    _, gitdir = _git(cwd, "rev-parse", "--absolute-git-dir")
    _, common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    _, branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    _, status = _git(cwd, "status", "--porcelain=v1", "--ignored")
    lines = status.splitlines()
    ignored = [x[3:] for x in lines if x.startswith("!! ")]
    status = "\n".join(x for x in lines if not x.startswith("!! "))
    has_default = _git(cwd, "rev-parse", "--verify", "-q", default)[0] == 0
    how = merged_by(cwd, default) if has_default else None
    _, head = _git(cwd, "rev-parse", "HEAD")
    return {"top": str(Path(top).resolve()), "branch": branch, "head": head, "dirty": bool(status), "ignored": ignored, "default": default,
            "has_default": has_default,
            "merged": how is not None, "merged_by": how,
            "linked": Path(gitdir).resolve() != Path(common).resolve(), "main": str(Path(common).resolve().parent)}


def refusals(state):
    """The reasons not to archive a session in this checkout (an empty list: go on)."""
    if state is None:
        return []  # no checkout: nothing to keep or remove
    out = []
    if state["dirty"]:
        out.append(f"{state['top']} has uncommitted changes")
    if state["linked"] and state["ignored"]:  # `git worktree remove` deletes them without a word
        shown = ", ".join(state["ignored"][:5]) + (" …" if len(state["ignored"]) > 5 else "")
        out.append(f"{state['top']} holds ignored files that removal would delete: {shown}")
    if not state["has_default"]:
        out.append(f"{state['default']} is not known in {state['top']}: cannot tell whether the work is merged")
    elif not state["merged"]:
        out.append(f"branch {state['branch']} is not merged into {state['default']} ({state['top']})")
    return out


def plan(state):
    """What goes with the session: its linked worktree and the merged branch of it."""
    linked = bool(state and state["linked"])
    return {"remove_worktree": state["top"] if linked else None,
            "delete_branch": state["branch"] if linked and state["branch"] not in KEEP else None,
            "head": state["head"],  # the commit that was checked: apply deletes nothing else
            "squash": state["merged_by"] in ("tree", "patch"),  # git branch -d cannot see a squash merge: -D, after the check
            "main": state["main"] if linked else None}


def describe(p):
    lines = []
    if p.get("remove_worktree"):
        lines.append(f"remove worktree {p['remove_worktree']}")
    if p.get("delete_branch"):
        lines.append(f"delete branch {p['delete_branch']}")
    return lines


def apply(p, err=None):
    """Run the plan. Returns 0, or the code of the first git command that refused (nothing is forced). A branch that
    moved since the check (a new commit) stops the plan before anything is removed."""
    if p.get("delete_branch") and p.get("head"):
        tip = _git(p["main"], "rev-parse", f"refs/heads/{p['delete_branch']}")[1]
        if tip != p["head"]:
            print(f"watchdog.py: branch {p['delete_branch']} moved after the check ({p['head'][:8]} -> {tip[:8]}): "
                  f"nothing removed", file=err)
            return 1
    for args in ((("worktree", "remove", p["remove_worktree"]),) if p.get("remove_worktree") else ()) + \
            ((("branch", "-D" if p.get("squash") else "-d", p["delete_branch"]),) if p.get("delete_branch") else ()):
        r = subprocess.run(["git", "-C", p["main"], *args], text=True, capture_output=True)
        if r.returncode:
            print(f"watchdog.py: git {' '.join(args)}: {r.stderr.strip()}", file=err)
            return r.returncode
    return 0
