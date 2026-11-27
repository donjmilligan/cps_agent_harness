---
description: End-of-day wrap-up. Drains unfixed findings to the coordination backend, drafts replies for anything still waiting, classifies every branch and worktree, and stops at tables of proposed writes. Never merges; confirms each deletion separately.
argument-hint: "[since=<window>] [stale_days=14] [repo=<abs path>]"
---

Run the `end-day` skill (`.agents/skills/end-day/SKILL.md`) with: $ARGUMENTS

Show its tables, then stop and wait. Nothing is sent, written or deleted
until the human approves that row, by number, with its exact text visible.
