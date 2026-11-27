# Import map: goose runtime (`imports/goose_harness/{install.sh,smoke,tests}`)

Written by the `adapters/cli` slice on 2026-11-27. It covers the goose *install
and test* side of the goose harness. Personas, recipes, checks, `coord` and the
working agreement are mapped by the content slices. The files came from
goose_agent@11c90591dfed (`harness/`), seeded as `imports/goose_harness/`;
slice 10 removed that copy, and the upstream commit is the durable source.

Every file gets one of these:

- a destination in this repo;
- "superseded by cps engine";
- "drop because …".

## Where goose looks, and what cps does now

The paths below are code facts from goose source (`crates/goose/src` in the
`goose_agent` fork, which changes no line under `crates/`). They are
cross-checked against goose-docs.ai. `adapters/goose.toml` is the cps form of
`install.sh`.

| What | goose reads (in order) | Source in goose | `install.sh` did | `adapters/goose.toml` does |
|---|---|---|---|---|
| Personas | project `.goose/agents` → `.claude/agents` → `.agents/agents`, then `~/.goose/agents` → `~/.agents/agents` → `<config>/agents` → `~/.claude/agents`; the first name wins | `agents/platform_extensions/summon.rs` `discover_filesystem_sources` | copy `*.md` → `~/.agents/agents` | **render** → project `.goose/agents` and global `~/.agents/agents`. Only `name` and `description` are kept, because goose passes `model` to the provider as a model ID (`summon.rs` `AgentMetadata`), so a tier like `deep` would fail |
| Recipes | `.`, `GOOSE_RECIPE_PATH`, `<config>/recipes`, `.goose/recipes`, `.agents/recipes`, `~/.agents/recipes` | `recipe/local_recipes.rs`, `summon.rs` | copy → `~/.agents/recipes` | project: nothing (goose reads `.agents/recipes`). Global: **copy**, `dir-per-item` → `~/.config/goose/recipes`, the sibling of the linked `~/.config/goose/skills`, so `{{recipe_dir}}/../skills` resolves (changed in slice 9) |
| Checks (`goose review`) | the project's `.agents/checks`, then `~/.config/goose/checks` → `~/.config/agents/checks` | `checks/mod.rs` `global_checks_dirs` | copy → `~/.config/goose/checks` | project: nothing. Global: **copy**, `dir-per-item` → `~/.config/goose/checks` |
| Skills | `.agents/skills` → `.goose/skills` → `.claude/skills`, then `~/.agents/skills` → `<config>/skills` → `~/.claude/skills` → `~/.config/agents/skills` | `skills/mod.rs` `all_skill_dirs_with_config` | (in the plugin) | project: nothing. Global: **link-dir** of the whole folder `~/.config/goose/skills` |
| Hooks and MCP | plugins in `~/.agents/plugins/<name>` (and `<repo>/.agents/plugins/<name>`) | `plugins/discovery.rs`, `plugins/mcp_servers.rs`, `hooks/mod.rs` | symlink the plugin dir, render `.mcp.json` | **render** a plugin → `~/.agents/plugins/cps` (`plugin.json`, `hooks/hooks.json`, `.mcp.json`) |
| Instructions | `CONTEXT_FILE_NAMES`, default `[".goosehints", "AGENTS.md"]`, from the git root down to the cwd. Globally, `<config>/<name>` for each of those, plus `~/.agents/AGENTS.md` | `hints/load_hints.rs` | copy the agreement into `<config>`, plus an `@include` block in `<config>/.goosehints` | project: nothing (goose reads the root `AGENTS.md` that other adapters link). Global: **copy** `.agents/AGENTS.md` → `~/.config/goose/AGENTS.md` |

### Why copy or render and not link

- **Files.** goose opens agent, recipe, check and skill files with
  `O_NOFOLLOW` (`skills/supporting_files.rs` `read_confined_file_with_hook`).
  `goose review` also skips any check whose `file_type()` isn't a regular file.
  So no goose entry is `link-file`. `tests/adapters/test_goose.py` asserts this.
- **Folders.** goose canonicalizes a discovery folder before opening anything
  in it, so a symlinked *folder* works
  (`checks/mod.rs` `allows_symlinked_global_check_directories`).
- **Skills are the exception for per-item links.** A per-item link such as
  `~/.config/goose/skills/x -> …/.agents/skills/x` canonicalizes outside every
  skill root, and `skills/mod.rs` `inferred_discoverable_skill_root` then
  refuses its supporting files. So skills link the whole folder, never per
  item.
- **Global hints.** A global hint file, and anything it `@`-includes, must
  canonicalize inside the config dir (`hints/import_files.rs`
  `sanitize_existing_path`). That's why the global `AGENTS.md` is a copy.
- **Project hints.** A project hint file only has to canonicalize inside the
  git root, so a symlinked root `AGENTS.md` is fine.

### Is a project entry needed?

**Agents: yes.** Recipes, checks, skills and instructions need no project
entry, because goose reads `.agents/{recipes,checks,skills}` and the root
`AGENTS.md` directly. Agents are the exception.

