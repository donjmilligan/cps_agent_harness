# Permissions: `.agents/permissions.json`

One runtime-neutral list of what an agent may do without asking, must ask
before, and must never do. `cps sync` (and `cps install` for global entries)
renders it into each runtime that has a file-based permission mechanism, and
each adapter that can't express a part of it lists that part under
`unsupported`. It replaces the `permissions` lists that projects kept by hand
in `.claude/settings.json`.

The contract wording is `docs/adapter-contract.md` v1.4 (§1 `.agents/permissions.json`,
§2 `unsupported`, §3 the strictness rule).

> **Claude Code applies these permissions, and the cps hooks, only when it is
> launched with `claude --settings .claude/settings.cps.json`.** cps never
> writes `.claude/settings.json`, so a plain `claude` in this repo loads neither.
> See [Claude Code](#claude-code-why-claudesettingscpsjson-not-claudesettingsjson)
> below.

## Schema

```json
{
  "allow": [{"tool": "Bash", "match": "git status *", "reason": "Read-only."}],
  "ask":   [{"tool": "slack__post_message", "reason": "Posts a message others can see."}],
  "deny":  [{"tool": "Read", "match": "**/.env", "reason": "Secrets stay out of the context."}]
}
```

The top level holds up to three lists, `allow`, `ask` and `deny`, and nothing
else. Each rule is an object with exactly these keys:

| Key | Required | Meaning |
|---|---|---|
| `tool` | yes | A Claude Code tool name, `Bash`, `Read`, `Edit`, `Write` or `WebFetch`, or an MCP tool written `<server>__<tool>` (`<server>__*` for every tool of a server). Never `mcp__...`: each runtime adds its own prefix, as for agent `tools`. The name holds exactly one `__`. |
| `match` | no | The argument pattern, in Claude Code's syntax (below). Without it the rule covers every call of the tool. An MCP rule has none. |
| `reason` | yes | Why the rule exists, one line of at most 300 characters. Renderers copy it where the runtime has a field for it (Codex `justification`, Gemini `denyMessage`). |

`match` by tool:

- **Bash**: the whole command, with `*` for any text. A trailing ` *` that is the
  only wildcard also matches the bare command (`git push *` matches `git push`).
  Write the trailing wildcard as ` *`, never `:*`. No parentheses.
- **Read, Edit, Write**: a gitignore-style path relative to the project: `*`
  inside one folder, `**` across folders, a bare name or `**/x` at any depth. No
  leading `/` or `~`, no `..`. In `ask` and `deny` a path starting with `!`
  carves an exception out of the rules for the same tool listed before it in the
  same list (`Read(**/.env.*)` then `Read(!.env.example)`).
- **WebFetch**: `domain:<host>` or `domain:*.<host>`.

Rules are evaluated as in Claude Code: **deny, then ask, then allow**; the
first level that matches decides. The same `tool` and `match` may appear once
in the whole file.

**Why objects, not Claude's strings.** The strings (`"Bash(rm -rf *)"`) would
map cleanly for Claude, Qwen and Grok, but not for the rest, and a string has
no place for the `reason` that Codex and Gemini show to the user. The object
form keeps the Claude syntax inside `match`, so `Rule.claude()` turns any rule
back into the Claude string exactly.

## Validation

`src/cps_harness/permissions.py` validates the file (`validate`, `load`).
It runs in two places:

- **every renderer that reads the file**, so `cps sync`, `cps install` and
  `cps doctor` report a bad file as a renderer error and write nothing from it;
- **the `cps doctor` lint**, check `permissions-json` (`docs/lint.md`), one
  error per problem, in any repo, whichever runtimes are detected.

Every problem is reported, not just the first. `tests/permissions/test_permissions_schema.py`
lists each refused shape.

## Never more permissive

A mapping may move a rule up the order `allow` < `ask` < `deny`, never down. Where
a runtime can't express a rule exactly it does one of:

- writes a **broader** match at the same level, but only for `ask` and `deny`
  (matching more is stricter there);
- writes nothing and records the rule as **dropped**, with a reason. Every
  rendered file that has a comment syntax ends with a `# not expressible: ...`
  line per dropped rule;
- for a runtime with no `ask` level (Cursor): leaves the ask unwritten, so the
  runtime's own default prompt applies, and **drops every allow of the same
  family** (the same built-in tool, or the same MCP server), so no allow can
  approve the asked call.

An allow is never widened: an allow that would match more in the runtime than
in Claude Code is dropped. `permissions.check_translation` refuses, at render
time, any mapping that writes a rule below its source level or loses a rule
without a reason. `tests/permissions/test_permissions_strictness.py` reads each
rendered file back with its own parser and checks the runtime's effective level
for every entry (the strictest one, or the last one in OpenCode) against the
source, for the fixture and for this repo's own file.

## Runtimes

Docs checked 2026-11-27. Each adapter's TOML header says the same, and lists
the lossy parts under `unsupported` (`permissions` or `permissions:<detail>`).

| Runtime | Mechanism | File and keys | Lossy |
|---|---|---|---|
| Claude Code | `permissions.allow` / `ask` / `deny` in settings | project: `.claude/settings.cps.json` `permissions` (render, beside `hooks`) | nothing in the mapping. Applies when Claude runs with `--settings .claude/settings.cps.json` (see below). Global: unsupported. |
| Codex CLI | execpolicy rules, `prefix_rule(pattern, decision)` | `.codex/rules/cps.rules`, `~/.codex/rules/cps.rules` (render) | Bash only; ask = `prompt`, deny = `forbidden`. A wildcard inside a pattern is dropped; an exact allow is dropped (a Codex prefix would approve longer commands). Read/Edit/Write, WebFetch and MCP dropped. Project rules load only in a trusted project. |
| Cursor CLI | `permissions.allow` / `deny` tokens | `.cursor/cli.json` (merge-json, keys `permissions`) | **no ask**: left to the default prompt, and allows of the same family dropped. `!` carve-outs dropped. Allows with mid-pattern wildcards dropped. Read by the CLI only. Global: unsupported. |
| Gemini CLI | policy engine, `[[rule]]` with `decision` and `priority` | `~/.gemini/policies/cps.toml` (global render) | project: unsupported (the Workspace tier is documented as non-functional). WebFetch and `!` dropped; a rooted (not `**/`) file allow dropped; Read covers `read_file` only. |
| GitHub Copilot | CLI flags `--deny-tool`, `--available-tools`, `--excluded-tools`; saved user approvals | none | unsupported: no repo-shipped rule file. `~/.copilot/permissions-config.json` has no deny or ask rules, and VS Code's terminal auto-approve can only require approval, which would turn a deny into an ask. |
| Qwen Code | `permissions.allow` / `ask` / `deny` in settings, Claude syntax | `.qwen/settings.json` `permissions` (the project merge entry gains the key) | `!` dropped. `WebFetch(host)` also covers subdomains, so a WebFetch allow is dropped. Global: unsupported. |
| Grok Build | `[permission]` allow / ask / deny | `.grok/config.toml` `[permission]` (the project render, beside `[mcp_servers]`) | `!` and WebFetch dropped. Global: unsupported. |
| Kiro | permission rules (capability, match, effect) in YAML | none | unsupported: the user file (`~/.kiro/settings/permissions.yaml`) is the user's own YAML (cps has no YAML merge), and the workspace file lives outside the repo by design ("A cloned repo cannot inject permission rules"). |
| OpenCode | V2 `permissions`: ordered `{action, resource, effect}`, last match wins | `.opencode/opencode.json` `permissions` (the project render) | written allow, then ask, then deny. OpenCode's `*` crosses `/`, so a path allow with a single `*` or `?` is dropped. `!` and WebFetch dropped. Global: unsupported. |
| goose | per-tool levels in Desktop settings or `goose configure` | none | unsupported: no documented file, and the plugin format has no permission field. |
| Amp | `amp.mcpPermissions` (allow or reject whole MCP servers); tool control by code plugin | none | unsupported: no allow/ask/deny rules for tools, and Amp ignores `amp.mcpPermissions` in workspace settings. |
| Cline | auto-approve toggles in the settings UI | none | unsupported: "The CLI has no allow or deny list for shell commands"; no documented file. |
| AGENTS.md | none | none | unsupported: the format is plain Markdown. |
| Roo Code | `roo-cline.allowedCommands` / `deniedCommands` VS Code settings (prefixes, no ask) | not rendered | unsupported, **mechanism exists, not yet rendered**. |
| Mistral Vibe | `[tools.<name>] permission` (`always`/`ask`/`never`), bash `allowlist`/`denylist`, in `.vibe/config.toml` | not rendered | unsupported, **mechanism exists, not yet rendered**. |
| Windsurf (Devin) | `permissions` allow / ask / deny rule strings in `.devin/config.json` | not rendered | unsupported, **mechanism exists, not yet rendered**. |

Doc pages:

- Claude Code: https://code.claude.com/docs/en/permissions, https://code.claude.com/docs/en/settings
- Codex: https://learn.chatgpt.com/docs/agent-configuration/rules, https://learn.chatgpt.com/docs/extend/mcp
- Cursor: https://cursor.com/docs/cli/reference/permissions
- Gemini: https://github.com/google-gemini/gemini-cli/blob/main/docs/reference/policy-engine.md
- Copilot: https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference
- Qwen: https://github.com/QwenLM/qwen-code/blob/main/docs/users/configuration/settings.md
- Grok: https://docs.x.ai/build/settings/reference, https://docs.x.ai/build/features/permissions
- Kiro: https://kiro.dev/docs/permissions/
- OpenCode: https://opencode.ai/docs/permissions/
- goose: https://goose-docs.ai/docs/guides/managing-tools/tool-permissions
- Amp: https://ampcode.com/docs/tools, https://ampcode.com/docs/cli/settings
- Cline: https://docs.cline.bot/cline-cli/cli-reference.md, https://docs.cline.bot/features/auto-approve.md
- AGENTS.md: https://agents.md/
- Roo Code: https://roocodeinc.github.io/Roo-Code/features/auto-approving-actions
- Mistral Vibe: https://docs.mistral.ai/vibe/code/safety-approvals-permissions
- Windsurf (Devin): https://docs.devin.ai/cli/reference/permissions.md

Global entries render only where the runtime reads a policy file cps can own
whole (Codex `~/.codex/rules/cps.rules`, Gemini `~/.gemini/policies/cps.toml`).
Every other global target is a settings file whose permission lists are the
user's; a merge key spec owns a whole list (`permissions.deny`), so it would
collide with the user's own rules. Those stay `permissions:global` until a
merge can own single list items.

## Claude Code: why `.claude/settings.cps.json`, not `.claude/settings.json`

Two places could hold the rules:

1. **`.claude/settings.cps.json`** (chosen). cps already renders the project
   hooks there, and `tests/adapters/test_claude.py` pins that cps never targets
   `.claude/settings.json`. One `claude --settings .claude/settings.cps.json`
   loads hooks and permissions together. The cost: without the flag (or a
   manual copy of the key) the rules don't apply, exactly as for the hooks.
2. **merge-json into `.claude/settings.json`**, keys `["permissions"]`. The rules
   would always apply, but a merge owns a whole list: a team that keeps its own
   `permissions.deny` there gets a collision, and cps writes none of its denies.
   Copilot CLI, Devin and Grok also read that file.

Option 2 needs the owner to lift the "never targets `.claude/settings.json`"
decision; it is a one-entry change in `adapters/claude.toml` (the renderer
already returns the block), recorded as a follow-up.

The entry that writes `.claude/settings.cps.json` now sources the whole `.agents`
folder (contract v1.1 d), because the file has two parts.

### Do `--settings` lists combine with the project files, or replace them?

**They combine.** Checked 2026-11-27 against
https://code.claude.com/docs/en/settings ("Settings precedence" and "Lists merge
instead of overriding") and https://code.claude.com/docs/en/permissions
("Settings precedence"):

- `--settings <file-or-json>` is the "Command line" level of the one settings
  stack, above project local, shared project and user, below managed. "A key you
  set there overrides the same key in your project and user settings files" is
  the rule for scalar keys.
- List keys are the stated exception: "When you set the same list key, such as
  `permissions.allow`, in more than one file, Claude Code combines the lists
  instead of picking one, so each file can add entries without removing another
  file's." The page then lists the four keys that do not merge (`fallbackModel`,
  `modelPicker`, `availableModels`, `modelSettings`); `modelPicker`'s entry names
  `--settings` as one of the sources it picks a whole value from, so `--settings`
  is part of that merge, and no `permissions` key is among the exceptions.
