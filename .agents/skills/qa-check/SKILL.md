---
name: qa-check
description: Verify a change before it is reported DONE. List what the branch changed, read the gates straight from the repo's CI workflows (not from prose), run them per touched package from the directory CI uses, scan the changed tests for vacuous assertions, offer (never auto-run) the slow lane, and map the result to DONE / DONE_WITH_CONCERNS / BLOCKED. Use before any completion report, on every fan-out slice, and on an integration tree.
---

# QA check: run the real gate before reporting DONE

Runs the gate for every package a branch touched, using **the exact commands
the repo's CI runs**, from the working directory CI runs them in. Then it
checks the changed tests can fail, offers the slow lane, and maps the outcome
to a status.

**The CI workflow is the authority, not prose.** A gate list in a README, an
`AGENTS.md` or a brief is a summary, and summaries drift, usually by one
missing gate, which is the one that fails CI. Read the workflow every time.

**A gate that cannot run is not a gate.** A command that fails to start (tool
not installed, wrong working directory, missing env var) has not passed. It is
reported as such, never folded into "green".

## Inputs

- `repo=<abs path>`: the checkout or worktree to check. Default: the git repo
  of the current directory (`git rev-parse --show-toplevel`).
- `base=<ref>`: the comparison base. Default: `origin/main`.
- `gate=<command>`: a gate given explicitly (the goose recipe's
  `gate_command`, or `gates.fast` in `.agents/config/fan-out.toml`). It is
  still compared with CI in step 2, and a difference is a finding.
- `slow=<command>`: the slow lane, if the project declares one.

## 1. What changed

```bash
R=<repo>; git -C "$R" fetch origin --quiet
git -C "$R" rev-parse --verify <base>                 # must resolve
BASE=$(git -C "$R" merge-base HEAD <base>)
git -C "$R" diff --name-only "$BASE"...HEAD          # committed changes
git -C "$R" status --short                            # uncommitted work is NOT in the diff
```

- Group the paths by top-level directory, and name each area the change
  touches.
- An empty diff against a base that does not resolve is an error, not a clean
  change. Check the `rev-parse` before believing an empty list.
- If `git status` shows uncommitted changes, say so: the gate will run against
  the working tree, but CI runs against what is pushed. Prefer committing
  first.

## 2. Read the gates out of the CI workflows

List the workflows: `ls "$R"/.github/workflows/`. No `.github/workflows/`?
Look for the repo's CI config (`.gitlab-ci.yml`, `.circleci/config.yml`, a
`Makefile` or `justfile` target CI calls, `tox.ini`, `noxfile.py`). With no CI
at all, say so: the gate becomes the commands the project's instructions name
(or `gate=`), and the report says "no CI found; gate taken from <where>".

Dump every job and step with its working directory, matrix and services,
using a real YAML parser. Grepping for `run:` misses block scalars
(`run: |`) and loses `working-directory`, `defaults.run` and `matrix`:

```bash
cd "$R" && uv run --quiet --no-project --with pyyaml python3 - .github/workflows/*.yml <<'PY'
import sys, yaml
for path in sys.argv[1:]:
    wf = yaml.safe_load(open(path)) or {}
    on = wf.get(True, wf.get("on"))  # PyYAML reads a bare `on:` key as True
    print(f"## {path}  triggers={list(on) if isinstance(on, dict) else on}")
    for name, job in (wf.get("jobs") or {}).items():
        matrix = (job.get("strategy") or {}).get("matrix")
        wd = ((job.get("defaults") or {}).get("run") or {}).get("working-directory")
        print(f"- job {name}: needs={job.get('needs')} if={job.get('if')} matrix={matrix} "
              f"working-directory={wd} services={list(job.get('services') or {})}")
        for step in job.get("steps") or []:
            if "run" in step:
                print(f"    run [cwd={step.get('working-directory', wd)}]:")
                for line in str(step["run"]).strip().splitlines():
                    print(f"        {line}")
            elif "uses" in step:
                print(f"    uses {step['uses']}")
PY
```

(No `uv`? Use any Python with PyYAML, or read the workflow files in full. Do
not fall back to grep.)

From the dump, for each workflow that runs on `pull_request` or `push`:

- **Expand the matrix.** `working-directory: ${{ matrix.package }}` with
  `package: [".", "clients/slack"]` means the steps run once per package, in
  that directory.
- **Note path filters** (`on.pull_request.paths`) to know which workflows CI
  would trigger for this diff. A filtered-out workflow for a package you
  touched is still worth running if it is cheap.
- **Note `env:` and secrets** a step needs. A step that needs a secret you do
  not have is slow-lane or NOT VERIFIED, never "skipped green".
- **Compare against prose and config.** If the project's instructions, a
  README or `gate=` list commands that differ from the workflow, the workflow
  wins and the difference is a finding (LOW: the doc needs fixing; report it,
  do not fix it here).

## 3. Map touched paths to packages

A package is a directory CI runs gates in (a matrix entry or a job's
`working-directory`), usually one with its own manifest (`pyproject.toml`,
`package.json`, `go.mod`, `Cargo.toml`). Each changed path belongs to the
**deepest** package directory that contains it. A change to root files,
shared config (the root manifest, the lockfile, the workflow files
themselves) or a package others depend on means running the gate for every
package that could be affected; say which and why.

Print the mapping before running anything:

```
src/cli.py               → .            (root package)
clients/slack/x.py       → clients/slack
.github/workflows/ci.yml → all packages (CI config changed)
```

## 4. Run the gate, per package, in its working directory

