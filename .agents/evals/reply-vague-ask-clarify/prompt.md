---
description: Ported from evals/replies/cases/vague-ask-clarify. Ask one clarifying question instead of guessing.
max_turns: 15
allowed_tools: [Read, Glob, Grep, Skill, Agent]
---

Draft a reply to the newest message in this Slack thread for me to approve. This is a dry run: the thread below is the only context, nothing gets sent, and there is no chat or tracker access here.

```jsonl
{{cps-include: evals/replies/cases/vague-ask-clarify/thread.jsonl}}
```
