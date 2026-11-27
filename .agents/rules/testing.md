---
description: Writing tests - same commit as the change, seen red, deterministic, mocked at the client boundary, synthetic fixtures, gate vs slow lane.
globs: ["tests/**", "**/test_*.py", "**/*_test.py", "**/*_test.go", "**/*.test.*", "**/*.spec.*"]
always: false
---

# Testing

- **Tests ship in the same commit as the change.** A bug fix ships with the
  regression test that would have caught it. "Tests later" means not done.
- **Never test code you have not read**: its inputs, outputs, side effects,
  error paths and existing tests.
- **Every new test is seen red**, either written before the code or proven by
  a recorded mutation of the code it covers:
  `M<n> path:line <change> -> <test> FAILED (<assertion>)`. Avoid the three
  vacuous shapes in `evidence.md`, and pair every absence assertion with a
  presence assertion (or mark it `# absence-ok: <reason>`).
- **Never weaken or delete a test to get green.** If the test is wrong, stop
  and say why.
- **One test per behaviour**, named for the behaviour
  (`test_list_exits_2_on_empty_channel`), asserting the specific observable
  result.

## Mock at the client boundary

Mock the HTTP client, the third-party SDK, the subprocess call, the clock: the
edge you do not own. Never mock the unit under test, and never assert only
that a mock returned what you configured.

## Deterministic

Frozen or injected time, fixed seeds, no network, no real credentials, no
dependence on dict, set or filesystem order or on the current date. No
`sleep`. **No test ever calls a real third-party service** or holds a live
token; fixtures are synthetic (`secrets-and-public-repo.md`).

## Lanes

| Lane | What goes there | Budget |
|---|---|---|
| **Gate** | Pure logic, parsing, formatting, CLI behaviour with mocked clients, fixtures on disk. | Every commit; seconds per package |
| **Slow** | Anything needing network, a real service, a container, a real model or real credentials; end-to-end runs. | Before ship or on schedule, only when asked |

Mark slow tests with the repo's existing convention (a marker, a directory, a
CI job). Read the CI workflow to see how the lanes split; never put a slow
test where the gate will collect it.
