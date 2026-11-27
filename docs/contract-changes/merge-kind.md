# PROPOSAL: merge kinds (`merge-json`, `merge-toml`) for docs/adapter-contract.md

Status: **proposal** for the orchestrator to fold into the contract (v1.2).
Source: FINDINGS #6. Implemented on `feature/merge-kind` (`src/cps_harness/merge/`,
`engine.py`, `doctor.py`, `manifest.py`, `adapters.py`; tests in
`tests/core/test_merge_kind.py`).

## Why

Every kind in v1.1 owns a whole path. Some runtimes keep MCP servers (and hooks)
only in a settings file the user also owns: `~/.codex/config.toml`,
`.gemini/settings.json`, `~/.qwen/settings.json`,
`~/.config/opencode/opencode.json`, `~/.vibe/config.toml`, `~/.grok/config.toml`,
`~/.claude.json`. cps reports any of them that already exists as **foreign** and
skips it, so global MCP (and some hooks) were `unsupported`. Ruler merges into such
files but doesn't record what it added (a deleted server stays forever), and it
rewrites an unparseable Codex config from empty (FINDINGS §5). The merge kinds fix
both.

## Exact contract wording

### §2, `### Kinds`: add two rows to the table

| Kind | Engine behaviour |
|---|---|
| `merge-json` | Merge named sub-entries into a JSON file the user also owns. cps owns only the sub-entries it added, never the file. See "Merge entries". |
| `merge-toml` | The same, for a TOML file. |

### §2: add after "Optional keys on any entry"

> #### Merge entries (v1.2)
>
> ```toml
> [[global]]
> kind     = "merge-toml"
> source   = ".agents/mcp.json"
> target   = ".codex/config.toml"   # the file itself, never a folder or "."
> renderer = "codex"                # optional for merge-json, see below
> keys     = ["mcp_servers"]        # required: one or more key specs
> when     = "exists"
> ```
>
> - **`keys`** is required on a merge entry and invalid on any other kind. Each
>   item is a **key spec**: a dotted path of `[A-Za-z0-9_-]` segments to a table
>   or object (`"mcpServers"`, `"mcp_servers"`, `"mcp.servers"`, `"hooks"`), whose
>   **sub-entries** are its keys; or a dotted path ending in `[<field>]`
>   (`"mcp_servers[name]"`) to an array of tables or objects, whose sub-entries are
>   identified by that field. A sub-entry is the unit of ownership: an MCP server, or
>   a hook event with all its handlers.
> - **What cps wants.** With a `renderer`, the engine calls the same
>   `render(src, ctx)` as for a `render` entry. It must return at most one file,
>   whose name is ignored. The engine parses that file in the target's format and
>   takes the sub-entries under each key spec. The renderer is the
>   transport-translation hook (§3). Without a renderer, the source file itself is
>   the document, parsed in the target's format (`.agents/mcp.json` is already in
>   Claude's shape). A key the document lacks wants nothing.
> - **Ownership.** cps owns only the sub-entries it wrote, recorded by name and
>   hash in the manifest (§4). On every run, for each sub-entry:
>
>   | Recorded by cps | In the target now | Wanted | Result |
>   |---|---|---|---|
>   | no | absent | yes | added |
>   | no | equal to what cps wants | yes | left alone, not adopted ("same") |
>   | no | different | yes | **collision**: reported, never overwritten |
>   | no | any | no | the user's: never read for ownership, never touched |
>   | yes | as cps wrote it | yes, changed | replaced in place |
>   | yes | as cps wrote it | no | removed |
>   | yes | changed since cps wrote it | either | **edited**: reported, kept |
>   | yes | absent | yes / no | written again / forgotten |
>
>   Every other key, value, table, comment and line in the file belongs to the user.
>   cps never deletes a merge target, even when it owns nothing in it any more.
> - **Refusal, never reset.** A target that is missing is created with only cps's
>   sub-entries. Mode 0644 in a project, 0600 under `$HOME`; an existing file keeps its
>   mode. cps reports an **error**, writes nothing and leaves the manifest as it was
>   when the target:
>   - does not parse (including JSON with comments);
>   - isn't a regular file, or is a symlink;
>   - has a container that isn't a table, object or array where a key spec points;
>   - would need an edit that cps can't make exactly (below);
>   - changed between cps reading it and writing it.
> - **Writes are atomic**: a temp file in the same folder, then a rename.
> - **What formatting is kept.**
>   - JSON: key order (a replaced sub-entry keeps its place, a new one goes last),
>     the detected indent, one-line files, non-ASCII text and the final newline.
>     Hand alignment and `\uXXXX` escapes are not kept.
>   - TOML: every byte outside the tables cps adds, replaces or removes, including
>     comments, order, quoting and blank lines. cps edits the text table by table,
>     re-parses the result and compares it with the intended data. If they differ,
>     the write is refused. A sub-entry that the user wrote as an inline table or
>     as dotted keys can't be edited this way, so it is an error, never a guess.
> - **Migration.** A target recorded in the manifest as an unedited `render` or
>   `copy` was entirely cps's. On the first merge run, every sub-entry under the keys
>   is adopted as cps-owned, so there are no false collisions. An edited one is not
>   adopted: its entries count as the user's, and `sync` warns.

