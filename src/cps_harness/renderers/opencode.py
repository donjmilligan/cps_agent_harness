"""OpenCode renderer (docs/adapter-contract.md section 3). Targets the V2 config format.

One ``render`` serves every ``kind = "render"`` entry in adapters/opencode.toml and
dispatches on the source name:

- ``.agents/agents``: ``.opencode/agents/*.md`` with ``mode: subagent``. OpenCode
  takes the name from the path. ``tools`` (deprecated in V2) and ``model`` (V2
  wants ``provider/model``, never a tier) are dropped.
- ``.agents/commands``: ``.opencode/commands/*.md``. OpenCode already expands
  ``$ARGUMENTS``; only unknown frontmatter is dropped.
- ``.agents`` (the folder itself): ``.opencode/opencode.json`` with V2
  ``mcp.servers`` from ``mcp.json`` and ``instructions`` listing every
  ``always: true`` rule.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

SCHEMA = "https://opencode.ai/config.json"


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the OpenCode adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "commands":
        return _commands(src, ctx)
    if src.name == ".agents":
        return _config(src, ctx)
    raise ValueError(f"opencode renderer has no mapping for {src.name!r}")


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


def _md(meta: dict[str, Any], body: str, path: Path, ctx: RenderContext) -> str:
    return frontmatter.join(meta, f"{ctx.header(_rel(path, ctx))}\n{body}")


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new = {"description": meta["description"], "mode": "subagent"}
        out[PurePosixPath(path.name)] = _md(new, body, path, ctx)
    return out


def _commands(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        out[PurePosixPath(path.name)] = _md({"description": meta["description"]}, body, path, ctx)
    return out


def _server(server: dict[str, Any]) -> dict[str, Any]:
    """Contract shape to V2: one ``command`` array, ``environment`` instead of ``env``."""
    if "url" in server:
        out: dict[str, Any] = {"type": "remote", "url": server["url"]}
        if server.get("headers"):
            out["headers"] = server["headers"]
        return out
    out = {"type": "local", "command": [server["command"], *server.get("args", [])]}
    if server.get("env"):
        out["environment"] = server["env"]
    return out


def _config(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    config: dict[str, Any] = {}
    rules = src / "rules"
    if rules.is_dir():
        always = [
            ctx.source_path(ctx.agents_dir / "rules" / path.name)  # v1.1 (a)
            for path, meta, _ in _markdown_items(rules)
            if meta.get("always") is True
        ]
        if always:
            config["instructions"] = always
    mcp = src / "mcp.json"
    if mcp.is_file():
        servers = mcp_servers(mcp, ctx)
        if servers:
            config["mcp"] = {"servers": {n: _server(s) for n, s in servers.items()}}
    if not config:
        return {}
    text = json.dumps({"$schema": SCHEMA, **config}, indent=2) + "\n"
    return {PurePosixPath("opencode.json"): text}
