# Contract change proposal: hook hardening

Status: proposed (wave 3b, branch `fix/hook-hardening`). The contract
(`docs/adapter-contract.md` v1.2) is frozen, so this branch does not edit it.
The code on the branch already works within v1.2; these lines would make
what it relies on binding.

## 1. Shell tool names in hook matchers (section 1, hooks.json)

**Today.** Section 1 says hooks.json uses Claude Code event names, and the
repo rule says tool names are Claude Code spellings that renderers translate.
Neither says how a *regex* matcher is translated, so every renderer passed
`^(Bash|(developer__)?shell)$` through unchanged. It never matched Cursor's
`Shell` or Gemini CLI's `run_shell_command`, and the guards never ran there.

**Proposed text**, after the paragraph on MCP matchers:

> A tool matcher is either a plain list of names (`Bash|Read`) or an anchored
> regex over a closed set of names, built only from name characters, `|`,
> groups and `?` (`^(Bash|Read)$`). Either kind may list another runtime's
> spelling of the shell tool (`Shell`, `run_shell_command`, `shell`,
> `developer__shell`) next to `Bash`, so that a hook script can check a
> payload against the same pattern. A renderer maps the set to its runtime's
> names, every shell spelling to that runtime's shell tool, through the
> shared `cps_harness.hookmap.tool_names`, and writes it in its runtime's
> matcher syntax. Any other regex (an MCP pattern, `.`, `*`, a class) passes
> through unchanged.

**Shell tool by runtime** (`cps_harness.hookmap.SHELL_TOOLS`, sources there):

| Runtime | Shell tool in hook payloads | Rendered guard matcher |
|---|---|---|
| Claude Code | `Bash` | the source pattern (Claude spelling, passed through) |
| Codex | `Bash` | `^(?:Bash)$` |
| Cursor | `Shell` | `^(Shell)$` |
| Gemini CLI | `run_shell_command` | `^(run_shell_command)$` |
| goose | `shell` (`developer__shell`) | `^(developer__)?(shell)$` |

**Not yet covered.** The Qwen, Vibe, Windsurf/Devin and Kiro renderers translate
plain lists but still pass the regex through. Qwen's shell tool is
`run_shell_command`, which the source pattern lists, so the guards now fire
there through the pass-through, against a payload no fixture models yet.
Vibe (`bash`), Windsurf/Devin (`exec`) and Kiro (the `shell` tag) neither match
the pattern nor appear in `hooklib.SHELL_TOOL`, so the shell guards do not run
there. Wiring each needs a payload fixture under `tests/hooks/contract/fixtures/`
first: `.agents/hooks/outbound_guard.py` now blocks input it cannot judge, so a
wrong guess about a payload would block every shell call there. Copilot and
Grok read Claude matchers as they are.

## 2. Runtime identification for hooks (section 3, renderers)

**Proposed text:**

> A renderer whose runtime sends a payload another runtime also sends (Codex
> sends Claude Code's shape) writes `CPS_HOOK_RUNTIME=<runtime>` before each
> hook command, so the scripts answer in that runtime's protocol.

Why: Codex documents `permissionDecision: "ask"` as "parsed but not supported
yet ... continues the tool call", so a Claude-shaped "ask" is a silent allow
there. The payload has one Codex-only field, `turn_id`, on turn-scoped events
(https://learn.chatgpt.com/docs/hooks, checked 2026-11-27); the hooks read it
as a fallback, but a field we do not control is not enough to keep a send
guarded, so the renderer pins it.

## 3. `onFailure` (section 1, extra keys; v1.1 g)

**Today.** `onFailure: "block"` is an extra key the Claude renderer copies and
every other renderer drops.

**Proposed text:** list `onFailure` (`"continue"` or `"block"`) as a named
optional key. The owner's ruling "Block on crash only" puts `"block"` on every
guard entry.

**Open question for Cursor.** Cursor has a per-script `failClosed: true`
("hook failures (crash, timeout, non-zero exit code, no output) block the
action", https://cursor.com/docs/agent/hooks, 2026-11-27). Mapping
`onFailure: "block"` to it looks right, but "no output" is how these guards
allow. Until someone confirms in Cursor that an exit-0, empty-stdout hook
still allows with `failClosed`, the Cursor renderer does not write it.