goose would also read `.agents/agents`, but with the raw `model: <tier>`. The
render to `.goose/agents` is searched first, so its translated copies
**shadow** the raw files on purpose.

**Shadowing risks.** The first name found wins, so watch for these:

- A same-named agent in `.claude/agents`, for example rendered by the Claude
  adapter with a Claude model alias, beats `.agents/agents`. It does not beat
  `.goose/agents`.
- Globally, a stale `~/.goose/agents/<name>.md` beats the cps copy in
  `~/.agents/agents`.
- `~/.agents/skills`, if another adapter links it, is read before
  `~/.config/goose/skills`. The content is the same, but `cps doctor` reports
  it as shadowed.

## File by file

### `install.sh`

| File | Fate |
|---|---|
| `install.sh` | **superseded by cps engine** (manifest, never-overwrite, prune, uninstall) plus `adapters/goose.toml` (the targets in the table above) |

These parts are dropped:

- **The hints `@include` block.** It's dropped because cps copies
  `.agents/AGENTS.md` to `~/.config/goose/AGENTS.md`, which goose loads by
  default. No marked block in a hand-edited `.goosehints` is needed.
- **The `harness-coord` uv tool install.** It's dropped because installing
  executables is not an adapter concern. The coord content slice owns it.

### `tests/`

| File | Fate |
|---|---|
| `tests/test_install.py` | **superseded by cps engine** tests for: idempotence, dry run, foreign files not overwritten, edited copies kept, unmodified copies updated, deleted sources pruned, and uninstall. The target paths and the "never a symlinked file" rule are now asserted in `tests/adapters/test_goose.py`. These tests are dropped: the hints-block tests (no block any more), the coord-CLI tests (not an adapter concern), the `GOOSE_PATH_ROOT`/`XDG_CONFIG_HOME` tests (the contract can't express them yet; see open items) and the shellcheck test (no shell script left) |
| `tests/test_goose_live.py` | **drop because** it tests the `plugin/agent-harness` scripts (`guard.py`, `claim_gate.py`, notify) and `install.sh`. Neither is in this import. The technique is worth reviving as a live check of the rendered `~/.agents/plugins/cps`: run real goose under a temp `HOME`, skip without `GOOSE_BIN`, and use `!cmd` to drive hooks with no model (open item) |
| `tests/fake_openai.py` | **drop because** only `test_goose_live.py` uses it. Bring it back with that live check |

### `smoke/`

| File | Fate |
|---|---|
| `smoke/run.sh` | **drop because** it drives `install.sh` and the BMAD recipes against a local llama.cpp model. That's a model benchmark, not config install. A cps smoke would be `cps install` into a sandbox `HOME`, then `goose run --recipe qa-check` (open item) |
| `smoke/README.md` | **drop because** it documents `run.sh` only |
| `smoke/RESULTS.md` | **drop because** it's a log of the 2026-11-04 run. Its one config finding (`--max-turns` doesn't reach delegates, so recipes pass `max_turns` per delegate call) already lives in the recipes |
| `smoke/make-toyrepo.sh` | **drop because** only `run.sh` uses it |
| `smoke/reqlog_watch.py` | **drop because** it's goose request-log timing tooling, unrelated to harness config. It stays in `goose_agent` |
| `smoke/transcript.py` | **drop because** it's a goose stream-json log viewer, unrelated to harness config. It stays in `goose_agent` |

**`smoke/fixtures/toyrepo/`:** every file below is dropped, because only
`run.sh` and `make-toyrepo.sh` use the fixture. cps uses
`tests/fixtures/agents_tree`.

- `smoke/fixtures/toyrepo/.gitignore`
- `smoke/fixtures/toyrepo/README.md`
- `smoke/fixtures/toyrepo/docs/architecture.md`
- `smoke/fixtures/toyrepo/docs/prd.md`
- `smoke/fixtures/toyrepo/docs/stories/1.1-subtract.md`
- `smoke/fixtures/toyrepo/pyproject.toml`
- `smoke/fixtures/toyrepo/src/toycalc/__init__.py`
- `smoke/fixtures/toyrepo/src/toycalc/calc.py`
- `smoke/fixtures/toyrepo/tests/test_calc.py`
- `smoke/fixtures/toyrepo/uv.lock`

## Open items

1. **`GOOSE_PATH_ROOT` and `XDG_CONFIG_HOME`.** These move `<config>` and the
   plugins dir. Contract targets are relative to `$HOME`, so cps assumes both
   are unset. Proposal: allow `${GOOSE_CONFIG}`-style placeholders in global
   targets.
2. **Project hooks and MCP for goose.** goose reads project plugins only from
   `<repo>/.agents/plugins/<name>`, which is inside the source of truth. Either
   allow a render target under `.agents/plugins/` (excluded from discovery as a
   source), or leave project hooks to the global plugin.
3. **Live goose check.** Bring `fake_openai.py` back, plus a `GOOSE_BIN`-gated
   test that the rendered plugin loads and that its PreToolUse hook blocks.
