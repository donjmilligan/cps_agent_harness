"""Kiro renderer (adapters/kiro.toml).

One module serves every `render` entry of the kiro adapter; `render` picks the
format from the source name:

- `.agents/rules`            -> `<name>.md` steering with `inclusion` frontmatter
- `.agents/commands`         -> `<name>.md` steering with `inclusion: manual`
  (manual steering files appear as slash commands)
- `.agents/agents`           -> `<name>.md` custom agents (frontmatter config, body prompt)
- `.agents/hooks/hooks.json` -> `cps-hooks.json` (`version: "v1"` hook file)

Docs: https://kiro.dev/docs/steering.md, https://kiro.dev/docs/custom-agents.md,
https://kiro.dev/docs/custom-agents/configuration-reference.md,
https://kiro.dev/docs/hooks.md, https://kiro.dev/docs/hooks/types.md
(all checked 2026-11-27).
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from cps_harness import frontmatter

if TYPE_CHECKING:
    from cps_harness.context import RenderContext

# Contract event -> Kiro trigger. Kiro uses the same PascalCase names; only
# Notification has no equivalent. SessionEnd and SubagentStop fire in CLI V3 only.
EVENTS: dict[str, str] = {
    "PreToolUse": "PreToolUse",
    "PostToolUse": "PostToolUse",
    "UserPromptSubmit": "UserPromptSubmit",
    "SessionStart": "SessionStart",
    "SessionEnd": "SessionEnd",
    "Stop": "Stop",
    "SubagentStop": "SubagentStop",
    "PreCompact": "PreCompact",
}

# Claude Code tool name -> Kiro tool category tag (used by agent `tools` and by
# PreToolUse/PostToolUse matchers).
TAGS: dict[str, str] = {
    "Read": "read",
    "Grep": "read",
    "Glob": "read",
    "Edit": "write",
    "MultiEdit": "write",
    "Write": "write",
    "NotebookEdit": "write",
    "Bash": "shell",
    "WebFetch": "web",
    "WebSearch": "web",
    "Task": "subagent",
    "Agent": "subagent",
}

_ALTERNATION = re.compile(r"^[A-Za-z_]+(\|[A-Za-z_]+)*$")


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    if src.name == "rules":
        return {PurePosixPath(p.name): _rule(p, ctx) for p in _md_files(src)}
    if src.name == "commands":
        return {PurePosixPath(p.name): _command(p, ctx) for p in _md_files(src)}
    if src.name == "agents":
        return {PurePosixPath(p.name): _agent(p, ctx) for p in _md_files(src)}
    if src.name == "hooks.json":
        return {PurePosixPath("cps-hooks.json"): _hooks(src, ctx)}
    raise ValueError(f"kiro renderer has no format for {src}")


def _md_files(src: Path) -> list[Path]:
    return sorted(p for p in src.glob("*.md") if p.is_file())


def _with_header(meta: dict[str, Any], body: str, path: Path, ctx: RenderContext) -> str:
    header = ctx.header(path.relative_to(ctx.agents_dir.parent).as_posix()) + "\n"
    return frontmatter.join(meta, header + body)


def _rule(path: Path, ctx: RenderContext) -> str:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    globs = [str(g) for g in meta.get("globs") or []]
    if meta.get("always") is True:
        out: dict[str, Any] = {"inclusion": "always"}
    elif globs:
        out = {"inclusion": "fileMatch", "fileMatchPattern": globs}
    else:
        out = {
            "inclusion": "auto",
            "name": path.stem,
            "description": str(meta.get("description", "")),
        }
    return _with_header(out, body, path, ctx)


def _command(path: Path, ctx: RenderContext) -> str:
    _meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    return _with_header({"inclusion": "manual"}, body, path, ctx)


def _agent(path: Path, ctx: RenderContext) -> str:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    out: dict[str, Any] = {
        "name": meta.get("name", path.stem),
        "description": meta.get("description", ""),
    }
    # `model` takes a Kiro model ID only; contract tiers are dropped (default model).
    tools = meta.get("tools")
    if tools is None:
        out["tools"] = ["*"]
        out["includeMcpJson"] = True
    else:
        names = [str(t) for t in tools]
        selected = dict.fromkeys(TAGS[t] for t in names if t in TAGS)
        for name in names:
            if name.startswith("mcp__"):
                server, _, tool = name.removeprefix("mcp__").partition("__")
                selected[f"@{server}/{tool}" if tool else f"@{server}"] = None
        out["tools"] = list(selected)
        if any(n.startswith("mcp__") for n in names):
            out["includeMcpJson"] = True
    return _with_header(out, body, path, ctx)


def _hook_command(command: str, ctx: RenderContext) -> str:
    """Command actions run in the project root."""
    # Contract v1.1 (a): repo-relative in a project, absolute in a global render.
    path = ctx.source_path(ctx.agents_dir / "hooks" / command)
    return shlex.quote(path) if ctx.scope == "global" else path


def _matchers(matcher: str | None) -> list[str | None]:
    """A Kiro matcher without regex metacharacters is a tag selector, so an
    alternation like `Edit|Bash` becomes one hook per distinct tag."""
    if matcher in (None, "", "*"):
        return [None]
    if _ALTERNATION.match(matcher):
        return list(dict.fromkeys(TAGS.get(t, t) for t in matcher.split("|")))
    return [matcher]  # regex against Kiro tool IDs: passed through unchanged


def _hooks(src: Path, ctx: RenderContext) -> str:
    data = json.loads(src.read_text(encoding="utf-8"))
    hooks: list[dict[str, Any]] = []
    for hook in data.get("hooks", []):
        trigger = EVENTS.get(hook["event"])
        if trigger is None:
            continue
        for matcher in _matchers(hook.get("matcher")):
            name = f"cps {trigger} {hook['command']}"
            entry: dict[str, Any] = {"name": name if matcher is None else f"{name} [{matcher}]"}
            entry["trigger"] = trigger
            if matcher is not None:
                entry["matcher"] = matcher
            entry["action"] = {"type": "command", "command": _hook_command(hook["command"], ctx)}
            if "timeout" in hook:
                entry["timeout"] = hook["timeout"]
            hooks.append(entry)
    return json.dumps({"version": "v1", "hooks": hooks}, indent=2) + "\n"
