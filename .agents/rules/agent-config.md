---
description: Editing .agents/ - frontmatter contract, model tiers not vendor IDs, runtime-neutral wording, agent section layout, edit sources not rendered copies.
globs: [".agents/**", "AGENTS.md", "CLAUDE.md", "GEMINI.md"]
always: false
---

# Editing agent configuration

`.agents/` is the only source of truth. Runtime folders (`.claude/`,
`.cursor/`, `.codex/`, `.goose/` and the rest) are links or renders made by
`cps sync`. **Never hand-edit a rendered copy**: edit the source, then run
`cps sync`; `cps doctor` reports stale and hand-edited copies. The binding
spec is `docs/adapter-contract.md` in the cps repo.

## Frontmatter

- **agents/<name>.md**: `name` (kebab-case, equal to the file stem),
  `description`, optional `tools` (a YAML list in Claude Code spelling:
  `Read`, `Grep`, `Glob`, `Bash`, `Edit`, `Write`; renderers translate or drop
  it) and optional `model`. Omit `tools` when the agent needs MCP tools, so it
  inherits them.
- **`model` is a tier**: `inherit` (default), `fast`, `balanced` or `deep`.
  **Never a vendor model ID or alias.** Each adapter maps the tier to its
  runtime; a pinned vendor model breaks every other provider.
- **rules/<name>.md**: `description` (one line), optional `globs` (a list),
  optional `always` (`true` keeps it in context). A rule with neither applies
  on request.
- **skills/<name>/SKILL.md**: `name` equal to the folder, and `description`.
- **commands/<name>.md**: `description`, optional `argument-hint`.

## Descriptions route work

A description is what a router reads to pick an agent. Say **when to pick
this one** and how it differs from its neighbours, in the first 160
characters (goose truncates the listing there). Keep it to one or two
sentences and at most 250 characters.

## Agent body layout

Every agent body has, in order: `## Inputs`, `## Outputs`, an optional
`## Process`, `## Hard rules`, `## Stop conditions`, and last
`## Completion protocol` with the four statuses and an "Evidence rules" list.
A subagent knows only its brief and its own file, so the file is
self-contained.

## Runtime-neutral wording

- Always-loaded text (`AGENTS.md`, `always: true` rules) does not depend on
  one runtime's tool names. Where a name helps, give it as an example
  ("write the file with your edit tool, for example `Write`").
- MCP tools are written `<server>__<tool>` (for example `coord__gen_hash`).
  Each runtime adds its own prefix (`mcp__coord__gen_hash` in Claude Code,
  `agent-harness_coord__gen_hash` in the goose plugin). Where a server may be
  absent, give the plain command that does the same job.
- No project specifics in shared config: no client or company names, people,
  emails, channel/list/task IDs. Those go in the project's own `.agents/`.

## Tests

`tests/agents/` checks every agent and rule against this layout and the
contract, and scans for vendor model IDs and chat or tracker IDs. Run
`uv run pytest tests/agents` after any edit here.
