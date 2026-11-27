# Import map: root files

Slice 10 (`chore/remove-imports`). The root-level files of the two harnesses
that no content slice owned, found unmapped by `scripts/check_import_map.py`.
`W` is wall3_agent@07e607ac0234 and `G` is goose_agent@11c90591dfed
`harness/`. Both were seeded under `imports/wall3_agent/` and
`imports/goose_harness/`; those upstream commits are now the durable source.

| Source | Destination | Notes |
|---|---|---|
| W `README.md` | superseded by `README.md` | Token setup and `whoami` checks: `clients/slack/README.md`, `clients/clickup/README.md`. Safety model: `.agents/rules/messaging-safety.md` (approval, untrusted content), `.agents/hooks/README.md` (what `outbound_guard.py` guarantees and its limits), `.agents/rules/secrets-and-public-repo.md`, `.agents/rules/git-workflow.md`. Command table: `.agents/commands/`. Dropped because they describe wall3 only: the layout table (wall3's tree; this repo's layout is set by `docs/adapter-contract.md`), the owner's name, the clone URL, the `permissions.ask` layer (no permissions slot in the contract; see `clients-hooks.md`) and the pyright gate line (deferred below). |
| W `LICENSE` | superseded by `LICENSE` | Byte-identical Apache-2.0 text (`diff -q` reports no difference). |
| W `.gitignore` | ported into `.gitignore` | Added `exports/`, `.claude/settings.local.json` and `.claude/worktrees/`, which the root file lacked. Dropped: `*.py[cod]` (root has `*.pyc`; nothing here writes `.pyo` or `.pyd`), `**/.venv/` (root `.venv/` already matches at any depth), `.pyright/` (no pyright here). |
| W `pyproject.toml` | dropped, except the deferred lines below | A `package = false` dev environment for wall3's hooks and scripts; `pyproject.toml` is the root project here. `jsonschema` moved to the PEP 723 header of `scripts/check_message_contract.py`. `--import-mode=importlib` is not needed: the suite passes under the default mode. The `<3.13` Python cap is dropped (`>=3.12` here). |
| W `pyproject.toml` `[tool.ruff.lint] select` | deferred: enable `select = ["E", "F", "I", "UP", "B"]` | The root uses ruff's default rules. With wall3's set, `ruff check` reports 10 E501 lines in `src/cps_harness/adapters.py` and `tests/` files other slices own; enabling it means fixing those first. |
| W `pyproject.toml` `[tool.pyright]` | deferred: a pyright gate over `.agents/hooks`, `scripts` and `tests` | wall3 ran pyright `standard` on its hooks, scripts and tests. No gate here runs a type checker; adding one is a new dependency and a CI step. |
| W `uv.lock` | dropped | The lock of wall3's dev environment; `uv.lock` is regenerated from the root `pyproject.toml`. |
| W `docs/voice/VOICE.md` | ported to `templates/VOICE.md` | The unfilled voice-guide template the `reply-voice` skill detects by its `STATUS: TEMPLATE` line. The owner's name became "the owner"; paths now name skills and CLIs, not wall3 files. A project copies it to `docs/voice/VOICE.md`. |
| G `.gitignore` | dropped | Its only specific entry, `plugin/agent-harness/.mcp.json`, ignored a file `install.sh` rendered with an absolute path; cps renders the goose plugin to `~/.agents/plugins/cps`, outside the repo, and `.agents/mcp.json` uses repo-relative paths. `__pycache__/` and `.pytest_cache/` are already in `.gitignore`. |
