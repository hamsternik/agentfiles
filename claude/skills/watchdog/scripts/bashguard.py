"""The Bash check of the watchdog guard (rules.md, rule 1): a watchdog runs read-only and routing commands only.

check(command, may_write, cwd_changes=False) gives the reason to refuse, or None to pass. A compound command (`;`, `&&`,
`||`, `|`, `&`, a new line, `$(...)`, back ticks, `bash -c '...'`, `ssh host '...'`) passes only when every part passes. When
unsure, refuse: a refused read costs one message; an allowed write breaks the rule. This is a safety net for a
cooperating agent, not a sandbox. Standard library only.
"""
import os
import re
from pathlib import Path

READ = frozenset("""
ls gls cat gcat head ghead tail gtail wc gwc grep ggrep egrep rg cut gcut tr gtr nl column jq
cmp date gdate pwd echo printf test [ true false : which type stat gstat file diff du gdu df ps pgrep uname whoami
hostname id basename dirname realpath readlink sleep sha256sum shasum md5 lsof cd export unset
find gfind sed gsed
""".split())
# find and sed write only with these arguments
FIND_WRITE = frozenset("-delete -exec -execdir -ok -okdir -fprint -fprint0 -fprintf -fls".split())
GIT_READ = frozenset("""status log diff show rev-parse rev-list ls-files ls-tree ls-remote cat-file blame describe shortlog
grep check-ignore for-each-ref merge-base name-rev show-ref diff-tree count-objects whatchanged""".split())
GIT_LIST_ONLY = {"worktree": {"list"}, "stash": {"list"}, "remote": {"-v", "--verbose", "show"},
                 "config": {"--get", "--get-all", "--list", "-l"}, "tag": {"-l", "--list"},
                 "branch": {"-a", "-r", "-v", "-vv", "-l", "--list", "--show-current", "--all", "--remotes",
                            "--verbose", "--merged", "--no-merged", "--contains"}}
GH_READ = {"pr": {"view", "list", "diff", "checks", "status"}, "issue": {"view", "list", "status"},
           "run": {"view", "list"}, "repo": {"view"}, "api": None}
GH_API_WRITE = ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input")  # also the attached forms: -XPOST
# routing: the commands a watchdog uses to send the work on
WATCHDOG_PY = frozenset("status restore start handoff ready retire archive whatsup help note board".split())
REX = frozenset("whoami hosts ls list session window capture wait events actions focus".split())
AF = frozenset("help inbox versions health doctor projects".split())
SSH_FLAGS = frozenset("-T -q -n -4 -6 -v".split())  # any other ssh option can run a local command or open a tunnel
SSH_WITH_ARG = frozenset("-p -i -l".split())
SSH_OPTIONS = ("BatchMode=", "ConnectTimeout=", "StrictHostKeyChecking=")
UNSAFE_ENV = re.compile(r"^(PATH|BASH_ENV|ENV|PAGER|EDITOR|VISUAL|IFS|LD_\w*|DYLD_\w*|GIT_\w*|SSH_\w*)=")
TRUSTED_DIRS = ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin")
SAFE_SED = (r"(\d+|\$)?(,(\d+|\$))?[pdq]", r"s(.)(?:(?!\1).)*\1(?:(?!\1).)*\1[gpIiMm0-9]*")  # a print or a plain substitution
SUBCOMMAND_READ = frozenset("list ls info show rename current get".split())
GIT_RISKY = ("--ext-diff", "--textconv", "-O", "--open-files-in-pager", "--output")
SHELLS = frozenset("sh bash zsh".split())
SUB = "$\0SUB"  # stands in a word for a command substitution; the "$" keeps it unknown for every other check
# A substitution's output is not known, so it may not be an argument of a command that some argument turns into a write.
ARGUMENT_WRITES = frozenset("find gfind sed gsed sort gsort uniq guniq awk gawk gh date gdate hostname printf export "
                            "bash sh zsh ssh python python3 xcrun rtk af file".split())
