# Adapter contract

**Version 1.4** (2026-11-27). v1 was frozen at bootstrap and every wave-1 slice
built against it; v1.1 is the integration revision of wave 1, v1.2 that of
wave 3, v1.3 adds adopt, revert and the ignore block, and v1.4 is the
integration revision of wave 3b: permissions, hook hardening and eval case
defects (see the [changelog](#changelog)). To change the contract, report the need to the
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
├── permissions.json     # allow / ask / deny rules (v1.4; docs/permissions.md)
├── evals/<case>/        # eval cases for `cps eval` (v1.2); no adapter links or renders them
└── config/              # project-owned config (see below); cps never touches it
```

`.agents/config/` holds project-owned settings that skills read, such as
`.agents/config/fan-out.toml`. The engine never reads, links, renders or prunes it, and no
adapter entry may name it as a source. Personal overrides go in
`*.local.toml` beside them, which `.gitignore` excludes
(`.agents/config/*.local.toml`).

### `.agents/evals/` (v1.2)

`.agents/evals/<case>/` holds eval cases read only by `cps eval`
(`docs/evals.md`). **No adapter entry may name `.agents/evals` as a source**
(`cps` refuses one on load), and the plugin emitter (`cps plugin`) leaves it
out. `cps eval` builds a temporary plugin of its own, outside the repo, from
the plugin emitter's agents, skills and commands plus the cases. A case is a
folder whose name is kebab-case, holding:

| File | Required | Meaning |
|---|---|---|
| `<case>/prompt.md` | yes | The prompt (body). Optional frontmatter, limited to `description`, `tags`, `expected_outcome`, `max_turns`, `timeout_seconds`, `allowed_tools`, `disallowed_tools`, `append_system_prompt`, `env`. Unknown keys are errors. |
| `<case>/graders/*.md` | yes, at least one | One grader per file, in the `claude plugin eval` grader format: `type` (`regex`, `tool_used`, `tool_order`, `file_exists`, `llm`, `baseline`), optional `weight`, optional `arm` (`with-only`, `both`), plus the type's options. Copied byte for byte. |
| `<case>/fixtures/` | no | Files the agent may read during a run. The case must list `Read` in `allowed_tools`. |
| `<case>/case.toml` | no | `runs` (1 to 50, default 3), `model` (a tier: `fast`, `balanced` or `deep`, default `balanced`; never `inherit` or a vendor ID), `ablation` (`with-without` or `none`), `source` (provenance), `[expect]` with `with` and `without`, each `pass`, `fail` or `any`, and (v1.4) `[defect]`, below. Unknown keys are errors. |

**`[defect]`** (v1.4) is the case's own seeded defect, a positive control for
the isolated runner (`cps eval --runtime codex`, condition `seeded-defect`):

| Key | Required | Meaning |
|---|---|---|
| `file` | yes | A path relative to `.agents/`, not under `evals/`. |
| `find` | yes | Text that must occur exactly once in `file`. |
| `replace` | yes | Its replacement. It must change the file. |

Unknown `[defect]` keys are errors. `cps eval --runtime claude` ignores the
table. `--defects FILE` stays as an override: its `[<case>]` table replaces that
case's `[defect]`. `cps eval` reads it (`src/cps_harness/eval/cases.py`), so a
default codex run includes the condition for every case that declares one.

**`cps-include`.** A body line `{{cps-include: <repo-relative path>}}` in a
case's `<case>/prompt.md` is replaced by that file's text when `cps eval` runs. The
path must resolve to a file inside the repo; anything else is an error. It
lets a case quote source data kept outside `.agents/` (which every runtime
loads and the leak scan reads), so `.agents/` never holds ID-shaped data.
Only `cps eval` expands it.

### `.agents/permissions.json` (v1.4)

`{"allow": [...], "ask": [...], "deny": [...]}`, any of the three, and nothing
else. Each list holds rules `{"tool": ..., "match": ..., "reason": ...}` with
exactly those keys:

- `tool` (required) is a Claude Code tool name (`Bash`, `Read`, `Edit`,
  `Write`, `WebFetch`) or an MCP tool written `<server>__<tool>`
  (`<server>__*` for a whole server), never `mcp__...`;
- `match` (optional) is the argument pattern in Claude Code's syntax: a Bash
  command with `*`, a gitignore-style path (no leading `/` or `~`, no `..`;
  `!` carves an exception in `ask` and `deny`), or `domain:<host>`. An MCP rule
  has none;
- `reason` (required) is one line, at most 300 characters.

Evaluation is deny, then ask, then allow. The same `tool` and `match` may appear
once in the file. `cps` refuses a file that breaks the schema: renderers report
an error and write nothing from it, and the `cps doctor` lint reports
`permissions-json`. The full schema and the per-runtime table are in
`docs/permissions.md`.

### `.agents/mcp.json` (v1.2)

Besides `mcpServers`, `.agents/mcp.json` may carry `x-env-passthrough`: a
list of environment variable **names**, never values, each matching
`^[A-Za-z_][A-Za-z0-9_]*$`. `cps plugin` turns them into plugin `userConfig`
options. A renderer that doesn't use the field ignores it; one that writes the
file into a runtime drops it.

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

A matcher names an MCP tool (v1.2) in one of two ways:

- `mcp__<server>__<tool>`, with the server spelled out literally, not inside
  an alternation group, so that a renderer can map it (a Claude Code plugin
  renames it to `mcp__plugin_<plugin>_<server>__`);
- a wildcard form that also matches each runtime's own prefixes, such as
  `^mcp__.*slack.*__`.

A matcher such as `mcp__(slack|clickup)__` hides the server names and is not
mapped: in a plugin it never fires.

A tool matcher (v1.4) is either a plain list of names (`Bash|Read`) or an
anchored regex over a closed set of names, built only from name characters,
`|`, groups and `?` (`^(Bash|Read)$`). Either kind may list another runtime's
spelling of the shell tool (`Shell`, `run_shell_command`, `shell`,
`developer__shell`) next to `Bash`, so that a hook script can check a payload
against the same pattern. A renderer maps the set to its runtime's names,
every shell spelling to that runtime's shell tool, through the shared
`cps_harness.hookmap.tool_names`, and writes it in its runtime's matcher
syntax. Any other regex (an MCP pattern, `.`, `*`, a character class) passes
through unchanged. The shell tool per runtime is
`cps_harness.hookmap.SHELL_TOOLS`: `Bash` for Claude Code and Codex, `Shell`
for Cursor, `run_shell_command` for Gemini CLI, `shell` (`developer__shell`)
for goose. The Qwen, Vibe, Windsurf/Devin and Kiro renderers do not map regex
matchers yet (`.agents/hooks/README.md`).

An entry may carry extra keys (v1.1). A renderer whose runtime understands a
key passes it through (the Claude renderer copies every extra key onto the
handler); every other renderer ignores it.

`onFailure` (v1.4) is a named optional key: `"continue"` or `"block"`. It says
what the runtime does when the hook itself fails (crashes, times out). Every
guard entry carries `"block"` ("block on crash only"); a guard that runs and
allows still exits 0 with no output. The Claude renderer passes it through.
**Known gap:** Cursor's per-script `failClosed` is not written for it, because
Cursor counts "no output" as a failure too, and no output is how these guards
allow; mapping it would block every allowed call.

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
  `hooks`, `mcp`, `recipes`, `checks`, and (v1.4) `permissions`.
- `detail` is optional. It is a contract hook event name (`hooks:PreCompact`),
  `global` or `project` (the scope that lacks the feature), or a short
  lowercase token naming the lossy part (`agents:model`, `rules:on-request`,
  `commands:$ARGUMENTS`). For `hooks`, only an event name, `global` or
  `project` is allowed. For `permissions` (v1.4) the details in use are `global`,
  `project`, `ask`, `negation`, `wildcards`, `files`, `webfetch` and `mcp`; a bare
  `permissions` means the runtime gets no rendered rules at all, and the TOML
  header says whether a mechanism exists that cps doesn't render yet.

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
| `merge-json` | (v1.2) Merge named sub-entries into a JSON file the user also owns. cps owns only the sub-entries it added, never the file. See "Merge entries". |
| `merge-toml` | (v1.2) The same, for a TOML file. |

Optional keys on any entry:

- `when = "exists"`: apply the entry only if `source` exists.
- `mode = "dir-per-item"`: for `copy` and `link-dir`, link or copy each child
  rather than the folder itself.

#### Merge entries (v1.2)

```toml
[[global]]
kind     = "merge-toml"
source   = ".agents/mcp.json"
target   = ".codex/config.toml"   # the file itself, never a folder or "."
renderer = "codex"                # optional for merge-json, see below
keys     = ["mcp_servers"]        # required: one or more key specs
when     = "exists"
```

- **`keys`** is required on a merge entry and invalid on any other kind. Each
  item is a **key spec**: a dotted path of `[A-Za-z0-9_-]` segments to a table
  or object (`"mcpServers"`, `"mcp_servers"`, `"mcp.servers"`, `"hooks"`), whose
  **sub-entries** are its keys; or a dotted path ending in `[<field>]`
  (`"mcp_servers[name]"`) to an array of tables or objects, whose sub-entries
  are identified by that field. A sub-entry is the unit of ownership: an MCP
  server, or a hook event with all its handlers.
- **What cps wants.** With a `renderer`, the engine calls the same
  `render(src, ctx)` as for a `render` entry. It must return at most one file,
  whose name is ignored. The engine parses that file in the target's format and
  takes the sub-entries under each key spec. Without a renderer, the source file
  itself is the document, parsed in the target's format (`.agents/mcp.json` is
  already Claude's shape; its servers still go through the scope rule in §3,
  "MCP launch paths"). A key the document lacks wants nothing.
- **Ownership.** cps owns only the sub-entries it wrote, recorded by name and
  hash in the manifest (§4). On every run, for each sub-entry:

  | Recorded by cps | In the target now | Wanted | Result |
  |---|---|---|---|
  | no | absent | yes | added |
  | no | equal to what cps wants | yes | left alone, not adopted ("same") |
  | no | different | yes | **collision**: reported, never overwritten |
  | no | any | no | the user's: never read for ownership, never touched |
  | yes | as cps wrote it | yes, changed | replaced in place |
  | yes | as cps wrote it | no | removed |
  | yes | changed since cps wrote it | either | **edited**: reported, kept |
  | yes | absent | yes / no | written again / forgotten |

  Every other key, value, table, comment and line in the file belongs to the
  user. cps never deletes a merge target, even when it owns nothing in it any
  more.
- **Refusal, never reset.** A target that is missing is created with only cps's
  sub-entries: mode 0644 in a project, 0600 under `$HOME`; an existing file
  keeps its mode. cps reports an **error**, writes nothing and leaves the
  manifest as it was when the target:
  - does not parse (including JSON with comments);
  - isn't a regular file, or is a symlink;
  - has a container that isn't a table, object or array where a key spec points;
  - would need an edit that cps can't make exactly (below);
  - changed between cps reading it and writing it.
- **Writes are atomic**: a temp file in the same folder, then a rename.
- **What formatting is kept.**
  - JSON: key order (a replaced sub-entry keeps its place, a new one goes last),
    the detected indent, one-line files, non-ASCII text and the final newline.
    Hand alignment and `\uXXXX` escapes are not kept.
  - TOML: every byte outside the tables cps adds, replaces or removes, including
    comments, order, quoting and blank lines. cps edits the text table by table,
    re-parses the result with `tomllib` and compares it with the intended data;
    if they differ, the write is refused. A sub-entry that the user wrote as an
    inline table or as dotted keys can't be edited this way, so it is an error,
    never a guess. No TOML writer dependency is taken.
- **Migration.** A target recorded in the manifest as an unedited `render` or
  `copy` was entirely cps's. On the first merge run, every sub-entry under the
  keys is adopted as cps-owned, so there are no false collisions. An edited one
  is not adopted: its entries count as the user's, and `sync` warns.

`unsupported` keeps `mcp:global` and `hooks:global` as valid entries. An adapter
that now merges drops them; they stay where no merge target exists or merging
isn't safe. Claude Code project hooks stay in `.claude/settings.cps.json`, not
merged into `.claude/settings.json`: a merge owns a whole hook event, so a
team's own handlers for that event would collide and block cps's, and other
runtimes that read `.claude/settings.json` would run merged hooks twice. Global
Claude hooks stay `hooks:global` until a merge can own single handlers.
The project permissions (v1.4) go in the same file for the same reason (a merge
would own a whole `permissions.deny` list), so its render entry sources the
whole `.agents` folder. Claude Code applies both only when launched with
`claude --settings .claude/settings.cps.json`; its list keys, such as
`permissions.allow`, combine with the project files' lists rather than replace
them (`docs/permissions.md`). Global Claude permissions stay
`permissions:global`.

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
- **Merge targets** (v1.2) name one file. A merge entry may not target `.`,
  and two entries may not target the same file.
- **Nothing under `.agents/`.** A `[[project]]` target may not lie under
  `.agents/`, the source tree. This is why goose's project hooks and MCP (which
  goose reads only from `<repo>/.agents/plugins/`) stay `unsupported`.
- **Foreign paths.** A `render` or `copy` whose output path exists and isn't in
  the manifest is reported as **foreign** and left untouched, exactly like a
  link target. (It is adopted quietly only if it already holds the bytes cps
  would write.)
  A foreign path becomes cps's only through **`cps adopt <path>`** (v1.3),
  never silently.

  - A path is moved into a backup, and the next sync writes cps's version.
  - For a merge target, adopt turns each **collision** (or the one named as
    `<path>#<key>.<name>`) into an owned sub-entry recorded with the user's
    value hash, so the next sync replaces it. The whole file is copied to the
    backup first. Adopt refuses an entry that the next sync couldn't replace,
    such as a TOML inline table.
  - Adopt prints what it will replace and honours `--dry-run`.

Sources (v1.1): `source = ".agents"`, the whole folder, is allowed for a
renderer that reads several parts of it at once (`.gemini/settings.json`,
`.qwen/settings.json`, `.opencode/opencode.json`, the goose plugin, and (v1.4)
`.claude/settings.cps.json` and `.grok/config.toml`, which hold hooks or MCP
servers beside the permission rules). Staleness for
a folder source hashes every file under it except the project-owned
`.agents/config/` and (v1.2) the eval cases in `.agents/evals/`, so any other
change under `.agents/` marks such a render stale. No entry may source
`.agents/config` or `.agents/evals`, or anything under them.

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

A merge entry (v1.2) calls the same `render(src, ctx)`. The renderer therefore
does **transport translation** for both kinds, and the project render and the
global merge of one runtime share the same code, so they can't drift: Gemini
and Qwen drop `type` and map `http` to `httpUrl`; Codex forwards `"${VAR}"` env
values through `env_vars`, maps `Authorization: Bearer ${VAR}` to
`bearer_token_env_var` and skips SSE servers; OpenCode turns servers into
`local` and `remote` entries with a `command` array; Vibe writes
`[[mcp_servers]]` with a `transport` field. A renderer that serves a merge
entry returns at most one file. A renderer must never invent a transport
fallback that runs unpinned code (such as `npx -y mcp-remote@latest`).

A renderer whose runtime sends a hook payload another runtime also sends
(v1.4; Codex sends Claude Code's shape) writes `CPS_HOOK_RUNTIME=<runtime>`
before each hook command, so the scripts answer in that runtime's protocol. The
Codex renderer does; a Claude-shaped `"ask"` is a silent allow in Codex.

A renderer that writes permissions (v1.4) **never writes a rule at a less
strict level than its source** (`allow` < `ask` < `deny`). It may write a
broader match for an ask or a deny; it never widens an allow. A rule it can't
express is dropped with a reason, named in a comment where the format has one.
A runtime with no ask level leaves an ask to its default prompt and drops every
allow of the same tool or MCP server. Every mapping passes through
`permissions.check_translation`, and the adapter lists each lossy part under
`unsupported`.

Renderers find each other by module name only. **There is no shared
registry.** A renderer must not import another renderer. Shared helpers go in
`src/cps_harness/frontmatter.py`, which ships at bootstrap, (v1.2)
`src/cps_harness/mcp.py`, and (v1.4) `src/cps_harness/permissions.py`
(parsing, validation, the strictness order, `check_translation`) and
`src/cps_harness/hookmap.py` (matcher translation). A module that is not a renderer and that no adapter
names (`cps_harness.plugin`, `cps_harness.eval`) may import a renderer's public
functions, so that it reuses a runtime's mapping instead of forking it.

**MCP launch paths** (v1.2). Every renderer that writes MCP servers reads them
with `cps_harness.mcp.servers(path, ctx)`, and the engine does the same for a
merge entry without a renderer. In a **global** render or merge, a relative
path after `--project` or `--directory` (also `--project=<path>`) becomes
absolute under the source checkout (`ctx.repo_root`), since a global file
such as `~/.claude.json` or `~/.codex/config.toml` is read from any folder. A
**project** render or merge keeps the paths as written: committed output never
holds an absolute path. An absolute path, or one starting with `~` or `$`, is
never changed.

A renderer puts the header where the target format allows a comment:

- after the frontmatter for `.md` and `.mdc` files;
- as `# …` for TOML and YAML;
- nowhere for JSON. A JSON file is identified only by the manifest.

## 4. Manifest

`cps` writes `.agents/.cps-manifest.json` in each repo it manages, and
`~/.local/state/cps/manifest.json` for global installs. Each entry:

`{"target": "<rel path>", "kind": "...", "runtime": "...", "source": "<rel path>", "sha256": "<of written bytes>", "source_sha256": "<of source at write time>"}`

A merge entry (v1.2) also has
`"owned": {"<key spec>": {"<name>": "<sha256 of the value>"}}`. Its `sha256` is
a digest of `owned`, not of the file. A value's hash is of its canonical JSON
(sorted keys, no whitespace), so reformatting doesn't count as an edit.
`owned` is absent from every other kind.

**Backups and `adopted`** (v1.3). `cps adopt` keeps the user's version under
`$XDG_STATE_HOME/cps/backups/<id>/` (default `~/.local/state/cps/backups/`),
for both scopes, never under `.agents/`. The manifest records each adoption
in a top-level list:

`"adopted": [{"target", "backup": "<16 hex digits>", "kind": "file|link|dir|merge", "sha256", "names"?}]`

- `names` (merge only) maps a key spec to the adopted sub-entry names.
- `backup` is an opaque id, validated on load. A committed manifest never
  holds an absolute path.

**`ignore`** (v1.3). When cps keeps an ignore block (§4, "Committed output"),
the manifest records `"ignore": {"mode": "gitignore" | "exclude", "created": <bool>}`.

Both keys are omitted when empty.

`cps doctor` reports:

- **stale**: the source's sha has changed since the last write;
- **edited**: the target's sha differs from the manifest;
- **dangling**: a link doesn't resolve;
- **foreign**: the path exists and isn't in the manifest;
- **shadowed**: the same agent, skill or command name appears in two discovery
  folders of one runtime;
- **double-load** (v1.1, a warning that doesn't change the exit code): one
  source reaches a runtime twice through `also_reads`;
- **collision** (v1.2, a failure): a merge target holds a user entry with the
  name cps wants and different content;
- **error**: a renderer is missing or failed, or a merge target does not parse
  or can't be edited safely.

For a merge target each finding names one sub-entry
(`~/.codex/config.toml#mcp_servers.coord`). **stale** then means: not merged
yet, the source changed, no source wants it now, deleted from the target since
cps wrote it, or still recorded as a whole-file render. **edited** means an
owned sub-entry changed since cps wrote it.

### Committed output (v1.1)

In a repo that cps manages, **the manifest and every generated file are
committed**: the links, the rendered files and `.agents/.cps-manifest.json`.
A fresh clone then works in every runtime without cps installed, and
`cps doctor` in CI catches drift: a source edited without `cps sync`
(**stale**), or a generated file edited by hand (**edited**). Global installs
are never committed; their manifest lives in `~/.local/state/cps/`.

#### Ignored output (v1.3, opt-in)

`<repo>/.cps.toml`, a repo-root file beside `<repo>/.cps-lint.toml`, may set
`ignore = "none" | "gitignore" | "exclude"`. The default is `none`: output is
committed, as above.

- With `gitignore`, every project sync keeps a block between
  `# >>> cps managed` and `# <<< cps managed` in `<repo>/.gitignore`.
- With `exclude`, it keeps the same block in the git common dir's
  `info/exclude`.

The block lists, as anchored and escaped patterns:

- every non-merge path in the manifest;
- the manifest itself.

Lines outside the markers are never changed, and a marker without its
partner is an error. Switching to `none` removes the block. `cps doctor`
reports a block that doesn't match the manifest as **stale**. The engine
reads `<repo>/.cps.toml` and nothing else outside `.agents/`. Unknown keys in it
are errors.

#### Revert (v1.3)

`cps revert [REPO]` and `cps revert --global` remove every manifest path, and
every owned merge sub-entry, that is unchanged.

- Each one that is **edited** is kept and stays in the manifest.
- Adopted backups are restored: a path is moved back; a merge sub-entry gets
  the user's value, and for TOML their text, back in place.
- The empty folders cps created are removed.
- In a repo, the ignore block is removed, and so is the ignore file if cps
  created it and it is now empty.
- `.agents/` and the user's keys in merge targets are never touched.

A sync that prunes an adopted path, and `cps uninstall`, restore its backup
the same way. If a backup is missing, cps's version stays in place and stops
being managed. The path is never left empty. Revert exits 1 when anything was
kept.

## 5. Naming and layout in this repo

- Python package `cps_harness` under `src/`. CLI entry point `cps`, from
  `[project.scripts]`, and a shim at `bin/cps`.
- Tests go under `tests/<area>/`. Adapter tests are in
  `tests/adapters/test_<runtime>.py`, with golden files in
  `tests/adapters/golden/<runtime>/` and a shared fixture `.agents/` tree in
  `tests/fixtures/agents_tree/` (shipped at bootstrap).

## Changelog

### v1.4 (2026-11-27, integration of wave 3b)

Decided by the orchestrator when wave 3b merged. The three proposals
(permissions, hook hardening, eval v2) were accepted with the rulings below,
and the three proposal files were removed.

- **(a) `.agents/permissions.json`** (§1): allow / ask / deny rules of
  `{tool, match, reason}`, validated by every renderer and the
  `permissions-json` lint. `permissions` joins the `unsupported` vocabulary
  (§2). The strictness rule and `cps_harness.permissions` as a shared helper
  (§3). The Claude entry for `.claude/settings.cps.json` and the Grok project
  entry for `.grok/config.toml` source `.agents` (§2 Sources). Ruling: Claude
  stays on `.claude/settings.cps.json` and never targets `.claude/settings.json`;
  the rules and hooks apply under `claude --settings .claude/settings.cps.json`,
  whose lists combine with the project files' (Claude Code settings docs,
  checked 2026-11-27). Amp, Cline and AGENTS.md have no file-based mechanism;
  Roo, Mistral Vibe and Windsurf (Devin) have one that is not yet rendered; all
  six list `permissions` as unsupported.
- **(b) Hook matchers** (§1): plain lists or closed anchored regexes, mapped
  through `cps_harness.hookmap.tool_names`, shared like the other helpers (§3).
- **(c) `CPS_HOOK_RUNTIME`** (§3): a renderer may pin the runtime for its hook
  scripts; Codex does.
- **(d) `onFailure`** (§1): a named optional key, `"block"` on every guard.
  Ruling: it is not mapped to Cursor's `failClosed`, which treats no output as a
  failure; recorded as a known gap.
- **(e) `[defect]` in `<case>/case.toml`** (§1): the case's own seeded defect,
  read by `cps eval`, so `--defects` is an optional override.

### v1.3 (2026-11-27, adopt, revert and the ignore block)

Folded from the adopt/revert proposal; the orchestrator accepted all five of its
decisions:

- Backups live in `$XDG_STATE_HOME/cps/backups/`, never under the committed
  `.agents/`; the manifest records only an opaque 16-hex id.
- The ignore setting lives in `<repo>/.cps.toml`, the only file outside
  `.agents/` the engine reads; the default stays `none`, so output is committed.
- The manifest itself is listed in the ignore block.
- Merge targets are never ignored: they are the user's files.
- `cps revert` exits 1 when anything was kept (`cps uninstall` still exits 0).

### v1.2 (2026-11-27, integration of wave 3)

Decided by the orchestrator when wave 3 merged; the three proposals
(eval, merge kinds, plugin emitter) were accepted with the rulings below.
Record: `docs/decisions/2026-11-27-3y8i-contract-v12.md`.

- **(a) `.agents/evals/`** (§1): eval cases read only by `cps eval`.
  `cps-include` is contract vocabulary. No adapter may source `.agents/evals`
  (refused on load), the plugin emitter leaves it out, and the folder-source
  staleness hash excludes it, as it does `.agents/config/` (§2 Sources).
- **(b) Merge kinds** `merge-json` and `merge-toml` with `keys` (§2), owning
  named sub-entries inside user-owned files; renderers double as the MCP
  transport hook for merge entries (§3); manifest `owned` and doctor
  `collision` (§4). Switched to merge: Claude, Codex, Gemini, Qwen, OpenCode,
  Vibe and Grok global MCP; Gemini and Qwen global hooks; the project files for
  Codex, Gemini, Qwen and Vibe. Grok's project `.grok/config.toml` and
  OpenCode's project `.opencode/opencode.json` stay whole-file renders.
- **(c) MCP launch paths by scope** (§3): `cps_harness.mcp` makes relative
  `--project`/`--directory` paths absolute in global renders and merges, and
  keeps them relative in project output.
- **(d) Plugin emitter.** `x-env-passthrough` in `.agents/mcp.json` (§1, P1); MCP tool
  matchers in hooks.json (§1, P2); a non-renderer module may import a
  renderer's public functions (§3, P3).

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
