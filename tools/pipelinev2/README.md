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

`pipelinev2 --help` and the docstring of `pipelinev2/__main__.py`. Exit codes: 0 ok, 1 verdict fail / push fail,
2 refused.

## State

`<git common dir>/pipelinev2/<slug>/`: `state.json` (builder, branch, repro, suites), `verdict.json`, the logs.
It is inside `.git/`, so it is shared by all worktrees of the clone and never committed. `verify` runs in temporary
detached checkouts there (`run-main`, `run-branch`) and removes them; the shared checkout is never used for a run.

## Tests

    cd tools/pipelinev2/skills/pipelinev2/scripts && python3 -m unittest discover -s tests

16 use cases on throwaway repos with a bare origin (no network).
