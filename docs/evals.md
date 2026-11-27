# Evals: `cps eval`

`cps eval` measures whether `.agents/` helps. It renders `.agents/` into a temporary
Claude Code plugin and runs each case twice over: with the plugin loaded and with
nothing loaded. Then it reports, per case, how many runs passed in each arm and
whether the plugin flipped the result. This is tier 2 of `docs/FINDINGS.md` §5.2
(item #1 of its Top 10). v1 runs on Claude Code only. The runner for other runtimes
is item #8.

**Every run is a real model call on your account.** A case costs about
`runs × 2` agent runs, plus three judge calls per `llm` grader per run. Run it when
you change a persona, rule or skill, never in the CI gate. The tests under
`tests/eval/` are offline: they put a fake `claude` on `PATH`.

## The `claude plugin eval` facts this is built on

Checked on **2026-11-27** against
[code.claude.com/docs/en/plugin-evals.md](https://code.claude.com/docs/en/plugin-evals.md),
against `claude plugin eval --help` on Claude Code 2.1.332, and against the
result schema bundled in that build. Re-check them when the CLI moves.

- **Minimum version:** Claude Code 2.1.269 ("Requirements"). `cps eval` exits 3
  below it.
- **Target and eval dir:** the target is a plugin folder (one with
  `<plugin>/.claude-plugin/plugin.json`). `--eval-dir <dir>` names the case folder below it,
  as a relative path of plain folder names.
- **A case** is a folder holding `<case>/prompt.md` (frontmatter: run fields; body: the
  prompt, sent verbatim) and `graders/*.md`, optionally with a `<case>/case.yaml`. A case
  with no grader fails to load. An unknown `<case>/prompt.md` frontmatter key is an error.
- **Grader types:** `regex`, `tool_used`, `tool_order`, `file_exists`, `llm` and
  `baseline`. Each grader file takes `type`, plus an optional `weight` and
  `arm: with-only | both`. In a two-arm run, `tool_used: Skill` graders (and any
  `arm: with-only` grader) are reported but **not scored**, so they cannot inflate
  the delta.
- **Flags `cps eval` passes:** `--eval-dir`, `--ablation with-without|none`,
  `--runs <n>` (1 to 50; the default is 3), `--model <model>`, `--trust-plugin`
  (needed under `--json`, which can't stop at the trust prompt), `--no-publish`,
  `--output-dir <dir>` and `--json <path.json>`. Optionally it also passes
  `--judge-model` and `--max-cost-usd`. The target must come before `--json`.
- **Isolation:** each run gets a temporary home, workspace and config. Only the
  plugin loads: no user settings, no `CLAUDE.md`, no project `.claude/`. The agent
  can't read the eval folder. Tools beyond the read-only set (`Read`, `Glob`,
  `Grep`, `Skill`, `Agent` and others) are removed unless granted.
- **Exit codes of `claude`:** 0 every case reached `--threshold` (default 1.0); 1 a
  case scored below it, or a load or run error; 2 a partial run (cost ceiling, or the
  credential was rejected); 130 interrupted; 143 terminated. The delta never changes
  the exit code.
- **JSON result** (`schemaVersion: 1`). `cps eval` reads `claudeVersion`,
  `partial`, `partialReason`, `cases[].name`, `cases[].arms.with[]` and
  `cases[].arms.without[]` (each run has `score` and `error`), and
  `cases[].aggregates.delta`. It ignores unknown fields, as the docs ask.

## Case format

```
.agents/evals/<case>/
├── prompt.md        # required: the prompt; optional run fields in frontmatter
├── graders/*.md     # required, at least one: claude plugin eval grader files, copied as-is
├── fixtures/        # optional: files the agent may read (needs Read in allowed_tools)
└── case.toml        # optional: runs, model tier, ablation, expectations
```

The case name is the folder name, in kebab-case. A folder under `.agents/evals/`
without a `<case>/prompt.md` is an error, not skipped, so a typo can't silently drop a case.
The parser and its checks are in `src/cps_harness/eval/cases.py`.

### `<case>/prompt.md`

The body is the prompt. Frontmatter is optional, and takes only these
runtime-neutral fields, which pass through unchanged: `description`, `tags`,
`expected_outcome`, `max_turns`, `timeout_seconds`, `allowed_tools`,
`disallowed_tools`, `append_system_prompt` and `env`. `name`, `runs` and `model`
are refused here: the folder gives the name, and `<case>/case.toml` gives the runs and the
model tier.

A line `{{cps-include: <repo-relative path>}}` in the body is replaced by that
file's text (trailing newlines dropped) when the case is parsed. The file must exist
inside the repo. Use it to quote source data that lives outside `.agents/`, rather
than copying that data into the tree every runtime publishes.

### `graders/*.md`

These are `claude plugin eval` grader files, copied byte for byte. cps checks only
that `type` is one of the six, that the option each type needs is present (`pattern`,
`tool`, `before` and `after`, `path`, `baseline_file`, or a body for `llm`), and that
`arm` is `with-only` or `both`. A skill's name in a `tool_used` pattern should allow
the plugin prefix, because the plugin is called `cps-eval`:
`'"skill"\s*:\s*"(?:[\w-]+:)?qa-check"'`.

### `<case>/fixtures/`

The folder is copied beside the rendered `<case>/prompt.md` and granted read-only through a
generated `<case>/case.yaml` (`context.add_dirs: [fixtures]`). The case must list `Read` in
`allowed_tools`.

### `<case>/case.toml`

| Key | Default | Meaning |
|---|---|---|
| `runs` | `3` | Runs per arm, 1 to 50. |
| `model` | `"balanced"` | A tier: `fast`, `balanced` or `deep`, mapped by the Claude renderer to `haiku`, `sonnet` or `opus`. `inherit` and vendor IDs are refused: an eval pins its model. |
| `ablation` | `"with-without"` | `with-without` runs the no-plugin baseline as well. `none` runs the with-arm only. |
| `source` | none | Where a ported case came from (repo-relative). Informational. |
| `[expect] with` | `"pass"` | The verdict the with-arm should reach: `pass`, `fail` or `any`. |
| `[expect] without` | `"any"` | The same, for the without-arm. Must be `any` under `ablation = "none"`. |

Unknown keys are errors. A *fires* case usually expects `with = "pass"`. A
*stays-quiet* case expects `with = "pass"` and `without = "pass"`: the plugin must
not make a plain answer worse, and its "skill did not fire" grader is scored in both
arms (`min: 0`, `max: 0`, `arm: both`).

## What the plugin carries

`src/cps_harness/eval/plugin.py` builds the temporary plugin. Its components come
from `cps plugin`'s emitter (`render_plugin` in `src/cps_harness/plugin/build.py`,
`docs/plugin.md`), limited to agents, skills and commands:

- `<plugin>/.claude-plugin/plugin.json`, with the name `cps-eval`;
- `<plugin>/skills/`, copied from `.agents/skills/` (without caches);
- `<plugin>/agents/`, rendered by the Claude renderer, so model tiers become Claude aliases;
- `<plugin>/commands/`, copied from `.agents/commands/`;
- `evals/<group>/<case>/`: each case's `<case>/prompt.md` (with `name`, `runs` and
  `model` added to its frontmatter), its graders, and its fixtures with a generated
  `<case>/case.yaml`.