- Permission rules "follow the same settings precedence as all other Claude Code
  settings", and "If a tool is denied at any level, no other level can allow it".

So a team's own `permissions` in `.claude/settings.json` stay in force beside
cps's, and even if lists were replaced, a cps `deny` or `ask` could not be undone
by a lower-level allow. This answer is from the docs, not from a run of Claude
Code. One consequence for path rules: a `/path` rule in a `--settings` file
anchors at that file's folder (`.claude/`), but `.agents/permissions.json` never
holds a leading `/`, so no cps rule is affected.

## Limits

- Bash patterns match the command text. A deny such as `Bash(rm -rf *)` does not
  catch `/bin/rm -rf`, `sh -c 'rm -rf x'` or `find -delete`, in any runtime. The
  hooks (`.agents/hooks/git_guard.py`, `.agents/hooks/outbound_guard.py`) stay the
  enforcement backstop; these rules are the first, cheap layer.
- A Read deny covers the runtime's file tools. Claude Code and Qwen also apply it
  to `cat` and friends; the others don't.
- Runtimes that never documented part of their syntax (Cursor's args globs,
  Grok's globs, Qwen's mid-pattern wildcards) get the pattern as written; their
  TOML headers say so.

## This repo's rules

`.agents/permissions.json` asks before every outbound write: the repo's own
`slack` and `clickup` servers (`post_message`, `reply`, `create_task`,
`add_comment`, `update_task`, `set_status`), all 53 hosted Slack and ClickUp
connector writes (server names `claude_ai_Slack` and `claude_ai_ClickUp`), and
the `bin/slack send`, `bin/clickup comment` and `bin/clickup status` CLI forms. It
denies recursive force deletes, force pushes, `git reset --hard`, `--no-verify`
on commit and push, reading `.env` files (but not `.env.example`), and `curl` or
`wget` straight to the Slack and ClickUp APIs. It holds no workspace, channel or
list IDs; those stay in each project's own `.agents/`.
