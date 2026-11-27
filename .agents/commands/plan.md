---
description: Produce a PROPOSED implementation plan for a development task with a read-only planner, then stop and ask before anything is built.
argument-hint: "<task description | task id | issue #> [repo=<abs path>]"
---

Run the `plan` skill (`.agents/skills/plan/SKILL.md`) on: $ARGUMENTS

Write nothing but the plan, then stop and ask: approve, build it (the `build`
skill, or the `fan-out` skill for parallel slices), or stop.
