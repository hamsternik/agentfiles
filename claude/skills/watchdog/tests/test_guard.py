#!/usr/bin/env python3
"""Tests of `watchdog.py guard`, the PreToolUse hook that stops a watchdog from doing file work inline (gap G1), and
of `watchdog.py guard --install --settings F`. Use cases 1-15, 19-20 and 24 of the change "watchdog inline guard"
(the owner checked the list first, 2026-11-27).

The hook reads the PreToolUse JSON on stdin. Pass: exit 0, no output. Refuse: exit 2, the reason on stderr.
Allow-list of a watchdog session (paths from the git root of the project):
  the project's memory folder; <prompts folder>/<project>-watchdog*.md; a file name with "handoff" (any type,
  any case); *-prompt-*.md. Not the decision queue: a watchdog changes it only with the `dqueue` CLI (spec B11)."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SCRIPT = SKILL / "scripts" / "watchdog.py"
sys.path.insert(0, str(SKILL.parent / "handoff-session-context" / "scripts"))
import context  # noqa: E402
sys.path.insert(0, str(SKILL / "scripts"))
from guard import HOOK_COMMAND  # noqa: E402

SID = "0a1b2c3d-1111-2222-3333-444455556666"
WATCHDOG = "myproj (watchdog) #0a1b2c3d"
MATCHER = "Edit|Write|NotebookEdit|Bash"


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.proj = self.git_repo("myproj")
        self.projects = self.root / "claude-projects"
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()
        self.projects.mkdir()

    def tearDown(self):
        self._td.cleanup()

    def git_repo(self, name):
        d = self.root / name
        d.mkdir()
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        return d

    def memory(self, repo=None):
        return self.projects / context.project_slug(repo or self.proj) / "memory"

    def live(self, name, session=SID):
        (self.sessions / f"{os.getpid()}.json").write_text(
            json.dumps({"pid": os.getpid(), "sessionId": session, "name": name}))

    def transcript(self, title, session=SID):
        p = self.projects / context.project_slug(self.proj) / f"{session}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"type": "custom-title", "customTitle": title, "sessionId": session}) + "\n")
        return p

    def payload(self, path, tool="Edit", **extra):
        key = "notebook_path" if tool == "NotebookEdit" else "file_path"
        return {"session_id": SID, "hook_event_name": "PreToolUse", "tool_name": tool, "cwd": str(self.proj),
                "transcript_path": str(self.projects / context.project_slug(self.proj) / f"{SID}.jsonl"),
                "tool_input": {key: str(path)}, **extra}

    def env(self, project_dir=True, **more):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_PROJECT_DIR")}
        env.update(HANDOFF_PROJECTS_DIR=str(self.projects), HANDOFF_SESSIONS_DIR=str(self.sessions),
                   PATH="/usr/bin:/bin", **more)
        if project_dir:
            env["CLAUDE_PROJECT_DIR"] = str(self.proj if project_dir is True else project_dir)
        return env

    def guard(self, data, **env):
        text = data if isinstance(data, str) else json.dumps(data)
        return subprocess.run([sys.executable, str(SCRIPT), "guard"], input=text, text=True, capture_output=True,
                              env=self.env(**env), cwd=self.root)

    def assertPass(self, r, msg=None):
        self.assertEqual((r.returncode, r.stdout), (0, ""), f"{msg}: {r.stderr}")

    def assertRefused(self, r, msg=None):
        self.assertEqual(r.returncode, 2, f"{msg}: rc {r.returncode} {r.stderr}")
        self.assertIn("route it:", r.stderr, msg)

    def check(self, paths, want, tool="Edit"):
        for rel in paths:
            path = rel if os.path.isabs(str(rel)) else self.proj / rel
            with self.subTest(path=str(rel)):
                want(self.guard(self.payload(path, tool)), str(rel))


class Watchdog(Base):
    def setUp(self):
        super().setUp()
        self.live(WATCHDOG)


# 1, 2. only a session with "(watchdog" in its name is guarded
class TestWhichSession(Base):
    def test_a_work_session_passes(self):
        self.live("data load #1a2b3c4d")
        self.assertPass(self.guard(self.payload(self.proj / "src/main.py")))

    def test_watchdog_with_no_bracket_passes(self):
        for name in ("watchdog inline guard", "myproj-watchdog", "fix the watchdog (queue)", "x (watchdog) y"):
            with self.subTest(name=name):
                self.live(name)
                self.assertPass(self.guard(self.payload(self.proj / "src/main.py")), name)

    def test_each_watchdog_form_is_guarded(self):
        for name in ("myproj (watchdog)", "myproj (watchdog-master) #1a2b3c4d", "myproj (watchdog-slave)",
                     "watchdog (myproj:master) #1a2b3c4d", "watchdog (myproj:slave)"):
            with self.subTest(name=name):
                self.live(name)
                self.assertRefused(self.guard(self.payload(self.proj / "src/main.py")), name)


# 3. a code file: refused, with the way out
class TestRefuse(Watchdog):
    def test_each_write_tool(self):
        for tool, rel in (("Edit", "src/main.py"), ("Write", "tests/test_x.py"), ("NotebookEdit", "a.ipynb")):
            with self.subTest(tool=tool):
                self.assertRefused(self.guard(self.payload(self.proj / rel, tool)), tool)

    def test_the_message_names_the_file_and_the_routes(self):
        r = self.guard(self.payload(self.proj / "docs/local/report-20261127.md", "Write"))
        self.assertRefused(r)
        for part in ("report-20261127.md", "sub-agent", "watchdog.py start --title", '--first-prompt "<task>"'):
            self.assertIn(part, r.stderr)

    def test_a_relative_path_counts_from_the_cwd(self):
        data = self.payload("x")
        data["tool_input"]["file_path"] = "src/main.py"
        self.assertRefused(self.guard(data))

    def test_without_project_dir_the_cwd_gives_the_project(self):
        sub = self.proj / "src"
        sub.mkdir()
        refused = self.payload(sub / "main.py", cwd=str(sub))
        allowed = self.payload(self.proj / "docs/local/a-prompt-1.md", cwd=str(sub))
        self.assertRefused(self.guard(refused, project_dir=False))
        self.assertPass(self.guard(allowed, project_dir=False))

    def test_project_dir_wins_over_a_changed_cwd(self):
        other = self.git_repo("other")
        self.assertRefused(self.guard(self.payload(other / "docs/local/a-prompt-1.md", cwd=str(other))))


# 4. the memory folder of the project
class TestMemory(Watchdog):
    def test_memory_files_pass(self):
        self.check([self.memory() / "watchdog-session.md", self.memory() / "MEMORY.md"], self.assertPass, "Write")

    def test_a_worktree_uses_the_memory_of_the_main_repo(self):
        git = ["git", "-C", str(self.proj), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        wt = self.root / "wt"
        subprocess.run([*git, "worktree", "add", "-q", str(wt), "-b", "wt"], check=True, capture_output=True)
        data = self.payload(self.memory() / "MEMORY.md", cwd=str(wt))
        self.assertPass(self.guard(data, project_dir=wt))

    def test_other_memory_and_other_files_beside_it_are_refused(self):
        other = self.git_repo("other")
        self.check([self.memory(other) / "MEMORY.md", self.memory().parent / "notes.md"], self.assertRefused)


# 5. the project part
class TestProjectPart(Watchdog):
    def test_every_place_and_machine(self):
        self.check([".claude/docs/prompts/myproj-watchdog.md", "docs/prompts/myproj-watchdog.md",
                    "docs/prompts/myproj-watchdog-master.md"], self.assertPass)

    def test_other_prompt_files_are_refused(self):
        self.check([".claude/docs/prompts/some-task.md", ".claude/docs/prompts/other-watchdog.md",
                    "src/myproj-watchdog.md"], self.assertRefused)


# 6, 7. hand-off files and route prompt files
class TestHandoffAndPrompt(Watchdog):
    def test_handoff_files_of_any_type_and_case(self):
        self.check(["docs/local/myproj-watchdog-handoff-20261127.md", "runs/run1/HANDOFF.md",
                    "notes/handoff.txt", "src/handoff.py"], self.assertPass, "Write")

    def test_a_folder_named_handoff_gives_no_pass(self):
        self.check(["handoff/main.py", "claude/handoff-skill/notes.md"], self.assertRefused)

    def test_route_prompt_files(self):
        self.check(["docs/local/queue-titles-prompt-20261127.md", "docs/prompts/a-prompt-1.md"], self.assertPass,
                   "Write")

    def test_near_misses_are_refused(self):
        self.check(["docs/local/a-prompt-1.txt", "docs/local/prompt.md", "docs/local/a-prompts.md",
                    "a-prompt-1/main.py"], self.assertRefused)


# 8, 9. no way out of an allowed place
class TestOutside(Watchdog):
    def test_dot_dot(self):
        self.check([f"{self.proj}/docs/local/../../../outside/x-handoff.md",
                    f"{self.memory()}/../x.jsonl",
                    f"{self.proj}/docs/a-prompt-1.md/../../src/main.py"], self.assertRefused)

    def test_a_symlink_counts_as_its_target(self):
        (self.proj / "docs/local").mkdir(parents=True)
        (self.proj / "src").mkdir()
        (self.proj / "src/main.py").write_text("x\n")
        (self.proj / "docs/local/x-handoff.md").symlink_to(self.proj / "src/main.py")
        self.check(["docs/local/x-handoff.md"], self.assertRefused)

    def test_files_outside_the_project(self):
        other = self.git_repo("other")
        self.check([other / "docs/local/a-prompt-1.md", other / "docs/local/x-handoff.md",
                    self.root / "scratchpad/query.py", self.root / ".claude/settings.json"], self.assertRefused)


# 10, 11. the queue is not a watchdog file: the `dqueue` CLI (Bash) is its one writer (spec B11)
class TestQueue(Watchdog):
    def test_queue_files_are_refused(self):
        p = self.proj / "docs/prompts/myproj-watchdog.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# myproj\n\nQueue file: `docs/decisions/queue.md`\n")  # prose names no allowed file
        self.check([".claude/docs/decisions/queue.md", ".claude/docs/queue.md", "docs/decisions/queue.md"],
                   self.assertRefused)


# 12. a sub-agent does the routed work
class TestSubAgent(Watchdog):
    def test_a_sub_agent_passes(self):
        data = self.payload(self.proj / "src/main.py", agent_id="a1b2c3", agent_type="general-purpose")
        self.assertPass(self.guard(data))

    def test_agent_type_alone_is_the_main_session(self):  # a session started with --agent
        self.assertRefused(self.guard(self.payload(self.proj / "src/main.py", agent_type="claude")))


# 13. the live name, else the transcript title
class TestName(Base):
    def test_live_name_wins_over_the_transcript(self):
        self.transcript("myproj (watchdog)")
        self.live("renamed work session")
        self.assertPass(self.guard(self.payload(self.proj / "src/main.py")))
        self.transcript("work")
        self.live(WATCHDOG)
        self.assertRefused(self.guard(self.payload(self.proj / "src/main.py")))

    def test_no_live_record_uses_the_transcript_title(self):
        self.transcript(WATCHDOG)
        self.assertRefused(self.guard(self.payload(self.proj / "src/main.py")))

    def test_the_record_of_another_session_does_not_count(self):
        self.live(WATCHDOG, session="ffffffff-1111-2222-3333-444455556666")
        self.assertPass(self.guard(self.payload(self.proj / "src/main.py")))


# 14, 15. fail open: a broken input never blocks a session
class TestFailOpen(Watchdog):
    def test_bad_input_passes(self):
        for text in ("", "not json", "[1, 2]", "{}", json.dumps({"session_id": SID, "tool_name": "Edit"}),
                     json.dumps({"session_id": SID, "tool_name": "Edit", "tool_input": "x"})):
            with self.subTest(text=text):
                self.assertPass(self.guard(text), text)

    def test_no_name_passes(self):
        (self.sessions / f"{os.getpid()}.json").unlink()
        self.assertPass(self.guard(self.payload(self.proj / "src/main.py")))

    def test_other_tools_pass(self):
        for tool in ("Read", "Bash", "Agent"):
            with self.subTest(tool=tool):
                self.assertPass(self.guard(self.payload(self.proj / "src/main.py", tool)), tool)


# Bash: a watchdog runs read-only and routing commands only (rules.md, rule 1); a compound command passes only when
# every part passes; when unsure, refuse.
class TestBash(Watchdog):
    def bash(self, command, **extra):
        return {"session_id": SID, "hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(self.proj),
                "transcript_path": str(self.projects / context.project_slug(self.proj) / f"{SID}.jsonl"),
                "tool_input": {"command": command}, **extra}

    def table(self, rows, want):
        for command in rows:
            with self.subTest(command=command):
                want(self.guard(self.bash(command)), command)

    def test_read_only_and_routing_commands_pass(self):
        self.table([
            "git status", "git log --oneline -5", "git -C /x diff main...HEAD", "git branch --show-current",
            "git worktree list", "git stash list", "git remote -v", "git config --get user.name",
            "ls -la docs", "gls", "cat README.md", "ggrep -n guard claude/skills/watchdog/SKILL.md", "rg guard",
            "head -5 a.md | gwc -l", "gfind . -name '*.py' | sort | uniq -c", "jq . x.json", "date; pwd",
            "gsed -n 1,5p a.md", "echo hi 2>&1", "cat a.md > /dev/null", "cd /x && ls", "FOO=1 git status",
            "gh pr view 3", "gh api repos/x/y/pulls", "dqueue add --title x", "dqueue list",
            "watchdog.py start --title t --first-prompt p --frontend rex",
            "~/.claude/skills/watchdog/scripts/watchdog.py handoff --frontend rex", "watchdog.py whatsup",
            "rex session rename agentfiles", "rex window list", "rex whoami --json",
            "ssh slave 'git status'", "ssh -o BatchMode=yes slave 'ls ~/Developer; git log -1'",
            "ssh slave 'ps aux | ggrep claude'", "af inbox answer I-1 ok",
            "for f in a b; do cat $f; done", "bash -c 'git status; ls'", "git status && git log -1 | head -3",
        ], lambda r, c: self.assertPass(r, c))

    def test_commands_that_change_state_are_refused(self):
        self.table([
            "git pull --ff-only", "git commit -m x", "git push", "git checkout main", "git merge x",
            "git branch -D x", "git branch newbranch", "git stash", "git worktree add ../w", "git config user.name x",
            "git tag v1", "git remote add o u", "git diff --output=x.patch", "git -c core.pager=x log",
            "ln -s a b", "rm -rf x", "mv a b", "cp a b", "mkdir d", "chmod +x f", "touch f", "tee f",
            "brew install x", "make test", "pip install x", "npm install", "./bootstrap.sh", "bash ./bootstrap.sh",
            "af versions --record x", "af secret set k", "python3 x.py", "sed -i s/a/b/ f", "gsed -i.bak s/a/b/ f",
            "gfind . -delete", "find . -exec rm {} +", "gh pr merge 3", "gh api -X POST repos/x/y", "xargs rm",
            "rex run ls", "rex send x", "rex kill x", "watchdog.py init", "guard --install", "pipelinev2 start x",
            "ssh slave 'git pull'", "ssh slave 'rm -rf x'", "ssh slave 'echo x > f'", "ssh slave", "ssh -L 1:2:3 slave ls",
            "scp a slave:b", "bash -c 'git pull'", "bash script.sh", "eval ls", "$CMD", "ls $(rm x)", "ls `rm x`",
            "echo x > notes.md", "echo x >> src/main.py", "cat a | tee f", "echo x > $F",
            "install_watchdog_skill",
        ], lambda r, c: self.assertRefused(r, c))

    def test_one_write_part_refuses_the_whole_command(self):
        self.table(["git status; git pull", "ls && rm x", "git log | tee f", "cat a & mv a b",
                    "for f in a; do rm $f; done", "ls\nrm x", "git status || git pull --ff-only"],
                   lambda r, c: self.assertRefused(r, c))

    def test_the_watchdogs_own_files_may_be_written(self):
        mem = self.memory()
        self.table([
            f"cat > .claude/docs/prompts/task-prompt-20261215.md <<'EOF'\nbody with $(rm x) and > y\nEOF",
            f"cat > {self.proj}/docs/prompts/x-prompt-1.md <<'EOF'\nbody\nEOF",
            f"echo note >> {mem}/project_x.md", f"printf '%s' a > {self.proj}/s-handoff.md",
            "dqueue add --title 'a > b' | cat",
        ], lambda r, c: self.assertPass(r, c))

    def test_the_archive_commands_of_2026_12_15_pass(self):  # defect 2: refused in the watchdog session
        self.table([
            "cat > .claude/docs/prompts/archive-double-prefix-prompt-20261215.md <<'EOF'\nbody\nEOF",
            "W=~/.claude/skills/watchdog/scripts/watchdog.py; python3 $W archive --session 39f9edea --frontend rex --yes",
            "W=~/.claude/skills/watchdog/scripts/watchdog.py; python3 $W archive --session 39f9edea --frontend rex",
            "python3 ~/.claude/skills/watchdog/scripts/watchdog.py archive --session 39f9edea --keep-worktree --frontend rex --yes",
        ], lambda r, c: self.assertPass(r, c))

    def test_bypasses_found_by_the_verifier_are_refused(self):  # the independent verify of 2026-12-15
        self.table([
            "git remote -v add o http://x/y", "git remote -v set-url o u", "gh api x -XDELETE", "gh api --method=POST x",
            "gh api x -fa=b", "gh api x --input=f", "gsort -rno out.txt in.txt", "sort --compress-program=sh f",
            "sed -n 'w sedout.txt' f", "sed 's/a/b/w /tmp/out' f", "sed -e 's/a/b/;w x' f", "sed -n '1e echo hi' f",
            "sed 's/a/rm x/e' f", "gsed -f script f", "sed --in-place=.bak p f", "echo x <>x", "echo y {fd}>fdvar.txt",
            "ssh -o ProxyCommand=rm slave ls", "ssh -F /x slave ls", "ssh -L1:2:3 slave ls", "ssh -fN slave ls",
            "ssh $H ls", "ssh slave ''", "ssh slave 'dqueue add x'", "ssh slave 'watchdog.py start'",
            "GIT_EXTERNAL_DIFF=rm git diff", "GIT_PAGER=rm git log", "PATH=/tmp/evil ls", "export PATH=/tmp/evil:$PATH",
            "./ls", "/tmp/x/git status", "git log --ext-diff", "git cat-file --textconv x",
            "git grep -O sh foo", "af doctor --fix", "date -s x", "tail -f x",
            "gdate --set=x", "git config --get x --unset", "git config -l --rename-section a b", "rex hosts add x",
            "cat >a{b,c}-prompt-1.md", "echo x >a?-prompt-1.md", "rex session kill x", "rex window run x", "rex session new", "rex window close",
        ], lambda r, c: self.assertRefused(r, c))

    def test_safe_forms_still_pass(self):
        self.table(["gsed -n 1,5p a.md", "sed 's/a/b/g' f", "sed -n '$p' f", "git remote show origin",
                    "gh api repos/x/y", "ssh -o ConnectTimeout=5 -p 22 slave 'git status'", "/usr/bin/git status",
                    "$HOME/.claude/skills/watchdog/scripts/watchdog.py status", "~/.local/bin/dqueue list",
                    "rex window list", "rex session info", "tail -n 5 a.md"], lambda r, c: self.assertPass(r, c))

    def test_routing_tools_called_by_path_pass(self):  # defect of 2026-12-15: the form SKILL.md documents was refused
        self.table([
            "python3 ~/.claude/skills/watchdog/scripts/watchdog.py help",
            "python3 -I ~/.claude/skills/watchdog/scripts/watchdog.py start --title t --first-prompt p --frontend rex",
            "python3 $PWD/claude/skills/watchdog/scripts/watchdog.py note --session x --state working",
            "python3 $PWD/claude/skills/watchdog/scripts/watchdog.py board --json",
            "W=~/.claude/skills/watchdog/scripts/watchdog.py; python3 $W whatsup",
            "python3 ~/clone/claude/skills/watchdog/scripts/watchdog.py status", "$HOME/.claude/skills/watchdog/scripts/watchdog.py handoff --frontend rex",
            "~/clone/tools/dqueue/bin/dqueue list", "$PWD/tools/dqueue/bin/dqueue add --title x",
            "python3 claude/skills/watchdog/scripts/watchdog.py board", "python3 ./claude/skills/watchdog/scripts/watchdog.py note --state done",
            "./bin/af inbox add x", "bin/af inbox answer I-1 ok", "tools/dqueue/bin/dqueue list",
            "cmp a.md b.md", "git fetch", "git fetch origin", "git fetch --all -q", "git fetch origin main", "git branch --list '*question-row*'",
            "git branch -a", "git branch --contains abc", "git branch --merged main", "git branch", "pipelinev2 status x",
            "~/.claude/inbox/af inbox add --title x", "$HOME/.claude/inbox/af inbox answer I-1 ok",
            "~/.claude/inbox/af inbox add x", "A=~/.claude/inbox/af; $A inbox answer I-1 ok", "af inbox add x",
            "W=~/.claude/skills/watchdog/scripts/watchdog.py; python3 -I $W start --title t",
        ], lambda r, c: self.assertPass(r, c))

    def test_the_path_form_keeps_the_subcommand_rules(self):
        self.table([
            "python3 ~/.claude/skills/watchdog/scripts/watchdog.py init", "python3 ~/.claude/skills/watchdog/scripts/watchdog.py guard --install",
            "python3 /x/other.py status", "python3 -c 'print(1)'", "python3 -m http.server", "python3 ~/.claude/skills/watchdog/scripts/watchdog.py",
            "python3 $PWD/claude/skills/watchdog/scripts/watchdog.py status; rm x", "python3 ~/.claude/skills/watchdog/scripts/watchdog.py status > out.txt", "/x/y/notwatchdog.py status",
            "python3 $(echo /x)/watchdog.py status", "/tmp/bin/af inbox", "/tmp/skills/watchdog/scripts/watchdog.py status",
            "/tmp/tools/dqueue/bin/dqueue add", "~root/.local/bin/dqueue add", "$PWD/skills/watchdog/scripts/watchdog.py status",
            "python3 ~/.claude/skills/watchdog/scripts/../../../../tmp/x/watchdog.py status", "/a/../../tmp/x/bin/af inbox",
            "python3 $PWD/../x/claude/skills/watchdog/scripts/watchdog.py status",
            "python3 claude/skills/watchdog/scripts/../../../../x/watchdog.py status", "python3 x/claude/skills/watchdog/scripts/watchdog.py status", "/tmp/evil/af inbox add x", "./af inbox add x", "$X/af inbox add x", "~/.claude/inbox/af secret set k", "python3 /tmp/evil/watchdog.py status", "python3 ./watchdog.py status",
            "python3 watchdog.py status", "./dqueue add x", "/tmp/dqueue add x", "python3 $X/watchdog.py status",
            "$X/dqueue rm x", "W=/tmp/evil/watchdog.py; python3 $W status", "P=python3; $P /x/watchdog.py status",
            "true || W=~/.claude/skills/watchdog/scripts/watchdog.py; python3 $W status",
            "git fetch origin feat:main", "git fetch origin +main:main", "git fetch /tmp/evil", "git fetch file:///tmp/evil",
            "git fetch ext::sh", "ssh slave 'git fetch origin main:main'", "git branch new", "git branch -D x",
            "git branch -m a b", "git branch --list -D x", "pipelinev2 start x", "pipelinev2 merge x", "git fetch --upload-pack=sh origin", "git fetch --exec=x",
            "ssh slave 'python3 ~/.claude/skills/watchdog/scripts/watchdog.py start'", "./ls", "/tmp/x/git status",
        ], lambda r, c: self.assertRefused(r, c))

    def test_a_heredoc_with_expansion_into_an_own_file_is_refused(self):
        self.assertRefused(self.guard(self.bash("cat > a-prompt-1.md <<EOF\n$(rm x)\nEOF")))

    def test_a_redirect_after_cd_needs_an_absolute_path(self):
        self.assertRefused(self.guard(self.bash("cd /tmp && cat > a-prompt-1.md <<'EOF'\nx\nEOF")))

    def test_the_message_names_the_command_and_the_route(self):
        r = self.guard(self.bash("git pull --ff-only"))
        self.assertRefused(r)
        for part in ("git pull --ff-only", "rule 1", "work session", "sub-agent"):
            self.assertIn(part, r.stderr)

    def test_a_sub_agent_and_a_work_session_pass(self):
        self.assertPass(self.guard(self.bash("git pull", agent_id="a1")))
        self.live("data load #1a2b3c4d")
        self.assertPass(self.guard(self.bash("git pull")))

    def test_bad_input_passes(self):
        for data in ({**self.bash("x"), "tool_input": None}, {**self.bash("x"), "tool_input": {}},
                     {**self.bash("x"), "tool_input": {"command": 5}}):
            self.assertPass(self.guard(data))

    def test_a_command_that_cannot_be_read_is_refused(self):
        self.assertRefused(self.guard(self.bash("echo 'open quote")))


# The command forms the docs show must pass the guard: a drift here made the watchdog unable to route (2026-12-15).
REPO = SKILL.parents[2]
DOCS = ("claude/skills/watchdog/SKILL.md", "claude/skills/watchdog/rules.md", "tools/dqueue/skills/dqueue/SKILL.md")
NOT_ROUTING = ("init", "public", "guard", "dqueue record", "restore --title")  # forms of work, not of routing: refused
PLACEHOLDER = {"FRONT-END": "--frontend rex", "D<nn>": "D01", "D<mm>": "D02", "<I-id>": "I-1"}
W_PATH = "~/.claude/skills/watchdog/scripts/watchdog.py"


def doc_forms():
    import re
    out = {}
    for rel in DOCS:
        for m in re.finditer(r"`([^`\n]+)`", (REPO / rel).read_text(encoding="utf-8")):
            span = m.group(1).strip().replace("\\|", "|")
            if not span.startswith(("python3 $W ", "watchdog.py ", "dqueue ", "af inbox ")) or span == "dqueue init":
                continue
            form = span.split(" | ")[0]
            for k, v in PLACEHOLDER.items():
                form = form.replace(k, v)
            form = re.sub(r"\[[^\]]*\]", "", form).replace("…", "x").replace("...", "x")
            form = re.sub(r"<[^>]*>", "x", form)
            form = re.sub(r"(?<![$\w-])[A-Z]{1,5}\b", "x", form).replace("add|decide|default", "add")
            form = re.sub(r"\s+", " ", form).strip()
            out[form] = rel
    return out


class TestDocForms(Watchdog):
    maxDiff = None
    bash = TestBash.bash
    def forms(self):
        found = doc_forms()
        self.assertGreater(len(found), 20, "the doc parser found no forms")
        return found

    def test_every_documented_routing_form_passes_in_each_call_form(self):
        refused = []
        for form, rel in self.forms().items():
            if any(n in form for n in NOT_ROUTING):
                continue
            if form.startswith("python3 $W "):
                rest = form[len("python3 $W "):]
                calls = [f"python3 {W_PATH} {rest}", f"python3 -I {W_PATH} {rest}", f"python3 $HOME/.claude/skills/watchdog/scripts/watchdog.py {rest}",
                         f"python3 $PWD/claude/skills/watchdog/scripts/watchdog.py {rest}", f"W={W_PATH}; python3 $W {rest}",
                         f"watchdog.py {rest}"]
            elif form.startswith("af "):
                calls = [form, f"~/.claude/inbox/{form}", f"$HOME/.claude/inbox/{form}", f"A=~/.claude/inbox/af; $A {form[3:]}"]
            else:
                calls = [form]
            for call in calls:
                if self.guard(self.bash(call)).returncode != 0:
                    refused.append(f"{rel}: {call}")
        self.assertEqual(refused, [])

    def test_the_documented_substitution_forms_pass(self):
        found = []
        for rel in DOCS:
            text = (SKILL.parent.parent.parent / rel).read_text(encoding="utf-8")
            found += re.findall(r"`((?:D=\$\(dqueue|I=\$\(\$A|\$A )[^`]*)`", text)
        self.assertGreaterEqual(len(found), 3, found)
        for span in found:
            form = re.sub(r"<[^>]*>", "x", re.sub(r"\[[^\]]*\]", "", " ".join(span.split()))).replace("…", "x")
            call = f"A=~/.claude/inbox/af; D=D01; {form}"
            self.assertPass(self.guard(self.bash(call)), call)

    def test_the_forms_of_work_stay_refused(self):
        for form in ("init --local", "public", "guard --install --settings F"):
            self.assertRefused(self.guard(self.bash(f"python3 {W_PATH} {form}")), form)


# 25. the read-only gaps of 2026-12-16
class TestReadOnlyGaps(Watchdog):
    bash = TestBash.bash
    table = TestBash.table
    AF = "~/.claude/inbox/af"

    def passes(self, *rows):
        self.table(rows, lambda r, c: self.assertPass(r, c))

    def refused(self, *rows):
        self.table(rows, lambda r, c: self.assertRefused(r, c))

    def test_devicectl_reads_only(self):
        self.passes("xcrun devicectl list devices", "xcrun devicectl device info apps --device 00008101-ABC",
                    "xcrun devicectl device info apps --device x --bundle-id a.b | ggrep a")
        self.refused("xcrun devicectl device install app --device x a.app", "xcrun devicectl device uninstall app --device x a",
                     "xcrun devicectl device process launch --device x a", "xcrun devicectl device copy to --device x",
                     "xcrun devicectl list devices --json-output f", "xcrun devicectl list devices -j f",
                     "xcrun devicectl device info apps --device x --log-output=f", "xcrun simctl boot x", "xcrun rm x")

    def test_git_check_ignore(self):
        self.passes("git check-ignore -v .state/x", "git check-ignore a")
        self.refused("git check-ignore a; git add a")

    def test_awk_as_a_filter(self):
        self.passes("ps aux | awk '{print $2}'", "gawk -F: '{print $1}' f", "awk -v n=3 'NR==n' f",
                    "awk '$3 > 5' f", "awk '$3 >= 5 || /a|b/ {print $1}' f", "awk -F , '$1 > 0 {n++} END {print n}' f")
        self.refused("awk -i inplace '{print}' f", "awk -f prog.awk f", "awk '{system(\"rm x\")}' f",
                     "awk '{print > \"out\"}' f", "awk '{print $1 >> \"out\"}' f", "awk '{print \";\" > \"o\"}' f",
                     "awk '{print | \"sh\"}' f", "awk 'BEGIN{\"rm x\" | getline}'", "awk 'BEGIN{f=\"sys\" \"tem\"; @f(\"rm x\")}'",
                     "awk \"$P\" f", "awk --source '{}' f", "awk -E p f", "awk '{}' -i inplace", "awk $(cat p) f")

    def test_an_allowed_command_substitution(self):
        self.passes("echo $(git status)", "echo \"at $(date +%H)\"", "cat `ls`", "D=$(dqueue next-id)",
                    "git log $(git merge-base main HEAD)..HEAD", "git show \"$(git rev-parse --short HEAD)\"",
                    "ps -p $(pgrep claude)", "echo $(echo \"a)b\" $(pwd))",
                    f"A={self.AF}; D=$(dqueue next-id); I=$($A inbox add --type decision --ref $D --title \"t (x)\")",
                    "for f in $(ls); do cat $f; done")

    def test_a_refused_command_substitution(self):
        self.refused("ls $(rm x)", "ls `rm x`", "echo \"$(git pull)\"", "echo $(echo $(rm x))", "D=$(rm x)",
                     "$(echo rm) x", "git $(echo push)", "find . $(echo -delete)", "sort $(echo -o) a b",
                     "git log $(echo --output=x)", "gh api x $(echo -XPOST)", "echo x > $(echo f)", "PATH=$(pwd) ls",
                     "export $(cat f)", "cat <(rm x)", "echo $(ls", "echo `ls", "echo $(ls # )\nrm x)",
                     "cd /x; echo $(echo y > f)", "ssh slave \"ls $(rm x)\"")
        r = self.guard(self.bash("ls $(rm x)"))
        self.assertIn("a command substitution: not checked", r.stderr)

    def test_a_tool_path_in_a_variable(self):
        w = W_PATH
        self.passes(f"AF={self.AF}; $AF inbox list", f"W={w}; python3 $W board", f"cd /x; W={w}; python3 ${{W}} board",
                    f"W={w} && python3 $W board", f"A={self.AF}\n\"$A\" inbox list")
        self.refused(f"W={w}; true; W=rm; $W -rf x", "AF=/tmp/af; $AF inbox list", "$AF inbox list",
                     f"false && D=~/.local/bin/dqueue; $D rm x", f"D=~/.local/bin/dqueue | true; $D rm x",
                     f"if false; then\nD=~/.local/bin/dqueue\nfi; $D rm x", f"(D=~/.local/bin/dqueue); $D rm x",
                     f"D=~/.local/bin/dqueue; unset D; $D rm x", f"D=~/.local/bin/dqueue; read D; $D rm x",
                     f"D=~/.local/bin/dqueue; export D=; $D rm x", "printf -v PATH /tmp; ls")

    def test_rtk_is_the_inner_command(self):
        self.passes("rtk gh pr diff 93", "rtk gh pr checks 93", "rtk git status", "rtk ls -la", "rtk read a.md",
                    "rtk read a.md --max-lines 5 | head", "rtk grep -n x a.md", "rtk find . -name x", "rtk wc -l a")
        self.refused("rtk git push", "rtk gh pr merge 93", "rtk rm x", "rtk proxy rm x", "rtk test rm x",
                     "rtk err rm x", "rtk summary rm x", "rtk find . -delete", "rtk init -g", "rtk", "rtk read a > b")

    def test_bypasses_of_the_verify_of_2026_12_16(self):
        self.refused("awk $'BEGIN{\\x73ystem(\"rm x\")}'", "P='system(\"rm x\")'; awk \"BEGIN{$P}\"",
                     "P='{print > \"o\"}'; awk \" $P\" f", "awk -F$E '1' 'BEGIN{system(\"rm x\")}'",
                     "awk -v$E x=1 'BEGIN{system(\"rm x\")}'", "awk -F $E '1' 'BEGIN{system(\"rm x\")}'",
                     "gawk {-i,inplace,'{print}'} f", "echo \"$(echo ${x:-)} '\"' )\" ; rm x ; echo \\'",
                     "echo \"$(echo ${x#)} '\"' )\" ; rm x ; echo \\'",
                     "echo \"$(case x in x) echo '\"' ;; esac)\"; rm x; echo \\'",
                     "echo $(echo $'\\'' )", "file $(echo -C) -m x", "file -C -m x")
        self.passes("echo $(echo ${HOME})", "awk '{print $1}' *.log", "awk -F'|' '{print $1}' f", "file a.md",
                    "rtk ps aux", "rtk du -sh .", "rtk df -h")

    def test_bypasses_of_the_second_verify(self):
        d = "D=~/.local/bin/dqueue; "
        self.refused(d + "awk $D; rm x", d + "awk -F $D 'BEGIN{system(\"rm x\")}'",
                     "P='system(\"rm x\")'; awk \"BEGIN{ x=\\\"'\\\"; $P; y=\\\"'\\\" }\"",
                     "echo \"$(echo $\\\n{x:-)} '\"' )\" ; rm x ; echo \\'", "echo \"$\\\n(rm x)\"",
                     "echo \"$(c\\\nase x in x) echo '\"' ;; esac)\"; rm x; echo \\'", "file --compil -m x")
        self.passes("watchdog.py status \\\n --title x", "awk \"{print \\$1}\" f")

    def test_bypasses_of_the_third_verify(self):
        self.refused("awk \"BEGIN{sys\\\ntem(\\\"rm x\\\")}\"", "awk \"BEGIN{\\\"rm x\\\" | get\\\nline}\"",
                     "awk \"{pri\\\nnt > \\\"o\\\"}\" f", "find . \"-del\\\nete\"", "gh api x -\\\nXPOST",
                     "file -\\\nC -m x", "P='system(\"rm x\")'; bash -c \"awk 'BEGIN{$P}'\"",
                     "P='system(\"rm x\")'; ssh h \"awk 'BEGIN{$P}'\"")
        self.passes("ssh h \"echo $HOME\"", "ssh h \"ps aux | awk '{print}'\"", "bash -c 'awk \"{print}\" f'")

    def test_an_error_inside_the_guard_refuses(self):
        self.assertRefused(self.guard(self.bash("echo " + "$(" * 3000 + "ls" + ")" * 3000)))

    def test_gh_reads(self):
        self.passes("gh pr view 1", "gh pr diff 1", "gh pr list", "gh pr checks 1", "gh api repos/x/y")
        self.refused("gh api -iXPOST repos/x/y", "gh api x -if a=b")


# 19, 20, 24. install into one settings file
class TestInstall(Base):
    def setUp(self):
        super().setUp()
        self.settings = self.proj / ".claude/settings.local.json"
        self.settings.parent.mkdir()

    def install(self):
        return subprocess.run([sys.executable, str(SCRIPT), "guard", "--install", "--settings", str(self.settings)],
                              text=True, capture_output=True, env=self.env(), cwd=self.root)

    def entries(self):
        data = json.loads(self.settings.read_text())
        return [h for g in data["hooks"]["PreToolUse"] if g.get("matcher") == MATCHER for h in g["hooks"]]

    def backups(self):
        return sorted(self.settings.parent.glob("settings.local.json.bak-*"))

    def test_adds_the_hook_to_a_new_file(self):
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "added"), r.stderr)
        self.assertEqual([h["type"] for h in self.entries()], ["command"])

    def test_keeps_the_other_settings_and_hooks(self):
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other"}]}
        self.settings.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]},
                                             "hooks": {"PreToolUse": [other], "Stop": [{"hooks": []}]}}))
        self.assertEqual(self.install().returncode, 0)
        data = json.loads(self.settings.read_text())
        self.assertEqual(data["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(data["hooks"]["Stop"][0], {"hooks": []})  # the Stop hook of the question rows is added after it
        self.assertEqual(data["hooks"]["PreToolUse"][0], other)
        self.assertEqual(len(self.entries()), 1)

    def test_a_second_run_changes_nothing(self):
        self.install()
        before = self.settings.read_bytes()
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "present"), r.stderr)
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_invalid_json_is_left_alone(self):
        self.settings.write_text("{ not json")
        r = self.install()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("settings.local.json", r.stderr)
        self.assertEqual(self.settings.read_text(), "{ not json")

    def test_an_older_backup_is_never_overwritten(self):
        self.settings.write_text('{"model": "first"}\n')
        self.install()
        first = self.backups()
        self.assertEqual([p.read_text() for p in first], ['{"model": "first"}\n'])
        self.settings.write_text('{"model": "second"}\n')  # same day, an other edit
        self.install()
        self.assertEqual(sorted(p.read_text() for p in self.backups()),
                         ['{"model": "first"}\n', '{"model": "second"}\n'])

    def run_hook(self, home):
        self.install()
        command = self.entries()[0]["command"]
        return subprocess.run(["/bin/sh", "-c", command], input=json.dumps(self.payload(self.proj / "src/main.py")),
                              text=True, capture_output=True, env=self.env(HOME=str(home)), cwd=self.root)

    def test_the_installed_command_runs_the_guard(self):
        home = self.root / "home"
        (home / ".claude/skills").mkdir(parents=True)
        (home / ".claude/skills/watchdog").symlink_to(SKILL)
        self.live(WATCHDOG)
        self.assertRefused(self.run_hook(home))

    def test_the_hook_runs_through_the_launcher(self):  # the uv shebang of watchdog.py picks the Python (spec B3)
        self.assertIn('"$f" guard', HOOK_COMMAND)
        self.assertNotIn("python3", HOOK_COMMAND)

    def test_the_hook_runs_with_a_short_path(self):  # a hook may get PATH=/usr/bin:/bin
        home = self.root / "home"
        (home / ".claude/skills").mkdir(parents=True)
        (home / ".claude/skills/watchdog").symlink_to(SKILL)
        self.live(WATCHDOG)
        self.install()
        command = self.entries()[0]["command"]
        r = subprocess.run(["/bin/sh", "-c", command], input=json.dumps(self.payload(self.proj / "src/main.py")),
                           text=True, capture_output=True, env=self.env(HOME=str(home)),  # env(): PATH=/usr/bin:/bin
                           cwd=self.root)
        self.assertRefused(r)

    def test_an_old_guard_command_is_replaced_not_added(self):
        old = 'f="$HOME/.claude/skills/watchdog/scripts/watchdog.py"; [ ! -f "$f" ] || python3 "$f" guard'
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other"}]}
        self.settings.write_text(json.dumps({"hooks": {"PreToolUse": [
            other, {"matcher": MATCHER, "hooks": [{"type": "command", "command": old, "timeout": 10}]}]}}))
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "updated"), r.stderr)
        self.assertEqual([h["command"] for h in self.entries()], [HOOK_COMMAND])
        self.assertEqual(json.loads(self.settings.read_text())["hooks"]["PreToolUse"][0], other)
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual((self.install().stdout.strip()), "present")

    def test_a_guard_with_the_old_matcher_gets_bash(self):
        old = {"matcher": "Edit|Write|NotebookEdit", "hooks": [{"type": "command", "command": HOOK_COMMAND, "timeout": 10}]}
        self.settings.write_text(json.dumps({"hooks": {"PreToolUse": [old]}}))
        r = self.install()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "updated"), r.stderr)
        self.assertEqual([h["command"] for h in self.entries()], [HOOK_COMMAND])
        self.assertEqual(len(json.loads(self.settings.read_text())["hooks"]["PreToolUse"]), 1)
        self.assertEqual(self.install().stdout.strip(), "present")

    def test_a_missing_script_never_blocks(self):  # python3 exits 2 for a missing file, and 2 blocks the tool
        self.live(WATCHDOG)
        r = self.run_hook(self.root / "empty-home")
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)


class TestHelp(unittest.TestCase):
    def test_help_names_guard(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "help"], text=True, capture_output=True)
        self.assertRegex(r.stdout, r"(?m)^  guard ")


if __name__ == "__main__":
    unittest.main()
