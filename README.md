# cps_agent_harness

A multi-provider agent harness. All agent config — agents, rules, skills,
commands, hooks, recipes, checks and evals — lives once in `.agents/`. The
`cps` CLI links (or renders, where a runtime needs its own format) every
agent runtime's folders back to it: Claude Code, OpenAI Codex, Cursor, Gemini,
Grok, GitHub Copilot, goose and more.

It is a harness, not an agent runtime.

```bash
cps init <repo>     # scaffold .agents/ in a repo and link every detected runtime to it
cps sync            # re-render and re-link after editing .agents/
cps doctor          # stale renders, hand-edited copies, dangling links, shadowed names
                    # (and double-load warnings, which don't fail it)
cps install         # global install into each runtime's home folder
```

**Commit what cps generates.** In a repo cps manages, the links, the rendered
files and `.agents/.cps-manifest.json` are committed. A fresh clone then works
in every runtime without cps installed, and `cps doctor` in CI catches drift:
a source edited without `cps sync` shows as **stale**, and a generated file
edited by hand shows as **edited**. This repo does both: it is managed by its
own `cps` (Claude Code, Codex, Copilot, Cursor, Gemini, Grok, goose and the
generic `AGENTS.md`), and `.github/workflows/ci.yml` runs `cps doctor`.
Project-owned settings go in `.agents/config/`, which cps never touches;
personal overrides go in git-ignored `*.local.toml` files beside them.

- Contract every adapter follows (v1.1): [`docs/adapter-contract.md`](docs/adapter-contract.md)
- Build status: [`PLAN.md`](PLAN.md)

Content was seeded from wall3_agent (commit 07e607ac0234) and the harness
folder of goose_agent (commit 11c90591dfed). Those upstream commits are the
durable source; `docs/import-map/` records where every file went.