# git takes a substitution only from these: they print a commit id or a folder
GIT_ID = re.compile(r"git (-C \S+ )?(merge-base|rev-parse)( (--short|--verify|--show-toplevel|[\w.][\w./^~@-]*))*")
RTK = frozenset("ls read grep git gh find wc diff ps du df".split())  # rtk test, err, summary and proxy run any command

SPLIT = ";&|\n()"
KEYWORDS = frozenset("if then elif else fi while until do done { } ! time".split())
REDIRECT = re.compile(r"^(\d*|&|\{\w+\})(>>?|>\||<>|<<<?|<<|<)(.*)$", re.S)
ASSIGN = re.compile(r"^[A-Za-z_]\w*=")


class Unsure(Exception):
    """The command text is not safe to read: refuse."""


class Word(str):
    """A word after quote removal. literal: the shell passes it as it is (no variable, substitution, brace or glob)."""
    literal = True

    def __new__(cls, value, typed):
        word = super().__new__(cls, value)
        word.literal = _literal(typed)
        return word


def _literal(typed):
    """True when the shell expands nothing in this typed word."""
    quote, i = "", 0
    while i < len(typed):
        c = typed[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "\\":
            i += 1
        elif c in "$`":
            return False
        elif quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c in "{*?[":
            return False
        i += 1
    return True


def _substitution(text, i):
    """(the command inside the `$(` or back tick at i, the index after it). Raises Unsure when the end is not clear."""
    if text[i] == "`":
        j = text.find("`", i + 1)
        if j < 0 or "\\" in text[i:j]:
            raise Unsure("a command substitution")
        return text[i + 1:j], j + 1
    j, depth, quote = i + 2, 1, ""
    while j < len(text):
        c = text[j]
        if c == "\\" and quote != "'":
            if text.startswith("\n", j + 1):
                break  # a joined line may spell ${ or case
            j += 2
            continue
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "`" or text.startswith("$(", j):
            j = _substitution(text, j)[1]
            continue
        elif text.startswith("${", j) and not re.compile(r"\$\{\w+\}").match(text, j):
            break  # ${x:-)} holds a bracket that does not close the substitution
        elif not quote and (text.startswith("$'", j) or re.compile(r"(?<![\w-])case\s").match(text, j)):
            break  # the same for $'…' and a case pattern
        elif quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif (c == "#" and text[j - 1] in " \t\n(;") or text.startswith("<<", j):
            break  # a comment or a heredoc may hide the closing bracket
        elif c in "()":
            depth += 1 if c == "(" else -1
            if not depth:
                return text[i + 2:j], j + 1
        j += 1
    raise Unsure("a command substitution")


def _parse(text):
    """Split text into segments; a segment is (words, redirects, separators before it, substituted commands). Quotes are
    removed from the words; a substitution becomes SUB. Raises Unsure for `<(`, a quote that stays open and a heredoc
    that the shell would expand and run."""
    segs, words, redirs, heredocs, subs, sep = [], [], [], [], [], ""
    if "$\\\n" in text:
        raise Unsure("a line break after `$`")
    cur = raw = None  # the word as it is (quotes removed) and as typed
    waiting = None  # a redirect operator that waits for its target word
    i, n = 0, len(text)

    def end_word():
        nonlocal cur, raw, waiting
        if cur is None:
            return
        m = REDIRECT.match(raw)
        if waiting:
            op, target, delim_raw = waiting, cur, raw
            waiting = None
        elif m:
            op, target, delim_raw = m.group(2), cur[len(m.group(1)) + len(m.group(2)):], m.group(3)
            if not target:
                waiting = op
                cur = raw = None
                return
        else:
            words.append(Word(cur, raw))
            cur = raw = None
            return
        if op == "<<":
            heredocs.append(delim_raw)
        else:
            redirs.append((op, target))
        cur = raw = None

    def end_segment():
        nonlocal words, redirs, subs, sep
        end_word()
        if words or redirs or subs:
            segs.append((words, redirs, sep, subs))
            sep = ""
        words, redirs, subs = [], [], []

    def add(chars, typed):
        nonlocal cur, raw
        cur, raw = (cur or "") + chars, (raw or "") + typed

    while i < n:
        c = text[i]
        if c == "\\" and text.startswith("\n", i + 1):  # the shell joins the two lines
            i += 2
        elif c == "\\" and i + 1 < n:
            add(text[i + 1], text[i:i + 2])
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                raise Unsure("a quote stays open")
            add(text[i + 1:j], text[i:j + 1])
            i = j + 1
        elif c == '"':
            j, buf = i + 1, ""
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    if text[j + 1] == "\n":
                        j += 2
                        continue
                    buf, j = buf + text[j + 1], j + 2
                    continue
                if text[j] == "`" or text.startswith("$(", j):
                    inner, j = _substitution(text, j)
                    subs.append(inner)
                    buf += SUB
                    continue
                buf, j = buf + text[j], j + 1
            if j >= n:
                raise Unsure("a quote stays open")
            add(buf, text[i:j + 1])
            i = j + 1
        elif c == "`" or text.startswith("$(", i):
            inner, j = _substitution(text, i)
            subs.append(inner)
            add(SUB, text[i:j])
            i = j
        elif text.startswith(("<(", ">("), i):
            raise Unsure("a command substitution")
        elif c in " \t":
            end_word()
            i += 1
        elif c in SPLIT and not _redirect_char(c, text, i, raw):
            end_segment()
            sep += c
            i += 1
            if c == "\n":
                for delim in heredocs:
                    i = _skip_heredoc(text, i, delim)
                heredocs = []
        else:
            add(c, c)
            i += 1
    end_segment()
    return segs


def _redirect_char(c, text, i, raw):
    """True for `&` or `|` that belongs to a redirect: 2>&1, >&2, &>file, >|file."""
    before = (raw or "")[-1:]
    return (c == "&" and (before in (">", "<") or text[i + 1:i + 2] == ">")) or (c == "|" and before == ">")


def _skip_heredoc(text, i, delim):
    """Skip a heredoc body from i to its closing line; return the index after it. A body is data when the delimiter was
    quoted; otherwise a `$(` or a back tick in it would run: Unsure."""
    word = delim.strip("'\"\\")
    lines, j = [], i
    while j <= len(text):
        k = text.find("\n", j)
        line = text[j:] if k < 0 else text[j:k]
        j = len(text) + 1 if k < 0 else k + 1
        if line.strip() == word:
            break
        lines.append(line)
    else:
        raise Unsure("a heredoc is not closed")
    body = "\n".join(lines)
    if delim == word and ("`" in body or "$(" in body):
        raise Unsure("a command substitution in a heredoc")
    return min(j, len(text))


def check(command, may_write, cwd_changed=False, remote=False, known=None):
    """_check, and a refusal for an error inside it: the hook passes a command when the guard crashes."""
    try:
        return _check(command, may_write, cwd_changed, remote, known)
    except Exception as e:  # noqa: BLE001
        return f"the guard could not read this command ({type(e).__name__}): not checked"


def _check(command, may_write, cwd_changed, remote, known):
    """The reason to refuse command, or None. may_write(path) says whether a redirect may write that path. known: the
    tool variables of the command that holds this substituted command."""
    try:
        segs = _parse(command)
    except Unsure as e:
        return f"{e}: not checked"
    # NAME=path of a tool: W=~/.claude/skills/watchdog/scripts/watchdog.py; python3 $W. It counts only when the
    # assignment surely runs in this shell and nothing else in the command names NAME.
    known, plain = dict(known or {}), True
    named = [m.group(1) for words, *_ in segs for w in words if (m := re.match(r"([A-Za-z_]\w*)(\+?=|$)", w))]
    for i, (words, redirs, sep, subs) in enumerate(segs):
        after = segs[i + 1][2] if i + 1 < len(segs) else ""
        if "(" in sep or ")" in sep or (words and words[0] in KEYWORDS | {"for", "case", "select", "function"}):
            plain = False
        for name in [n for n in known if any(re.match(rf"{n}(\+?=|$)", w) for w in words)]:
            del known[name]
        words = [Word(known[n], w) if re.fullmatch(r"\$\w+|\$\{\w+\}", w) and (n := w.strip("${}")) in known else w
                 for w in words]  # typed as $NAME: not literal
        for inner in subs:
            if check(inner, may_write, cwd_changed, remote, known):
                return "a command substitution: not checked"
        why = _segment(words, redirs, may_write, cwd_changed, remote, subs)
        if why:
            return why.replace(SUB, "$(…)")
        if plain and words and all(ASSIGN.match(w) for w in words) and not sep.strip(";\n") \
                and after.strip(";\n") in ("", "&&"):
            known.update((k, v) for k, v in (w.split("=", 1) for w in words) if _tool_name(v) and named.count(k) == 1)
        if words and words[0] == "cd":
            cwd_changed = True
    return None


def _target_ok(op, target, may_write, cwd_changed):
    if op in ("<", "<<<"):
        return True
    if target in ("/dev/null", "/dev/stderr", "/dev/stdout") or re.fullmatch(r"&\d", target):
        return True
    if not target or any(c in target for c in "$*?[]{}"):
        return False
    path = os.path.expanduser(target)
    if cwd_changed and not os.path.isabs(path):
        return False
    return may_write(Path(path))


def _segment(words, redirs, may_write, cwd_changed, remote=False, subs=()):
    for op, target in redirs:
        if not _target_ok(op, target, may_write, cwd_changed):
            return f"`{op} {target}` writes a file that is not a file of the watchdog"
    while words and (words[0] in KEYWORDS or ASSIGN.match(words[0])):
        if UNSAFE_ENV.match(words[0]):
            return f"`{words[0]}` changes how a program runs"
        words = words[1:]
    if not words:
        return None
    if words[0] in ("for", "case", "select", "function"):
        return None if words[0] == "for" and len(words) > 2 and words[2] == "in" else f"`{words[0]}` is not checked"
    text = " ".join(words)
    name = _command_name(words[0])
    if not name:
        return f"`{text}`: the command name is not known"
    args = words[1:]
    if name == "export" and any(UNSAFE_ENV.match(a) for a in args):
        return f"`{text}`: changes how a program runs"
    if remote and name in ROUTING:
        return f"`{text}`: the other machine is read-only (rules.md, rule 9)"
    if any(SUB in a for a in args) and _substitution_may_write(name, args, subs):
        return f"`{text}`: a command substitution may give an argument that writes"
    handler = HANDLERS.get(name)
    if handler:
        why = handler(args, may_write)
    elif name in READ:
        why = _read(name, args)
    else:
        why = "this program is not on the list of read-only and routing commands"
    return f"`{text}`: {why}" if why else None


def _substitution_may_write(name, args, subs):
    if name == "git":
        return not all(GIT_ID.fullmatch(inner.strip()) for inner in subs)
    if name == "export":
        return not all(ASSIGN.match(a) for a in args)
    if name == "af":
        return args[:1] != ["inbox"]
    return name in ARGUMENT_WRITES


def _tool_name(word):
    """watchdog.py, dqueue or af when word is the agentfiles tool by path, else None. A path may start with ~, $HOME or the
    home folder (any clone or link under it), or be relative to the project: $PWD/x, ./x, x (the clone itself). No `..`."""
    if ".." in word.split("/"):
        return None
    home = os.path.expanduser("~")
    w = os.path.expanduser(re.sub(r"^\$\{?HOME\}?(?=/)", home, word))
    rel = re.sub(r"^(\$\{?PWD\}?/|\./)", "", w)
    if not rel.startswith("/") and "$" not in rel:  # relative: only the layout of the clone
        return TOOLS_IN_CLONE.get(rel)
    if "$" in w or not w.startswith(home + "/"):
        return None
    inside = w[len(home) + 1:]
    for tail, name in {**TOOLS_IN_CLONE, **TOOLS_IN_HOME}.items():
        if inside == tail or inside.endswith("/" + tail):
            return name
    return None


def _python(args, may_write):
    """python3 [-I] <path>/watchdog.py <routing subcommand>: the form SKILL.md documents."""
    i = 0
    while i < len(args) and args[i] in ("-I", "-u", "-B", "-E", "-s", "-S", "-O", "-OO"):
        i += 1
    if i >= len(args) or "/" not in args[i] or _command_name(args[i]) != "watchdog.py":
        return "python runs only a watchdog.py path"
    return HANDLERS["watchdog.py"](args[i + 1:], may_write)


def _command_name(word):
    """The program name of a command word, or None when the word is not a known place: a path must lead to a system folder
    or to ~/.claude/skills or ~/.local/bin."""
    if re.match(r"^(\$HOME|\$\{HOME\})", word):
        word = "~" + re.sub(r"^(\$HOME|\$\{HOME\})", "", word)
    if ".." in word.split("/"):
        return None
    if "/" in word and (tool := _tool_name(word)):
        return tool
    if "$" in word or not word:
        return None
    if "/" not in word:
        return word
    path = os.path.expanduser(word)
    home = os.path.expanduser("~")
    folder = os.path.dirname(path)
    if folder in TRUSTED_DIRS or folder == f"{home}/.local/bin" or path.startswith(f"{home}/.claude/skills/"):
        return os.path.basename(path)
    return None


def _read(name, args):
    if name in ("find", "gfind") and FIND_WRITE & set(args):
        return "find writes with this argument"
    if name in ("sed", "gsed"):
        return _sed(args)
    if name in ("tail", "gtail") and any(a in ("-f", "-F", "--follow") or a.startswith("--follow=") for a in args):
        return "tail -f does not end"
    if name == "file" and any((len(a) > 3 and "--compile".startswith(a)) or re.match(r"-[a-zA-Z]*C", a) for a in args):
        return "file -C writes a magic file"
    if name == "printf" and any(a.startswith("-v") for a in args):
        return "printf -v sets a shell variable"
    if name in ("date", "gdate") and any(a in ("-s", "--set") or a.startswith("--set=") for a in args):
        return "date -s sets the clock"
    if name == "hostname" and args:
        return "hostname with an argument sets the name"
    return None


def _sed(args):
    """sed passes with -n/-E/-r and one script of a print, delete, quit or a plain substitution: the w and e commands
    write a file or run a command, and so do -i and -f."""
    rest = [a for a in args if a not in ("-n", "-E", "-r", "-s", "--quiet", "--silent", "--regexp-extended")]
    script = next((a for a in rest if not a.startswith("-")), None)
    if script is None or any(a.startswith("-") and a != "--" for a in rest):
        return "sed passes only with -n and a print or a plain substitution script"
    if not any(re.fullmatch(pat, script) for pat in SAFE_SED):
        return "this sed script may write a file or run a command"
    return None


def _git(args, _):
    i = 0
    while i < len(args) and args[i].startswith("-"):  # global options: only -C <dir> and --no-pager
        if args[i] == "-C" and i + 1 < len(args):
            i += 2
        elif args[i] in ("--no-pager", "-P", "--no-optional-locks"):
            i += 1
        else:
            return f"git option {args[i]} is not allowed"
    if i >= len(args):
        return None
    sub, rest = args[i], args[i + 1:]
    if any(a.startswith(GIT_RISKY) for a in rest):
        return "this git argument writes a file or runs a program"
    if sub in GIT_READ:
        return None
    if sub == "fetch":  # it updates the remote refs only, never a working file
        ok = all(a in ("--all", "-q", "--quiet", "-v", "--verbose", "--tags") or re.fullmatch(r"[\w][\w.-]*", a)
                 for a in rest)  # remote and branch names only: no refspec (a:b), no URL, no path
        return None if ok else "git fetch: only a remote name, a branch name and -q -v --all --tags"
    allowed = GIT_LIST_ONLY.get(sub)
    if allowed is None:
        return f"git {sub} changes state"
    if sub in ("worktree", "stash"):
        return None if rest[:1] and rest[0] in allowed else f"git {sub} changes state"
    if sub == "remote":
        return None if rest in ([], ["-v"], ["--verbose"]) or rest[:1] == ["show"] else "git remote changes state"
    if sub == "config":
        return None if len(rest) == 2 and rest[0] in allowed and not rest[1].startswith("-") else "git config changes state"
    if sub == "branch":  # a list flag makes the other words patterns; a word alone creates a branch
        write = [a for a in rest if re.match(r"^(-[dDmMcCuf]|--(delete|move|copy|set-upstream|unset-upstream|force|edit))", a)]
        listing = any(a in ("-l", "--list", "-a", "-r", "--all", "--remotes", "--contains", "--merged", "--no-merged",
                            "--show-current") for a in rest)
        words = [a for a in rest if not a.startswith("-")]
        return None if not write and (listing or not words) else "git branch changes state"
    return None if all(a in allowed for a in rest) else f"git {sub} changes state"  # tag: list only


def _uniq(args, _):  # a second file argument is the output file
    return "uniq writes the output file" if len([a for a in args if not a.startswith("-")]) > 1 else None


def _sort(args, _):
    bad = any(re.match(r"^-[a-zA-Z]*o", a) or a.startswith(("--output", "--compress-program")) for a in args)
    return "sort writes a file or runs a program with this argument" if bad else None


def _gh(args, _):
    if not args or args[0] not in GH_READ:
        return "gh: only read commands"
    if args[0] == "api":
        write = any(a.startswith(GH_API_WRITE) or re.match(r"-[a-zA-Z]*[XfF]", a) for a in args)
        return "gh api writes with this argument" if write else None
    return None if len(args) > 1 and args[1] in GH_READ[args[0]] else f"gh {args[0]}: only read commands"


def _awk(args, _):
    """awk as a filter: -F, -v and a program text that runs no command and writes no file."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "-":
        if args[i] in ("-F", "-v"):
            i += 2
        elif args[i].startswith(("-F", "-v")):
            i += 1
        elif args[i] == "--":
            i += 1
            break
        else:
            return f"awk {args[i]} is not allowed"
    if i >= len(args) or not all(a.literal for a in args[:i + 1]):
        return "the awk program is not known: an option or the program holds a shell expansion"
    program = args[i]
    if any(a.startswith("-") and a != "-" for a in args[i + 1:]):
        return "awk takes no option after the program"
    if "system" in program or "getline" in program or "@" in program or "\\\n" in program:
        return "this awk program may run a command"
    # A redirect stands after its print: before the first print, ">" can only compare.
    printed = program[program.find("print"):] if "print" in program else ""
    if re.search(r"[>|]", printed.replace("||", "").replace(">=", "")):
        return "this awk program may redirect its output (a `>` or `|` after print)"
    return None


def _xcrun(args, _):
    """xcrun devicectl: the two reads only; --json-output and --log-output write a file."""
    for head, with_value in ((["devicectl", "list", "devices"], ()),
                             (["devicectl", "device", "info", "apps"], ("--device", "-d", "--bundle-id"))):
        if args[:len(head)] == head:
            rest = iter(args[len(head):])
            for a in rest:
                if a in with_value:
                    next(rest, None)
                elif a not in ("-q", "--quiet", "--include-all-apps") and a.split("=")[0] not in with_value:
                    return f"xcrun devicectl {a} is not allowed"
            return None
    return "xcrun: only devicectl list devices and devicectl device info apps"


def _rtk(args, may_write):
    """rtk <cmd> (the rtk hook rewrites commands to this form) is <cmd>; rtk read is a file read."""
    if not args or args[0] not in RTK:
        return "rtk: only the read commands"
    if args[0] == "read":
        return None
    return _segment(list(args), [], may_write, False)


ROUTING = frozenset("dqueue watchdog.py rex af ssh python python3".split())
TOOLS_IN_CLONE = {"claude/skills/watchdog/scripts/watchdog.py": "watchdog.py", "tools/dqueue/bin/dqueue": "dqueue",
                  "bin/af": "af"}  # where the clone of agentfiles keeps them
TOOLS_IN_HOME = {".claude/skills/watchdog/scripts/watchdog.py": "watchdog.py", ".claude/inbox/af": "af",
                 ".local/bin/dqueue": "dqueue"}  # the links the steps make


def _rex(args, _):
    if not args or args[0] not in REX:
        return "rex: this subcommand is not a routing command"
    if args[0] == "hosts" and len(args) > 1 and args[1] not in SUBCOMMAND_READ:
        return "rex hosts: only list"
    if args[0] in ("session", "window") and (len(args) < 2 or args[1] not in SUBCOMMAND_READ):
        return f"rex {args[0]}: only list, info and rename"
    return None


def _first_arg_in(allowed, label, deny=()):
    def handler(args, _):
        if not args or args[0] not in allowed:
            return f"{label}: this subcommand is not a routing command"
        return "this argument changes a file" if any(a in deny for a in args) else None
    return handler


def _expands_into_awk(words):
    """The local shell expands a variable into the command string before awk reads its program."""
    return any("awk" in w and not w.literal for w in words)


def _ssh(args, may_write):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] in SSH_FLAGS:
            i += 1
        elif args[i] in SSH_WITH_ARG:
            i += 2
        elif args[i] == "-o" and i + 1 < len(args) and args[i + 1].startswith(SSH_OPTIONS):
            i += 2
        else:
            return f"ssh {args[i]} can run a local command or open a tunnel"
    if i >= len(args) or "$" in args[i] or args[i].startswith("-"):
        return "ssh host is not known"
    remote = " ".join(args[i + 1:])
    if _expands_into_awk(args[i + 1:]):
        return "a local expansion goes into an awk program"
    if not remote.strip():
        return "ssh without a remote command is a shell"
    return check(remote, lambda _p: False, remote=True)  # the other machine is read-only (rule 9)


def _shell(args, may_write):
    if len(args) >= 2 and args[0] == "-c":
        if _expands_into_awk(args[1:2]):
            return "a local expansion goes into an awk program"
        return check(args[1], may_write)
    return "a shell runs only with -c '<command>'"


HANDLERS = {
    "python3": _python, "python": _python, "git": _git, "gh": _gh, "ssh": _ssh,
    "bash": _shell, "sh": _shell, "zsh": _shell,
    "dqueue": lambda a, w: None,
    "pipelinev2": _first_arg_in(frozenset(("status", "help")), "pipelinev2"),
    "watchdog.py": _first_arg_in(WATCHDOG_PY, "watchdog.py", deny=("--install",)),
    "rex": _rex,
    "af": _first_arg_in(AF, "af", deny=("--record", "--fix", "--apply")),
    "tailscale": _first_arg_in(frozenset(("status", "ip", "whois", "ping", "version")), "tailscale"),
    "uniq": _uniq, "guniq": _uniq, "sort": _sort, "gsort": _sort,
    "awk": _awk, "gawk": _awk, "xcrun": _xcrun, "rtk": _rtk,
}
