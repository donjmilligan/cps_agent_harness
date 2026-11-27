---
description: Run every CI gate for the packages a branch touched, read straight from the repo's CI workflows, check the changed tests can fail, offer (never auto-run) the slow lane, and map the result to a completion status.
argument-hint: "[repo=<abs path>] [base=<ref>] [gate=<command>]"
---

Run the `qa-check` skill (`.agents/skills/qa-check/SKILL.md`) with: $ARGUMENTS

Then run the `concerns-pass` skill before reporting a status. It changes no
files and never runs the slow lane unasked.
