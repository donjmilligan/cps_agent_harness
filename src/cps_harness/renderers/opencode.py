"""OpenCode renderer (docs/adapter-contract.md section 3). Targets the V2 config format.

One ``render`` serves every ``kind = "render"`` entry in adapters/opencode.toml and
dispatches on the source name:

- ``.agents/agents``: ``.opencode/agents/*.md`` with ``mode: subagent``. OpenCode
  takes the name from the path. ``tools`` (deprecated in V2) and ``model`` (V2
  wants ``provider/model``, never a tier) are dropped.
- ``.agents/commands``: ``.opencode/commands/*.md``. OpenCode already expands
  ``$ARGUMENTS``; only unknown frontmatter is dropped.
- ``.agents`` (the folder itself): ``.opencode/opencode.json`` with V2
  ``mcp.servers`` from ``mcp.json``, ``instructions`` listing every
  ``always: true`` rule, and V2 ``permissions`` from ``permissions.json``
  (docs/permissions.md).
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness import permissions as perms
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
    rules = perms.find(src)
    if rules.is_file():
        entries = permission_entries(perms.load(rules))
        if entries:
            config["permissions"] = entries
    if not config:
        return {}
    text = json.dumps({"$schema": SCHEMA, **config}, indent=2) + "\n"
    return {PurePosixPath("opencode.json"): text}


# --------------------------------------------------------------------------- permissions
# https://opencode.ai/docs/permissions/ (V2, checked 2026-11-27): an ordered
# `permissions` array of {action, resource, effect}; effect allow / ask / deny;
# the LAST matching rule wins and no match means ask. `*` matches any run of
# characters including "/", `?` one character; a resource is the whole command
# (action "shell") or the whole normalized path ("read", "edit"). An MCP tool's
# action is <server>_<tool> with unsupported characters turned into "_".
_UNSAFE = re.compile(r"[^A-Za-z0-9_*-]")


def _paths(rule: perms.Rule) -> tuple[list[str] | None, str]:
    if rule.negated:
        return None, "OpenCode has no '!' carve-out; the broader rule stays (stricter)"
    glob = rule.match or "**"
    any_depth = glob.startswith("**/") or "/" not in glob
    rest = glob.removeprefix("**/")
    widens = "?" in rest or "*" in rest.replace("**", "")
    if widens and rule.level == "allow":
        return None, "OpenCode's * also crosses '/', which would widen an allow"
    path = rest.replace("**", "*")
    if any_depth or rule.level != "allow":
        return [path, f"*/{path}"], ""
    return [path], ""


def _natives(rule: perms.Rule) -> tuple[list[tuple[str, str]] | None, str]:
    if rule.is_mcp:
        action = _UNSAFE.sub("_", f"{rule.server}_{rule.mcp_tool}")
        return [(action, "*")], ""
    if rule.tool == perms.BASH:
        shape = perms.bash_shape(rule.match)
        if shape.kind == "any":
            return [("shell", "*")], ""
        assert rule.match is not None
        if shape.kind == "prefix":
            bare = " ".join(shape.words)  # Claude's `X *` also matches the bare X
            return [("shell", bare), ("shell", f"{bare} *")], ""
        return [("shell", rule.match)], ""
    if rule.tool == perms.WEBFETCH:
        return None, "the webfetch resource format is not documented"
    paths, why = _paths(rule)
    if paths is None:
        return None, why
    action = "read" if rule.tool == "Read" else "edit"
    return [(action, p) for p in paths], ""


def permission_translation(policy: perms.Policy) -> perms.Translation:
    out = perms.Translation()
    for rule in policy.rules:
        natives, why = _natives(rule)
        if natives is None:
            out.drop(rule, why)
            continue
        for action, resource in natives:
            out.add(rule.level, rule, f"{action}\t{resource}")
    return perms.check_translation(policy, out, "opencode")


def permission_entries(policy: perms.Policy) -> list[dict[str, str]]:
    """allow first, then ask, then deny: the last match wins, so deny beats both."""
    translation = permission_translation(policy)
    entries: list[dict[str, str]] = []
    for level in perms.LEVELS:
        for native in dict.fromkeys(m.native for m in translation.at(level)):
            action, resource = native.split("\t")
            entries.append({"action": action, "resource": resource, "effect": level})
    return entries
