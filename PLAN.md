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
| 9 | Integration + dogfood (`integration/wave-1`) | 1–8 | done, merged to `main`; contract v1.1 |
| 10 | Remove `imports/` (`chore/remove-imports`) | 5–7, 9 | done, merged to `main` |
| — | Public hygiene: synthetic fixture names, generic port notes (`chore/public-hygiene`, `-2`) | — | done, merged to `main` |

## Wave 3: FINDINGS top 10, plus owner rulings

Every row is merged to `main` (fast-forward only, by the owner's authorisation).
The contract went to v1.2 (wave 3a), v1.3 (adopt/revert) and v1.4 (wave 3b).

| FINDINGS # | Item | Branch |
|---|---|---|
| 1 | `cps eval` v1: A/B instruction evals through `claude plugin eval` | `feature/eval-v1` |
| 2, 10 | Content and supply-chain lint in `cps doctor` | `feature/doctor-lint` |
| 3 | Hook contract tests (fixtures for 5 runtimes, guard corpus) | `feature/hook-contract-tests` |
| 4 | Weakened-test guard (Stop hook, pre-commit, CI) | `feature/weakened-test-guard` |
| 5 | Revert-to-base proof for bug fixes | `feature/revert-to-base-proof` |
| 6 | `merge-json` / `merge-toml`, global MCP paths made absolute | `feature/merge-kind` |
| 7 | Claude Code plugin and marketplace emitter | `feature/plugin-emitter` |
| 8 | `cps eval --runtime codex`: isolated runner, four conditions, Clopper-Pearson | `feature/eval-v2` |
| 9 | `cps adopt`, `cps revert`, opt-in ignore block | `feature/adopt-revert` |
| ruling | Outbound approvals: per-write default, `--session` / `--always` grants | `feature/approval-scope` |
| ruling | Hook fail mode (block on crash only); deny where a runtime cannot ask; Cursor/Gemini shell matchers | `fix/hook-hardening` |
| ruling | Runtime-neutral `.agents/permissions.json` | `feature/permissions` |

## Open follow-ups (not started; new scope needs the owner's yes)

- Live checks nobody has run yet: one `cps eval` on Claude (`--case 'qa-check-*' --runs 1`), a Codex smoke run (`codex exec --help` first), one Cursor session (do the guards block every Shell call?), and `claude --settings .claude/settings.cps.json` showing both files' rules in `/permissions`.
- Renderers for permission mechanisms that exist but aren't rendered: Roo, Vibe, Windsurf/Devin.
- Hook matchers still unmapped for Qwen, Vibe, Windsurf/Devin and Kiro: each needs a payload fixture first.
- Cursor `failClosed` is not rendered for `onFailure: block`.
- The engine reports a byte-identical foreign render as "same … not managed" instead of adopting it quietly, as contract §2 says. Fix one or the other.
- Deferred from wall3: its ruff rule set and the pyright gate.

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

