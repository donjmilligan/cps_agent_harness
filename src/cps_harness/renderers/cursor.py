"""Cursor renderer (adapters/cursor.toml).

One module serves every `render` entry of the cursor adapter; `render` picks
the format from the source name:

- `.agents/rules`            -> `<name>.mdc` project rules (description/globs/alwaysApply)
- `.agents/agents`           -> `<name>.md` subagents (name/description/model/readonly)
- `.agents/commands`         -> `<name>.md` plain-Markdown commands (frontmatter stripped)
- `.agents/hooks/hooks.json` -> `hooks.json` (version 1, camelCase events)
- `.agents/mcp.json`         -> `mcp.json` (adds the documented `type` field)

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
