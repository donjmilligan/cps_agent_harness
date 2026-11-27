"""goose renderer (docs/adapter-contract.md section 3).

goose opens agent, recipe and check files with ``O_NOFOLLOW``, so nothing here
is ever a symlinked file: rendered output is written as regular files.

One ``render`` serves every ``kind = "render"`` entry in adapters/goose.toml and
dispatches on the source name:

- ``.agents/agents``: persona files for ``summon``. goose passes frontmatter
  ``model`` straight to the provider as a model ID (summon.rs AgentMetadata), so
  a contract tier such as ``deep`` would break the delegate. Only ``name`` and
  ``description`` are kept.
- ``.agents`` (the folder itself): a goose plugin (``plugin.json``,
  ``hooks/hooks.json``, ``.mcp.json``) for ``~/.agents/plugins/cps``. goose reads
  plugin folders with plain std::fs, and hook commands point back at the
  ``.agents/hooks`` scripts, so hooks stay live.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter, hookmap
from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

# The plugin's name is also the prefix of every MCP tool it serves: goose names
# a plugin's server `<plugin>:<server>` (plugins/mcp_servers.rs:150), and
# name_to_key (config/extensions.rs:22-32) turns that into `<plugin>_<server>`,
# so a tool is `<plugin>_<server>__<tool>`. The recipes call tools by that name;
# tests/workflows/recipe_schema.py imports PLUGIN_KEY_PREFIX from here.
PLUGIN_NAME = "cps"
PLUGIN_KEY_PREFIX = f"{PLUGIN_NAME}_"

PLUGIN = {
    "name": PLUGIN_NAME,
    "version": "0.1.0",
    "description": "Hooks and MCP servers rendered by cps from .agents/.",
}

# goose developer extension tools (platform_extensions/developer/mod.rs):
# write, edit, shell, tree, read_image. Hook matchers see "developer__<tool>".
TOOLS: dict[str, str] = {
    "Bash": "shell",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "write",
}

# hooks/mod.rs HookEvent. SubagentStop, Notification and PreCompact have none.
EVENTS = frozenset(
    {
        "PreToolUse",
        "PostToolUse",
        "UserPromptSubmit",
        "SessionStart",
        "SessionEnd",
        "Stop",
    }
)
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the goose adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == ".agents":
        return _plugin(src, ctx)
    raise ValueError(f"goose renderer has no mapping for {src.name!r}")


def _rel(path: Path, ctx: RenderContext) -> str:
    try:
        return path.relative_to(ctx.repo_root).as_posix()
    except ValueError:
        return PurePosixPath(".agents", path.relative_to(ctx.agents_dir).as_posix()).as_posix()


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path in sorted(src.glob("*.md")):
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
        if not meta:
            continue
        new = {"name": meta["name"], "description": meta["description"]}
        header = ctx.header(_rel(path, ctx))
        out[PurePosixPath(path.name)] = frontmatter.join(new, f"{header}\n{body}")
    return out


def _matcher(matcher: str) -> str:
    """Translate a plain ``A|B`` list of Claude tool names. Anything else passes through."""
    parts = matcher.split("|")
    if all(p in TOOLS for p in parts):
        names = "|".join(dict.fromkeys(TOOLS[p] for p in parts))
        return f"^(developer__)?({names})$"
    return _closed_matcher(matcher)


def _closed_matcher(matcher: str) -> str:
    """A regex over a closed set of names (the shell guards' matcher) becomes the
    same set in goose tool names; anything else passes through unchanged."""
    names = hookmap.tool_names(matcher, TOOLS)
    if names is None:
        return matcher
    return "^(developer__)?(" + "|".join(names) + ")$"


def _hooks(hooks_json: Path, ctx: RenderContext) -> dict[str, list[dict[str, Any]]]:
    spec = json.loads(hooks_json.read_text(encoding="utf-8"))
    out: dict[str, list[dict[str, Any]]] = {}
    for hook in spec.get("hooks", []):
        event = hook["event"]
        if event not in EVENTS:
            continue
        # Contract v1.1 (a): repo-relative in a project, absolute in a global render.
        command = shlex.quote(ctx.source_path(ctx.agents_dir / "hooks" / hook["command"]))
        action: dict[str, Any] = {"type": "command", "command": command}
        if "timeout" in hook:
            action["timeout"] = hook["timeout"]
        group: dict[str, Any] = {}
        if "matcher" in hook and event in TOOL_EVENTS:
            group["matcher"] = _matcher(hook["matcher"])
        group["hooks"] = [action]
        out.setdefault(event, []).append(group)
    return out


def _plugin(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    files: dict[PurePosixPath, str] = {}
    hooks_json = src / "hooks" / "hooks.json"
    if hooks_json.is_file():
        hooks = _hooks(hooks_json, ctx)
        if hooks:
            text = json.dumps({"hooks": hooks}, indent=2) + "\n"
            files[PurePosixPath("hooks/hooks.json")] = text
    mcp = src / "mcp.json"
    if mcp.is_file():
        servers = mcp_servers(mcp, ctx)
        if servers:
            text = json.dumps({"mcpServers": servers}, indent=2) + "\n"
            files[PurePosixPath(".mcp.json")] = text
    if not files:
        return {}
    files[PurePosixPath("plugin.json")] = json.dumps(PLUGIN, indent=2) + "\n"
    return files
