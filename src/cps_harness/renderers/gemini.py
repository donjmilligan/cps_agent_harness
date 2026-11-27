"""Gemini CLI renderer (docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/gemini.toml and
dispatches on the source name:

- ``.agents/agents``: subagents for ``.gemini/agents/*.md``. Claude tool names
  become Gemini tool names. ``model`` is dropped, so the agent inherits.
- ``.agents/commands``: ``.gemini/commands/*.toml``. ``$ARGUMENTS`` becomes
  ``{{args}}``.
- ``.agents`` (the folder itself): ``.gemini/settings.json`` with ``mcpServers``
  from ``mcp.json`` and ``hooks`` from ``hooks/hooks.json``. Both live in the one
  settings file, so this entry reads two sources.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter, hookmap
from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

# docs/tools/file-system.md, shell.md, web-fetch.md, web-search.md (gemini-cli main).
TOOLS: dict[str, str] = {
    "Bash": "run_shell_command",
    "Read": "read_file",
    "Write": "write_file",
    "Edit": "replace",
    "MultiEdit": "replace",
    "Glob": "glob",
    "Grep": "grep_search",
    "LS": "list_directory",
    "WebFetch": "web_fetch",
    "WebSearch": "google_web_search",
}

# docs/hooks/index.md. SubagentStop has no Gemini equivalent.
EVENTS: dict[str, str] = {
    "PreToolUse": "BeforeTool",
    "PostToolUse": "AfterTool",
    "UserPromptSubmit": "BeforeAgent",
    "Stop": "AfterAgent",
    "SessionStart": "SessionStart",
    "SessionEnd": "SessionEnd",
    "Notification": "Notification",
    "PreCompact": "PreCompress",
}
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Gemini adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "commands":
        return _commands(src, ctx)
    if src.name == ".agents":
        return _settings(src, ctx)
    raise ValueError(f"gemini renderer has no mapping for {src.name!r}")


def _rel(path: Path, ctx: RenderContext) -> str:
    try:
        return path.relative_to(ctx.repo_root).as_posix()
    except ValueError:
        return PurePosixPath(".agents", path.relative_to(ctx.agents_dir).as_posix()).as_posix()


def _markdown_items(src: Path) -> list[tuple[Path, dict[str, Any], str]]:
    items = []
    for path in sorted(src.glob("*.md")):
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
        if meta:
            items.append((path, meta, body))
    return items


def _tools(names: list[str]) -> list[str]:
    """Translate, keeping order. A name with no mapping is dropped (narrower, never wider)."""
    out: list[str] = []
    for name in names:
        mapped = TOOLS.get(name)
        if mapped and mapped not in out:
            out.append(mapped)
    return out


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new: dict[str, Any] = {"name": meta["name"], "description": meta["description"]}
        if "tools" in meta:
            new["tools"] = _tools(meta["tools"])
        header = ctx.header(_rel(path, ctx))
        out[PurePosixPath(path.name)] = frontmatter.join(new, f"{header}\n{body}")
    return out


def _toml_multiline(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return f'"""\n{escaped}"""'


def _commands(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        prompt = body.replace("$ARGUMENTS", "{{args}}")
        lines = [
            ctx.header(_rel(path, ctx), "# {}"),
            f"description = {json.dumps(meta['description'], ensure_ascii=False)}",
            f"prompt = {_toml_multiline(prompt)}",
            "",
        ]
        out[PurePosixPath(f"{path.stem}.toml")] = "\n".join(lines)
    return out


def _matcher(matcher: str) -> str:
    """Translate a plain ``A|B`` list of Claude tool names. Anything else passes through."""
    parts = matcher.split("|")
    if all(p in TOOLS for p in parts):
        return "|".join(dict.fromkeys(TOOLS[p] for p in parts))
    return _closed_matcher(matcher)


def _closed_matcher(matcher: str) -> str:
    """A regex over a closed set of names (the shell guards' matcher) becomes the
    same set in Gemini tool names, anchored; anything else passes through unchanged."""
    names = hookmap.tool_names(matcher, TOOLS)
    return matcher if names is None else hookmap.anchored(names)


def _hook_command(command: str, ctx: RenderContext) -> str:
    """Contract v1.1 (a): a project hook names its script under $GEMINI_PROJECT_DIR,
    which Gemini CLI sets for every hook; a global one uses the absolute path."""
    path = ctx.source_path(ctx.agents_dir / "hooks" / command)
    if ctx.scope == "global":
        return shlex.quote(path)
    return f'"$GEMINI_PROJECT_DIR"/{shlex.quote(path)}'


def _hooks(hooks_json: Path, ctx: RenderContext) -> dict[str, list[dict[str, Any]]]:
    spec = json.loads(hooks_json.read_text(encoding="utf-8"))
    out: dict[str, list[dict[str, Any]]] = {}
    for hook in spec.get("hooks", []):
        event = EVENTS.get(hook["event"])
        if event is None:
            continue
        command = _hook_command(hook["command"], ctx)
        action: dict[str, Any] = {"type": "command", "command": command}
        if "timeout" in hook:
            action["timeout"] = int(hook["timeout"] * 1000)  # Gemini wants milliseconds
        group: dict[str, Any] = {}
        if "matcher" in hook and hook["event"] in TOOL_EVENTS:
            group["matcher"] = _matcher(hook["matcher"])
        group["hooks"] = [action]
        out.setdefault(event, []).append(group)
    return out


def _server(server: dict[str, Any]) -> dict[str, Any]:
    """Gemini infers the transport from command, url (SSE) or httpUrl, and rejects "type"."""
    out = {k: v for k, v in server.items() if k != "type"}
    if server.get("type") in {"http", "streamable-http"} and "url" in out:
        out["httpUrl"] = out.pop("url")
    return out


def _settings(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    settings: dict[str, Any] = {}
    mcp = src / "mcp.json"
    if mcp.is_file():
        servers = mcp_servers(mcp, ctx)
        # Gemini infers the transport from command/url/httpUrl and rejects "type".
        settings["mcpServers"] = {name: _server(server) for name, server in servers.items()}
    hooks_json = src / "hooks" / "hooks.json"
    if hooks_json.is_file():
        hooks = _hooks(hooks_json, ctx)
        if hooks:
            settings["hooks"] = hooks
    if not settings:
        return {}
    return {PurePosixPath("settings.json"): json.dumps(settings, indent=2) + "\n"}
