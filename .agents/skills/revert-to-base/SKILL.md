---
name: revert-to-base
description: Prove a bug fix's regression test fails without the fix. Use on any bug-fix branch before reporting DONE. Runs the changed tests on the merge base and the head; reports the verdict and both exit codes.
---

# Revert-to-base: does the test fail against the real pre-fix code?

A hand mutation (the `tdd-mutation-check` skill) proves a test *can* fail. This
proves something sharper for a bug fix: the test fails against **the code as
it was before the fix**, so it would have caught the bug. Only the **proves**
verdict is that evidence.

The work is deterministic, so a script does it, not you:
`scripts/revert_to_base.py` in the harness checkout. It is one stdlib-only
Python file; from another project run it by its absolute path with
`--repo <worktree>`.

## When

- Every bug-fix or false-positive-fix branch that adds or changes a test, before
  the completion report. The `qa-check` skill runs it for bug-fix branches.
- Not for a new feature: its tests call code that did not exist, so the base
  cannot collect them and the answer is always **no verdict**.

## How

1. **Commit first.** The script tests commits, never the working tree:
   uncommitted changes are not in either run.
2. Run it from the worktree under test:

   ```bash
   python3 scripts/revert_to_base.py --repo "$WT"            # base = merge-base(HEAD, main)
   python3 scripts/revert_to_base.py --repo "$WT" --json     # machine-readable
   ```

   Options that matter:
   - `--base <ref>` / `--head <ref>`: an explicit pair, for example a single
     historical fix: `--base <sha>^ --head <sha>`. `--main <ref>` changes the
     branch the default merge base is taken against (for example `origin/main`).
   - `--cmd '<template>'`: the test command; `{tests}` becomes the quoted test
     paths. Default `uv run pytest {tests}`. Non-Python projects pass their own,
     including any install step, because both trees start without dependencies:
     `--cmd 'npm ci && npx jest {tests}'`.
   - `--glob` (copied files) and `--run-glob` (which copied files go into
     `{tests}`) replace the defaults; `--test <path or node id>` runs exactly
     that.
   - `--no-verdict-codes`: base exit codes that mean "could not collect"
     (default `2,3,4,5,126,127`, pytest's). Set them for another runner.
3. What it does: makes a fresh `mktemp -d` holding two detached worktrees (base
   and head), copies into the base **only** the test files the branch added or
   modified (tests, fixtures, helpers: every test glob, colocated tests
   included; never a source file), runs the same command in both, and always
   removes both worktrees and the temp directory, even on error.

## Read the verdict

| Base | Head | Verdict | Exit | What to do |
|---|---|---|---|---|
| fails | passes | **proves** | 0 | Keep the test. This is the evidence. |
| passes | passes | **does not prove** | 1 | The test would not have caught the bug. Rewrite it so it fails against the base, then rerun. |
| cannot collect (exit in `--no-verdict-codes`, or timed out) | passes | **no verdict** | 3 | The test only calls code the fix adds. Say so explicitly. If the fix changed existing behaviour, add or point at a test of that behaviour and prove that one. |
| any | fails | **broken** | 1 | Fix the test (or the fix) before anything else. |

Exit 2 is a setup error, not a verdict: a bad ref, or **no test file changed**,
which for a bug fix is itself a finding (`.agents/checks/missing-tests-in-diff.md`).

Before trusting **proves**, read the warning line if there is one: when the head
also *adds* non-test files, a base failure may mean "the file is missing", not
"the bug is there". Read the base output (printed for any verdict other than
proves, and always in `--json` as `base_run.output_tail`) and confirm the base
failure is the assertion about the bug.

## Report it

Every completion report for a bug fix carries the script's `report line`, in
the `Revert-to-base` line of the report shape (the completion-protocol rule):

```
Revert-to-base: proves (base exit 1, head exit 0) base=<sha> tests=<paths>
```

A verdict other than **proves** goes in the report as it is, with what you did
about it. Never round **no verdict** up to proves.

## What it will not do

- Judge "fails on an assertion" by reading output. The verdict comes from exit
  codes only; reading the base output for the right reason is your step.
- Test uncommitted work, push, or leave a worktree behind.

## Related

- `tdd-mutation-check`: the hand mutation; run both for a bug fix.
- `systematic-debugging`: finding the bug and writing the regression test.
- `qa-check`: step 5 runs this on bug-fix branches.
