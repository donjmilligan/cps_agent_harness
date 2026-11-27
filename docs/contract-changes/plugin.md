# Proposed contract changes: the plugin emitter

**Status:** proposed. The emitter (`cps plugin`, `docs/plugin.md`) works with
contract v1.1 as it stands. None of the changes below blocks it. Each one
writes down an assumption the emitter now relies on. The orchestrator decides
whether they go into the contract.

## P1. `x-env-passthrough` in `.agents/mcp.json` becomes a documented field

**Today.** The contract (§1) defines `.agents/mcp.json` only as
`{"mcpServers": {...}}`. This repo's `.agents/mcp.json` also carries
`x-env-passthrough`, a list of environment variable names.

**Now.** `cps plugin build` reads that list as the set of plugin `userConfig`
options. Each name becomes an option key and a `${user_config.NAME}` entry in
the server's `env`.

**Proposal.** Add `x-env-passthrough` to contract §1 as an optional field with
these rules:

- It is a list of environment variable **names**, never values.
- Each name matches `^[A-Za-z_][A-Za-z0-9_]*$`.
- Renderers that don't use it must ignore it.
- A renderer that writes it into a runtime file must drop it. The plugin's
  `.mcp.json` drops it.

## P2. Hook matchers on MCP tools use `mcp__<server>__<tool>`

**Today.** The contract (§1) says matchers are tool regexes in Claude Code
spelling. Elsewhere it says MCP tools in agent frontmatter are written
`<server>__<tool>`. It doesn't say how a hook matcher names an MCP tool.

**Why it matters.** A plugin's MCP tools are
`mcp__plugin_<plugin>_<server>__<tool>`, and "a matcher on the server name
alone never fires"
([components](https://code.claude.com/docs/en/plugins/components)). The
emitter rewrites the literal `mcp__<server>__` for the plugin's own servers.
Two cases still slip through:

- a matcher that hides the server in an alternation, such as
  `mcp__(slack|clickup)__`, is not rewritten, and silently never fires in the
  plugin;
- a wildcard form, such as `^mcp__.*slack.*__`, works in both places.

**Proposal.** State in contract §1 that a hooks.json matcher names an MCP tool
in one of two ways:

- `mcp__<server>__<tool>`, with the server spelled out literally (not inside
  an alternation group), so that renderers can map it;
- a wildcard form that also matches the runtime's own prefixes.

Renderers map the literal form. A lint (`cps doctor`) could flag an
alternation over server names.

## P3. Who may import a renderer

**Today.** Contract §3 says "a renderer must not import another renderer".

**Now.** The emitter imports `renderers.claude` (`agents`, `rule_frontmatter`,
`hook_events` and `hook_command`) so that it doesn't fork the Claude mapping.
The emitter is not a renderer: it lives in `src/cps_harness/plugin/` and isn't
named by any adapter TOML. So the rule isn't broken, but it is close.

**Proposal.** Add one sentence to §3: non-renderer modules, such as
`cps_harness.plugin`, may import a renderer's public functions. A renderer
still must not import another renderer.
