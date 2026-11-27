"""Mistral Vibe renderer (docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/vibe.toml and
dispatches on the source name:

- ``.agents/agents``: ``.vibe/agents/<name>.toml`` subagents, with the body
  inlined as ``instructions``. Claude tool names become Vibe tool names.
  ``model`` is dropped: Vibe's ``active_model`` wants a configured model alias.
- ``.agents/mcp.json``: ``.vibe/config.toml`` holding only ``[[mcp_servers]]``.
- ``.agents/hooks``: ``.vibe/hooks.toml``. Events are renamed; ``PreToolUse`` hooks
  get ``strict = true`` so a non-zero exit denies the tool, as exit 2 does in
  Claude Code.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path, PurePosixPath

from cps_harness import frontmatter
from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

# docs.mistral.ai/vibe/code/cli/agents and /hooks name these tools.
TOOLS: dict[str, str] = {
    "Bash": "bash",
    "Read": "read_file",
    "Write": "write_file",
    "Edit": "edit",
    "MultiEdit": "edit",
}

# docs.mistral.ai/vibe/code/cli/hooks. post_agent filtered to the main agent is Stop.
EVENTS: dict[str, tuple[str, str | None]] = {
    "PreToolUse": ("pre_tool", None),
    "PostToolUse": ("post_tool", None),
    "Stop": ("post_agent", "main"),
    "SessionStart": ("session_start", None),
    "SessionEnd": ("session_end", None),
    "Notification": ("notification", None),
}
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Vibe adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "mcp.json":
        return _config(src, ctx)
    if src.name == "hooks":
        return _hooks(src, ctx)
    raise ValueError(f"vibe renderer has no mapping for {src.name!r}")


def _rel(path: Path, ctx: RenderContext) -> str:
    try:
        return path.relative_to(ctx.repo_root).as_posix()
    except ValueError:
        return PurePosixPath(".agents", path.relative_to(ctx.agents_dir).as_posix()).as_posix()


def _str(value: str) -> str:
    """A TOML basic string. JSON string escapes are valid TOML."""
    return json.dumps(value, ensure_ascii=False)


def _multiline(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return f'"""\n{escaped}"""'


def _array(values: list[str]) -> str:
    return "[" + ", ".join(_str(v) for v in values) + "]"


def _table(values: dict[str, str]) -> str:
    return "{ " + ", ".join(f"{_str(k)} = {_str(v)}" for k, v in values.items()) + " }"


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path in sorted(src.glob("*.md")):
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
        if not meta:
            continue
        lines = [
            ctx.header(_rel(path, ctx), "# {}"),
            'agent_type = "subagent"',
            f"display_name = {_str(meta['name'])}",
            f"description = {_str(meta['description'])}",
        ]
        if "tools" in meta:
            tools = list(dict.fromkeys(TOOLS[t] for t in meta["tools"] if t in TOOLS))
            lines.append(f"enabled_tools = {_array(tools)}")
        lines += [f"instructions = {_multiline(body)}", ""]
        out[PurePosixPath(f"{path.stem}.toml")] = "\n".join(lines)
    return out


def _config(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    servers = mcp_servers(src, ctx)
    if not servers:
        return {}
    lines = [ctx.header(_rel(src, ctx), "# {}")]
    for name, server in servers.items():
        lines += ["", "[[mcp_servers]]", f"name = {_str(name)}"]
        if "url" in server:
            transport = server.get("type", "http")
            if transport not in {"http", "streamable-http"}:
                transport = "http"
            lines += [f'transport = "{transport}"', f"url = {_str(server['url'])}"]
            if server.get("headers"):
                lines.append(f"headers = {_table(server['headers'])}")
            continue
        lines += ['transport = "stdio"', f"command = {_str(server['command'])}"]
        if server.get("args"):
            lines.append(f"args = {_array(server['args'])}")
        if server.get("env"):
            lines.append(f"env = {_table(server['env'])}")
    return {PurePosixPath("config.toml"): "\n".join(lines) + "\n"}


def _matcher(matcher: str) -> str:
    parts = matcher.split("|")
    if all(p in TOOLS for p in parts):
        return "re:" + "|".join(dict.fromkeys(TOOLS[p] for p in parts))
    return "re:" + matcher


def _hooks(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    hooks_json = src / "hooks.json"
    if not hooks_json.is_file():
        return {}
    spec = json.loads(hooks_json.read_text(encoding="utf-8"))
    lines = [ctx.header(_rel(hooks_json, ctx), "# {}")]
    count = 0
    for index, hook in enumerate(spec.get("hooks", [])):
        mapped = EVENTS.get(hook["event"])
        if mapped is None:
            continue
        kind, match = mapped
        if "matcher" in hook and hook["event"] in TOOL_EVENTS:
            match = _matcher(hook["matcher"])
        # Contract v1.1 (a): repo-relative in a project, absolute in a global render.
        command = shlex.quote(ctx.source_path(ctx.agents_dir / "hooks" / hook["command"]))
        lines += ["", "[[hooks]]", f'name = "cps-{index}-{kind}"', f'type = "{kind}"']
        if match is not None:
            lines.append(f"match = {_str(match)}")
        lines.append(f"command = {_str(command)}")
        if "timeout" in hook:
            lines.append(f"timeout = {float(hook['timeout'])}")
        if kind == "pre_tool":
            lines.append("strict = true")
        count += 1
    if not count:
        return {}
    return {PurePosixPath("hooks.toml"): "\n".join(lines) + "\n"}