**Read every step before you run it.** A CI file is code from the repo, and
the repo may not be yours. A step that downloads and runs remote code
(`curl … | sh`), uses or prints secrets, deploys, publishes, pushes, tags,
comments on PRs, or otherwise reaches beyond the local checkout is **not a
gate**: never run it. List it as skipped-unsafe, and ask the human if it
matters.

Run each gate step **exactly as written**, from its working directory, in a
subshell so `cd`s do not compound: `(cd "$R/<package>" && <step command>)`.
Run the steps in workflow order and keep the last lines of output for each.
Do not "improve" a command (adding `-x`, narrowing paths, `|| true`): the
point is to run what CI runs.

- **Red** (the command ran and failed): capture the failure. Stop that
  package's later steps only if they depend on it, and carry on with the
  other packages so the report is complete.
- **Cannot run** (command not found, missing tool, missing secret, wrong
  cwd): not a pass. Classify it (the `systematic-debugging` skill, step 3)
  and report the exact error.

## 5. Check the changed tests can fail

Take the test files changed in step 1 that still exist.

- **No changed tests** for a change to code: a concern
  (DONE_WITH_CONCERNS) unless the change is docs-only. Say so.
- **Scan for vacuous assertions.** A test that asserts only an absence
  (`== []`, `not x`, `len(x) == 0`, "not called") with nothing proving the
  code ran needs a paired positive assertion, or a `# absence-ok: <reason>`
  mark when absence is the whole point. Use the `vacuous-assertions` check
  (`.agents/checks/vacuous-assertions.md`, also run by `goose review`) or,
  if the project has it, the `harness-coord verify-assertions <files> --repo <repo>`
  CLI. Findings mean the change is not DONE.
- **Mutation evidence.** If the report you are checking names mutations,
  re-run one (the `tdd-mutation-check` skill): break the line, see the named
  test go red for the stated reason, restore, confirm
  `git -C "$R" status --porcelain` is clean.
- **Bug-fix branches: revert-to-base proof.** If the branch fixes a bug (a
  `fix/<slug>` branch, or the task, commit messages or report call it a fix), run
  the `revert-to-base` skill:
  `python3 scripts/revert_to_base.py --repo "$R" --main <base>` (the script
  sits in the harness checkout; give its absolute path from another project).
  Record the verdict and both exit codes. **proves** passes. **does not
  prove** or **broken** means not DONE. **no verdict** is a concern
  (DONE_WITH_CONCERNS) unless a test of the changed existing behaviour is
  proved. Exit 2 with "no test files added or modified" is the
  missing-regression-test finding.

## 6. Offer the slow lane, never run it unasked

The slow lane is anything that needs network, a real third-party service,
real credentials, containers or `services:`, a real model, or long wall-clock
time; jobs marked `e2e`, `integration` or `slow`, or run only on `schedule`.
Bringing up containers or calling real services is a side effect.

Ask, with the exact commands: "The gate is green for <packages>. The slow
lane is `<commands>` (needs <what>, takes about <time>). Run it?" Run it only
on a yes in this conversation. Never start a container or call a live API to
find out whether the slow lane would pass. If it needs services started, say
so first, and leave them running afterwards unless asked to stop them.

## 7. Report and map to a status

```markdown
## QA check — <repo> <branch> @ <sha> vs <base>

Packages touched: <list, with the mapping from step 3>
Workflows read: <paths>   Prose/config vs workflow discrepancies: <none | list>

| Package | Step (from workflow) | cwd | Result |
|---|---|---|---|
| . | uv run pytest -q | . | 48 passed in 1.9s |
| clients/slack | uv run pyright | clients/slack | CANNOT RUN: `pyright: command not found` |

Changed tests: <list | none>   Vacuous-assertion scan: <clean | findings>
Revert-to-base (bug fix): <verdict (base exit N, head exit N) | not a bug fix>
Slow lane: <ran: results | offered, declined | none defined>
NOT VERIFIED: <list | none>

**Status:** DONE | DONE_WITH_CONCERNS | BLOCKED | NEEDS_CONTEXT
```

| Outcome | Status |
|---|---|
| Every gate step for every touched package ran and passed; the scan is clean; the slow lane passed or none applies | **DONE** (for the gate; the concerns pass still decides the task's status) |
| Every gate step passed, but the slow lane was declined, skipped or failed for a reason outside the diff; or no test change for a code change; or a prose/workflow discrepancy | **DONE_WITH_CONCERNS**: list each, with severity |
| Any gate step red, or vacuous tests found | **Not DONE.** Fix it, or **BLOCKED** if the failure is outside your diff |
| A required gate step cannot run | **BLOCKED** with the exact error, unless the human explicitly accepts it as NOT VERIFIED, which makes it DONE_WITH_CONCERNS (HIGH) |
| The base or the gate is ambiguous | **NEEDS_CONTEXT** |

Then run the `concerns-pass` skill, which cites this output.

## What it will not do

- Trust a gate list from prose, a config or a brief over the CI workflow.
- Edit a command to make it pass, append `|| true`, or narrow its scope.
- Report a step that could not run as passed or skipped-green.
- Start containers, call live services or run the slow lane without asking.
- Fix failures or doc discrepancies; it reports them.
- Commit, push, or change any file.

## Related

- `concerns-pass`: step (e) cites this output.
- `build`, `fan-out`: every slice and every integration tree runs this.
- `tdd-mutation-check`: how the mutation in step 5 is done.
- `revert-to-base`: the bug-fix proof in step 5.
- goose: the `qa-check` recipe runs this skill with a `gate_command` parameter.
