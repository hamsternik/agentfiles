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
| 5. merge | builder | `pipelinev2 merge <slug> [--message M]` → `--no-ff` merge, push, worktree removed |
| 6. report | builder | one line: the slug, the verdict, the merge commit |

## The verifier (step 4)

Start a sub-agent (Agent tool, a cheaper model) that did not build the fix. Give it the defect and where it was found,
not your conclusion. Tell it: read `git diff main...fix/<slug>`, judge whether the repro is the reported scenario and
whether the fix is complete, run `verify`, read `repro-main.log` (the repro must fail on main for the real reason, not a
usage or import error), report the verdict line and any gap. It never edits, commits or merges.
A run longer than one shell call (about 10 min): the verifier starts `verify` in the background and waits.

## Rules

- `verify` refuses uncommitted changes and a verifier label equal to the builder. `merge` refuses a missing or failed
  verdict, and a branch or main that moved after the verdict (merge main into the branch, then verify again).
- A FAIL verdict: fix the cause (also a wrong repro command), record again, verify again. Never merge by hand.
- A PASS of `verify` is the owner's word for the merge and the push of that fix.
- Still ask the owner before a database write, a site request, a delete, a budget number or a requirement choice.
