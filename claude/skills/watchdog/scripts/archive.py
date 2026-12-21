"""The git side of `watchdog.py archive` (rules.md: archive a finished work session after a check).

git_state(cwd) reads the checkout of a session; refusals(state) says why it must not be archived; plan(state) says what
goes with it (a linked worktree and its merged branch); apply(plan) removes them with plain `git worktree remove` and
`git branch -d` (-D for a branch checked as squash merged): never --force. With a trash target (--remove-worktree) the
folder is moved to the Trash instead (users() says who still uses it; never rm). Standard library only.

The decision queue file belongs to the watchdog, not to the session: in the shared (main) checkout, changes and
unpushed commits of only that file do not refuse. A linked worktree stays strict: its removal would lose them."""
import importlib.util
import os
import subprocess
from pathlib import Path

DEFAULT = "origin/main"
KEEP = ("main", "master", "HEAD")  # a branch that stays
TREE_SCAN = 2000  # how many commits of `default` are compared with the tree of the branch tip (a squash merge)
DQUEUE_CONFIG = Path(__file__).resolve().parents[4] / "tools/dqueue/skills/dqueue/scripts/dqueue/config.py"


def queue_files(config=DQUEUE_CONFIG):
    """The queue files of a project, relative to its top folder. The dqueue tool owns the names (its config.py); no
    such file: none, so the checks are strict."""
    if not Path(config).is_file():
        return ()
    spec = importlib.util.spec_from_file_location("dqueue_config", config)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(f"{module.DIR}/{name}" for name in (module.SHARED, module.LOCAL))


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


def dirty_beyond(cwd, files):
    """True when a path other than files (relative to the top folder) has an uncommitted change."""
    code, status = _git(cwd, "status", "--porcelain=v1", "--untracked-files=all", "--", ":(top)",
                        *(f":(top,exclude,literal){f}" for f in files))
    return bool(code or status)


def unpushed_beyond(cwd, default, files):
    """True when a commit of HEAD that `default` does not have touches a path other than files. Two looks: each commit
    (-c: a merge shows only what differs from all its parents), and the sum since the merge base (a merge that drops
    or changes work of `default`)."""
    for args in (("log", "-c", "--no-renames", "--name-only", "--format=", "-z", f"{default}..HEAD"),
                 ("diff", "--no-renames", "--name-only", "-z", f"{default}...HEAD")):
        code, names = _git(cwd, *args)
        if code or {n.strip("\n") for n in names.split("\0")} - {"", *files}:
            return True
    return False


def git_state(cwd, default=DEFAULT):
    """The checkout of cwd: top folder, branch, dirty, merged (the work is on `default`; how: merged_by), linked (a worktree, not the main
    checkout), main (the main checkout), queue_only_dirty and queue_only_unpushed (only the queue file is dirty / not on
    `default`; never in a linked worktree). None when cwd is no git checkout."""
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
    tracked = [x.split(None, 1)[1] for x in status.splitlines() if not x.startswith("??")]  # _git strips the first space
    untracked = [x.split(None, 1)[1] for x in status.splitlines() if x.startswith("??")]
    has_default = _git(cwd, "rev-parse", "--verify", "-q", default)[0] == 0
    how = merged_by(cwd, default) if has_default else None
    _, head = _git(cwd, "rev-parse", "HEAD")
    listing = _git(cwd, "worktree", "list", "--porcelain")[1].split("\n\n")
    locked = any(Path(x.split("\n", 1)[0][len("worktree "):]).resolve() == Path(top).resolve() and "\nlocked" in x
                 for x in listing if x.startswith("worktree "))  # the exact path: wt is not wt2
    linked = Path(gitdir).resolve() != Path(common).resolve()
    queue = () if linked else queue_files()  # a linked worktree is removed: strict
    return {"top": str(Path(top).resolve()), "branch": branch, "head": head, "locked": locked, "dirty": bool(status), "ignored": ignored, "tracked": tracked, "untracked": untracked, "default": default,
            "has_default": has_default,
            "merged": how is not None, "merged_by": how,
            "queue_only_dirty": bool(queue and status) and not dirty_beyond(cwd, queue),
            "queue_only_unpushed": bool(queue and has_default and how is None) and not unpushed_beyond(cwd, default, queue),
            "linked": linked, "main": str(Path(common).resolve().parent)}


