"""Cursor renderer (adapters/cursor.toml).

One module serves every `render` entry of the cursor adapter; `render` picks
the format from the source name:

- `.agents/rules`            -> `<name>.mdc` project rules (description/globs/alwaysApply)
- `.agents/agents`           -> `<name>.md` subagents (name/description/model/readonly)
- `.agents/commands`         -> `<name>.md` plain-Markdown commands (frontmatter stripped)
- `.agents/hooks/hooks.json` -> `hooks.json` (version 1, camelCase events)
- `.agents/mcp.json`         -> `mcp.json` (adds the documented `type` field)
- `.agents/permissions.json` -> `cli.json` `permissions` (allow / deny tokens for the CLI)

Docs: https://cursor.com/docs/context/rules, https://cursor.com/docs/context/subagents,
https://cursor.com/docs/agent/hooks, https://cursor.com/docs/context/mcp
(all checked 2026-11-27).
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from cps_harness import frontmatter, hookmap
from cps_harness import permissions as perms
from cps_harness.mcp import servers as mcp_servers

if TYPE_CHECKING:
    from cps_harness.context import RenderContext

# Contract event (Claude Code spelling) -> Cursor hooks.json event.
# Notification has no Cursor equivalent and is dropped (see `unsupported`).
EVENTS: dict[str, str] = {
    "PreToolUse": "preToolUse",
    "PostToolUse": "postToolUse",
    "UserPromptSubmit": "beforeSubmitPrompt",
    "SessionStart": "sessionStart",
    "SessionEnd": "sessionEnd",
    "Stop": "stop",
    "SubagentStop": "subagentStop",
    "PreCompact": "preCompact",
}

# Claude Code tool name -> Cursor hook tool type (matcher subject for tool hooks).
TOOL_TYPES: dict[str, str] = {
    "Bash": "Shell",
    "Read": "Read",
    "Edit": "Write",
    "MultiEdit": "Write",
    "Write": "Write",
    "NotebookEdit": "Write",
    "Grep": "Grep",
    "Glob": "Grep",
    "Task": "Task",
    "Agent": "Task",
}

# Tools that can change the workspace. An agent whose `tools` list avoids all of
# them is rendered with `readonly: true`.
_WRITE_TOOLS = frozenset({"Edit", "MultiEdit", "Write", "NotebookEdit", "Bash"})
_ALTERNATION = re.compile(r"^[A-Za-z_]+(\|[A-Za-z_]+)*$")


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    if src.name == "rules":
        return {_out(p, ".mdc"): _rule(p, ctx) for p in _md_files(src)}
    if src.name == "agents":
        return {_out(p, ".md"): _agent(p, ctx) for p in _md_files(src)}
    if src.name == "commands":
        return {_out(p, ".md"): _command(p, ctx) for p in _md_files(src)}
    if src.name == "hooks.json":
        return {PurePosixPath("hooks.json"): _hooks(src, ctx)}
    if src.name == "mcp.json":
        return {PurePosixPath("mcp.json"): _mcp(src, ctx)}
    if src.name == perms.FILE_NAME:
        return _cli_config(src)
    raise ValueError(f"cursor renderer has no format for {src}")


def _md_files(src: Path) -> list[Path]:
    return sorted(p for p in src.glob("*.md") if p.is_file())


def _out(path: Path, suffix: str) -> PurePosixPath:
    return PurePosixPath(path.stem + suffix)


def _source_rel(path: Path, ctx: RenderContext) -> str:
    return path.relative_to(ctx.agents_dir.parent).as_posix()


def _with_header(meta: dict[str, Any], body: str, path: Path, ctx: RenderContext) -> str:
    """Frontmatter first, then the generated header, then the body (contract section 3)."""
    header = ctx.header(_source_rel(path, ctx)) + "\n"
    if not meta:
        return header + body
    return frontmatter.join(meta, header + body)


def _rule(path: Path, ctx: RenderContext) -> str:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    globs = [str(g) for g in meta.get("globs") or []]
    description = str(meta.get("description", ""))
    if meta.get("always") is True:
        # Always Apply: description and globs are ignored by Cursor; keep the
        # description for the rules UI.
        out: dict[str, Any] = {"description": description, "alwaysApply": True}
    elif globs:
        # Apply to Specific Files: globs set, description omitted.
        out = {"globs": ", ".join(globs), "alwaysApply": False}
    else:
        # Apply Intelligently: description set, globs omitted.
        out = {"description": description, "alwaysApply": False}
    return _with_header(out, body, path, ctx)


def _agent(path: Path, ctx: RenderContext) -> str:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    out: dict[str, Any] = {
        "name": meta.get("name", path.stem),
        "description": meta.get("description", ""),
        # Cursor takes `inherit` or a concrete Cursor model ID; contract tiers
        # (fast/balanced/deep) have no Cursor equivalent, so every agent inherits.
        "model": "inherit",
    }
    tools = meta.get("tools")
    if tools is not None and not _WRITE_TOOLS.intersection(map(str, tools)):
        out["readonly"] = True
    return _with_header(out, body, path, ctx)


def _command(path: Path, ctx: RenderContext) -> str:
    # Cursor commands are plain Markdown with no frontmatter.
    _meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    return _with_header({}, body, path, ctx)


def _hook_command(command: str, ctx: RenderContext) -> str:
    """Project hooks run from the project root; point at the script under .agents/hooks."""
    # Contract v1.1 (a): repo-relative in a project, absolute in a global render.
    path = ctx.source_path(ctx.agents_dir / "hooks" / command)
    return shlex.quote(path) if ctx.scope == "global" else path


def _matcher(matcher: str | None) -> str | None:
    if matcher in (None, "", "*"):
        return None
    if _ALTERNATION.match(matcher):
        mapped = dict.fromkeys(TOOL_TYPES.get(t, t) for t in matcher.split("|"))
        return "|".join(mapped)
    return _closed_matcher(matcher)


def _closed_matcher(matcher: str) -> str:
    """A regex over a closed set of names (the shell guards' matcher) becomes the
    same set in Cursor tool types, anchored; anything else passes through unchanged."""
    names = hookmap.tool_names(matcher, TOOL_TYPES)
    return matcher if names is None else hookmap.anchored(names)


def _hooks(src: Path, ctx: RenderContext) -> str:
    data = json.loads(src.read_text(encoding="utf-8"))
    events: dict[str, list[dict[str, Any]]] = {}
    for hook in data.get("hooks", []):
        event = EVENTS.get(hook["event"])
        if event is None:
            continue
        entry: dict[str, Any] = {"command": _hook_command(hook["command"], ctx)}
        if "timeout" in hook:
            entry["timeout"] = hook["timeout"]
        matcher = _matcher(hook.get("matcher"))
        if matcher is not None:
            entry["matcher"] = matcher
        events.setdefault(event, []).append(entry)
    return json.dumps({"version": 1, "hooks": events}, indent=2) + "\n"


def _mcp(src: Path, ctx: RenderContext) -> str:
    servers: dict[str, Any] = {}
    for name, server in mcp_servers(src, ctx).items():
        entry = dict(server)
        if "type" not in entry and "command" in entry:
            # Cursor documents `type` as required for stdio servers. Remote
            # (`url`) entries are passed through unchanged.
            entry = {"type": "stdio", **entry}
        servers[name] = entry
    return json.dumps({"mcpServers": servers}, indent=2) + "\n"


# --------------------------------------------------------------------------- permissions
# https://cursor.com/docs/cli/reference/permissions (checked 2026-11-27): a
# `permissions` object with `allow` and `deny` token lists in .cursor/cli.json;
# deny wins; Shell(commandBase) or Shell(command:args) with globs, Read(glob),
# Write(glob), WebFetch(domain), Mcp(server:tool). There is no "ask" list: a
# call that no allow token covers prompts (unless the CLI runs with --force).


def _shell_tokens(rule: perms.Rule) -> list[str] | None:
    """Cursor Shell tokens for a Bash rule; None when Cursor can't take it."""
    shape = perms.bash_shape(rule.match)
    strict = rule.level != "allow"  # matching more is only safe for ask and deny
    if shape.kind == "any":
        return ["Shell(*)"]
    if shape.kind == "glob":
        assert rule.match is not None
        cmd, _, rest = rule.match.partition(" ")
        if not strict or "*" in cmd or not rest:
            return None
        return [f"Shell({cmd}:{rest})"]
    cmd, rest = shape.words[0], " ".join(shape.words[1:])
    if shape.kind == "exact":
        if not rest:  # Shell(cmd) covers every invocation of cmd
            return [f"Shell({cmd})"] if strict else None
        return [f"Shell({cmd}:{rest})"]
    if not rest:  # `cmd *`
        return [f"Shell({cmd})"]
    # `cmd rest *` also matches the bare `cmd rest` in Claude Code
    open_args = f"Shell({cmd}:{rest} *)"
    return [f"Shell({cmd}:{rest})", open_args] if strict else [open_args]


def _tokens(rule: perms.Rule) -> tuple[list[str] | None, str]:
    """(tokens, why-not). Tokens None means the rule is dropped for that reason."""
    if rule.is_mcp:
        return [f"Mcp({rule.server}:{rule.mcp_tool})"], ""
    if rule.tool == perms.BASH:
        tokens = _shell_tokens(rule)
        return tokens, "no Cursor Shell token for this pattern that keeps an allow as narrow"
    if rule.negated:
        return None, "Cursor has no '!' carve-out; the broader deny stays (stricter)"
    if rule.tool == perms.WEBFETCH:
        assert rule.match is not None
        return [f"WebFetch({rule.match.removeprefix('domain:')})"], ""
    kind = "Read" if rule.tool == "Read" else "Write"
    return [f"{kind}({rule.match or '**'})"], ""


def permission_translation(policy: perms.Policy) -> perms.Translation:
    """allow and deny map to Cursor tokens; ask is left unwritten, so Cursor's
    default prompt applies, and an allow of the same family (tool or MCP server)
    as any ask is dropped so it can't approve the asked call."""
    out = perms.Translation()
    _, shadowed = perms.drop_shadowed(policy, policy.level("allow"))
    shadowed_ids = {id(r) for r in shadowed}
    for rule in policy.rules:
        if rule.level == "ask":
            out.drop(rule, "Cursor has no ask level; its default prompt applies")
            continue
        if id(rule) in shadowed_ids:
            out.drop(rule, "an ask of the same tool or server exists; Cursor has no ask level")
            continue
        tokens, why = _tokens(rule)
        if tokens is None:
            out.drop(rule, why)
            continue
        for token in tokens:
            out.add(rule.level, rule, token)
    return perms.check_translation(policy, out, "cursor")


def _cli_config(src: Path) -> dict[PurePosixPath, str]:
    translation = permission_translation(perms.load(src))
    block: dict[str, list[str]] = {}
    for level in ("allow", "deny"):
        tokens = list(dict.fromkeys(m.native for m in translation.at(level)))
        if tokens:
            block[level] = tokens
    if not block:
        return {}
    return {PurePosixPath("cli.json"): json.dumps({"permissions": block}, indent=2) + "\n"}
