# Import map: workflows

Where every workflow source under `imports/` went: commands, skills, goose
recipes, review checks and the brief template. This slice changed and deleted
nothing in `imports/`. Slice 10 removed the seed copy; wall3_agent@07e607ac0234 and
goose_agent@11c90591dfed (`harness/`) are the durable source of every file
cited here.

## The rule for the merged layout

- **A skill holds the procedure** (`.agents/skills/<name>/SKILL.md`). It is the
  portable form: Claude Code, Codex, Cursor, Gemini, Copilot and goose all read
  Agent Skills.
- **A command is a thin pointer** (`.agents/commands/<name>.md`) for runtimes
  with slash commands. It names its skill and adds at most a few guardrails.
  `tests/workflows/test_contract.py` fails if a command names no skill, names
  one that does not exist, or grows past 30 lines.
- **A goose recipe is a binding** (`.agents/recipes/<name>.yaml`), used where
  goose's parameters, `delegate` and `retry.checks` add something. A recipe
  backed by a skill reads `{{recipe_dir}}/../skills/<name>/SKILL.md` and adds
  only goose mechanics. `tests/workflows/test_recipes.py` fails if it stops
  pointing at its skill or grows past half the skill's length.
- **Personal and project names were generalised.** The owner's name became "the human";
  `bin/<cli>` became the CLI name (`slack`, `clickup`, `check-draft`,
  `inbox-rank`), which slice 7 provides; `.claude/<kind>/<name>` paths became
  "the `<name>` skill / agent / rule".

## Overlaps merged