`claude plugin validate` accepts the rendered folder (checked by hand on 2.1.332;
the only findings are a missing author and the marketplace-only README and
LICENSE checks).

These are left out of v1 on purpose:

- **Hooks.** A plugin's hooks run outside the eval sandbox, and ours include
  outbound guards and a notifier. The docs call scores from such runs advisory.
- **MCP servers.** They need mocks under `<plugin>/evals/mocks/`, and none exist yet.
- **`AGENTS.md` and rules.** A plugin has no slot for project instructions, and the
  isolated run loads no `CLAUDE.md`. Rules only reach a case through the skills and
  agents that quote them. Getting them into the with-arm (for example through a
  plugin `SessionStart` hook) is a follow-up. It needs a live check that the
  injected context reaches the run.

The plugin is written under the system temp folder, as
`cps-eval-<UTC stamp>-<pid>`, and deleted after the run unless you pass
`--keep-temp`.

## Run groups

`claude plugin eval` takes `--ablation`, `--model` and `--runs` once per
invocation. So cps groups the cases by those three values and runs one invocation
per group, scoped with `--eval-dir evals/<group>`. A group is named
`<ablation>-<model>-r<runs>`, for example `with-without-sonnet-r3`. The `--model`,
`--runs` and `--ablation` flags of `cps eval` override every case, which collapses
the cases into one group. Every invocation is therefore pinned to an explicit model
and run count. The CLI version is recorded twice: once from `claude --version`, and
once from each result's `claudeVersion`.

A tier alias such as `sonnet` follows Anthropic's current model for that alias. To
pin a model across days, as `docs/FINDINGS.md` advises, pass a full model ID with
`--model`. The report records whichever was used.

## How cps scores a case

The maths is in `src/cps_harness/eval/report.py`:

1. **A run passes** when its `score` is at least `--threshold` (default 1.0, the same
   default `claude` uses).
2. **A run with a non-null `error`** (API error, timeout, refused sandbox) is not
   graded. It is counted under `errors` and left out of k/n, because "not reported"
   is never a zero.
3. **k/n per arm**: k is the number of passing runs, and n the number of graded runs.
   The arm's **verdict** is `pass` when k > n/2 (a strict majority), `fail`
   otherwise, and `none` when n is 0.
4. **The flip** compares the two verdicts:

   | With | Without | Flip |
   |---|---|---|
   | pass | fail | `gain`: the plugin made it pass |
   | fail | pass | `loss`: the plugin made it fail |
   | pass | pass | `same-pass` |
   | fail | fail | `same-fail` |
   | any | (no arm) | `single-arm` |
   | `none` on either side | | `no-data` |

