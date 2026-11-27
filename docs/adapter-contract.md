# Adapter contract

**Version 1.1** (2026-11-27). v1 was frozen at bootstrap and every wave-1 slice
built against it; v1.1 is the integration revision (see the
[changelog](#changelog)). To change the contract, report the need to the
orchestrator. Don't edit it in a slice branch.

## 1. `.agents/` is the only source of truth

```
.agents/
├── AGENTS.md            # project instructions, in plain Markdown, no frontmatter
├── agents/<name>.md     # subagents / personas
├── skills/<name>/SKILL.md  (+ supporting files)  # Agent Skills standard
├── commands/<name>.md   # slash commands / prompts
├── rules/<name>.md      # modular rules
├── hooks/hooks.json     # lifecycle hooks (+ scripts beside it)
├── recipes/<name>.yaml  # goose recipes (other runtimes ignore them)
├── checks/<name>.md     # review checks (goose `review`, and qa)
├── mcp.json             # MCP servers, in the `{"mcpServers": {...}}` shape
└── config/              # project-owned config (see below); cps never touches it
```

`.agents/config/` holds project-owned settings that skills read, such as
`.agents/config/fan-out.toml`. The engine never reads, links, renders or prunes it, and no
adapter entry may name it as a source. Personal overrides go in
`*.local.toml` beside them, which `.gitignore` excludes
(`.agents/config/*.local.toml`).

### Frontmatter

All frontmatter is YAML between `---` lines. Fields not listed here are passed
through to runtimes that understand them and dropped by renderers that don't.

**agents/*.md**

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Kebab-case. Must equal the file stem. |
| `description` | yes | When to use this agent. One or two sentences. |
| `tools` | no | List of tool names in Claude Code spelling (`Read`, `Edit`, `Bash`, …). Renderers translate it or drop it. |
| `model` | no | `inherit` (default), or a tier: `fast`, `balanced` or `deep`. Never a vendor model ID. Each adapter maps the tier to its runtime. |

**skills/<name>/SKILL.md** follows the Agent Skills standard: `name` (equal to
the folder name) and `description` are required. A skill is linked or copied
as a whole folder.

**commands/*.md** has `description` (required) and `argument-hint`
(optional). The body may use `$ARGUMENTS`.

**rules/*.md**

| Field | Required | Meaning |
|---|---|---|
| `description` | yes | One line. |
| `globs` | no | List of path globs the rule applies to. |
| `always` | no | `true` means the rule is always in context. Default `false`, which means the rule applies by glob or on request. |

**hooks/hooks.json** has this shape:
`{"hooks": [{"event": "<Event>", "matcher": "<tool regex or omitted>", "command": "<path relative to .agents/hooks>", "timeout": <s>}]}`.
Event names use Claude Code spelling (`PreToolUse`, `PostToolUse`,
`UserPromptSubmit`, `SessionStart`, `Stop`, `SubagentStop`, `Notification`,
`PreCompact`, `SessionEnd`). An adapter that can't express an event leaves it
out and lists it under `unsupported` in its TOML.

An entry may carry extra keys, for example `"onFailure": "block"` (v1.1). A
renderer whose runtime understands a key passes it through (the Claude
renderer copies every extra key onto the handler); every other renderer
ignores it.

**checks/*.md** (v1.1)

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Kebab-case. Must equal the file stem. |
| `description` | yes | What the check looks for. One or two sentences. |
| `severity-default` | no | The severity a finding gets when the check doesn't say otherwise. |

## 2. `adapters/<runtime>.toml`

There is one file per runtime. The engine loads every `adapters/*.toml`.

```toml
name    = "cursor"                 # equals the file stem; used for --only
display = "Cursor"
detect  = [".cursor", "bin:cursor-agent"]   # a path in the repo or under ~, or "bin:<exe>" on PATH
docs    = [{ url = "https://…", checked = "2026-11-27" }]
unsupported = ["hooks:PreCompact"]          # optional, informational; vocabulary below
also_reads  = [".agents/skills", ".claude/agents"]  # optional, v1.1; see below

[[project]]                        # applied by `cps init <repo>` / `cps sync`
kind   = "link-dir"                # link-dir | link-file | render | copy
source = ".agents/skills"          # relative to the repo root
target = ".cursor/skills"          # relative to the repo root

[[project]]
kind     = "render"
source   = ".agents/rules"
target   = ".cursor/rules"
renderer = "cursor"                # module src/cps_harness/renderers/cursor.py

[[global]]                         # applied by `cps install`; target is relative to $HOME
kind   = "link-dir"
source = ".agents/skills"          # relative to the cps checkout (or the repo, with --from)
target = ".cursor/skills-cursor"
```

### `unsupported` (v1.1)

Each entry is `<feature>[:<detail>]`.

- `feature` is one of `instructions`, `agents`, `skills`, `commands`, `rules`,
  `hooks`, `mcp`, `recipes`, `checks`.
- `detail` is optional. It is a contract hook event name (`hooks:PreCompact`),
  `global` or `project` (the scope that lacks the feature), or a short
  lowercase token naming the lossy part (`agents:model`, `rules:on-request`,
  `commands:$ARGUMENTS`). For `hooks`, only an event name, `global` or
  `project` is allowed.

`cps` refuses an adapter whose `unsupported` breaks this vocabulary
(`tests/core/test_contract_v11.py`).

### `also_reads` (v1.1)

Paths this runtime loads besides its own entries' targets, usually another
runtime's paths: Cursor reads `.claude/agents` and `.claude/skills`, Devin
reads hooks from `.claude/settings.json` and `.cursor/rules`, Grok reads
`CLAUDE.md`, `.claude/rules` and `.mcp.json`, Copilot in VS Code reads
`.claude/rules`. A path under `.agents/` records a native read (Cursor reads
`.agents/skills` itself). A `~/` path applies to global installs, any other
path to the project.

`cps doctor` reports **double-load** when one source reaches a runtime twice:
another selected adapter writes a path in its `also_reads`, and the runtime
already gets the same source through its own entries, a native read, or a
second such path. Double-load is a warning: `doctor` prints it and still
exits 0. A skill and a command sharing a name (`fan-out`, `start-day` and so
on) is intended, and is neither double-load nor shadowing.

### Kinds

| Kind | Engine behaviour |
|---|---|
| `link-dir` | Make `target` a **relative** symlink to the `source` folder. If `target` exists and isn't cps-owned, stop and report. Never overwrite. |
| `link-file` | The same, for one file. Example: `CLAUDE.md -> .agents/AGENTS.md`. |
| `render` | Call `renderer.render(source_path, ctx)`. Write every returned file under `target`, with the generated header. Record each file in the manifest. |
| `copy` | Copy files byte for byte, with no header when the runtime parses the file strictly. Record each file in the manifest. Used where a runtime refuses symlinks (goose opens files with `O_NOFOLLOW`). |

Optional keys on any entry:

- `when = "exists"`: apply the entry only if `source` exists.
- `mode = "dir-per-item"`: for `copy` and `link-dir`, link or copy each child
  rather than the folder itself.

Targets (v1.1):

- **Root target.** A `render` or `copy` entry may set `target = "."`, the repo
  root (or `$HOME` for `[[global]]`). Its outputs are files at the root, for
  example Roo's `.roomodes`. The engine owns those files through the manifest
  and prunes only manifest paths. It never owns, links or prunes `.` itself.
  Links can't target `.`.
- **Shared folders.** Several `render` or `copy` entries may write into one
  folder (Kiro renders rules and commands into `.kiro/steering`). Two entries
  writing the same file is an error, and so is any other entry at the target
  of a link.
- **Nothing under `.agents/`.** A `[[project]]` target may not lie under
  `.agents/`, the source tree. This is why goose's project hooks and MCP (which
  goose reads only from `<repo>/.agents/plugins/`) stay `unsupported`.
- **Foreign paths.** A `render` or `copy` whose output path exists and isn't in
  the manifest is reported as **foreign** and left untouched, exactly like a
  link target. (It is adopted quietly only if it already holds the bytes cps
  would write.)

Sources (v1.1): `source = ".agents"`, the whole folder, is allowed for a
renderer that reads several parts of it at once (`.gemini/settings.json`,
`.qwen/settings.json`, `.opencode/opencode.json`, the goose plugin). Staleness for
a folder source hashes every file under it (except the project-owned
`.agents/config/`), so any other change under `.agents/`
marks such a render stale.

## 3. Renderers

`src/cps_harness/renderers/<renderer>.py` exports:

```python
def render(src: pathlib.Path, ctx: RenderContext) -> dict[pathlib.PurePosixPath, str]:
    """Return {relative output path under target: file text}. Pure: no I/O except reading src."""
```

`RenderContext` is a frozen dataclass in `src/cps_harness/context.py`, which
ships at bootstrap:

- `repo_root: Path`;
- `agents_dir: Path`;
- `runtime: str`;
- `scope: Literal["project", "global"]`, default `"project"` (v1.1);
- `target_root: Path`, where outputs land: the repo root for a project
  render, `$HOME` for a global one. It defaults to `repo_root` (v1.1);
- `header(source_rel: str, comment: str = "<!-- {} -->") -> str`;
- `source_path(path: Path) -> str` (v1.1): how output should name a file under
  `agents_dir`, repo-relative in a project and absolute in a global render.

Paths inside rendered output (v1.1):

- **Project renders are committed**, so they hold no absolute path. Hook
  commands and instruction lists name files under `.agents/` repo-relatively, or under
  the runtime's project-dir variable where it has one. Claude Code hooks render
  as `python3 "${CLAUDE_PROJECT_DIR}/.agents/hooks/<script>"`, Gemini's as
  `"$GEMINI_PROJECT_DIR"/.agents/hooks/<script>`, and Codex and Copilot resolve
  from `"$(git rev-parse --show-toplevel)"`.
- **Global renders** may use absolute paths under `ctx.agents_dir`, the cps
  checkout. Global hooks are rendered where the runtime has a hooks file of its
  own (Codex `~/.codex/hooks.json`, Cursor `~/.cursor/hooks.json`, Grok, Mistral
  Vibe, the goose plugin). Where hooks live only in a user-owned settings file,
  they stay `unsupported` (`hooks:global`).

`header` returns the generated-file banner. Example:
`<!-- generated by cps from .agents/rules/testing.md. Edit the source, then run cps sync. -->`

Renderers find each other by module name only. **There is no shared
registry.** A renderer must not import another renderer. Shared helpers go in
`src/cps_harness/frontmatter.py`, which ships at bootstrap.

A renderer puts the header where the target format allows a comment:

- after the frontmatter for `.md` and `.mdc` files;
- as `# …` for TOML and YAML;
- nowhere for JSON. A JSON file is identified only by the manifest.

## 4. Manifest

`cps` writes `.agents/.cps-manifest.json` in each repo it manages, and
`~/.local/state/cps/manifest.json` for global installs. Each entry:

`{"target": "<rel path>", "kind": "...", "runtime": "...", "source": "<rel path>", "sha256": "<of written bytes>", "source_sha256": "<of source at write time>"}`

`cps doctor` reports:

- **stale**: the source's sha has changed since the last write;
- **edited**: the target's sha differs from the manifest;
- **dangling**: a link doesn't resolve;
- **foreign**: the path exists and isn't in the manifest;
- **shadowed**: the same agent, skill or command name appears in two discovery
  folders of one runtime;
- **double-load** (v1.1, a warning that doesn't change the exit code): one
  source reaches a runtime twice through `also_reads`.

### Committed output (v1.1)

In a repo that cps manages, **the manifest and every generated file are
committed**: the links, the rendered files and `.agents/.cps-manifest.json`.
A fresh clone then works in every runtime without cps installed, and
`cps doctor` in CI catches drift: a source edited without `cps sync`
(**stale**), or a generated file edited by hand (**edited**). Global installs
are never committed; their manifest lives in `~/.local/state/cps/`.

## 5. Naming and layout in this repo

- Python package `cps_harness` under `src/`. CLI entry point `cps`, from
  `[project.scripts]`, and a shim at `bin/cps`.
- Tests go under `tests/<area>/`. Adapter tests are in
  `tests/adapters/test_<runtime>.py`, with golden files in
  `tests/adapters/golden/<runtime>/` and a shared fixture `.agents/` tree in
  `tests/fixtures/agents_tree/` (shipped at bootstrap).

## Changelog

### v1.1 (2026-11-27, integration of wave 1)

Decided by the orchestrator when slice 9 merged slices 1–8.

- **(a) Scope in `RenderContext`.** `scope` and `target_root`, with defaults,
  plus `source_path()`. Project renders hold no absolute paths; global renders
  may name scripts under `agents_dir`. Codex and Cursor gained global hooks.
- **(b) Root target.** `target = "."` for `render` and `copy` (Roo's
  `.roomodes`). Pruning goes only through the manifest.
- **(c) Foreign renders and copies.** Confirmed: an existing output that isn't
  in the manifest is reported and left untouched, like a link.
- **(d) Multi-source renders.** `source = ".agents"` is allowed; staleness
  hashes the folder.
- **(e) `unsupported` vocabulary.** `<feature>[:<detail>]`, validated on load.
  All 16 adapter files were normalised (`global:mcp` became `mcp:global`, and
  so on).
- **(f) `also_reads`** and the **double-load** doctor warning.
- **(g) Extra keys in hooks.json** entries pass through where supported.
- **(h) Checks frontmatter:** `name`, `description`, optional
  `severity-default`.
- **(i) `.agents/config/`** is project-owned; cps never reads, links or prunes
  it. `*.local.toml` is git-ignored.
- **(j) Committed output.** The manifest and generated files are committed;
  `cps doctor` in CI is the drift check.
- **(k)** Project targets under `.agents/` stay forbidden; goose project hooks
  and MCP stay `unsupported`.
- Also relaxed: two `render`/`copy` entries may share a target folder (Kiro);
  a conflict is now two entries writing one file, or anything at a link's
  target.

### v1 (2026-11-27, bootstrap)

The first frozen contract.
