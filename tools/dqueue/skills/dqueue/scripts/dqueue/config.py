"""The project directory .dqueue/ at the git root: the config, the ignore rule, and one queue per clone; `dqueue init`.

.dqueue/config.toml   tracked; no keys now (strict: every key is an error until a key is added)
.dqueue/.gitignore    tracked; `*.local.*`: every clone ignores the local files with no setup
.dqueue/queue.md      `dqueue init`: tracked, shared through git
.dqueue/queue.local.md  `dqueue init --local-only`: ignored; each clone owns its queue

Queue discovery: --file (the CLI) > the one queue file in .dqueue/ > ConfigError. No silent default: a missing or bad
directory is an error that names the fix."""
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11: run dqueue through uv (bin/dqueue pins the version)
    tomllib = None

DIR = ".dqueue"
CONFIG = "config.toml"
IGNORE = ".gitignore"
IGNORE_RULE = "*.local.*"
SHARED = "queue.md"
LOCAL = "queue.local.md"
OLD_CONFIG = ".dqueue.toml"  # commit A (2026-12-13), replaced by .dqueue/
KEYS = ()
TEMPLATE = Path(__file__).resolve().parents[2] / "templates" / "queue.md"  # skills/dqueue/templates/
CONFIG_TEXT = """# dqueue: the project config (tracked). No keys yet; a later machine-only setting goes into config.local.toml.
"""


class ConfigError(Exception):
    pass


def git_root(cwd):
    r = subprocess.run(["git", "-C", str(cwd), "rev-parse", "--show-toplevel"], text=True, capture_output=True)
    if r.returncode:
        raise ConfigError("not in a git repo: give --file")
    return Path(r.stdout.strip()).resolve()


def load(root):
    """The checked config of the git root `root` as a dict."""
    d = Path(root) / DIR
    if not d.is_dir():
        old = f" ({OLD_CONFIG} is the old config: move the queue into {DIR}/)" if (Path(root) / OLD_CONFIG).exists() else ""
        raise ConfigError(f"no {DIR}/ in {root}: run `dqueue init` (shared queue) or `dqueue init --local-only`{old}")
    path = d / CONFIG
    if not path.is_file():
        raise ConfigError(f"no {DIR}/{CONFIG} in {root}: run `dqueue init` (it never overwrites)")
    if tomllib is None:
        raise ConfigError(f"Python {sys.version.split()[0]} has no tomllib: run dqueue through uv (bin/dqueue)")
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{DIR}/{CONFIG}: {e}") from None
    unknown = sorted(set(data) - set(KEYS))
    if unknown:
        raise ConfigError(f'{DIR}/{CONFIG}: unknown key "{unknown[0]}"')
    return data


def queue_path(cwd):
    """The one queue file of the project around `cwd`."""
    root = git_root(cwd)
    load(root)
    found = [root / DIR / n for n in (SHARED, LOCAL) if (root / DIR / n).is_file()]
    if len(found) == 2:
        raise ConfigError(f"two queues in {DIR}/: keep one ({SHARED} shared, or {LOCAL} for this clone only)")
    if not found:
        raise ConfigError(f"no queue in {DIR}/: run `dqueue init` or `dqueue init --local-only`")
    return found[0]


def is_local(path):
    """True for a local-only queue: the file name of a local file (`*.local.*`)."""
    return ".local." in Path(path).name


def init(cwd, local_only=False):
    """Write .dqueue/ (never overwrite; the ignore rule is added when it is missing). Returns the lines."""
    root = git_root(cwd)
    d = root / DIR
    want, other = (LOCAL, SHARED) if local_only else (SHARED, LOCAL)
    if (d / other).exists():
        raise ConfigError(f"one queue per clone: {DIR}/{other} exists")
    d.mkdir(exist_ok=True)
    lines = []
    cfg = d / CONFIG
    if cfg.exists():
        load(root)
        lines.append(f"kept     {cfg}")
    else:
        cfg.write_text(CONFIG_TEXT)
        lines.append(f"created  {cfg}")
    ign = d / IGNORE
    if not ign.exists():
        ign.write_text(IGNORE_RULE + "\n")
        lines.append(f"created  {ign}")
    else:
        text = ign.read_text()
        if IGNORE_RULE in text.splitlines():
            lines.append(f"kept     {ign}")
        else:
            ign.write_text(text + ("" if not text or text.endswith("\n") else "\n") + IGNORE_RULE + "\n")
            lines.append(f"updated  {ign}")
    queue = d / want
    if queue.exists():
        lines.append(f"kept     {queue}")
    else:
        shutil.copyfile(TEMPLATE, queue)
        lines.append(f"created  {queue}")
    return lines