| Workflow | Skill (procedure) | Command | Recipe | Sources merged |
|---|---|---|---|---|
| fan-out | `.agents/skills/fan-out/SKILL.md` + `agent-brief.md`, `backends.md`, `config.example.toml` | `.agents/commands/fan-out.md` | `.agents/recipes/fan-out.yaml` | wall3 `commands/fan-out.md`; goose `recipes/fan-out.yaml`; wall3 `templates/agent-brief.md`; the method (not the identifiers) of a private project's `fan-out` command |
| start-day | `.agents/skills/start-day/SKILL.md` | `.agents/commands/start-day.md` | `.agents/recipes/start-day.yaml` | wall3 `commands/start-day.md` (and the START mode of wall3's `day-cycle` agent, which held its procedure); goose `recipes/start-day.yaml` |
| end-day | `.agents/skills/end-day/SKILL.md` | `.agents/commands/end-day.md` | `.agents/recipes/end-day.yaml` | wall3 `commands/end-day.md` (and the END mode of `day-cycle`); goose `recipes/end-day.yaml` |
| qa-check | `.agents/skills/qa-check/SKILL.md` | `.agents/commands/qa-check.md` | `.agents/recipes/qa-check.yaml` | wall3 `commands/qa-check.md` (gates read from CI); goose `recipes/qa-check.yaml` (changed paths, verify-assertions, slow lane offered) |

## `imports/wall3_agent/.claude/commands/`

| Source | Destination | Notes |
|---|---|---|
| `README.md` | dropped | An index of `.claude/commands`. The command list is the folder itself, and the skill/command split is described above. |
| `build.md` | `.agents/skills/build/SKILL.md`, `.agents/commands/build.md` | Procedure moved to the skill. Agent tool steps kept, with a pointer to the fan-out skill's runtime table for other runtimes. |
| `catch-up.md` | `.agents/skills/catch-up/SKILL.md`, `.agents/commands/catch-up.md` | `allowed-tools` moved to the skill's frontmatter, with `bin/slack` → `slack`, `bin/clickup` → `clickup`. |
| `debug.md` | `.agents/commands/debug.md` | Already a thin wrapper over `systematic-debugging`; kept as a command with its checkpoints. |
| `end-day.md` | merged into end-day (table above) | |
| `fan-out.md` | merged into fan-out (table above) | |
| `inbox.md` | `.agents/commands/inbox.md` | Stays a thin delegation to the `inbox-triage` agent (slice 5), with a fallback for runtimes without subagents. |
| `plan.md` | `.agents/skills/plan/SKILL.md`, `.agents/commands/plan.md` | Procedure moved to the skill; planner dispatch made runtime-neutral. |
| `qa-check.md` | merged into qa-check (table above) | |
| `reply.md` | `.agents/skills/reply/SKILL.md`, `.agents/commands/reply.md` | Procedure moved to the skill. The send protocol (dry run, sha256, `--confirm --expect-sha256`) is unchanged. |
| `start-day.md` | merged into start-day (table above) | |

## `imports/wall3_agent/.claude/skills/`

| Source | Destination | Notes |
|---|---|---|
| `README.md` | dropped | An index of `.claude/skills`; the folder is the index. |
| `concerns-pass/SKILL.md` | `.agents/skills/concerns-pass/SKILL.md` | Paths and names generalised. |
| `reply-voice/SKILL.md` | `.agents/skills/reply-voice/SKILL.md` | Still reads `docs/voice/VOICE.md` in the target project; `check-draft` by CLI name. |
| `subagent-briefs/SKILL.md` | `.agents/skills/subagent-briefs/SKILL.md` | Points at the fan-out skill's `agent-brief.md`. |
| `systematic-debugging/SKILL.md` | `.agents/skills/systematic-debugging/SKILL.md` | Paths and names generalised. |
| `tdd-mutation-check/SKILL.md` | `.agents/skills/tdd-mutation-check/SKILL.md` | Paths and names generalised. |
| `thread-context/SKILL.md` | `.agents/skills/thread-context/SKILL.md` | Message schema path replaced by "the schema the clients emit". |

## `imports/wall3_agent/templates/`

| Source | Destination | Notes |
|---|---|---|
| `agent-brief.md` | `.agents/skills/fan-out/agent-brief.md`; `templates/agent-brief.md` is a relative symlink to it | Merged with the goose fan-out brief and the private project's brief: adds a Coordination block (batch, backend, claim reference, re-read claims before the first edit and before the push), shared resources, and a Questions field. It lives in the skill folder so it travels with the skill when a runtime links or copies `skills/`. |

## `imports/goose_harness/recipes/`

| Source | Destination | Notes |
|---|---|---|
| `README.md` | dropped | Parameters now live in each recipe, the procedures in the skills, and the goose limits it documented are in the fan-out skill ("goose specifics") and the recipes' own instructions. Install via `install.sh` is replaced by `cps`. |
| `bmad-plan.yaml` | `.agents/recipes/bmad-plan.yaml` | Unchanged. Delegates to the analyst, pm and architect personas (slice 5). |
| `bmad-shard.yaml` | `.agents/recipes/bmad-shard.yaml` | Unchanged. Still calls the `agent-harness_clickup__*` MCP tools (see open items). |
| `bmad-story.yaml` | `.agents/recipes/bmad-story.yaml` | One description changed: the coord CLI path is now a placeholder. Still calls the `agent-harness_coord__*` and `agent-harness_clickup__*` MCP tools. |
| `end-day.yaml` | `.agents/recipes/end-day.yaml` | Rewritten as a binding of the end-day skill. `clickup_list` dropped: the backend comes from `.agents/config/fan-out.toml`. |
| `fan-out.yaml` | `.agents/recipes/fan-out.yaml` | Rewritten as a binding of the fan-out skill. `claim_channel` replaced by `backend`; `gate_command` now optional (`ci`). MCP calls replaced by the skill's shell commands; `delegate` calls and turn caps kept. |
| `qa-check.yaml` | `.agents/recipes/qa-check.yaml` | Rewritten as a binding of the qa-check skill. `gate_command` now optional (`ci`). |
| `start-day.yaml` | `.agents/recipes/start-day.yaml` | Rewritten as a binding of the start-day skill. `claim_channel` and `clickup_list` replaced by the config file; `since` added. |
| `tests/recipe_schema.py` | `tests/workflows/recipe_schema.py` | Unchanged apart from docstrings and one `if` merged for ruff. |
| `tests/test_recipes.py` | `tests/workflows/test_recipes.py` | Paths moved to `.agents/`. MCP-tool checks kept for the bmad recipes; for the skill-backed recipes they became "points at its skill, stays thin, calls no MCP tools", and the rules they asserted are now asserted in the skills. Added backend and config checks. The persona and MCP-server cross-checks look in `.agents/agents/`, `clients/` and `tools/`, and skip until those slices merge. |
| `tests/test_goose_live.py` | `tests/workflows/test_goose_live.py` (recipe part) | Kept: `goose recipe validate`, `--explain`, `--render-recipe`, refusal without required params. Dropped: the `mcp-probe` server checks (they test slice 7's servers and belong with them) and the post-`install.sh` discovery checks (`install.sh` is replaced by `cps`; discovery belongs in the goose adapter's tests). Skips unless `GOOSE_BIN` is set. |
| `tests/goose_validate.sh` | `tests/workflows/goose_validate.sh` | No longer syncs the coord and client projects, which the trimmed test does not use. |

## `imports/goose_harness/checks/`

| Source | Destination | Notes |
|---|---|---|
| `missing-tests-in-diff.md` | `.agents/checks/missing-tests-in-diff.md` | Unchanged; frontmatter already has `name` (= stem), `description`, `severity-default`. |
| `scope-creep.md` | `.agents/checks/scope-creep.md` | Unchanged. |
| `unsourced-numbers.md` | `.agents/checks/unsourced-numbers.md` | Unchanged. |
| `vacuous-assertions.md` | `.agents/checks/vacuous-assertions.md` | Unchanged. The qa-check skill now uses it for its test scan. |

## Read but not imported

| Source | What was taken |
|---|---|
| A private project's `.claude/commands/fan-out.md` (outside this repo) | The method only: continuous run with a standing authority, claims before the board moves, completion as a reply to the claim, re-reading claims before the first edit and before the push, the shared-resources table, waves capped at 10. Its tracker, channel, lane, database and package-manager specifics were not copied. |
