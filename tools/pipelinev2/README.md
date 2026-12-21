# pipelinev2

The fix pipeline of a git project: `start` → fix with tests → `repro` / `suite` → an independent `verify` → `merge`.
Standard library only, Python 3.9+. The launcher runs through `uv` on the Python of its header (like dqueue).

Users: any session that finds a defect (skill `pipelinev2`, `skills/pipelinev2/SKILL.md`). First used in shelf-crawl
(2026-12-14: D115 Kroger no_catalog, Albertsons crash handlers, the browser record, the `--channel` flag).

## Layout

```
tools/pipelinev2/
├── README.md
├── .gitignore
└── skills/pipelinev2/
    ├── SKILL.md            # the skill (linked to ~/.claude/skills/pipelinev2 by install_watchdog_skill)
    └── scripts/            # the CLI: bin/pipelinev2 (linked to ~/.local/bin/pipelinev2), the package pipelinev2/, tests/
```

## Commands

`pipelinev2 --help` and the docstring of `pipelinev2/__main__.py`. Exit codes: 0 ok, 1 verdict fail / push fail
(`merge --push`: the local merge stays), 2 refused.

## Finish mode

`merge` is the default: `--no-ff` merge into the local main. It does not push: the output says so and names the push
command. `merge --push` also pushes main, only on the owner's word (D18, 2026-12-21); with no upstream it is refused
before the merge. A project with the line `pipelinev2_finish: pr` in its
`.agent/project.yaml` (read from the repo folder, else from `main`) finishes with a pull request instead: `merge` calls
`pipelinev2 pr <slug>`, which makes the same checks (pass verdict, independent verifier, branch and main not moved),
pushes `fix/<slug>` to the remote of main, runs `gh pr create --base main --head fix/<slug>` (the body carries the
verdict line), and never touches main (also with `--push`). The worktree goes only after the PR exists; the local
branch stays. Other values of the key are refused. The project's CLAUDE.md names the mode in its push-policy line.

What uses the network: `merge` fetches (it refuses when origin/main has commits that main has not); `merge --push` pushes
main once, with no retry; `pr` pushes `fix/<slug>`. `start`, `repro`, `suite`, `verify`, `status` and the re-check after
main moved never fetch or push.

## State

`<git common dir>/pipelinev2/<slug>/`: `state.json` (builder, branch, repro, suites), `verdict.json`, the logs.
It is inside `.git/`, so it is shared by all worktrees of the clone and never committed. `verify` runs in temporary
detached checkouts there (`run-main`, `run-branch`) and removes them; the shared checkout is never used for a run.

## Tests

    cd tools/pipelinev2/skills/pipelinev2/scripts && python3 -m unittest discover -s tests

44 tests (`test_pr_mode.py`: PR mode, with a stub `gh`; `test_merge_push.py`: the push flag) on throwaway repos with a bare origin (no network).
