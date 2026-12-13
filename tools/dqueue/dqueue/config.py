"""The project config .dqueue.toml: the git root, the queue path, and `dqueue init`.

Queue discovery: --file (the CLI) > `file` in .dqueue.toml at the git root of the cwd > ConfigError. No silent default:
a missing or bad config is an error that names the fix."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11: run dqueue through uv (bin/dqueue pins the version)
    tomllib = None

NAME = ".dqueue.toml"
DEFAULT_FILE = ".claude/docs/queue.md"
KEYS = ("file",)
TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "queue.md"
HEADER = """# dqueue: the decision queue of this project. `dqueue init --local-only` keeps this file out of git.
# Path of the queue file, relative to the git root.
"""


class ConfigError(Exception):
    pass


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], text=True, capture_output=True)


def git_root(cwd):
    r = _git(cwd, "rev-parse", "--show-toplevel")
    if r.returncode:
        raise ConfigError("not in a git repo: give --file")
    return Path(r.stdout.strip()).resolve()


def check_file(value):
    """The `file` value: a relative path that stays in the project. Returns it unchanged."""
    if not isinstance(value, str):
        raise ConfigError(f'{NAME}: "file" must be a string')
    if not value.strip():
        raise ConfigError(f'{NAME}: "file" must not be empty')
    if os.path.isabs(value):
        raise ConfigError(f'{NAME}: "file" must be relative to the git root')
    norm = os.path.normpath(value)
    if norm == ".." or norm.startswith(".." + os.sep):
        raise ConfigError(f'{NAME}: "file" must stay in the project')
    return value


def load(root):
    """The checked config of the git root `root` as a dict."""
    path = Path(root) / NAME
    if not path.is_file():
        raise ConfigError(f"no {NAME} in {root}: run `dqueue init --file <queue path>`, or give --file")
    if tomllib is None:
        raise ConfigError(f"Python {sys.version.split()[0]} has no tomllib: run dqueue through uv (bin/dqueue)")
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{NAME}: {e}") from None
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise ConfigError(f'{NAME}: unknown key "{unknown[0]}"')
    if "file" not in data:
        raise ConfigError(f'{NAME}: "file" is missing')
    check_file(data["file"])
    return data


def queue_path(cwd):
    """The queue file of the project around `cwd`, from its config."""
    root = git_root(cwd)
    return root / load(root)["file"]


def _exclude(root, line):
    """Add `line` to the repo's .git/info/exclude once. True when it was added."""
    r = _git(root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    if r.returncode:
        raise ConfigError(f"not a git repo: {root}")
    f = Path(r.stdout.strip())
    text = f.read_text() if f.exists() else ""
    if line in text.splitlines():
        return False
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:
        fh.write(("\n" if text and not text.endswith("\n") else "") + line + "\n")
    return True


def init(cwd, file=None, local_only=False):
    """Write the config and the queue (never overwrite). local_only: hide the config from git. Returns the lines."""
    root = git_root(cwd)
    cfg = root / NAME
    lines = []
    if cfg.exists():
        current = load(root)["file"]
        if file is not None and os.path.normpath(file) != os.path.normpath(current):
            raise ConfigError(f"{NAME} already names {current}: edit it")
        lines.append(f"kept     {cfg}")
    else:
        current = check_file(file if file is not None else DEFAULT_FILE)
        cfg.write_text(HEADER + f"file = {json.dumps(current)}\n")
        lines.append(f"created  {cfg}")
    queue = root / current
    if queue.exists():
        lines.append(f"kept     {queue}")
    else:
        queue.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TEMPLATE, queue)
        lines.append(f"created  {queue}")
    if local_only and _exclude(root, "/" + NAME):
        lines.append(f"excluded /{NAME}")
    return lines
