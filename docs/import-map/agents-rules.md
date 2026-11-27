# Import map: agents, rules and top-level instructions

Slice 5 (`content/agents-rules`). Every source file this slice handled, and
where its content went. Sources were read-only seed copies under `imports/`.
Slice 10 removed the seed copy; wall3_agent@07e607ac0234 and
goose_agent@11c90591dfed (`harness/`) are the durable source of every file
cited here. Decision:
`docs/decisions/2026-11-27-futy-fresh-copy-merge-into-cps.md`.

"De-specialised" means people's names, client and company names, internal
plan ids, channel/list IDs and the repo-specific URL were replaced by "the
user", "the owner", placeholders, or a "configure in your project's
`.agents/`" note.

## imports/wall3_agent (wall3_agent@07e607ac0234)

| Source | Destination | Notes |
|---|---|---|
| `CLAUDE.md` | `.agents/AGENTS.md` | How to work, latent vs deterministic, context window, non-negotiables, completion and confusion protocols, safety, how to talk: merged with goose's agreement, shortened, de-specialised. Messaging summary -> `.agents/rules/messaging-safety.md`. |
| `CLAUDE.md` § The CLIs | dropped here | CLI reference (verbs, exit codes, sha256 confirm flow) belongs with the clients (slice 7). The approval flow it enforces is kept in `messaging-safety.md` § 2. |
| `CLAUDE.md` § Gates | dropped | wall3's per-package gates; replaced by this repo's gates in `AGENTS.md` § This repo. |
| `CLAUDE.md` § Index | `.agents/AGENTS.md` § Index | Rebuilt for the merged rule and agent sets. Commands, skills and hooks rows dropped (slices 6 and 7). |
| `.claude/README.md` | dropped | Describes `.claude/settings.json` permissions and hook wiring (Claude-only; slice 7 and the Claude adapter). Its "add a rule" note -> `.agents/rules/agent-config.md`. |
| `.claude/agents/README.md` | `.agents/rules/delegation.md` | When to delegate, never auto-chain, brief like a peer, verify the report. The roster table -> `delegation.md` and `AGENTS.md`. "Adding an agent" -> `agent-config.md`. No README stays in `.agents/agents/` (every file there must be an agent). |
| `.claude/agents/code-reviewer.md` | `.agents/agents/code-reviewer.md` | Kept as review stage 2; restructured to the shared layout; `tools` as a list. |
| `.claude/agents/day-cycle.md` | `.agents/agents/day-cycle.md` | De-specialised; `model: sonnet` -> `balanced`. Its START/END procedure moved to the `start-day` and `end-day` skills (slice 6); slice 9 shrank the agent to a pointer at them. |
| `.claude/agents/implementer.md` | `.agents/agents/implementer.md` | Merged with goose `dev` (see below). Kept: brief input, owned paths, report-back format, stop list, concerns pass. |
| `.claude/agents/inbox-triage.md` | `.agents/agents/inbox-triage.md` | De-specialised (chat/tracker wording, "the user"); `model: sonnet` -> `balanced`. Needs the messaging CLIs (slice 7). |
| `.claude/agents/planner.md` | `.agents/agents/planner.md` | Kept, distinct from `architect`. Example path de-specialised. |
| `.claude/agents/regression.md` | `.agents/agents/regression.md` | Merged with goose `regression` (see below). Kept: read-only, symbol listing, dependent tracing, risk table, report format. |
| `.claude/agents/reply-drafter.md` | `.agents/agents/reply-drafter.md` | De-specialised; `model: sonnet` -> `balanced`; Write-tool instruction phrased as an example. |
| `.claude/agents/security-reviewer.md` | `.agents/agents/security-reviewer.md` | Merged with goose `devsecops` (see below). Kept: harness threat model, prompt-injection and outbound-gate checklists, history scan, report format. |
| `.claude/agents/spec-reviewer.md` | `.agents/agents/spec-reviewer.md` | Kept as review stage 1; restructured. |
| `.claude/agents/test-writer.md` | `.agents/agents/test-writer.md` | Kept (no goose equivalent). Lane table also -> `.agents/rules/testing.md`. |
| `.claude/rules/agentic-patterns.md` | `.agents/rules/evidence.md` | Evidence, positive control, red-before-green, three shapes, escape table, discover-before-asserting, fault tolerance. Safety gates -> `AGENTS.md` § Safety. Subagents -> `delegation.md`. |
| `.claude/rules/completion-protocol.md` | `.agents/rules/completion-protocol.md` | Merged with goose agreement § 10 (branch @ sha, gate counts, mutation, "explain where it breaks"). |
| `.claude/rules/core-rules.md` | `.agents/rules/core-rules.md` | Merged with goose agreement §§ 1, 4 (latent vs deterministic, lanes). wall3 Message-contract specifics generalised to "contracts first". |
| `.claude/rules/git-workflow.md` | `.agents/rules/git-workflow.md` | Merged with goose agreement §§ 6, 7. Repo-specific worktree path made generic. |
| `.claude/rules/messaging-safety.md` | `.agents/rules/messaging-safety.md` | Generalised from Slack/ClickUp to chat and tracker; added the standing-approval section; voice guide and IDs moved to project configuration. |
| `.claude/rules/secrets-and-public-repo.md` | `.agents/rules/secrets-and-public-repo.md` | Repo URL removed; now checks visibility per repo; "names other than the owner's" -> "people's names"; client specifics added. |
| `.claude/rules/task-lifecycle.md` | `.agents/rules/task-lifecycle.md` | Merged with goose agreement §§ 5, 9 (three claim signals, review ceiling, before/after checklist). |
| `templates/agent-brief.md` | not ported here | Reference only; owned by slice 6. `delegation.md` lists what a brief must hold and says to use the project's template where one exists. |

