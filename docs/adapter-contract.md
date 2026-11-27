# Adapter contract

Frozen at bootstrap (2026-11-27). Every wave-1 slice builds against this file.
To change it, report the need to the orchestrator. Don't edit it in a slice
branch.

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
└── mcp.json             # MCP servers, in the `{"mcpServers": {...}}` shape
```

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

## 2. `adapters/<runtime>.toml`

There is one file per runtime. The engine loads every `adapters/*.toml`.

```toml
name    = "cursor"                 # equals the file stem; used for --only
display = "Cursor"
detect  = [".cursor", "bin:cursor-agent"]   # a path in the repo or under ~, or "bin:<exe>" on PATH
docs    = [{ url = "https://…", checked = "2026-11-27" }]
unsupported = ["hooks:PreCompact"]          # optional, informational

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
- `header(source_rel: str, comment: str = "<!-- {} -->") -> str`.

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
  folders of one runtime.

## 5. Naming and layout in this repo

- Python package `cps_harness` under `src/`. CLI entry point `cps`, from
  `[project.scripts]`, and a shim at `bin/cps`.
- Tests go under `tests/<area>/`. Adapter tests are in
  `tests/adapters/test_<runtime>.py`, with golden files in
  `tests/adapters/golden/<runtime>/` and a shared fixture `.agents/` tree in
  `tests/fixtures/agents_tree/` (shipped at bootstrap).
