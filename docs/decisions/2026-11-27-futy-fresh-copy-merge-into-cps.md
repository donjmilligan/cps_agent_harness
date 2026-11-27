# Fresh-copy merge of wall3_agent and the goose harness into cps

**Date:** 2026-11-27
**Status:** ACCEPTED (the copy approach, implemented at bootstrap `d9bd400`); the merge conventions below are PROPOSED until the owner rules at integration
**Scope:** `imports/`, `.agents/AGENTS.md`, `.agents/agents/`, `.agents/rules/`, `docs/decisions/`, `docs/import-map/`
**Author:** Claude (wave-1 slice 5, agents and rules)

## Context

Two harnesses grew separately and overlap: `wall3_agent` (Claude Code:
`CLAUDE.md`, `.claude/agents`, `.claude/rules`) and the goose_agent
`harness/` tree (goose: personas, `WORKING_AGREEMENT.md`, recipes, MCP
servers). Both carry a regression agent, the completion protocol,
claim-before-work, worktree rules, and Slack/ClickUp integration. cps must
hold one canonical version of each in `.agents/` and render it into every
runtime.

## Options Considered

### Option A: import history (`git filter-repo` on each source)
- Pro: blame and history survive.
- Con: two unrelated histories in one repo, each full of runtime-specific
  paths and private names that would then be public forever.

### Option B: fresh copy under `imports/`, merged file by file, then deleted
- Pro: the public repo starts clean; every source file gets an explicit
  destination or a reason it was dropped (`docs/import-map/`).
- Pro: slices can merge in parallel, each owning disjoint paths.
- Con: history stays in the source repos, which are pinned by commit in
  `PLAN.md`.

### Option C: keep both trees side by side under namespaces
- Pro: no merge work.
- Con: two versions of every overlapping rule and agent: exactly the drift cps
  exists to remove.

## Decision

**Option B.** For agents, rules and top-level instructions:

1. One `.agents/AGENTS.md`, runtime-neutral, merging wall3's `CLAUDE.md` and
   goose's `WORKING_AGREEMENT.md`; detail lives in rules.
2. Rules split by concern as wall3 did, with `always`, `globs` or
   on-request loading per `docs/adapter-contract.md`.
3. One agent per job. Same job, two sources: one merged file
   (`regression`; `security-reviewer` from wall3 `security-reviewer` + goose
   `devsecops`; `implementer` from wall3 `implementer` + goose `dev`). Same
   area, different job: both kept with distinct descriptions (`planner` vs
   `architect`; `spec-reviewer` + `code-reviewer` vs `qa`).
4. Every agent uses goose's self-contained layout (Inputs, Outputs, Hard
   rules, Stop conditions, Completion protocol last), because a subagent sees
   only its own file.
5. `model` is a tier; MCP tools are cited as `<server>__<tool>` with a plain
   command fallback; outbound writes need per-message approval unless the
   project grants a standing approval for a named write class.
6. Project specifics (people, client names, channel and list IDs, voice
   guide) are removed and replaced by "configure in your project's
   `.agents/`".

## Consequences

- Callers that named goose `dev` or `devsecops` must use `implementer` and
  `security-reviewer`.
- goose unattended runs that posted tracker comments now need a standing
  approval in the project's own `.agents/rules/` to keep doing so.
- `tests/agents/` enforces the frontmatter contract, the agent layout, the
  MCP tool contract, and the absence of vendor model IDs and private IDs.

## Implementation Notes

- The per-file mapping is `docs/import-map/agents-rules.md`.
- The hash `futy` came from `secrets.choice` (the command in
  `.agents/rules/decision-records.md`), not from a model.
- Open for the owner's ruling: the two renames above, the standing-approval
  mechanism, and whether the messaging agents (`inbox-triage`,
  `reply-drafter`, `day-cycle`) belong in the shared set or in a private
  project that ships the messaging CLIs.
- Added 2026-11-27 (slice 10, `chore/remove-imports`): Option B's "then
  deleted" is done. `imports/` was removed with `git rm -r imports` once
  `scripts/check_import_map.py` reported 0 unmapped files. Every file it held
  came from wall3_agent@07e607ac0234 or goose_agent@11c90591dfed
  (`harness/`); those upstream commits are the durable source. The script
  now prints the removal commit, and `--rev <that commit>^` re-runs the
  coverage check. The decision above is unchanged.