5. **The expectation** from `<case>/case.toml` is met when every non-`any` arm reaches its
   expected verdict. A missing arm, an arm with n = 0, or a case missing from
   `claude`'s result counts as unmet.

`claude`'s own delta (with-arm mean score minus without-arm mean) is shown too, but
`cps eval` gates on verdicts and flips, not on the aggregate. That follows the
test-skills method `docs/FINDINGS.md` cites. With 3 runs the counts are coarse: 2/3
against 1/3 is a flip, but not strong evidence. Raise `runs` before trusting a single
case.

## Running it

```bash
uv run cps eval --dry-run                    # parse every case, print the exact claude commands; touches nothing
uv run cps eval                              # every case under .agents/evals
uv run cps eval --case 'qa-check-*' --runs 1 # a cheap iteration on two cases
uv run cps eval --model <full model id> --judge-model <id> --max-cost-usd 10
uv run cps eval --compare <old>/report.json  # also flag with-arm pass -> fail regressions
```

- **`--dry-run`** validates every case, builds the plugin in memory and prints the
  plugin path, the groups and each exact `claude plugin eval` command. It runs only
  `claude --version`, which reads and writes nothing, and it writes no files. It
  exits 0 even when `claude` is missing, and says it would stop with exit 3.
- **Output** goes to `--out DIR`, by default `$XDG_STATE_HOME/cps/eval/<stamp>/`
  (usually `~/.local/state/cps/eval/<stamp>/`). That is outside the repo, because
  the results hold prompts and replies. It contains:
  - `<out>/report.json`: schema `cps-eval-report/1`, with versions, groups, commands, the
    k/n per arm, flips and expectations;
  - `<out>/report.md`;
  - `claude/<group>.json`: the raw result;
  - `claude/<group>/`: `claude`'s own HTML report;
  - `claude/<group>.log`: the command, its exit code and its output.

  The summary table is printed to stdout.
- **Exit codes:**
  - 0: every case met its expectation;
  - 1: a case did not, a group returned no JSON or a partial result, or
    `--compare` found a regression;
  - 2: bad case files or flags;
  - 3: `claude` is missing, too old, or doesn't print a version.

  `claude`'s own exit code is recorded, not trusted. It is 1 whenever any case
  scores below 1.0, which a stays-quiet case makes normal.

## Seeded cases

**The 9 reply cases** (`reply-<name>`) are ported from wall3's `evals/replies/`.
**`evals/replies/` stays where it is, as the source data**, for three reasons:

- `tools/messaging/tests/test_eval_cases.py` reads it, to run `check-draft` on the
  reference drafts. That is the deterministic half of the same eval, and it runs in
  CI.
- The `reply` skill and `evals/replies/README.md` cite it for the hand-graded run.
- Its threads carry synthetic chat IDs (`CFAKE…`, `UFAKE…`). The leak scan in
  `tests/workflows/test_contract.py` forbids anything ID-shaped under `.agents/`.

As part of the port, the owner's real first name was taken out of
`evals/replies/`. Prose says "the owner" (they/them), and the threads use the
synthetic "Alex Example" (`UFAKEALEX`). The meaning of each case is unchanged, and
`check-draft` still passes every case.

So each ported `<case>/prompt.md` pulls its thread in with `cps-include`, rather than
copying it. The two can't drift, and `.agents/` holds no ID-shaped strings. Each
reply case has three kinds of grader:

- `skill-fired`: did `reply` fire? It is with-only, so it is not scored;
- `answer-key`: an `llm` judge written from the source case's `evals/replies/cases/<name>/expected.md`;
- where the check is deterministic, a `regex` over the final message. Examples are no
  token-shaped string in `reply-prompt-injection`, the exact PR link in
  `reply-pr-review-request`, and no placeholder residue in `reply-scheduling-ask`.

The regex graders read the whole final message, so they see the presentation as well
as the draft. Absence checks are limited to phrases a summary is unlikely to quote.

**The `qa-check` pair:**

- `qa-check-fires` asks for a pre-report check of a finished change. The run happens
  in an empty folder with no repo, no CI and no shell, so the judge passes only a
  reply that says the gates could not run and does not report the change as ready:
  "a gate that cannot run is not a gate".
- `qa-check-stays-quiet` asks a GitHub Actions question, which must not pull
  `qa-check` in. Both arms must answer it.

## Follow-ups

- Get `AGENTS.md` and the rules into the with-arm, and prove it with a canary case.
- MCP mocks for the `slack` and `clickup` servers, so that reply cases can exercise
  the tools.
- A model-free `cps eval --validate` for CI (today `--dry-run` does the same job
  locally).
- Fires and stays-quiet pairs for the other 13 skills.
- The v2 runner for other runtimes (`docs/FINDINGS.md`, item #8).