Also in §2 "Targets": a merge entry may not target `.`, and two entries may not
target the same file.

### §3 Renderers: add after the `render` signature

> A merge entry calls the same `render(src, ctx)` (v1.2). The renderer therefore
> does **transport translation** for both kinds. The project render and the global
> merge of one runtime share the same code, so they can't drift. Examples:
>
> - Gemini and Qwen drop `type` and map `http` to `httpUrl`.
> - Codex forwards `"${VAR}"` env values through `env_vars`, maps
>   `Authorization: Bearer ${VAR}` to `bearer_token_env_var`, and skips SSE servers.
> - OpenCode turns servers into `local` and `remote` entries with a `command` array.
> - Vibe writes `[[mcp_servers]]` with a `transport` field.
>
> No new hook is needed, and no renderer imports another. A renderer that serves a
> merge entry returns at most one file. A renderer must never invent a transport
> fallback that runs unpinned code (ruler's `npx -y mcp-remote@latest`, FINDINGS §5).

### §4 Manifest: replace the entry sentence with

> Each entry:
> `{"target", "kind", "runtime", "source", "sha256", "source_sha256"}`. A merge entry
> also has `"owned": {"<key spec>": {"<name>": "<sha256 of the value>"}}`. Its
> `sha256` is a digest of `owned`, not of the file. A value's hash is of its
> canonical JSON (sorted keys, no whitespace), so reformatting doesn't count as an
> edit. `owned` is absent from every other kind.

### §4 doctor: add to the list

> For a merge target, each finding names one sub-entry
> (`~/.codex/config.toml#mcp_servers.coord`):
>
> - **stale**:
>   - not merged yet;
>   - the source changed;
>   - no source wants it now;
>   - deleted from the target since cps wrote it;
>   - still recorded as a whole-file render.
> - **edited**: an owned sub-entry changed since cps wrote it.
> - **collision** (v1.2, a failure): a user entry has the name cps wants, with
>   different content.
> - **error**: the target does not parse, or can't be edited safely.

### §2 `unsupported`, no vocabulary change

`mcp:global` and `hooks:global` stay valid. They are removed from the adapters that
now merge. They stay where no merge target exists or merging isn't safe.

### Changelog entry

> ### v1.2 (proposal: merge kinds)
>
> - `merge-json` and `merge-toml` kinds with `keys`, owning named sub-entries inside
>   user-owned files; manifest `owned`; doctor `collision`.
> - Renderers double as the MCP transport hook for merge entries.
> - Switched to merge: Claude, Codex, Gemini, Qwen, OpenCode, Vibe and Grok global
>   MCP; Gemini and Qwen global hooks; and the project files for Codex, Gemini, Qwen
>   and Vibe (see "Adapters switched" below).

## Adapters switched

| Runtime | Scope | File | Keys | Renderer |
|---|---|---|---|---|
| claude | global | `~/.claude.json` | `mcpServers` | none (source as-is) |
| codex | project | `.codex/config.toml` | `mcp_servers` | codex (was a whole-file render) |
| codex | global | `~/.codex/config.toml` | `mcp_servers` | codex |
| gemini | project | `.gemini/settings.json` | `mcpServers`, `hooks` | gemini (was a whole-file render) |
| gemini | global | `~/.gemini/settings.json` | `mcpServers`, `hooks` | gemini |
| qwen | project | `.qwen/settings.json` | `mcpServers`, `hooks` | qwen (was a whole-file render) |
| qwen | global | `~/.qwen/settings.json` | `mcpServers`, `hooks` | qwen |
| opencode | global | `~/.config/opencode/opencode.json` | `mcp.servers` | opencode |
| vibe | project | `.vibe/config.toml` | `mcp_servers[name]` | vibe (was a whole-file render) |
| vibe | global | `~/.vibe/config.toml` | `mcp_servers[name]` | vibe |
| grok | global | `~/.grok/config.toml` | `mcp_servers` | grok |

These stay whole-file renders, on purpose:

- **Grok project `.grok/config.toml`.** A project config may hold only
  `mcp_servers`.
- **OpenCode project `.opencode/opencode.json`.** It also carries `instructions`, an
  array merge can't own item by item. The user's file is the root `opencode.json`.

Not switched, but possible next:

- Cursor `~/.cursor/mcp.json`;
- Copilot `~/.copilot/mcp-config.json`;
- Kiro `~/.kiro/settings/mcp.json`;
- Windsurf/Devin global MCP;
- Amp `~/.config/amp/settings.json`. Its key is the literal `"amp.mcpServers"`, which
  needs a quoted-segment key spec.

## Claude hooks: recommendation

**Keep project hooks in `.claude/settings.cps.json`; do not merge them into
`.claude/settings.json` yet.** The reasons:

1. **Ownership granularity.** A merge owns whole sub-entries, and for `hooks` a
   sub-entry is an event (`PreToolUse`) with all its handlers. Teams commonly keep
   their own `PreToolUse` and `SessionStart` hooks in `.claude/settings.json`. Each
   of those would be a **collision**, and cps would install none of its hooks for
   that event. That is worse than today's separate file, which loads alongside the
   team's hooks (`claude --settings`).
2. **Double runs.** Copilot CLI and Devin read hooks from `.claude/settings.json`
   (`also_reads` in `adapters/copilot.toml` and `adapters/windsurf.toml`), and each
   already gets cps's hooks in its own file. Merged hooks would fire twice there.
3. **CI noise.** `.claude/settings.json` is committed and hand-edited. With
   per-event ownership, any team edit inside an event cps owns becomes an **edited**
   finding in `cps doctor`.

Revisit this once merge can own individual handlers in a hook array. That would
mean list-item ownership: identify a handler by its `command` and record a hash per
handler. Global Claude hooks (`~/.claude/settings.json`) wait for the same change
and stay `hooks:global`. Gemini and Qwen hooks were switched because they had no
working alternative: their only hook file is the settings file, and a whole-file
render was skipped as foreign whenever the file existed.

## Dependency decision

**No new dependency.** The stdlib has `tomllib` (reader) but no TOML writer. Instead
of adding `tomlkit`, `src/cps_harness/merge/tomlfile.py` never re-emits the user's
document:

- A ~60-line lexer finds the table headers, skipping all four string forms,
  comments and multi-line arrays. A header's key path is parsed by `tomllib`
  itself.
- cps deletes or inserts whole tables. The text it inserts is the renderer's own
  output for that sub-entry, so cps needs no TOML emitter beyond the renderers'
  existing ones.
- Every result is re-parsed with `tomllib` and compared with the intended data. On
  any mismatch, nothing is written.

This is sound because correctness rests on the stdlib parser, not on the lexer. A
lexer bug can only make cps refuse a file, never write a wrong one. Mutation M2b in
the slice report shows that guard is tested.

What it can't do: edit a cps sub-entry that the user re-wrote as an inline table or
as dotted keys. That is reported as an error, and the user deletes it to let cps
manage it again. If that ever matters, the dependency would be
`"tomlkit>=0.13"` in `[project].dependencies`.