def refusals(state):
    """The reasons not to archive a session in this checkout (an empty list: go on)."""
    if state is None:
        return []  # no checkout: nothing to keep or remove
    out = []
    if state["dirty"] and not state["queue_only_dirty"]:
        out.append(f"{state['top']} has uncommitted changes")
    if state["linked"] and state["ignored"]:  # `git worktree remove` deletes them without a word
        shown = ", ".join(state["ignored"][:5]) + (" …" if len(state["ignored"]) > 5 else "")
        out.append(f"{state['top']} holds ignored files that removal would delete: {shown}")
    if not state["has_default"]:
        out.append(f"{state['default']} is not known in {state['top']}: cannot tell whether the work is merged")
    elif not state["merged"] and not state["queue_only_unpushed"]:
        out.append(f"branch {state['branch']} is not merged into {state['default']} ({state['top']})")
    return out


def family(pid, descendants=True):
    """pid and its ancestors (the shell of its tab), and its descendants (they end with it): who may use the folder."""
    out = subprocess.run(["ps", "-axo", "pid=,ppid="], text=True, capture_output=True).stdout
    parent = {int(a): int(b) for a, b in (x.split() for x in out.splitlines() if x.strip())}
    found, up = {pid}, parent.get(pid)
    while up and up not in found:
        found.add(up)
        up = parent.get(up)
    below, kids = {pid}, descendants  # the children of the session only, not of its ancestors
    while kids:
        kids = {p for p, q in parent.items() if q in below and p not in below}
        below |= kids
    return found | below


