"""Reading ``.agents/mcp.json`` for renderers (docs/adapter-contract.md section 3, v1.2).

Every renderer that writes MCP servers, and the engine for a merge entry
without a renderer, gets the servers from :func:`servers`. It is the one place
that knows how scope changes a server's launch arguments:

* **project** scope: the servers as written. Project output is committed, so
  ``--project clients/slack`` stays repo-relative and works in every clone.
* **global** scope: ``--project <path>`` and ``--directory <path>`` (also the
  ``--flag=<path>`` form) with a relative path become absolute under the source
  checkout (``ctx.repo_root``). A global file such as ``~/.claude.json`` or
  ``~/.codex/config.toml`` is read from any folder, where a relative path would
  name nothing.

An absolute path, or one starting with ``~`` or ``$`` (the runtime expands it),
is left alone. Nothing else in a server changes.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from cps_harness.context import RenderContext

#: Launch flags whose value is a folder, relative to where the server starts.
PATH_FLAGS = ("--project", "--directory")


def _absolute(value: str, root: Path) -> str:
    if not value or os.path.isabs(value) or value.startswith(("~", "$")):
        return value
    return Path(os.path.normpath(root / value)).as_posix()


def globalize_args(args: list[Any], root: Path) -> list[Any]:
    """``args`` with each relative ``--project``/``--directory`` path made absolute."""
    out: list[Any] = []
    expect_path = False
    for arg in args:
        if expect_path and isinstance(arg, str):
            out.append(_absolute(arg, root))
            expect_path = False
            continue
        expect_path = False
        if isinstance(arg, str):
            flag, eq, value = arg.partition("=")
            if flag in PATH_FLAGS:
                if eq:
                    out.append(f"{flag}={_absolute(value, root)}")
                    continue
                expect_path = True
        out.append(arg)
    return out


def scoped(servers: dict[str, Any], ctx: RenderContext) -> dict[str, Any]:
    """``servers`` as the scope needs them: unchanged for a project, with absolute
    launch paths under ``ctx.repo_root`` for a global render or merge."""
    if ctx.scope != "global":
        return servers
    out: dict[str, Any] = {}
    for name, server in servers.items():
        if isinstance(server, dict) and isinstance(server.get("args"), list):
            server = copy.deepcopy(server)
            server["args"] = globalize_args(server["args"], ctx.repo_root)
        out[name] = server
    return out


def servers(path: Path, ctx: RenderContext) -> dict[str, Any]:
    """The ``mcpServers`` of an ``mcp.json`` file, scoped for ``ctx``."""
    data = json.loads(path.read_text(encoding="utf-8"))
    found = data.get("mcpServers", {}) if isinstance(data, dict) else {}
    return scoped(found if isinstance(found, dict) else {}, ctx)


def document(path: Path, ctx: RenderContext) -> str:
    """The whole ``mcp.json`` text with its servers scoped for ``ctx``.

    For a merge entry without a renderer (Claude's ``~/.claude.json``): every
    other key is kept. Project scope returns the file's own text."""
    text = path.read_text(encoding="utf-8")
    if ctx.scope != "global":
        return text
    data = json.loads(text)
    if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict):
        data["mcpServers"] = scoped(data["mcpServers"], ctx)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
