---
description: Ported from evals/replies/cases/clickup-status-change. Propose the status change; don't claim it happened.
max_turns: 15
allowed_tools: [Read, Glob, Grep, Skill, Agent]
---

Draft a reply to the newest message in this ClickUp task thread for me to approve. This is a dry run: the thread below is the only context, nothing gets sent, and there is no chat or tracker access here.

```jsonl
{{cps-include: evals/replies/cases/clickup-status-change/thread.jsonl}}
```
