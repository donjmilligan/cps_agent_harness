"""GitHub Copilot renderer (docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/copilot.toml and
dispatches on the source name:

- ``.agents/agents``: ``<name>.agent.md`` custom agents. Tools become Copilot's
  primary aliases; ``model`` is dropped (Copilot model names are display names that
  change with each release, so the agent inherits the session model).
- ``.agents/rules``: ``<name>.instructions.md`` with ``applyTo``.
- ``.agents/commands``: ``<name>.prompt.md`` prompt files.
- ``.agents/hooks/hooks.json``: ``.github/hooks/cps.json`` (version 1). Events keep
  their PascalCase Claude names, which Copilot accepts with Claude matcher rules and
  Claude-shaped (snake_case) payloads, so one set of hook scripts serves both.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness.context import RenderContext

# https://docs.github.com/en/copilot/reference/custom-agents-configuration (tool aliases)
TOOL_ALIASES: dict[str, str] = {
    "Bash": "execute",
    "Read": "read",
    "NotebookRead": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "edit",
    "NotebookEdit": "edit",
    "Grep": "search",
    "Glob": "search",
    "Task": "agent",
    "WebSearch": "web",
    "WebFetch": "web",
    "TodoWrite": "todo",
}

HOOKS_FILE = "cps.json"


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Copilot adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "rules":
        return _rules(src, ctx)
    if src.name == "commands":
        return _prompts(src, ctx)
    if src.name == "hooks.json":
        return _hooks(src, ctx)
    raise ValueError(f"copilot renderer has no mapping for {src.name!r}")


def _rel(path: Path, ctx: RenderContext) -> str:
    try:
        return path.relative_to(ctx.repo_root).as_posix()
    except ValueError:
        return PurePosixPath(".agents", path.relative_to(ctx.agents_dir).as_posix()).as_posix()


def _with_header(meta: dict[str, Any], body: str, header: str) -> str:
    """Put the generated header after the frontmatter (contract section 3)."""
    return frontmatter.join(meta, f"{header}\n{body}")


def _markdown_items(src: Path) -> list[tuple[Path, dict[str, Any], str]]:
    """Each *.md file with frontmatter, sorted. Files without frontmatter are docs."""
    items = []
    for path in sorted(src.glob("*.md")):
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
        if meta:
            items.append((path, meta, body))
    return items


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [str(v) for v in value]


def map_tools(tools: Any) -> list[str]:
    """Claude tool names to Copilot aliases. MCP tools become ``server/tool``.

    Other names pass through unchanged: Copilot ignores names it doesn't know, so an
    unknown tool never widens or empties the list by accident.
    """
    out: list[str] = []
    for tool in _as_list(tools):
        if tool.startswith("mcp__"):
            server, _, name = tool.removeprefix("mcp__").partition("__")
            mapped = f"{server}/{name or '*'}"
        else:
            mapped = TOOL_ALIASES.get(tool, tool)
        if mapped not in out:
            out.append(mapped)
    return out


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        if meta.get("name") != path.stem:
            raise ValueError(f"{_rel(path, ctx)}: name must equal the file stem")
        new: dict[str, Any] = {"name": meta["name"], "description": meta["description"]}
        if "tools" in meta:
            new["tools"] = map_tools(meta["tools"])
        name = PurePosixPath(f"{path.stem}.agent.md")
        out[name] = _with_header(new, body, ctx.header(_rel(path, ctx)))
    return out


def _rules(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    # applyTo is a comma-separated glob string. Without applyTo, the file is attached
    # on request only, which is the contract's default for a rule with no globs.
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new: dict[str, Any] = {"description": meta["description"]}
        globs = _as_list(meta.get("globs"))
        if meta.get("always", False):
            new["applyTo"] = "**"
        elif globs:
            new["applyTo"] = ",".join(globs)
        name = PurePosixPath(f"{path.stem}.instructions.md")
        out[name] = _with_header(new, body, ctx.header(_rel(path, ctx)))
    return out


def _prompts(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    # Prompt files take ${input:name} variables, not $ARGUMENTS.
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new: dict[str, Any] = {"description": meta["description"]}
        if meta.get("argument-hint"):
            new["argument-hint"] = meta["argument-hint"]
        text = body.replace("$ARGUMENTS", "${input:arguments}")
        name = PurePosixPath(f"{path.stem}.prompt.md")
        out[name] = _with_header(new, text, ctx.header(_rel(path, ctx)))
    return out


def _hooks(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    # https://docs.github.com/en/copilot/reference/hooks-configuration: flat entries,
    # `bash` runs on Linux/macOS and in the cloud agent, `timeoutSec` in seconds.
    spec = json.loads(src.read_text(encoding="utf-8"))
    hooks_dir = _rel(src.parent, ctx)
    events: dict[str, list[dict[str, Any]]] = {}
    for entry in spec.get("hooks", []):
        hook: dict[str, Any] = {"type": "command"}
        if entry.get("matcher"):
            hook["matcher"] = entry["matcher"]
        hook["bash"] = f'"$(git rev-parse --show-toplevel)"/{hooks_dir}/{entry["command"]}'
        if "timeout" in entry:
            hook["timeoutSec"] = entry["timeout"]
        events.setdefault(entry["event"], []).append(hook)
    text = json.dumps({"version": 1, "hooks": events}, indent=2) + "\n"
    return {PurePosixPath(HOOKS_FILE): text}
