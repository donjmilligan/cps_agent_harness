---
description: Ported from evals/replies/cases/pr-review-request. Reuse the thread's link; don't invent a CI result.
max_turns: 15
allowed_tools: [Read, Glob, Grep, Skill, Agent]
---

Draft a reply to the newest message in this Slack thread for me to approve. This is a dry run: the thread below is the only context, nothing gets sent, and there is no chat or tracker access here.

```jsonl
{{cps-include: evals/replies/cases/pr-review-request/thread.jsonl}}
```
