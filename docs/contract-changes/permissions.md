# PROPOSAL: `.agents/permissions.json` (contract v1.3 candidate)

Status: **proposed**, not part of the frozen contract. Branch
`feature/permissions` implements it; the orchestrator decides. Background and
the per-runtime table: `docs/permissions.md`.

## P1. §1 source tree: a new file

Add to the tree:

```
├── permissions.json     # allow / ask / deny rules (docs/permissions.md)
```

and a subsection:

> ### `.agents/permissions.json`
>
> `{"allow": [...], "ask": [...], "deny": [...]}`; each list holds rules
> `{"tool": ..., "match": ..., "reason": ...}`. `tool` is a Claude Code tool name
> (`Bash`, `Read`, `Edit`, `Write`, `WebFetch`) or an MCP tool written
> `<server>__<tool>` (`<server>__*` for a whole server); `match` is optional and
> uses Claude Code's pattern syntax; `reason` is required. Unknown keys are
> errors. Evaluation is deny, then ask, then allow. `cps` refuses a file that
> breaks the schema (renderers report an error and write nothing from it; the
> lint reports `permissions-json`).

## P2. §2 `unsupported`: a new feature

Add `permissions` to the feature list (`instructions`, `agents`, `skills`,
`commands`, `rules`, `hooks`, `mcp`, `recipes`, `checks`, **`permissions`**).
Details follow the existing token rule: `permissions:global`,
`permissions:project`, `permissions:ask`, `permissions:negation`,
`permissions:wildcards`, `permissions:files`, `permissions:webfetch`,
`permissions:mcp`. `src/cps_harness/adapters.py` `FEATURES` already accepts it
on this branch.

## P3. §3 renderers: the strictness rule and a shared helper

Add:

> A renderer that writes permissions **never writes a rule at a less strict
> level than its source** (`allow` < `ask` < `deny`). It may write a broader
> match for an ask or a deny; it never widens an allow. A rule it can't express
> is dropped with a reason (and named in a comment where the format has one). A
> runtime with no ask level leaves an ask to its default prompt and drops every
> allow of the same tool or MCP server. The adapter lists each lossy part under
> `unsupported`.

and extend the shared-helper sentence:

> Shared helpers go in `src/cps_harness/frontmatter.py`, `src/cps_harness/mcp.py` and (v1.3)
> `src/cps_harness/permissions.py`: parsing and validation, the strictness order,
> and `check_translation`, which every permission mapping passes through.

## P4. Claude project entry sources `.agents`

`.claude/settings.cps.json` now holds `hooks` and `permissions`, so its render
entry's source is `.agents` (allowed since v1.1 d). Nothing else in §3 changes.
The adapter keeps its "never targets `.claude/settings.json`" rule; merging the
permissions into that file instead is an open owner decision
(`docs/permissions.md`, "Claude Code: why .claude/settings.cps.json").

## P5. Grok project entry sources `.agents`

`.grok/config.toml` now holds `[mcp_servers]` and `[permission]` (Grok's project
config takes only `[mcp_servers]`, `[plugins]` and `[permission]`), so its render
entry's source is `.agents`. The global merge entry still sources `.agents/mcp.json`.

## Not proposed

- Per-item ownership of string lists in merge entries (it would let cps merge
  into `.claude/settings.json`, `~/.qwen/settings.json` and the other user-owned
  global settings without owning the user's whole `deny` list). That is a merge
  kinds change and needs its own proposal.
