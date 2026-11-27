---
description: Build one task through the full pipeline — implementer, spec review, code review, risk-flagged regression/security review, then the orchestrator's own verification — and report honestly.
argument-hint: "<task description | approved plan item | task id> [repo=<abs path>] [base=<ref>]"
---

Run the `build` skill (`.agents/skills/build/SKILL.md`) on: $ARGUMENTS

One task only; several go to the `fan-out` skill. No PRs, no merges, nothing
to the default branch.
