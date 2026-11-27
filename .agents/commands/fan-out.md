---
description: Plan a batch of tickets, issues or a feature in plan mode, then keep 5–10 parallel agents running on it — one ticket, one agent, one worktree outside the repo, claims through the project's coordination backend, every report verified, no merges.
argument-hint: "<ids | list/label | feature | (empty)> [agents=N] [once] [repo=<abs path>]"
---

Run the `fan-out` skill (`.agents/skills/fan-out/SKILL.md`) on: $ARGUMENTS

Follow the skill's phases in order: plan read-only and wait for approval,
then claim, create worktrees serially, dispatch, verify every report, and
refill the pool until the approved scope is done. Its "Dispatching in your
runtime" section says how to run parallel agents here. No merges, and no PRs
unless asked.
