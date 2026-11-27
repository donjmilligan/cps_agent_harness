"""Qwen Code renderer (docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/qwen.toml and
dispatches on the source name:

- ``.agents/agents``: ``.qwen/agents/*.md``. Claude tool names become Qwen tool
  names. Tier ``fast`` stays ``fast`` (Qwen accepts it); other tiers inherit.
- ``.agents/commands``: ``.qwen/commands/*.md`` (Qwen's current format; TOML is
  deprecated). ``$ARGUMENTS`` becomes ``{{args}}``.
- ``.agents/rules``: ``.qwen/rules/*.md``. ``globs`` becomes ``paths``.
- ``.agents`` (the folder itself): ``.qwen/settings.json`` with ``mcpServers``
  and ``hooks``. Qwen uses Claude's event names and seconds for timeouts. It also
  carries ``permissions`` from ``permissions.json``, which only the project merge
  entry takes (docs/permissions.md).
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness import permissions as perms
from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

# docs/users/features/sub-agents.md and hooks.md (qwen-code main).
TOOLS: dict[str, str] = {
    "Bash": "run_shell_command",
    "Read": "read_file",
    "Write": "write_file",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Glob": "glob",
    "Grep": "grep_search",
    "WebFetch": "web_fetch",
}

# Qwen's hook events are a superset of the contract's, under the same names.
EVENTS = frozenset(
    {
        "PreToolUse",
        "PostToolUse",
        "UserPromptSubmit",
        "SessionStart",
        "SessionEnd",
        "Stop",
        "SubagentStop",
        "Notification",
        "PreCompact",
    }
)
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Qwen adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "commands":
        return _commands(src, ctx)
    if src.name == "rules":
        return _rules(src, ctx)
    if src.name == ".agents":
        return _settings(src, ctx)
    raise ValueError(f"qwen renderer has no mapping for {src.name!r}")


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
        if meta.get("model") == "fast":
            new["model"] = "fast"
        out[PurePosixPath(path.name)] = _md(new, body, path, ctx)
    return out


def _commands(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new = {"description": meta["description"]}
        prompt = body.replace("$ARGUMENTS", "{{args}}")
        out[PurePosixPath(path.name)] = _md(new, prompt, path, ctx)
    return out


def _rules(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """A rule with ``paths`` loads when a matching file is touched; without, always."""
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new: dict[str, Any] = {"description": meta["description"]}
        if meta.get("globs") and not meta.get("always"):
            new["paths"] = list(meta["globs"])
        out[PurePosixPath(path.name)] = _md(new, body, path, ctx)
    return out


def _matcher(matcher: str) -> str:
    """Translate a plain ``A|B`` list of Claude tool names. Anything else passes through."""
    parts = matcher.split("|")
    if all(p in TOOLS for p in parts):
        return "|".join(dict.fromkeys(TOOLS[p] for p in parts))
    return matcher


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


def _server(server: dict[str, Any]) -> dict[str, Any]:
    """Qwen infers the transport from command, url (SSE) or httpUrl; there is no "type"."""
    out = {k: v for k, v in server.items() if k != "type"}
    if server.get("type") in {"http", "streamable-http"} and "url" in out:
        out["httpUrl"] = out.pop("url")
    return out


def _settings(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    settings: dict[str, Any] = {}
    mcp = src / "mcp.json"
    if mcp.is_file():
        servers = mcp_servers(mcp, ctx)
        settings["mcpServers"] = {name: _server(server) for name, server in servers.items()}
    hooks_json = src / "hooks" / "hooks.json"
    if hooks_json.is_file():
        hooks = _hooks(hooks_json, ctx)
        if hooks:
            settings["hooks"] = hooks
    rules = perms.find(src)
    if rules.is_file():
        block = permission_block(perms.load(rules))
        if block:
            settings["permissions"] = block
    if not settings:
        return {}
    return {PurePosixPath("settings.json"): json.dumps(settings, indent=2) + "\n"}


# --------------------------------------------------------------------------- permissions
# docs/users/configuration/settings.md "permissions" (qwen-code main, checked
# 2026-11-27): permissions.allow / ask / deny lists of "Tool" or "Tool(specifier)",
# deny > ask > allow, merged across user, project and system scopes. Bash, Read,
# Edit and Write are accepted aliases; MCP tools are mcp__<server>__<tool>, a whole
# server mcp__<server>; WebFetch(<host>) also covers the host's subdomains.


def _qwen_rule(rule: perms.Rule) -> tuple[str | None, str]:
    if rule.is_mcp:
        if rule.mcp_tool == "*":
            return f"mcp__{rule.server}", ""
        return f"mcp__{rule.tool}", ""
    if rule.negated:
        return None, "Qwen documents no '!' carve-out; the broader rule stays (stricter)"
    if rule.tool == perms.WEBFETCH:
        assert rule.match is not None
        host = rule.match.removeprefix("domain:").removeprefix("*.")
        if rule.level == "allow":
            return None, "WebFetch(<host>) also covers subdomains, which would widen an allow"
        return f"WebFetch({host})", ""
    return rule.claude(), ""


def permission_translation(policy: perms.Policy) -> perms.Translation:
    out = perms.Translation()
    for rule in policy.rules:
        native, why = _qwen_rule(rule)
        if native is None:
            out.drop(rule, why)
        else:
            out.add(rule.level, rule, native)
    return perms.check_translation(policy, out, "qwen")


def permission_block(policy: perms.Policy) -> dict[str, list[str]]:
    translation = permission_translation(policy)
    block: dict[str, list[str]] = {}
    for level in perms.LEVELS:
        natives = list(dict.fromkeys(m.native for m in translation.at(level)))
        if natives:
            block[level] = natives
    return block
