"""Amp renderer (docs/adapter-contract.md section 3).

Amp reads ``AGENTS.md`` and ``.agents/skills`` natively, so the only rendered
file is the workspace settings file:

- ``.agents/mcp.json``: ``.amp/settings.json`` with ``amp.mcpServers``. Amp's
  server shape (``command``/``args``/``env`` or ``url``/``headers``) matches the
  contract's, less the ``type`` key.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

KEYS = ("command", "args", "env", "url", "headers")


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Amp adapter."""
    if src.name == "mcp.json":
        return _settings(src, ctx)
    raise ValueError(f"amp renderer has no mapping for {src.name!r}")


def _settings(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    servers = mcp_servers(src, ctx)
    if not servers:
        return {}
    shaped: dict[str, dict[str, Any]] = {
        name: {k: server[k] for k in KEYS if k in server} for name, server in servers.items()
    }
    text = json.dumps({"amp.mcpServers": shaped}, indent=2) + "\n"
    return {PurePosixPath("settings.json"): text}
