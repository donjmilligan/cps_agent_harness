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
cps install         # global install into each runtime's home folder
```

- Contract every adapter follows: [`docs/adapter-contract.md`](docs/adapter-contract.md)
- Build status: [`PLAN.md`](PLAN.md)

Content was seeded from `wall3_agent` and `goose_agent/harness` as a fresh
copy under `imports/`, which is removed once every file is mapped
(`docs/import-map/`).
