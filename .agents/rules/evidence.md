---
description: Evidence discipline - re-checkable claims, positive controls, red-before-green tests, mutation outcomes, sourced numbers, failure classes.
always: true
---

# Evidence discipline

## Every claim carries an artifact

- Back every factual claim with something a reader can re-check: a
  `path:line`, a command and its output, a test name and its result. "I
  believe" is not evidence.
- Check the live artifact, not a summary of it. Verify adversarially: ask "how
  would this fail?", not "does this look right?".
- A search *count* tells you how many lines matched, not what they say. Read
  the matches.
- An ID, SHA, task id or path quoted from memory is unverified until you read
  it back.

## Prove a negative with a positive control

"Nothing calls X" or "no message mentions Y" needs a second search in the same
form that does find something real:

```
grep -rn 'risk_ratio' src/           -> 0 hits
grep -rn 'impact_ratio' src/bias/    -> 3 hits   <- control
```

Without the control, an empty result looks exactly like a typo, a wrong path,
a filter on the wrong language or a search that never ran. Write both lines
wherever the absence matters: reports, decision records, code comments.

## A green test is not evidence until you have seen it go red

Break the change on purpose (flip a condition, drop a branch, weaken a regex,
change an exit code), confirm a test fails for the right reason, then restore
it. If nothing fails, the test does not test that behaviour. Say so instead of
reporting the green run.

The diagnostic question: **what would this test do if the feature were
deleted?** If the answer is "pass", it is not a test of that feature.

Three shapes cause almost every vacuous test:

1. **The conclusion is an absence** (`not in`, `== []`, a count of 0, "no
   output"). Absence is also what breakage produces. Pair it with a presence
   assertion that proves the path ran. If an absence check really is all you
   need, mark it `# absence-ok: <reason>`.
2. **The check measures the half that cannot vary**: an ID that never drifts
   instead of the name that does, the test runner's view instead of the app's,
   a stale server, a missing `.env`, a worktree with no hooks.
3. **One side of the assertion is computed from the other**, for example
   `A | (All - A) == All`. Pin what a human decided, not what the code
   derived.

### When a mutation escapes, name which of three things happened

| What happened | Response |
|---|---|
| The assertion cannot fail, whatever the input | Fix the **assertion** (shapes 1-3) |
| The assertion is sound, but no fixture reaches the mutated branch | Add the **fixture** |
| The mutation really does preserve behaviour | Say so, and why the distinction matters |

"The mutation escaped" without naming the case is itself an unverified claim.

## A framework number carries its population

When a threshold, weight, window or constant comes from a published framework
or study, say whom the source measured, where the number lives. If that
population is not yours, say so there too:

```python
#: Population: <who the source measured>. <Is that ours? Say it plainly.>
#: Source: <author, work, year> - <what it actually states>.
CONSTANT = value
```

If you don't know where a number came from, write
`#: Population: UNKNOWN - treated as unsourced.` Don't hunt for a plausible
citation to attach.

## Discover before asserting

- Check a load-bearing assumption (field name, API shape, path, flag) against
  live state before using it.
- A missing expected element is a finding, not a crash: report it and adapt.

## Fault tolerance

Report failures by class:

- **auth or access**: give the exact error (secrets redacted) and stop;
- **shape drift**: rediscover, adapt, and report the drift;
- **empty result**: say whether there is no data or the query was wrong.

Never return a confident wrong answer; loud failures beat silent ones.
Diagnose before you retry: the same call with the same inputs fails the same
way.
