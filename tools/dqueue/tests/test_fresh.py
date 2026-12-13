"""Use cases 17-31: the freshness check between 2 machines. Reads (--fresh, from shelf-crawl status.py section 1b,
its QueueSource cases 01-12) and writes (decision 6: a write on an outdated file is refused).

Each test has a bare upstream, "other" (the writer machine, it pushes) and "local" (where dqueue runs). HOME is the
temporary folder, so the ssh fallback reads ~/local/docs/decisions/queue.md. ssh and a hanging git are stubs in PATH."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from common import queue, row, run

QPATH = Path("docs/decisions/queue.md")
BASE_TEXT = queue(row("D10", "2026-11-20", "first decision"), row("D11", "2026-11-20", "second decision"))


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.t = Path(self._td.name).resolve()
        self.remote, self.other, self.local = self.t / "remote.git", self.t / "other", self.t / "local"
        self.bin, self.ssh_log = self.t / "bin", self.t / "ssh.log"
        self.bin.mkdir()
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.other)], check=True, capture_output=True)
        self.ident(self.other)
        self.put(self.other, BASE_TEXT)
        git(self.other, "add", "-A"); git(self.other, "commit", "-q", "-m", "queue"); git(self.other, "push", "-q", "origin", "HEAD:main")
        subprocess.run(["git", "clone", "-q", str(self.remote), str(self.local)], check=True, capture_output=True)
        self.ident(self.local)
        self.q = self.local / QPATH

    def tearDown(self):
        self._td.cleanup()

    @staticmethod
    def ident(repo):
        git(repo, "config", "user.email", "t@example.invalid"); git(repo, "config", "user.name", "t")

    @staticmethod
    def put(repo, text):
        p = repo / QPATH
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def push_queue(self, text):
        self.put(self.other, text)
        git(self.other, "commit", "-q", "-am", "queue change"); git(self.other, "push", "-q", "origin", "HEAD:main")

    def newer_upstream(self):
        self.push_queue(BASE_TEXT.replace(row("D11", "2026-11-20", "second decision"),
                                          row("D11", "2026-11-20", "second decision", status="decided 2026-11-21: A")
                                          + row("D12", "2026-11-21", "third decision")))

    def break_remote(self):
        git(self.local, "remote", "set-url", "origin", str(self.t / "gone.git"))

    def stub(self, name, body):
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(0o755)

    def fake_ssh(self, text=None, fail=False):
        self.stub("ssh", f'echo "$@" >> "{self.ssh_log}"\n' + ("exit 255\n" if fail else f"cat <<'EOF'\n{text}EOF\n"))

    def hang(self, name):
        """ssh always sleeps; git sleeps only for a fetch (in a child process, as a real fetch does)."""
        wait = "sleep 20; exit 1"
        if name == "ssh":
            self.stub("ssh", wait + "\n")
        else:
            self.stub("git", f'for a in "$@"; do if [ "$a" = fetch ]; then {wait}; fi; done\n'
                             f'exec "{shutil.which("git")}" "$@"\n')

    def ssh_calls(self):
        return self.ssh_log.read_text() if self.ssh_log.exists() else ""

    def dq(self, *args, ssh=None, cwd=None, timeout=None, file=None):
        pre = ["--file", str(file or self.q)] + (["--ssh", ssh] if ssh else [])
        env = {"HOME": str(self.t)}
        if timeout:
            env["DQUEUE_TIMEOUT"] = str(timeout)
        return run(*pre, *args, cwd=cwd or self.t, path_first=self.bin, env=env)

    def listed(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        return [x.split()[0] for x in r.stdout.splitlines()]


class FreshRead(Base):
    def test_17_same_as_upstream_lists_the_local_rows_up_to_date(self):
        r = self.dq("--fresh", "list")
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("queue: up to date with origin/main", r.stderr)

    def test_18_a_newer_upstream_row_is_listed_and_nothing_local_changes(self):
        self.newer_upstream()
        before, head = self.q.read_bytes(), git(self.local, "rev-parse", "HEAD")
        r = self.dq("--fresh", "list")
        self.assertIn("D12", self.listed(r))
        self.assertIn("outdated", r.stderr)
        self.assertEqual(self.q.read_bytes(), before)
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.local, "status", "--porcelain"), "")

    def test_19_a_row_decided_upstream_is_not_listed(self):
        self.newer_upstream()
        self.assertNotIn("D11", self.listed(self.dq("--fresh", "list")))

    def test_20_an_uncommitted_local_edit_wins(self):
        self.newer_upstream()
        self.q.write_text(BASE_TEXT.replace(row("D11", "2026-11-20", "second decision"),
                                            row("D11", "2026-11-20", "second decision") + row("D13", "2026-11-22", "mine")))
        r = self.dq("--fresh", "list")
        self.assertEqual(self.listed(r), ["D10", "D11", "D13"])
        self.assertIn("local changes", r.stderr)

    def test_20_a_local_commit_not_pushed_wins(self):
        self.newer_upstream()
        self.q.write_text(BASE_TEXT + "\n")
        git(self.local, "commit", "-q", "-am", "local queue")
        r = self.dq("--fresh", "list")
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("not pushed", r.stderr)

    def test_21_fetch_fails_the_rows_come_over_ssh_from_the_same_path(self):
        self.break_remote()
        self.fake_ssh(queue(row("D10", "2026-11-20", "first decision"), row("D14", "2026-11-23", "over ssh")))
        r = self.dq("--fresh", "list", ssh="host-x")
        self.assertEqual(self.listed(r), ["D10", "D14"])
        self.assertIn("read over ssh host-x", r.stderr)
        self.assertIn("host-x", self.ssh_calls())
        self.assertIn("~/local/docs/decisions/queue.md", self.ssh_calls())

    def test_21_fetch_works_ssh_is_never_called(self):
        self.fake_ssh(BASE_TEXT)
        self.dq("--fresh", "list", ssh="host-x")
        self.assertEqual(self.ssh_calls(), "")

    def test_22_fetch_and_ssh_fail_list_the_local_rows_with_a_warning(self):
        self.break_remote()
        self.fake_ssh(fail=True)
        r = self.dq("--fresh", "list", ssh="host-x")
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("fetch and ssh failed", r.stderr)

    def test_22_fetch_fails_and_no_ssh_host(self):
        self.break_remote()
        r = self.dq("--fresh", "list")
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("fetch failed", r.stderr)

    def test_23_no_git_repo(self):
        plain = self.t / "plain" / "queue.md"
        plain.parent.mkdir()
        plain.write_text(BASE_TEXT)
        r = self.dq("--fresh", "list", file=plain)
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("no upstream", r.stderr)

    def test_24_a_fetch_over_the_time_limit_is_stopped(self):
        self.hang("git")
        start = time.monotonic()
        r = self.dq("--fresh", "list", timeout=2)
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("fetch failed", r.stderr)

    def test_24_an_ssh_call_over_the_time_limit_is_stopped(self):
        self.break_remote()
        self.hang("ssh")
        start = time.monotonic()
        r = self.dq("--fresh", "list", ssh="host-x", timeout=2)
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("fetch and ssh failed", r.stderr)

    def test_25_a_list_without_fresh_never_fetches(self):
        self.newer_upstream()
        self.hang("git")
        self.fake_ssh(BASE_TEXT)
        start = time.monotonic()
        r = self.dq("list", ssh="host-x")
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertNotIn("queue:", r.stderr)
        self.assertEqual(self.ssh_calls(), "")

    def test_26_an_absolute_file_works_from_any_folder(self):
        self.newer_upstream()
        elsewhere = self.t / "elsewhere"
        elsewhere.mkdir()
        r = self.dq("--fresh", "list", cwd=elsewhere)
        self.assertIn("D12", self.listed(r))
        r = self.dq("--fresh", "list", cwd=self.local / "docs")
        self.assertIn("D12", self.listed(r))


class FreshWrite(Base):
    WRITES = (("add", "--title", "new one", "--item", "x", "--default", "A"), ("decide", "D10", "B"),
              ("default", "D10"), ("close",))

    def test_27_every_write_on_an_outdated_file_is_refused(self):
        self.newer_upstream()
        before = self.q.read_bytes()
        for args in self.WRITES:
            with self.subTest(cmd=args[0]):
                r = self.dq(*args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("outdated", r.stderr)
                self.assertEqual(self.q.read_bytes(), before)

    def test_28_no_fresh_writes_anyway(self):
        self.newer_upstream()
        r = self.dq("--no-fresh", "decide", "D10", "B")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decided 2026-11-26: B", self.q.read_text())

    def test_29_an_up_to_date_file_is_written(self):
        r = self.dq("decide", "D10", "B")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("outdated", r.stderr)
        self.assertIn("decided 2026-11-26: B", self.q.read_text())

    def test_29_an_uncommitted_local_edit_is_written(self):
        self.newer_upstream()
        self.q.write_text(BASE_TEXT + "\n")
        r = self.dq("decide", "D10", "B")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_30_fetch_fails_with_no_ssh_the_write_goes_on_with_a_warning(self):
        self.break_remote()
        r = self.dq("decide", "D10", "B")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("queue:", r.stderr)
        self.assertIn("fetch failed", r.stderr)

    def test_30_no_git_repo_the_write_goes_on_with_a_warning(self):
        plain = self.t / "plain" / "queue.md"
        plain.parent.mkdir()
        plain.write_text(BASE_TEXT)
        r = self.dq("decide", "D10", "B", file=plain)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no upstream", r.stderr)

    def test_31_fetch_fails_and_the_ssh_text_differs(self):
        self.break_remote()
        before = self.q.read_bytes()
        self.fake_ssh(BASE_TEXT.replace("second decision", "second decision, changed"))
        r = self.dq("decide", "D10", "B", ssh="host-x")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("outdated", r.stderr)
        self.assertEqual(self.q.read_bytes(), before)

    def test_31_fetch_fails_and_the_ssh_text_is_the_same(self):
        self.break_remote()
        self.fake_ssh(BASE_TEXT)
        r = self.dq("decide", "D10", "B", ssh="host-x")
        self.assertEqual(r.returncode, 0, r.stderr)



# A2 (spec 6a): a local-only queue (.dqueue/queue.local.md, ignored by .dqueue/.gitignore) has no upstream. Each clone owns
# its queue: a write never compares; --fresh reads the local file, or with --ssh HOST the copy on HOST.
class LocalOnly(Base):
    def setUp(self):
        super().setUp()
        d = self.local / ".dqueue"
        d.mkdir()
        (d / "config.toml").write_text("# dqueue\n")
        (d / ".gitignore").write_text("*.local.*\n")
        self.lq = d / "queue.local.md"
        self.lq.write_text(BASE_TEXT)
        self.newer_upstream()  # the tracked queue upstream changes: it must not matter for the local queue

    def test_a_write_has_no_check_and_no_warning(self):
        r = self.dq("decide", "D10", "yes", file=self.lq)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("queue:", r.stderr)
        self.assertIn("decided 2026-11-26: yes", self.lq.read_text())

    def test_fresh_without_ssh_reads_the_local_file(self):
        r = self.dq("--fresh", "list", file=self.lq)
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("queue: local-only queue", r.stderr)

    def test_fresh_with_ssh_reads_the_copy_on_the_host(self):
        self.fake_ssh(queue(row("D10", "2026-11-20", "first decision"), row("D20", "2026-11-25", "slave row")))
        r = self.dq("--fresh", "list", ssh="host-x", file=self.lq)
        self.assertEqual(self.listed(r), ["D10", "D20"])
        self.assertIn("local-only queue, read over ssh host-x", r.stderr)
        self.assertIn("~/local/.dqueue/queue.local.md", self.ssh_calls())
        self.assertEqual(self.lq.read_text(), BASE_TEXT)

    def test_fresh_with_a_failed_ssh_reads_the_local_file_with_a_warning(self):
        self.fake_ssh(fail=True)
        r = self.dq("--fresh", "list", ssh="host-x", file=self.lq)
        self.assertEqual(self.listed(r), ["D10", "D11"])
        self.assertIn("ssh host-x failed", r.stderr)


if __name__ == "__main__":
    unittest.main()
