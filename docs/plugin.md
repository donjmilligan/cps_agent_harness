# Claude Code plugin and marketplace

`cps plugin` renders `.agents/` into a Claude Code plugin, and can wrap that
plugin in a self-hosted marketplace (FINDINGS #7, §4). It's a one-command
install route for teammates. `cps eval` (FINDINGS #1) needs it too.

```bash
cps plugin build       [REPO] [--out DIR] [--name NAME] [--version V] [--validate [--strict]]
cps plugin marketplace [REPO] [--out DIR] [--name NAME] [--marketplace-name M] [--owner O] [--validate [--strict]]
```

| Command | Writes | Default `--out` |
|---|---|---|
| `build` | one plugin folder | `dist/plugins/<name>` |
| `marketplace` | `<root>/.claude-plugin/marketplace.json`, plus the plugin at `plugins/<name>` | `dist/marketplace` |

Both commands share these flags:

- `--name`: the plugin name, in kebab-case. It defaults to the repo's folder
  name. In a git worktree it defaults to the primary checkout's name, so
  `cps_agent_harness` becomes `cps-agent-harness`.
- `--version`: no default. With no version, a git-hosted marketplace versions
  the plugin by commit SHA, so users get every push. Set it only to pin a
  release.
- `--description`: the plugin's description.
- `--author`: the plugin's author.

`dist/` is git-ignored. Don't commit a built plugin.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | Built. Validation passed, or was skipped and said so. |
| 1 | `claude plugin validate` failed. |
| 2 | Bad input: no `.agents/`, a name Claude Code refuses, or an unsafe `--out`. |

## What goes where

| `.agents/` | Plugin | How |
|---|---|---|
| `agents/*.md` | `agents/*.md` | `renderers.claude.agents`: the model tier becomes an alias, and the other fields pass through. |
| `skills/<n>/` | `skills/<n>/` | Copied byte for byte. |
| `rules/<n>.md` | `skills/rule-<n>/SKILL.md` | `renderers.claude.rule_frontmatter`: `globs` become `paths`, and an `always` rule gets no `paths`. |
| `commands/*.md` | `commands/*.md` | Copied byte for byte. |
| `.agents/hooks/hooks.json` and its scripts | `<plugin>/hooks/hooks.json` and `<plugin>/hooks/<script>` | `renderers.claude.hook_events`. Each command is `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/<script>"`. |
| `.agents/mcp.json` | `<plugin>/.mcp.json`, in the wrapped `{"mcpServers": …}` shape | Repo paths are bundled and rewritten; see below. |
| `x-env-passthrough` in `.agents/mcp.json`, with `.env.example` | `userConfig` in `<plugin>/.claude-plugin/plugin.json` | Holds names only; see below. |
| `AGENTS.md` | Left out | See below. |
| `.agents/recipes/` | Left out | goose only. |
| `.agents/checks/` | Left out | goose only. |
| `.agents/config/*` | Left out | Project-owned (contract §1). |
| `.agents/evals/` | Left out | Eval cases, read only by `cps eval` (contract §1, v1.2). |

Why the Claude Code rules are reshaped:

- **Rules become skills.** A plugin has no rules component, and Claude Code
  doesn't load a `CLAUDE.md` at the plugin root. Its docs say to write
  instructions as a skill
  ([components](https://code.claude.com/docs/en/plugins/components)). A skill
  loads when its description matches the task, or when its `paths` match a
  file. So an `always: true` rule becomes a skill the model *may* load. This
  mapping is lossy: if a rule must hold every time, enforce it with a hook.
- **`AGENTS.md` is left out.** It holds instructions for working in *this*
  repo, which don't belong in every project that installs the plugin.

### Hooks

- **Commands are quoted.** Hook commands run through a shell, so the whole
  script path is double-quoted: `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/x.py"`.
  An install path with a space then stays one word. `claude plugin validate`
  warns on an unquoted variable.
- **Matchers are mapped.** A plugin's MCP tools are named
  `mcp__plugin_<plugin>_<server>__<tool>`, and "a matcher on the server name
  alone never fires" (same page). So `mcp__<server>__` becomes
  `mcp__plugin_<plugin>_<server>__` for each server the plugin declares.
  - Built-in tool names, such as `Bash`, pass through unchanged.
  - Wildcard forms, such as `^mcp__.*([Ss]lack|[Cc]lick[Uu]p).*__`, already
    match the plugin names and pass through unchanged.
  - A matcher that names a server through an alternation group, such as
    `mcp__(slack|clickup)__`, isn't rewritten. Write `mcp__slack__…|mcp__clickup__…`
    instead.
- **Every script is bundled.** All the scripts beside `.agents/hooks/hooks.json` are
  bundled, so sibling imports such as `hooklib` keep working.

### MCP servers and `userConfig`

**Repo paths.** A server `command` or argument that names a path in the repo
(for example `--project clients/slack`) only works from the repo root. The
build handles it in three steps:

1. It copies that folder into the plugin.
2. It rewrites the reference to `${CLAUDE_PLUGIN_ROOT}/clients/slack`.
3. For `uv` servers, it sets
   `UV_PROJECT_ENVIRONMENT=${CLAUDE_PLUGIN_DATA}/venvs/<server>`. Without
   this, uv would create the venv inside the plugin root, which is replaced
   on every update.

An absolute path in `.agents/mcp.json` is refused.

**What a copy leaves out.** Bundling a folder, a skill or a hook script skips
these files:

- caches, `.venv`, `.git` and `node_modules`;
- `.env` and `.env.*`, apart from `.env.example`;
- anything git ignores.

**`userConfig`** lists the variables in `x-env-passthrough`, by **name** only:

- Each option is a `string`.
  - Its `title` is the variable's name.
  - Its `description` is the comment above the variable in `.env.example`.
- An option is `sensitive: true` when the name ends in `_TOKEN`, `_SECRET`,
  `_KEY` or `_PASSWORD`. Claude Code then masks the input and keeps the value
  in secure storage.
- No option has a `default`, and no value is ever read from `.env.example`.
- Each server's `env` gets `"VAR": "${user_config.VAR}"`, but only for its own
  variables. A variable goes to the servers named in the variable or in its
  `.env.example` section header. One that names no server, such as
  `HARNESS_ENV_FILE`, goes to all of them.

Users set the values with `/plugin configure <plugin>@<marketplace>` or
`claude plugin install … --config KEY=VALUE`.

## Self-hosting this repo as a marketplace

`cps plugin marketplace` writes a marketplace root:

```
dist/marketplace/
├── .claude-plugin/marketplace.json   # source: "./plugins/<name>"
├── plugins/<name>/                   # the built plugin
└── .cps-build.json                   # what cps wrote (for pruning)
```

The marketplace follows these rules:

- Its relative `source` resolves from the marketplace root, the folder that
  holds `<root>/.claude-plugin/`, not from that folder itself. It starts with
  `./` and never contains `..`.
- The entry name equals the plugin's own `name`.
- The entry has no `version`, because the plugin's own `<plugin>/.claude-plugin/plugin.json` would win and validate
  warns about the duplicate.

To try the marketplace locally:

```bash
claude plugin marketplace add ./dist/marketplace
claude plugin install <name>@<marketplace>
```

To host it, push that folder's contents to a git repo or branch. Teammates
then run `claude plugin marketplace add <owner>/<repo>`. The committed copy is
a build output, so rebuild it with `cps plugin marketplace` rather than
editing it by hand.

## Validation

`--validate` runs `claude plugin validate --json <out>` and prints each error
and warning, then a verdict line. `--strict` passes `--strict` through, so
warnings also fail. The marketplace command validates the marketplace root
and then the plugin folder, because a marketplace run doesn't read plugin
component files.

When `claude` isn't on PATH, the command prints
`validate: skipped: \`claude\` is not on PATH` and exits 0. A skip is never
reported as a pass. A validator that crashes, or that prints no JSON report,
is an error (exit 1).

On this repo, `cps plugin marketplace --validate` with Claude Code 2.1.332
passes with two warnings: no `version` and no `author`. Both are deliberate
defaults; pass `--version` or `--author` to clear them.

## Safety of `--out`

A build is computed in memory before anything is written. Each output root
gets a `<out>/.cps-build.json` that lists the files written there.

- **Rebuilds prune their own files.** On a rebuild, a file listed in the old
  marker that the new build no longer produces is removed. Nothing else is
  touched.
- **Unknown folders are refused.** A non-empty `--out` with no marker is
  refused, and so is any path inside `.agents/`.

## Not done here

- **A `<plugin>/.codex-plugin/plugin.json` twin.** FINDINGS §4 records that one exists
  (promptfoo, agent-skills). It doesn't document the format, and it wasn't
  verified against Codex docs, so it's a follow-up.
- **`relevance` signals and `renames`.** They're a follow-up for when the
  marketplace lists more than one plugin.
- **No `engines` field.** FINDINGS §4 says to skip it for now.

## Sources (checked 2026-11-27)

- <https://code.claude.com/docs/en/plugins-reference>: the manifest fields,
  `userConfig`, path rules, environment variables and quoting.
- <https://code.claude.com/docs/en/plugins/components>: the layout, rules as
  skills, plugin MCP tool names in matchers, and `${CLAUDE_PLUGIN_DATA}` for
  venvs.
- <https://code.claude.com/docs/en/plugin-marketplaces> and
  <https://code.claude.com/docs/en/plugins/marketplace-reference>: the
  required fields, relative sources, and reserved names.
- <https://code.claude.com/docs/en/plugins/cli-reference>: `plugin validate`,
  `--json`, `--strict` and the exit codes 0, 1 and 2.
- <https://code.claude.com/docs/en/plugins/loading>: versions, and why to
  leave `version` unset.
- <https://code.claude.com/docs/en/skills>: skill `paths`.
