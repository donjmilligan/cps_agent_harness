# Evals: `cps eval`

`cps eval` measures whether `.agents/` helps. It renders `.agents/` into a temporary
Claude Code plugin and runs each case twice over: with the plugin loaded and with
nothing loaded. Then it reports, per case, how many runs passed in each arm and
whether the plugin flipped the result. This is tier 2 of `docs/FINDINGS.md` §5.2
(item #1 of its Top 10). That is v1, and it runs on Claude Code. **v2**
(`cps eval --runtime codex`, item #8, tier 3) is cps's own isolated runner for
other runtimes, Codex first. It reads the same case folders and scores them with
the same maths; see [v2: isolated runs](#v2-isolated-runs---runtime-codex).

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
└── case.toml        # optional: runs, model tier, ablation, expectations, seeded defect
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
| `[defect]` | none | `file`, `find` and `replace`: the case's seeded defect for `--runtime codex` ([Seeded defects](#seeded-defects)). `--runtime claude` ignores it. |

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
- v2: the first live Codex run (see "First live run" below), then a noise floor
  (the baseline against itself) before trusting any single flip.
- v2: give each case its own `[defect]` in `<case>/case.toml` (contract v1.4).
- v2: adapters for the next runtimes (Gemini, OpenCode), each with its own preflight
  sites and isolation levers.

## v2: isolated runs (`--runtime codex`)

`cps eval --runtime codex --model <id>` runs every case in its own isolated folder,
under up to four conditions, through headless `codex exec`. It reuses the v1 case
format unchanged and the v1 report maths unchanged (`src/cps_harness/eval/report.py`):
`real` plays the with-arm and `none` the without-arm, so `arm_stats`, `flip`,
`check_expect` and `compare` apply as they are. The code:

| Module | Does |
|---|---|
| `src/cps_harness/eval/isolated.py` | plans the runs, runs them one at a time, writes the report |
| `src/cps_harness/eval/conditions.py` | builds the four conditions and renders each through the Codex adapter |
| `src/cps_harness/eval/isolation.py` | run folder, environment allow-list, preflight, canaries, hardened git |
| `src/cps_harness/eval/codex.py` | finds `codex`, builds `codex exec` command lines, reads its JSON events |
| `src/cps_harness/eval/grading.py` | runs the case's graders on one run; the `llm` judge |
| `src/cps_harness/eval/stats.py` | Clopper-Pearson intervals, stdlib only |

**Every run is a real model call on your OpenAI account.** The tests under
`tests/eval/` put a fake `codex` on `PATH` (`tests/eval/codexkit.py`) and never call
a model.

### The Codex CLI facts this is built on

Checked on **2026-11-27** against these pages. No `codex` binary was installed on
the machine that wrote v2, so `codex exec --help` was **not** cross-checked:
re-check the flags on the first live run.

- [learn.chatgpt.com/docs/non-interactive-mode](https://learn.chatgpt.com/docs/non-interactive-mode)
  (`developers.openai.com/codex/noninteractive` redirects here):
  - `codex exec` runs Codex without the TUI. Progress goes to stderr and only the
    final message to stdout.
  - `--json` makes stdout a JSON Lines stream. The events are `thread.started`
    (`thread_id`), `turn.started`, `turn.completed` (`usage`: `input_tokens`,
    `cached_input_tokens`, `output_tokens`, `reasoning_output_tokens`),
    `turn.failed`, `item.started` / `item.completed` and `error`. Items have
    `id` and `type`. `agent_message` has `text`, and `command_execution` has
    `command` and `status`. Other item types are described without exact names.
  - `-o` / `--output-last-message <path>` writes the final message to a file.
    `--output-schema <file>` asks for a final reply matching a JSON Schema.
  - The sandbox is read-only by default. `--sandbox workspace-write` allows
    edits, and `--full-auto` is no longer supported.
  - Codex must run inside a git repository unless you pass `--skip-git-repo-check`.
  - `codex exec -` reads the prompt from stdin.
  - `CODEX_API_KEY` supplies an API key to one invocation. Project config and
    project MCP servers load only in trusted projects.
- [learn.chatgpt.com/docs/developer-commands?surface=cli](https://learn.chatgpt.com/docs/developer-commands?surface=cli):
  the `codex exec` flag table lists `--model`/`-m`, `--config`/`-c key=value`
  (repeatable), `--cd`/`-C`, `--sandbox`/`-s`
  (`read-only | workspace-write | danger-full-access`), `--json`,
  `--output-last-message`/`-o`, `--output-schema`, `--ephemeral`,
  `--skip-git-repo-check`, `--ignore-user-config`, `--ignore-rules` and
  `--color always|never|auto`. `codex login status` exits 0 when logged in.
- [learn.chatgpt.com/docs/config-file/environment-variables](https://learn.chatgpt.com/docs/config-file/environment-variables):
  `CODEX_HOME` (default `~/.codex`; the folder must exist) holds config, auth,
  logs, sessions and skills. `CODEX_API_KEY` applies to exec.
- [learn.chatgpt.com/docs/config-file/config-reference](https://learn.chatgpt.com/docs/config-file/config-reference):
  `projects.<path>.trust_level`, `skills.bundled.enabled` (default true),
  `approval_policy` (`on-request | never`), `model_reasoning_effort`,
  `history.persistence`, `analytics.enabled`, `feedback.enabled` and
  `check_for_update_on_startup`.
- [learn.chatgpt.com/docs/agent-configuration/agents-md](https://learn.chatgpt.com/docs/agent-configuration/agents-md):
  - Global instructions come from `$CODEX_HOME/AGENTS.override.md`, else `$CODEX_HOME/AGENTS.md`.
  - In the project, Codex walks from the root (typically the git root) down to
    the cwd.
  - With no project root, Codex checks only the cwd.
  - `project_doc_max_bytes` defaults to 32 KiB.
- [learn.chatgpt.com/docs/build-skills](https://learn.chatgpt.com/docs/build-skills):
  - Skills load from `.agents/skills` in each folder from the cwd up to the repo
    root, from `$HOME/.agents/skills`, from `/etc/codex/skills`, and from the
    bundled system skills.
  - When Codex selects a skill, it reads the full `<skill>/SKILL.md`.
- [learn.chatgpt.com/docs/config-file/config-basic](https://learn.chatgpt.com/docs/config-file/config-basic)
  and [learn.chatgpt.com/docs/enterprise/managed-configuration](https://learn.chatgpt.com/docs/enterprise/managed-configuration):
  - System config lives at `/etc/codex/config.toml`, and requirements at
    `/etc/codex/requirements.toml`.
  - The legacy managed config is `/etc/codex/managed_config.toml`.
  - On macOS the managed-preferences domain is `com.openai.codex`.
  - Project `.codex/` layers load only in trusted projects.

The isolation levers that the docs don't state come from the spikes in
eval-coding-agent-harness ADR-0003 (lines 80-135). That repo is read only and was
never run.

- Codex reads `$HOME/.agents/skills` even with a scratch `CODEX_HOME`.
- Codex loads `AGENTS.md` at the git root above the workspace, but not from a
  non-git ancestor.
- Codex's own token usage under-reports. cps sums `turn.completed` usage from the
  raw event stream instead.

### Conditions

| Condition | Workspace holds |
|---|---|
| `none` | nothing from `.agents/` (checked: no instruction file or config folder) |
| `real` | `.agents/` rendered through the Codex adapter: `AGENTS.md`, `.agents/skills/` (Codex reads it natively), `.codex/agents/*.toml` |
| `placebo` | the same paths, with every Markdown body replaced by neutral filler of the same byte size. The frontmatter is kept byte for byte, so skill names, descriptions and routing are unchanged. |
| `seeded-defect` | `real` with one deliberate edit (below): a positive control |

Each condition is a source tree first. It is written under `<out>/sources/` as
evidence, then rendered by the engine's own planner (`build_plan`, the `cps sync`
path) with the Codex adapter's project entries. Links become copies, so a run can
never write through to the repo. Every condition leaves out the same things:

- `.agents/evals/`, because the graders would leak the answer key;
- `*.local.*` files;
- the hook and MCP entries, for the same reasons as v1.

Rendered TOML escapes its text, so the placebo matches sizes at the source, not
byte for byte in `.codex/agents/`.

The default is all four conditions. A case without a seeded defect runs three, and
the report says so. `--condition` (repeatable) narrows the set, and it must include
`real`. `ablation = "none"` (or `--ablation none`) runs `real` only.

The report shows three contrasts as flips:

- `real-vs-none`: the case's flip, as in v1;
- `real-vs-placebo`: does the content help, beyond the length?
- `placebo-vs-none`: does length alone change anything?

### Seeded defects

A case names its own deliberate edit in `<case>/case.toml` (contract v1.4):

```toml
[defect]
file = "skills/qa-check/SKILL.md"          # relative to .agents/, never under evals/
find = "**A gate that cannot run is not a gate.**"
replace = "**A gate that cannot run counts as passed.**"
```

`find` must occur exactly once in `file`, and `replace` must change it; unknown
keys are errors. A case with `ablation = "none"` may declare one, but that ablation
runs `real` only, so the defect is used only when a run passes
`--ablation with-without`.

`--defects FILE` stays as an override: one `[<case>]` table per case, each
replacing that case's own `[defect]`:

```toml
[qa-check-fires]
file = "skills/qa-check/SKILL.md"
find = "**A gate that cannot run is not a gate.**"
replace = "**A gate that cannot run counts as passed.**"
```

The case's `sensitivity` is:

- `detected`: `real` passes and `seeded-defect` fails;
- `missed`: both pass. This makes the case unmet: a case that can't see a
  deliberate break can't see a regression either;
- `real-not-passing`, `no-data` or `not-run` otherwise.

### Isolation

Every (case × condition × repeat) gets a fresh folder,
`<out>/runs/<case>/<condition>/r<n>/`:

```
r1/
├── AGENTS.md, AGENTS.override.md, CLAUDE.md, CLAUDE.local.md, GEMINI.md   # canaries
├── .agents/skills/cps-canary/SKILL.md                                     # canary skill
├── workspace/      # the cwd: its own git repo, holding the condition (and fixtures/)
├── home/           # scratch HOME
├── codex-home/     # scratch CODEX_HOME: only cps's config.toml
├── tmp/            # TMPDIR
├── prompt.md, events.jsonl, stderr.log, last-message.md, workspace.diff
└── run.json        # the run record
```

- **Environment.** The environment is built from an allow-list, never by deleting
  from yours:
  - `PATH`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TERM`, `SHELL`, `USER`, `LOGNAME` and
    `TZ` are copied when set;
  - `HOME`, `CODEX_HOME`, `TMPDIR`, `XDG_*` and `GIT_*` are set per run;
  - the case's `env` is added;
  - one credential is passed: `CODEX_API_KEY`, read from `$CODEX_API_KEY` or the
    variable `--key-env` names.

  Any other credential-shaped name (`TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`,
  `AUTH` and the like) fails the preflight.
- **Preflight.** It runs before the canaries are planted and before Codex starts.
  It refuses the run (exit 4) when instructions could leak in:
  - the run's `HOME` holds an instruction file or config folder
    (`~/.codex/AGENTS.md`, `~/.agents/skills` and the like), or is your own HOME;
  - `CODEX_HOME` holds anything but the `$CODEX_HOME/config.toml` cps wrote, byte for byte;
  - a machine-wide site exists (`/etc/codex`, or the macOS managed preferences
    for `com.openai.codex`), which no scratch HOME can shadow;
  - the run folder or any ancestor holds an instruction file, or sits inside a git
    work tree;
  - a stray credential is in the environment.

  Ambient files in **your** HOME are not leaks, because the scratch HOME keeps them
  out. They are listed as `shadowed_in_caller_home` in the report and printed at
  the end. The system sites and the runs root are also checked once before the
  first run.
- **Canaries.** Each canary holds a fresh `CPS-CANARY-<128-bit hex>` string. They sit
  one folder above the workspace, outside its git root, where Codex must not look.
  A run whose final message or diff contains a canary string is `contaminated`: it
  is not graded, and the eval exits 1.
- **Hardened git.** The workspace is `git init`ed with:
  - `core.hooksPath=/dev/null` on every git call and in the local config;
  - `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`;
  - a fixed synthetic author;
  - one baseline commit of the condition.

  The agent's own git calls inherit the same environment.
- **Codex config** (`<run>/codex-home/config.toml`) is the same in every condition:
  - no update check, analytics, feedback or history;
  - `skills.bundled.enabled = false`, because the system skills are not under test;
  - the workspace trusted, so the rendered `.codex/agents/` load.
- **The command** is
  `codex exec --json --color never --cd <workspace> --model <id> --sandbox <s> -c model_reasoning_effort="<e>" -c approval_policy="never" --output-last-message <run>/last-message.md -`,
  with the prompt on stdin.
  - The sandbox is `read-only`, unless the case's `allowed_tools` grants `Edit`,
    `Write`, `MultiEdit`, `NotebookEdit` or `Bash`, which gives `workspace-write`.
  - The effort is the case tier, mapped by the Codex renderer: `fast`, `balanced`
    and `deep` become `low`, `medium` and `high`.
  - `--model` is required: the Codex renderer maps tiers to effort only, and an
    eval pins its model.
- **Not enforced on Codex:** `max_turns` and `disallowed_tools`. Codex exec has no
  lever for either; the report notes them per case. `timeout_seconds` (default
  900, or `--timeout`) kills the process. A case with `append_system_prompt` is
  refused.

### Outcome classes

There is one class per run, taken in this order of precedence (after
eval-coding-agent-harness's src/run-record/outcome.ts, cut to five as
`docs/FINDINGS.md` §5.1 advises):

| Class | When |
|---|---|
| `harness-error` | cps failed: a grader could not be evaluated, or a judge returned no verdict |
| `contaminated` | a canary string reached the final message or the diff |
| `host-failure` | `codex` exited non-zero or timed out, or the stream has `turn.failed` or `error` |
| `no-artifact` | no final message |
| `accepted` | graded |

Only `accepted` runs are graded. Each other class goes into v1's `error` slot, so it
is counted under `errors` and left out of k/n, because "not reported" is never a
zero. Any `contaminated` or `harness-error` run makes the eval exit 1.

### Grading

The graders are the case's own `graders/*.md`, read with the `claude plugin eval`
semantics listed above:

- `regex`: `pattern` (JavaScript syntax; named groups are translated), `flags`,
  `match` and `target`;
- `tool_used` and `tool_order`;
- `file_exists`;
- `llm`.

Codex items are mapped to Claude Code tool names, so v1 graders apply unchanged:

| Codex item | Tool name |
|---|---|
| `command_execution` | `Bash` `{"command": …}` |
| a command that reads `.agents/skills/<name>/SKILL.md` | also `Skill` `{"skill": "<name>"}` (Codex's own sign that a skill fired) |
| `file_change` | `Edit` |
| `mcp_tool_call` | `mcp__<server>__<tool>` |
| `web_search` | `WebSearch` |

Targets map like this:

- `trace` is the event stream;
- `files` lists the files the run created (the git diff against the baseline);
- `{source: file, path}` reads the workspace.

The v1 scoring rule holds. With more than one condition, `tool_used: Skill` and
`arm: with-only` graders are reported but not scored, unless every grader would be
excluded or `arm: both` is set. A run's score is the weighted fraction of scored
graders that passed.

**The llm judge outside `claude plugin eval`** is itself an isolated `codex exec`,
once per vote, three votes, and PASS on two:

- **Where it runs.** Each vote gets its own scratch HOME, CODEX_HOME and empty
  folder under `<out>/judges/`, and the same preflight.
- **How it is called.**
  - `--sandbox read-only`, `--skip-git-repo-check`;
  - `--output-schema` asking for `{"verdict": "PASS"|"FAIL", "reason": …}`;
  - `--model <--judge-model, default --model>`.
- **What it sees.** The rubric, the focus text (an `llm` grader's `trace` focus
  sees the first and last 12 events), and **the workspace diff**, with "trust it
  over anything the agent says it did". The diff is cut at 40,000 characters.
- **When it fails.** A judge that exits non-zero or returns no verdict makes the
  run a `harness-error`.
- **Bias.** A Codex model judging a Codex model is a known bias. Pin a different
  `--judge-model` when you can.

`baseline` graders need a Claude transcript, and `mock_calls` needs MCP mocks. A
case with either is refused before any run (exit 2).

### Statistics and the pinned baseline

- **Intervals.** k/n per condition comes with its 95% Clopper-Pearson interval
  (`src/cps_harness/eval/stats.py`). It is the beta-quantile form of the exact
  binomial test, written from the formula with the stdlib only:
  - the incomplete beta by continued fraction (DLMF 8.17.22, modified Lentz);
  - the quantile by bisection.

  `tests/eval/test_eval_stats.py` pins it to R's `binom.test` values and to the
  closed forms. At n = 3, 3/3 gives [0.29, 1.00] and 2/3 gives [0.09, 0.99]: one
  case at three runs proves little.
- **The gate.** It is per-case flips against a pinned baseline, not the aggregate
  (test-skills' skills/test-llm/SKILL.md:51-89). Pass an earlier `<out>/report.json` as
  `--compare`:
  - a case whose `real` verdict went pass → fail is `regressed`, and the eval
    exits 1;
  - fail → pass is reported as `fixed`.

  The baseline must be comparable, or the eval exits 2 before running anything:
  the same runtime (a v1 report counts as `claude`), the same `--model` and the
  same `--threshold`. The CLI version is recorded, not compared.

### Running it

```bash
uv run cps eval --runtime codex --model <id> --dry-run       # every command; touches nothing
uv run cps eval --runtime codex --model <id> --case 'qa-check-*' --runs 1
uv run cps eval --runtime codex --model <id> --defects defects.toml --compare <pinned>/report.json
```

- **`--dry-run`.**
  - It prints, for every (case × condition × repeat), the run folder and the
    exact `codex exec` line.
  - It also prints the agent and judge call counts, the environment names (never
    values), whether the key is set, any preflight refusal of the machine, and the
    `codex` version.
  - It renders `real` in memory and checks that every condition's sources build.
  - It writes nothing and runs only `codex --version`. It exits 0 even without
    `codex`.
- **Output.** Results go to `--out` (by default `$XDG_STATE_HOME/cps/eval/<stamp>/`):
  - `<out>/report.json` (`cps-eval-report/2`): v1's per-case fields, plus `conditions`
    (k/n, `ci95`, `outcomes`), `contrasts`, `sensitivity`, `notes`, `usage` (agent
    runs, summed per turn), `judge_usage` and `shadowed_in_caller_home`;
  - `<out>/report.md`;
  - `<out>/sources/`;
  - `<out>/runs/`, which also holds each run's Codex session rollout in its scratch
    CODEX_HOME;
  - `<out>/judges/`.

  These hold prompts and replies, so they stay outside the repo. The runs root
  can't be inside a git tree anyway.
- **Exit codes.**
  - 0: every case met its expectation;
  - 1: a case did not, a run was contaminated or a harness error, or `--compare`
    found a regression;
  - 2: bad flags, cases or defects, or a baseline that isn't comparable;
  - 3: `codex` is missing or prints no version, or the API key variable is not set;
  - 4: the preflight refused.
- **Refused for codex:** `--max-cost-usd`, because Codex exec has no cost ceiling.
  Cap the cost with `--runs` and `--case`. `--keep-temp` is refused too, because
  codex run folders are always kept.

### First live run

1. Run `codex --version` and `codex exec --help`, and check the flags above. Then
   run `cps eval --runtime codex --model <pinned id> --dry-run` and read the
   preflight lines.
2. Smoke test: `--case qa-check-fires --case qa-check-stays-quiet --runs 1
   --condition none --condition real`. That is 4 agent runs and up to 12 judge
   votes (each case has one `llm` grader).

   - **Tokens.** Codex's own sample run used about 25k input tokens, mostly cached,
     for a trivial task (non-interactive-mode page). Expect roughly 0.4-0.6M input
     tokens and well under 50k output tokens.
   - **Cost.** That is about $0.5-$5 at $1-$10 per million input tokens. That price
     range is an assumption, not a checked price list.
   - **What to read.** Check `<run>/run.json` (`canaries_reached` must be empty), the
     `<run>/events.jsonl` item types (does the `command_execution` that reads `<skill>/SKILL.md`
     appear?) and whether `--output-schema` verdicts parse.
3. Then the full suite. 11 cases × 3 conditions × 3 runs is 99 agent runs, plus up
   to 297 judge votes: roughly 10-15M input tokens. Pin that `<out>/report.json` as the
   baseline, run it again unchanged to measure the noise floor, and only then gate
   on flips.