def users(path, allowed=()):
    """Every process that uses the folder path: its cwd or an open file below it, whatever the program is (lsof +D).
    allowed: pids that may use it. Returns [{"pid", "command"}]; None when lsof could not tell (then refuse)."""
    try:
        r = subprocess.run(["lsof", "-nP", "-F", "pc", "+D", str(path)], text=True, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found, pid = {}, None
    for line in r.stdout.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
            found.setdefault(pid, "")
        elif line.startswith("c") and pid is not None:
            found[pid] = line[1:]
    skip = {os.getpid(), *allowed}
    return [{"pid": p, "command": c} for p, c in sorted(found.items()) if p not in skip]


def trash_problem(trash_dir, worktree):
    """Why the folder cannot be moved into trash_dir (None: it can). Nothing is created: the nearest folder that
    exists must be writable, on the same volume as the worktree (one rename: no copy), and not inside the worktree."""
    folder = Path(trash_dir)
    if Path(worktree).resolve() in (folder.resolve(), *folder.resolve().parents):
        return f"the Trash folder {trash_dir} is inside the worktree {worktree}"
    near = folder
    while not near.exists() and near != near.parent:
        near = near.parent
    if not near.is_dir():
        return f"the Trash folder {trash_dir} cannot be made: {near} is not a folder"
    if not os.access(near, os.W_OK | os.X_OK):
        return f"the Trash folder {trash_dir} cannot be made: {near} is not writable"
    if os.stat(near).st_dev != os.stat(worktree).st_dev:
        return f"the Trash folder {trash_dir} is on another volume than {worktree}: the move would copy"
    return None


def remove_refusals(state, found, trash_dir=None):
    """The reasons not to move the worktree to the Trash (--remove-worktree). Untracked and ignored files do not refuse:
    they go to the Trash with the folder. found: users() of the folder."""
    if state is None or not state["linked"]:
        return ["the session does not run in a linked worktree: nothing to remove"]
    out = []
    if state["locked"]:
        out.append(f"{state['top']} is a locked worktree: unlock it first (git worktree unlock)")
    if state["tracked"]:
        shown = ", ".join(state["tracked"][:5]) + (" …" if len(state["tracked"]) > 5 else "")
        out.append(f"{state['top']} has tracked changes: {shown}")
    if not state["has_default"]:
        out.append(f"{state['default']} is not known in {state['top']}: cannot tell whether the work is merged")
    elif not state["merged"]:
        out.append(f"branch {state['branch']} is not merged into {state['default']} ({state['top']})")
    why = trash_problem(trash_dir, state["top"]) if trash_dir else None
    if why:
        out.append(why)
    if found is None:
        out.append(f"lsof could not tell who uses {state['top']}")
    for u in found or []:
        out.append(f"process {u['pid']} ({u['command']}) uses {state['top']}")
    return out


def plan(state, trash=None, allowed=()):
    """What goes with the session: its linked worktree and the merged branch of it. trash=(root, project, date): the
    worktree folder is moved to <root>/<project>-worktrees-<date>/<name> instead of `git worktree remove`."""
    linked = bool(state and state["linked"])
    if trash and linked:
        root, project, date = trash
        folder = Path(root) / f"{project}-worktrees-{date}"
        return {"remove_worktree": None, "trash_worktree": state["top"], "trash_dir": str(folder),
                "allowed_pids": sorted(allowed), "delete_branch": state["branch"] if state["branch"] not in KEEP else None,
                "head": state["head"], "squash": state["merged_by"] in ("tree", "patch"), "main": state["main"]}
    return {"remove_worktree": state["top"] if linked else None,
            "delete_branch": state["branch"] if linked and state["branch"] not in KEEP else None,
            "head": state["head"],  # the commit that was checked: apply deletes nothing else
            "squash": state["merged_by"] in ("tree", "patch"),  # git branch -d cannot see a squash merge: -D, after the check
            "main": state["main"] if linked else None}


def describe(p):
    lines = []
    if p.get("trash_worktree"):
        lines.append(f"move worktree {p['trash_worktree']} to the Trash ({_trash_target(p)}), then git worktree prune")
    if p.get("remove_worktree"):
        lines.append(f"remove worktree {p['remove_worktree']}")
    if p.get("delete_branch"):
        lines.append(f"delete branch {p['delete_branch']}")
    return lines


def _trash_target(p):
    base = Path(p["trash_dir"]) / Path(p["trash_worktree"]).name
    dest, n = base, 2
    while dest.exists():
        dest, n = base.with_name(f"{base.name}-{n}"), n + 1
    return dest


def _trash(p, err):
    """Move the folder to the Trash (never rm): the same volume only, so it is one rename. 0 or an error code."""
    found = users(p["trash_worktree"], p.get("allowed_pids", ()))
    if found is None or found:
        who = ", ".join(f"{u['pid']} ({u['command']})" for u in found or []) or "lsof could not tell"
        print(f"watchdog.py: {p['trash_worktree']} is in use: {who}: nothing moved", file=err)
        return 1
    dest = _trash_target(p)
    made = []
    for folder in reversed([d for d in dest.parents if not d.exists()]):  # only the folders that we make
        made.append(folder)
        folder.mkdir()
    try:
        os.rename(p["trash_worktree"], dest)
    except OSError as e:
        for folder in reversed(made):
            try:
                folder.rmdir()
            except OSError:
                pass
        print(f"watchdog.py: {p['trash_worktree']} was not moved to {dest}: {e}", file=err)
        return 1
    r = subprocess.run(["git", "-C", p["main"], "worktree", "prune"], text=True, capture_output=True)
    if r.returncode:
        print(f"watchdog.py: git worktree prune: {r.stderr.strip()}", file=err)
    return r.returncode


def apply(p, err=None):
    """Run the plan. Returns 0, or the code of the first git command that refused (nothing is forced). A branch that
    moved since the check (a new commit) stops the plan before anything is removed."""
    if p.get("delete_branch") and p.get("head"):
        tip = _git(p["main"], "rev-parse", f"refs/heads/{p['delete_branch']}")[1]
        if tip != p["head"]:
            print(f"watchdog.py: branch {p['delete_branch']} moved after the check ({p['head'][:8]} -> {tip[:8]}): "
                  f"nothing removed", file=err)
            return 1
    if p.get("trash_worktree"):
        code = _trash(p, err)
        if code:
            return code
    for args in ((("worktree", "remove", p["remove_worktree"]),) if p.get("remove_worktree") else ()) + \
            ((("branch", "-D" if p.get("squash") else "-d", p["delete_branch"]),) if p.get("delete_branch") else ()):
        r = subprocess.run(["git", "-C", p["main"], *args], text=True, capture_output=True)
        if r.returncode and p.get("trash_worktree") and args[0] == "branch":
            print(f"watchdog.py: branch {p['delete_branch']} kept (git {' '.join(args)}: {r.stderr.strip()}); the folder "
                  f"is in the Trash: pull main, then delete the branch", file=err)  # origin/main knows the work, the local main not yet
            return 0
        if r.returncode:
            print(f"watchdog.py: git {' '.join(args)}: {r.stderr.strip()}", file=err)
            return r.returncode
    return 0