## imports/goose_harness (goose_agent@11c90591dfed `harness/`)

| Source | Destination | Notes |
|---|---|---|
| `WORKING_AGREEMENT.md` § 1 Two kinds of work | `.agents/rules/core-rules.md`, `AGENTS.md` | Plugin-prefixed tool names -> `coord__*`. |
| `WORKING_AGREEMENT.md` § 2 Context window | `AGENTS.md` § How to work | |
| `WORKING_AGREEMENT.md` § 3 Evidence discipline | `.agents/rules/evidence.md` | Including `# absence-ok`, framework-number population. |
| `WORKING_AGREEMENT.md` § 4 Scope discipline | `.agents/rules/core-rules.md` | Lanes. |
| `WORKING_AGREEMENT.md` § 5 Claim before work | `.agents/rules/task-lifecycle.md` § 2, `AGENTS.md` | Plain git fallbacks added for runtimes without the `coord` server. |
| `WORKING_AGREEMENT.md` §§ 6, 7 Worktrees, git and PR safety | `.agents/rules/git-workflow.md`, `AGENTS.md` | |
| `WORKING_AGREEMENT.md` § 8 Decision records | `.agents/rules/decision-records.md` | Non-coord hash command added. |
| `WORKING_AGREEMENT.md` § 9 Task tracker | `.agents/rules/task-lifecycle.md` | |
| `WORKING_AGREEMENT.md` §§ 10, 11 Completion, confusion | `.agents/rules/completion-protocol.md`, `AGENTS.md` | |
| `WORKING_AGREEMENT.md` § Before and after | `.agents/rules/task-lifecycle.md` § Before and after | |
| `agents/analyst.md` | `.agents/agents/analyst.md` | Tool names unprefixed; "delegate" -> "subagent"; chain names `implementer`. |
| `agents/pm.md` | `.agents/agents/pm.md` | Same. |
| `agents/architect.md` | `.agents/agents/architect.md` | Same; record template points at `decision-records.md`. Kept distinct from `planner`. |
| `agents/po.md` | `.agents/agents/po.md` | Same; task creation now under the outbound-write rules. |
| `agents/sm.md` | `.agents/agents/sm.md` | Same; claim check has a git fallback. |
| `agents/dev.md` | `.agents/agents/implementer.md` | **Renamed.** Merged with wall3 `implementer`. Kept: Ready-story input, Dev record, `Status:` transitions, per-AC mutation, `changed_paths` scope check, `verify_assertions(paths=..., repo=...)`, stop-and-push behaviour. |
| `agents/qa.md` | `.agents/agents/qa.md` | Kept as the BMAD story gate, distinct from `spec-reviewer` + `code-reviewer`; tracker comment under the outbound-write rules. |
| `agents/regression.md` | `.agents/agents/regression.md` | Merged. Kept: `changed_paths` start, dependency-upgrade changelog, full-gate escalation, "intended change" ruling stop. Dropped: the optional "write tests in a given worktree" mode (writing is `test-writer`'s job). |
| `agents/devsecops.md` | `.agents/agents/security-reviewer.md` | **Renamed.** Merged. Kept: authz, data protection, API surface, infrastructure and agent-permission checklist items, policy-ruling stop. Tracker posting now returns text to the caller. |
| `agents/drift-identifier.md` | `.agents/agents/drift-identifier.md` | Instruction-file list now includes `.agents/` sources; "source beats rendered copy" added to the conflict hierarchy; tracker posting returns text. |
| `agents/README.md` | `.agents/rules/delegation.md`, `AGENTS.md` | Roster, flow diagram, when-to-delegate. Persona-wide rules -> each agent's Completion protocol. Goose install notes dropped here (goose adapter, slice 4; and the imported decision record). |
| `agents/tests/test_frontmatter.py` | `tests/agents/test_agent_personas.py`, `tests/agents/test_agents_contract.py` | Persona sections, completion statuses, MCP tool contract, `verify_assertions(..., repo=)` and goose-parser checks ported; contract, tier and private-ID checks added. `model` allowed as a tier. Check-file validators dropped: `.agents/checks/` is not this slice's. |
| `decisions/2026-11-04-s0id-harness-architecture.md` | `docs/decisions/2026-11-04-s0id-harness-architecture.md` | Copied with an import note; author name, internal plan ids and a client project name redacted ("Corrected 2026-11-27"). |
| `README.md` | dropped here | Describes `install.sh`, goose discovery paths and the plugin layout: superseded by `cps` and `docs/adapter-contract.md`; goose specifics belong to the goose adapter (slice 4) and remain in the imported decision record. |

## New in cps (no single source)

| File | Why |
|---|---|
| `.agents/rules/agent-config.md` | Dogfoods the adapter contract for anyone editing `.agents/`. |
| `.agents/rules/testing.md` | Test-writing rules gathered from wall3 `test-writer`, `CLAUDE.md` non-negotiables and the goose agreement, loaded by glob. |
| `docs/decisions/2026-11-27-futy-fresh-copy-merge-into-cps.md` | Records this merge. |
