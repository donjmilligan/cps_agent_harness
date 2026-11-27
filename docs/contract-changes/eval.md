# Proposal: `.agents/evals/` in the adapter contract

**Status: PROPOSAL** for the orchestrator to fold into `docs/adapter-contract.md`.
This file does not change the contract, and the contract text below is not in force
until it is folded in. It comes from branch `feature/eval-v1` (FINDINGS #1). The
full user-facing spec is `docs/evals.md`.

## 1. Add `evals/` to the §1 tree

```
.agents/
├── ...
├── evals/<case>/        # eval cases for `cps eval` (v1.2); no adapter links or renders them
└── config/              # ...
```

Proposed text for §1, after `.agents/config/`:

> `.agents/evals/<case>/` holds eval cases read only by `cps eval`
> (`docs/evals.md`). No adapter entry may name `.agents/evals` as a source; `cps
> eval` renders the cases into a temporary plugin of its own and never into the
> repo. A case is a folder whose name is kebab-case, holding:
>
> | File | Required | Meaning |
> |---|---|---|
> | `<case>/prompt.md` | yes | The prompt (body). Optional frontmatter, limited to `description`, `tags`, `expected_outcome`, `max_turns`, `timeout_seconds`, `allowed_tools`, `disallowed_tools`, `append_system_prompt`, `env`. Unknown keys are errors. A body line `{{cps-include: <repo-relative path>}}` is replaced by that file's text. |
> | `graders/*.md` | yes, at least one | One grader per file, in the `claude plugin eval` grader format: `type` (`regex`, `tool_used`, `tool_order`, `file_exists`, `llm`, `baseline`), optional `weight`, optional `arm` (`with-only`, `both`), plus the type's options. Copied byte for byte. |
> | `<case>/fixtures/` | no | Files the agent may read during a run. The case must list `Read` in `allowed_tools`. |
> | `<case>/case.toml` | no | `runs` (1 to 50, default 3), `model` (a tier: `fast`, `balanced` or `deep`, default `balanced`; never `inherit` or a vendor ID), `ablation` (`with-without` or `none`), `source` (provenance), and `[expect]` with `with` and `without`, each `pass`, `fail` or `any`. Unknown keys are errors. |

## 2. Decisions the orchestrator needs to make

1. **Staleness of folder-source renders (a real effect today).** Contract v1.1 (d)
   hashes every file under `.agents` except `.agents/config/` for a
   `source = ".agents"` render. Gemini, Qwen, OpenCode and goose use one
   (`adapters/{gemini,qwen,opencode,goose}.toml`). So on this branch,
   `uv run cps doctor` reports `stale .gemini/settings.json: source .agents
   changed since the last write` and exits 1. That is expected: the orchestrator
   regenerates the output at merge, and this branch runs no `cps sync`. After that,
   any edit to an eval case marks those renders stale too, although none of those
   renderers reads `.agents/evals`. **Proposal:** exclude `.agents/evals/` from
   folder-source hashing, as `.agents/config/` already is. This is a one-line
   change in the engine's folder hash (`src/cps_harness/engine.py`, not in this
   lane). The alternative is to accept the extra `cps sync` after case edits.
2. **`cps-include` reaches outside `.agents/`.** It reads only files inside the
   repo, refusing a path that resolves outside it, and only at eval time. It exists
   so that `.agents/` (published into every runtime and leak-scanned by
   `tests/workflows/test_contract.py`) never holds source data with synthetic chat
   IDs. Confirm that this is acceptable as contract vocabulary, or keep it as a
   `cps eval` feature only.
3. **Tier to model.** Eval cases reuse the agent-frontmatter tiers, and the Claude
   renderer's mapping (`TIERS` in `src/cps_harness/renderers/claude.py`) turns a
   tier into an alias. A full model ID is passed only on the `cps eval --model`
   command line, never in `.agents/`, which keeps the "no vendor model IDs" rule.
4. **No adapter target.** `cps eval` reads `.agents/evals/` itself, and no
   `[[project]]` or `[[global]]` entry should link it into a runtime folder. Once
   FINDINGS #7 (the Claude Code plugin emitter) lands, it should leave
   `.agents/evals/` out of the published plugin. Eval cases are test data, not a
   component.

## 3. Changelog line (proposed)

> **v1.2** `.agents/evals/<case>/` (prompt.md, graders/*.md, fixtures/, case.toml)
> is read by `cps eval` only; no adapter sources it; excluded from folder-source
> staleness (if decision 1 is accepted).
