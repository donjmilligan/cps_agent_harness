# Build plan and status

Orchestrated as a local fan-out: one slice per agent, one branch and one
worktree each, in `~/CODE/cps_agent_harness.wt/<slug>`. No PRs or merges
without the owner's say-so.

Background: `~/CODE/groove-plan.md`. Sources: `imports/wall3_agent`
(wall3_agent@07e607a) and `imports/goose_harness` (goose_agent@11c90591d,
`harness/`). References: `~/CODE/reference/` (untrusted, read-only).

## Wave 1

| # | Slice | Branch | Owns | Status |
|---|---|---|---|---|
| 1 | Core engine + CLI | `core/engine` | `src/cps_harness/{cli,engine,manifest,doctor}.py`, `tests/core/` | running |
| 2 | Adapters: Claude Code, Codex, Copilot, AGENTS.md | `adapters/anthropic-openai` | `adapters/{claude,codex,copilot,agentsmd}.toml` + renderers + tests | running |
| 3 | Adapters: Cursor, Windsurf, Cline, Roo, Kiro | `adapters/ide` | same pattern | running |
| 4 | Adapters: Gemini, Grok, Qwen, OpenCode, Amp, Mistral Vibe, goose | `adapters/cli` | same pattern | running |
| 5 | Agents + rules | `content/agents-rules` | `.agents/AGENTS.md`, `.agents/{agents,rules}/` | running |
| 6 | Workflows incl. fan-out | `content/workflows` | `.agents/{commands,skills,recipes}/` | running |
| 7 | Clients, hooks, MCP | `content/clients-hooks` | `clients/`, `tools/`, `.agents/hooks/`, `.agents/mcp.json`, `tests/hooks/` | running |
| 8 | Reference findings | `docs/findings` | `docs/FINDINGS.md` | running |

## Wave 2

| # | Slice | Depends on | Status |
|---|---|---|---|
| 9 | Integration + dogfood (`integration/wave-1`) | 1–7 | waiting |
| 10 | Remove `imports/` | 5–7, 9 | waiting |
| 11+ | Top features from FINDINGS (asks owner first) | 8 | waiting |
