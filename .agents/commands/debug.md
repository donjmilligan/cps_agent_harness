---
description: Debug a symptom systematically — reproduce, read the full error, classify, trace to the root cause, fix it with a regression test that failed first.
argument-hint: "<symptom: failing command, test id, error text, or wrong output> [repo=<abs path>]"
---

Run the `systematic-debugging` skill (`.agents/skills/systematic-debugging/SKILL.md`)
on: $ARGUMENTS

Checkpoints the skill holds you to, in order:

1. Show the exact reproduction command and its output before proposing any
   fix. Cannot reproduce: NEEDS_CONTEXT.
2. Classify the failure. Auth or access error: stop, surface it redacted,
   BLOCKED. Empty result: run a positive control first.
3. State the root cause in one sentence with `file:line` and the backward
   trace.
4. Write the regression test and see it fail first (the `tdd-mutation-check`
   skill), then fix the cause in a worktree on a `fix/<slug>` branch outside
   the repo root, never on main.
5. Gate with the `qa-check` skill, then the `concerns-pass` skill.
6. Three failed fixes: stop and bring the human the evidence and options.
7. A fix touching 3+ files, a public interface or a shared module: stop at the
   failing regression test and offer the `build` skill for the fix.
