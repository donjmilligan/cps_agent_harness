---
description: When and how to write an append-only decision record in docs/decisions/ (path, hash, template, superseding).
globs: ["docs/decisions/**"]
always: false
---

# Decision records

Write a record **before** any change that touches 3 or more files, introduces
a pattern, or chooses between real alternatives. Cite it in your completion
report.

## Path and hash

- **Path:** `docs/decisions/YYYY-MM-DD-<hash>-<slug>.md`.
- **Hash:** 4 lowercase alphanumeric characters from a random source:
  `coord__gen_hash` where the `coord` server is configured, otherwise
  `python3 -c "import secrets, string; a = string.ascii_lowercase + string.digits; print(''.join(secrets.choice(a) for _ in range(4)))"`.
  **Never invent the hash yourself.** A model asked for "random" does not
  sample uniformly: separate sessions have produced the same "random" value
  independently. Call it once per record and never reuse one.

## Template

```markdown
# <Title>

**Date:** YYYY-MM-DD
**Status:** PROPOSED | ACCEPTED | IMPLEMENTED | SUPERSEDED by <file>
**Scope:** <paths or area>
**Author:** <agent and/or role; no personal names in a public repo>

## Context
## Options Considered
### Option A: <name>
- Pro: ...
- Con: ...
## Decision
## Consequences
## Implementation Notes
```

## Rules

- **Records are append-only.** Never edit a record's decision, and never
  delete a record. A reversal is a new record that names the old one by
  filename as reversed or superseded; the only edit to the old record is its
  Status line.
- Corrections elsewhere say "Corrected <date>: this said X". Don't silently
  overwrite.
- A choice that follows a pattern already in the repo cites the pattern as
  `path:line` and can be ACCEPTED by the agent. A choice between plausible
  designs is a ruling: write it as PROPOSED with "Decision: awaiting ruling"
  and the options laid out, and let a human pick.
- A record that asserts an absence carries its positive control
  (`evidence.md`).
