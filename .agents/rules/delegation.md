---
description: When to delegate, which agent to pick, how to brief it, and the BMAD planning-to-QA chain.
always: false
---

# Delegation

Agents are specialists you call when a task matches; they are not a pipeline
that runs on every task.

- **Default: do the work yourself.** Delegate when a task matches an agent's
  specialty and its checklist or output format helps, or to run independent
  work in parallel.
- Never auto-chain agents unless asked. A delegate cannot delegate in turn;
  the orchestrator (you, a command or a recipe) runs the chain.
- **The brief is the delegate's whole context window.** Brief it like a peer:
  the goal and why, the request verbatim, what is ruled out, absolute paths
  (repo, its own worktree, scratch dir), what it owns and must not touch, the
  contract, the gates, and the report format. A line that does not apply says
  `none`. Use the project's brief template where one exists.
- **Its report is a claim.** Verify the load-bearing parts (re-run a gate,
  re-run one mutation, read the diff) before relaying them.

## Which agent

| Situation | Agent |
|---|---|
| New idea, no brief | `analyst` |
| Brief, no PRD | `pm` |
| PRD, no architecture | `architect` |
| PRD and architecture, no stories | `po` |
| A Draft story to make buildable | `sm` |
| One change needing a file-level plan first (3+ files, packages, trade-off, parallel split) | `planner` |
| One brief, plan item or Ready story to build | `implementer` |
| Tests to write, or an audit of what tests prove | `test-writer` |
| Diff vs the request it was built from | `spec-reviewer`, then `code-reviewer` |
| A story branch in Review | `qa` |
| After a fix, refactor, upgrade or interface change | `regression` |
| Diff touches secrets, auth, outbound writes, untrusted text, dependencies, infra or agent permissions | `security-reviewer` |
| Docs and instructions may have drifted from code | `drift-identifier` |
| What needs the user in chat and the tracker | `inbox-triage` |
| A reply to one thread or task | `reply-drafter` |
| Start or end of a working session | `day-cycle` |

## BMAD chain

```
idea / ticket / thread
  [analyst]   ==> docs/brief.md
  [pm]        ==> docs/prd.md (FR-n, NFR-n, epics)
  [architect] ==> docs/architecture.md + docs/decisions/*.md
  [po]        ==> docs/epics/<n>-*.md + docs/stories/<e>.<n>-*.md (Draft)
  [sm]        ==> one story: Draft -> Ready
  [implementer] => <repo>.wt/<slug>, branch story/<e>.<n>-<slug>; Ready -> Review
  [qa]        ==> PASS | CONCERNS | FAIL   (FAIL: back to implementer)
  (human)     ==> merge, task to Done

side lane, any time: [regression] [security-reviewer] [drift-identifier]
```

A small, already-specified fix skips the planning agents: write one story (or
a brief), then run `sm` (optional), `implementer` and `qa` (or
`spec-reviewer` then `code-reviewer`). Any agent can stop with NEEDS_CONTEXT
and a set of options; the chain waits for a human ruling, then re-runs that
agent.
