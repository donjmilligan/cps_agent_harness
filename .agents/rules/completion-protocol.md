---
description: The four completion statuses and the mandatory concerns pass before reporting any of them.
always: true
---

# Completion protocol

## The four statuses

End every task with exactly one:

| Status | Means | Must include |
|---|---|---|
| **DONE** | Every step complete. Tests in the diff. Branch committed (and pushed where the project pushes). | Evidence for every claim; gate commands and result lines; the mutation you ran and what went red. |
| **DONE_WITH_CONCERNS** | Complete, with issues the user should know. | Each concern with severity and a proposed follow-up. |
| **BLOCKED** | Cannot proceed. | What blocks, what was already tried, what would unblock it. |
| **NEEDS_CONTEXT** | Missing information. | Exactly what is needed, why it changes the approach, who can supply it. |

**"Partially done" is not a status.** Unfinished work is BLOCKED or
NEEDS_CONTEXT with the remainder named.

DONE is a claim ready for review. It never means merged, and it never moves a
task to Done on a board (`task-lifecycle.md`). You must be able to explain why
the change is correct and exactly where it would break. A passing test is not
understanding.

## The concerns pass: mandatory before any status

Run it every time, including for BLOCKED and NEEDS_CONTEXT. The minimum:

1. **Request vs diff, line by line.** Re-read the original request, not your
   memory of it. For each requirement write met / not met / changed, with the
   `path:line` or command output that shows it. Read the diff
   (`git diff <base>...HEAD`), not your summary of it.
2. **Each test: "what would it do if the feature were deleted?"** If the
   answer is "pass", it is not a test. Record the mutation you ran and the
   test that went red.
3. **Read the diff for secrets, real IDs, emails, private names and message
   content** (`secrets-and-public-repo.md`).
4. **List every concern** with a severity and a follow-up:
   - **HIGH**: wrong behaviour, data or secret exposure, an unguarded write, a
     requirement not met.
   - **MED**: a gap a reviewer would want fixed before merge, or an assumption
     that could be wrong.
   - **LOW**: polish, naming, docs, follow-ups that can wait.

"No concerns" is itself a claim: say what you checked to reach it.

## Report shape

```
STATUS: DONE_WITH_CONCERNS
Branch: feature/x @ <sha> (pushed | local only)
What changed: <files, one line each>
Evidence: <gate commands + result lines; mutation -> red test>
Revert-to-base: <bug fix: verdict (base exit N, head exit N), from scripts/revert_to_base.py | not a bug fix>
Decision records: <paths | none>
Concerns:
  [MED] <concern> -> <follow-up>
Needs restarting: <what must be reloaded for the change to take effect | nothing>
Next action: <one line>
```
