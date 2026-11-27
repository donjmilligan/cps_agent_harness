# Build plan and status

Orchestrated as a local fan-out: one slice per agent, one branch and one
worktree each, in `~/CODE/cps_agent_harness.wt/<slug>`. No PRs or merges
without the owner's say-so.

Background: `~/CODE/groove-plan.md`. Sources: wall3_agent@07e607a and
goose_agent@11c90591d (`harness/`), seeded as a fresh copy and removed in
slice 10; the upstream commits are the durable source, and
`docs/import-map/` records where every file went. References:
`~/CODE/reference/` (untrusted, read-only).

## Wave 1

| # | Slice | Branch | Owns | Status |
|---|---|---|---|---|
| 1 | Core engine + CLI | `core/engine` | `src/cps_harness/{cli,engine,manifest,doctor}.py`, `tests/core/` | done @ `5dcb854`, merged into `integration/wave-1` |
| 2 | Adapters: Claude Code, Codex, Copilot, AGENTS.md | `adapters/anthropic-openai` | `adapters/{claude,codex,copilot,agentsmd}.toml` + renderers + tests | done @ `21d0c01`, merged into `integration/wave-1` |
| 3 | Adapters: Cursor, Windsurf, Cline, Roo, Kiro | `adapters/ide` | same pattern | done @ `aad9605`, merged into `integration/wave-1` |
| 4 | Adapters: Gemini, Grok, Qwen, OpenCode, Amp, Mistral Vibe, goose | `adapters/cli` | same pattern | done @ `de2e044`, merged into `integration/wave-1` |
| 5 | Agents + rules | `content/agents-rules` | `.agents/AGENTS.md`, `.agents/{agents,rules}/` | done @ `e5a9f49`, merged into `integration/wave-1` |
| 6 | Workflows incl. fan-out | `content/workflows` | `.agents/{commands,skills,recipes}/` | done @ `222e1f3`, merged into `integration/wave-1` |
| 7 | Clients, hooks, MCP | `content/clients-hooks` | `clients/`, `tools/`, `.agents/hooks/`, `.agents/mcp.json`, `tests/hooks/` | done @ `e164a7e`, merged into `integration/wave-1` |
| 8 | Reference findings | `docs/findings` | `docs/FINDINGS.md` | done @ `13cdedf`, merged into `integration/wave-1` |

Wave 1 is done: all eight slices merged with `--no-ff` into
`integration/wave-1`, in table order.

## Wave 2

| # | Slice | Depends on | Status |
|---|---|---|---|
| 9 | Integration + dogfood (`integration/wave-1`) | 1–8 | done (local branch, not merged to `main`); contract v1.1 |
| 10 | Remove `imports/` (`chore/remove-imports`) | 5–7, 9 | done (local branch, not merged to `main`) |
| 11+ | Top features from FINDINGS (asks owner first) | 8 | waiting |

## Slice 9 notes (integration)

- `docs/adapter-contract.md` is v1.1 (changelog inside): `RenderContext`
  scope, root (`.`) render targets, the `unsupported` vocabulary,
  `also_reads` and double-load, extra hook keys, checks frontmatter,
  project-owned `.agents/config/`, committed generated output.
- The repo dogfoods itself: `cps init . --only
  agentsmd,claude,codex,copilot,cursor,gemini,grok,goose` (project scope), with
  the output and manifest committed. `cps doctor` is clean apart from 7
  double-load warnings, and `.github/workflows/ci.yml` runs it as the drift
  check.
- `docs/import-map/*.md` and `docs/decisions/` still cite `imports/` paths
  on purpose, as history (`scripts/check_harness_refs.py` skips them).

## Slice 10 notes (remove `imports/`)

- `scripts/check_import_map.py` proved coverage before the removal: 336
  tracked files, 0 unmapped, 0 stale. Its first run found 7 unmapped root
  files, now in `docs/import-map/root-files.md`. With `imports/` gone it
  prints the removal commit; `--rev <that commit>^` re-runs the check.
- Ported: `.gitignore` lines (`exports/`, Claude Code local state) and the
  voice-guide template (`templates/VOICE.md`).
- Deferred: wall3's ruff rule set (`E,F,I,UP,B`; 10 E501 lines to fix first)
  and its pyright gate. See `docs/import-map/root-files.md`.

