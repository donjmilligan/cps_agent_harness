# `cps doctor` content lint

`cps doctor` checks install state first (stale, edited, dangling, foreign,
shadowed, double-load). Then it lints the content of the repo's `.agents/`
with model-free, deterministic checks (`src/cps_harness/lint/`). Nothing is
sent to a model, and the same tree always gives the same findings.

```bash
cps doctor               # file checks, then the lint
cps doctor --no-lint     # file checks only
cps doctor --lint-only   # the lint only
cps doctor --json        # findings, plus a "lint" list: {category, path, message, severity, suppressed}
```

- An **error** fails the exit code (1).
- A **warning** is printed, and `doctor` still exits 0. Double-load warnings
  work the same way.
- A **suppressed** finding is printed with its reason and never fails.

The lint runs over the repo's `.agents/` only, not over global installs.
`--no-lint` and `--lint-only` can't be combined.

## Checks

The check id is the finding's `category`, and it is what a suppression names.

### Content (docs/FINDINGS.md, Top 10 #2)

| Check | Severity | Fires when |
|---|---|---|
| `frontmatter` | error | A file breaks a contract §1 rule. An agent, skill or check has no `name`, a `name` that isn't kebab-case, or a `name` that differs from its file stem or folder. A skill folder has no `<skill>/SKILL.md`, or a skill `name` is over 64 characters. An agent's `model` isn't a tier, or its `tools` isn't a list. A rule's `globs` isn't a list, or its `always` isn't a bool. `argument-hint` or `severity-default` isn't a string. There is no frontmatter or it doesn't parse, or `AGENTS.md` has frontmatter. |
| `description-missing` | error | `description` is absent, empty or not a string. This covers agents, skills, commands, rules and checks. |
| `description-length` | error | `description` is over 1024 characters. |
| `description-cue` | warn | An agent or skill `description` has no routing cue (see below). Commands, rules and checks are picked by name or glob, so they don't need one. |
| `description-collision` | error ≥ 0.75, warn ≥ 0.5 | Two agent descriptions, or two skill descriptions, are too similar by TF-IDF cosine. Agents are compared only with agents, and skills only with skills. |
| `skill-link` | error | A skill's Markdown names a `<skill>/references/<file>` or `<skill>/scripts/<file>` path that resolves neither inside the skill folder nor from the repo root (a repo-level `scripts/<tool>` is a valid link). |
| `model-pin` | error | A dated vendor model ID appears in any text file under `.agents/`. |
| `codex-size` | error | `.agents/AGENTS.md`, which Codex loads as `AGENTS.md`, is over 32 KiB. |

**Routing cue.** A description has a routing cue when it contains one of the
following (case-insensitive; `ROUTING_CUE` in `src/cps_harness/lint/content.py`):

- a pick verb, optionally followed by "this", "it", "me", "this agent" or
  "this skill", and then a condition word:
  - pick verbs: use, uses, used, trigger, triggers, triggered, invoke,
    invokes, invoked, pick, choose;
  - condition words: when, whenever, if, for, to, before, after, on, once,
    during, while;
- "only" followed by when, if, after, before or once;
- "for when".

Examples that pass are "Use when a PRD exists", "Trigger before drafting" and
"only after spec-reviewer returns". "Reviews code carefully" does not pass.

**Collisions.** Each item's document is its name tokens twice plus its
description tokens. Tokens are lower-cased, stop words are removed, light
suffixes are stripped, and a few clipped forms are folded (`docs` becomes
`document`). Weights are TF × `log(1 + n / (1 + df))`, and items are compared
by plain cosine. This follows agent-skills' scripts/run-evals.js, which the
thresholds came from. Those thresholds were measured on that repo's 26
skills, not on our agents or skills; see the comments on `COLLISION_ERROR`
and `COLLISION_WARN`.

**Links.** These don't count as links:

- a path preceded by `/` or `.`, such as a URL or `../scripts/x`;
- a path holding `<`, `>`, `{`, `}`, `*` or `$`, which is a placeholder;
- the bare folders `<skill>/scripts/` and `<skill>/references/`.

A path resolves against the skill folder, then against the folder of the
Markdown file that names it.

**Model pins.** A pin is a vendor family prefix (claude, gpt, chatgpt, o1-o9,
gemini, grok, mistral, codestral, deepseek, llama, qwen) followed by one
hyphenated part that is a date stamp. The stamp is `YYYYMMDD`, `YYYY-MM-DD`,
`MM-DD`, or a 4-digit `MMDD` or `YYMM`:

- dated pins: `claude-3-5-sonnet-20241022`, `gpt-4o-2024-08-06`,
  `gemini-2.5-pro-preview-05-06`, `mistral-large-2411`;
- not pins: undated aliases such as `claude-sonnet-4-5` and `gpt-5`.

The `frontmatter` check holds agent `model` fields to tiers in any case.
`.agents/config/` is never read, because it is project-owned (contract v1.1 i),
and neither is `.agents/.cps-manifest.json`.

### Supply chain (docs/FINDINGS.md, Top 10 #10)

