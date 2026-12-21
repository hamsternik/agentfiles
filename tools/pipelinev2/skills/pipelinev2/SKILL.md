---
name: pipelinev2
description: The fix pipeline for any git project — a found defect goes into its own worktree, gets a fix with tests, is checked by an independent verifier (a sub-agent that did not build it), and is merged into main only on a pass — run with the `pipelinev2` CLI (agentfiles tools/pipelinev2). Use when a session finds a defect that needs a code fix, when the owner says "pipeline", "pipelinev2", "verify the fix", "merge the fix", or when a technical fix would otherwise wait for a "go". Ask the owner only for a domain or requirement gap.
---

# pipelinev2: found defect → worktree fix → independent verify → merge

Reference: agentfiles `tools/pipelinev2/README.md`. The CLI enforces the order; do not do its steps by hand.

## Steps

| Step | Who | Command |
|---|---|---|
| 1. worktree | builder | `pipelinev2 start <slug> --by <builder>` → `.claude/worktrees/<slug>` on `fix/<slug>` from main |
| 2. fix | builder | echo the test use cases, write tests that fail, fix, commit in the worktree |
| 3. record | builder | `pipelinev2 repro <slug> --file <new test> ... -- <cmd>` (must FAIL on main); `pipelinev2 suite <slug> -- <cmd>` per suite |
| 4. verify | an independent sub-agent | `pipelinev2 verify <slug> --verifier <its own label> --scenario "<its own words>"` |
| 5. finish | builder | `pipelinev2 merge <slug> [--message M]` → local `--no-ff` merge, worktree removed, main NOT pushed. Add `--push` only after the owner's push word in your window. In a PR project: the same command opens a pull request (see "Finish mode") |
| 6. report | builder | one line: the slug, the verdict, the merge commit and "pushed" or "not pushed" (or the PR link) |

## The verifier (step 4)

Start a sub-agent (Agent tool, a cheaper model) that did not build the fix. Give it the defect and where it was found,
not your conclusion. Tell it: read `git diff main...fix/<slug>`, judge whether the repro is the reported scenario and
whether the fix is complete, run `verify`, read `repro-main.log` (the repro must fail on main for the real reason, not a
usage or import error), report the verdict line and any gap. It never edits, commits or merges.
A run longer than one shell call (about 10 min): the verifier starts `verify` in the background and waits.

## Finish mode

Push policy is per project, in its CLAUDE.md. The project states the mode for the tool in `.agent/project.yaml`:

    pipelinev2_finish: pr        # pull request for every change; no line or `merge`: merge into the local main

`merge` never pushes by itself. Its output says that main is not pushed and names the push command. The owner's word to
merge is not his word to push. A push of main also publishes the unpushed commits of other sessions: tell him the count.

With `pr`, `merge` (or `pipelinev2 pr <slug> [--message M]`) runs the same checks, pushes `fix/<slug>`, runs
`gh pr create --base main` with the verdict line in the body, and never touches main. That branch push is part of the mode;
`--push` changes nothing there. The worktree is removed only after the PR exists. A `gh` or push failure exits 1 and keeps the worktree. Report the PR link.

## Rules

- `verify` refuses uncommitted changes and a verifier label equal to the builder. `merge` and `pr` refuse a missing or failed
  verdict and a branch that moved after it. Main that moved after it: when its new commits touch no file of the
  branch, `merge` merges main into the branch and runs the checks again itself (at most 3 times); else verify again.
- A FAIL verdict: fix the cause (also a wrong repro command), record again, verify again. Never merge by hand.
- Still ask the owner before a database write, a site request, a delete, a budget number or a requirement choice.