| Check | Severity | Fires when |
|---|---|---|
| `mcp-unpinned` | error | A server in `.agents/mcp.json` is launched by a package runner with a floating spec. |
| `mcp-json` | error | `.agents/mcp.json` doesn't parse, isn't `{"mcpServers": {...}}`, or has non-string `args`. |
| `hook-broad-scope` | warn | A `PreToolUse` or `PostToolUse` entry in `.agents/hooks/hooks.json` has no `matcher`, or a match-all one (`""`, `*`, `.*`, `".+"`, `^.*$`). Any `UserPromptSubmit` entry also fires: Claude Code takes no matcher for that event, so it sees every prompt. |
| `hooks-json` | error | `.agents/hooks/hooks.json` doesn't parse or isn't `{"hooks": [...]}`. |
| `permissions-json` | error | `.agents/permissions.json` doesn't parse or breaks the schema in `docs/permissions.md` (one finding per problem). The renderers that read it refuse it the same way. |
| `vendored-skill` | error | A skill with the `<skill>/source.json` marker is incomplete (see below). |

**Runners checked.** These commands count as package runners:

- `npx`, `bunx`, `pnpx`, `pnpm dlx`, `yarn dlx` and `bun x`;
- `uvx` and `uv tool run`;
- any of these behind `cmd /c`;
- a `command` string holding the whole command line.

**What gets checked.** For npm-style runners, the specs come from `-p` /
`--package`; with no `-p`, the first positional argument is the spec. For uv,
the spec is `--from`, or the first positional argument, plus every `--with`.

**Pinned or floating.**

- An npm spec is pinned by an exact version (`pkg@1.2.3`).
- A Python spec is pinned by `==` / `===` or uv's `pkg@1.2.3`.
- A git spec is pinned only by a full 40-hex commit.
- A local path (`./x`, `/x`, `file:`) isn't checked.
- No version, a dist-tag (`@latest`, `@next`), a range (`^1`, `>=1`, `1.x`)
  or a URL is floating.

`uv run --project <dir>` runs local code and isn't a runner.

### The vendored-skill marker: `<skill>/source.json`

A skill folder under `.agents/skills/<name>/` that contains `<skill>/source.json`
declares that the skill is third-party content copied in. The lint then
requires all of these:

```json
{
  "repo": "owner/name",
  "commit": "<40 lowercase hex characters>",
  "license": "MIT",
  "path": "skills/<name>",
  "include": ["SKILL.md", "scripts"]
}
```

- `repo` is `owner/name` (GitHub) or an `https://` URL.
- `commit` is the full 40-hex sha that was reviewed. It is never a branch,
  a tag or a short sha.
- `license` is the upstream SPDX id, and it must not be empty.
- A license file sits beside `<skill>/source.json`. Any of these names counts,
  ignoring case: LICENSE, LICENSE.md, LICENSE.txt, LICENCE,
  LICENCE.md, LICENCE.txt, COPYING.
- `path`, `include` and other keys are optional and aren't checked.

The shape is claude-code-templates' `<skill>/source.json`
(`cli-tool/src/external-skill.js:1-60`), cited in docs/FINDINGS.md §6. A
skill without the marker is treated as our own. The lint can't detect a copied
skill whose `<skill>/source.json` was left out, so add one whenever you import.
Before you copy, check the license table in docs/FINDINGS.md.

## Suppressions: `<repo>/.cps-lint.toml`

When a finding is intended, suppress it in `<repo>/.cps-lint.toml` at the repo root,
beside `.agents/`:

```toml
[[suppress]]
check  = "description-cue"                   # a check id from the tables above
path   = ".agents/agents/spec-reviewer.md"   # repo-relative path; fnmatch globs allowed
reason = "Routed by its review stage, which the router sees in its name"
```

- All three keys are required. A missing key, an unknown check or a TOML
  error is reported as a `suppressions` error.
- A suppression that matches nothing is reported as a `suppression-unused`
  warning, so stale ones surface.
- A suppressed finding is still printed, with its reason.

The file lives outside `.agents/` for two reasons:

- `source = ".agents"` renders hash the whole folder for staleness (contract
  v1.1 d), so a lint file inside it would mark them stale.
- `.agents/config/` is project-owned, and cps never reads it.

## Not built (follow-ups)

- **Routing prompts.** FINDINGS #2 lists a further check: positive routing
  prompts must rank their item in the top 3, and negative prompts must not
  rank it first. `src/cps_harness/lint/tfidf.py` already has the scoring for it. It still needs a
  prompt file format (FINDINGS suggests a routing file under `.agents/evals/<name>`), which
  isn't in the contract §1 layout, and content for it. It needs a contract
  change and content before it can run.
- **Other runners.** `docker run image:latest` and `pipx run` aren't checked.
  Neither are package invocations inside skill or command Markdown, which run
  agent-invoked and behind permissions (the same scope that
  claude-plugins-community's scanner chose).
- **`<skill>/assets/` links.** Links to a skill's `<skill>/assets/` folder aren't checked.
  Only `<skill>/references/` and `<skill>/scripts/` are, as FINDINGS #2 scoped it.
