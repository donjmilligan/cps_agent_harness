"""Windsurf (Devin Desktop since 2026-06-02) renderer (adapters/windsurf.toml).

One module serves every `render` entry of the windsurf adapter; `render` picks
the format from the source name:

- `.agents/rules`            -> `<name>.md` rules with `trigger` frontmatter
- `.agents/hooks/hooks.json` -> `hooks.v1.json` (Claude-style nested schema, bare file)

Docs: https://docs.devin.ai/desktop/cascade/memories,
https://docs.devin.ai/cli/extensibility/rules.md,
https://docs.devin.ai/cli/extensibility/hooks/overview.md,
https://docs.devin.ai/cli/extensibility/hooks/lifecycle-hooks.md (all checked 2026-11-27).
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

# Contract event -> Devin hook event. SubagentStop, PreCompact (Devin only has
# PostCompaction) and Notification have no equivalent and are dropped.
EVENTS: dict[str, str] = {
    "PreToolUse": "PreToolUse",
    "PostToolUse": "PostToolUse",
    "UserPromptSubmit": "UserPromptSubmit",
    "SessionStart": "SessionStart",
    "SessionEnd": "SessionEnd",
    "Stop": "Stop",
}

# Claude Code tool name -> Devin tool name (matched by regex against tool_name).
TOOL_NAMES: dict[str, str] = {
    "Bash": "exec",
    "Read": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "write",
    "NotebookEdit": "notebook_edit",
    "Grep": "grep",
    "Glob": "glob",
    "WebFetch": "webfetch",
    "Task": "run_subagent",
    "Agent": "run_subagent",
}

_ALTERNATION = re.compile(r"^[A-Za-z_]+(\|[A-Za-z_]+)*$")


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    if src.name == "rules":
        return {PurePosixPath(p.name): _rule(p, ctx) for p in _md_files(src)}
    if src.name == "hooks.json":
        return {PurePosixPath("hooks.v1.json"): _hooks(src, ctx)}
    raise ValueError(f"windsurf renderer has no format for {src}")


def _md_files(src: Path) -> list[Path]:
    return sorted(p for p in src.glob("*.md") if p.is_file())


def _source_rel(path: Path, ctx: RenderContext) -> str:
    return path.relative_to(ctx.agents_dir.parent).as_posix()


def _rule(path: Path, ctx: RenderContext) -> str:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    globs = [str(g) for g in meta.get("globs") or []]
    out: dict[str, Any] = {"description": str(meta.get("description", ""))}
    if meta.get("always") is True:
        out["trigger"] = "always_on"
    elif globs:
        out["trigger"] = "glob"
        out["globs"] = ", ".join(globs)
    else:
        out["trigger"] = "model_decision"
    header = ctx.header(_source_rel(path, ctx)) + "\n"
    return frontmatter.join(out, header + body)


def _hook_command(command: str, ctx: RenderContext) -> str:
    # Contract v1.1 (a): repo-relative in a project, absolute in a global render.
    path = ctx.source_path(ctx.agents_dir / "hooks" / command)
    return shlex.quote(path) if ctx.scope == "global" else path


def _matcher(matcher: str | None) -> str | None:
    if matcher in (None, "", "*"):
        return None
    if _ALTERNATION.match(matcher):
        mapped = dict.fromkeys(TOOL_NAMES.get(t, t) for t in matcher.split("|"))
        return "|".join(mapped)
    return matcher  # Devin also spells MCP tools mcp__<server>__<tool>


def _hooks(src: Path, ctx: RenderContext) -> str:
    data = json.loads(src.read_text(encoding="utf-8"))
    events: dict[str, list[dict[str, Any]]] = {}
    for hook in data.get("hooks", []):
        event = EVENTS.get(hook["event"])
        if event is None:
            continue
        action: dict[str, Any] = {"type": "command", "command": _hook_command(hook["command"], ctx)}
        if "timeout" in hook:
            action["timeout"] = hook["timeout"]
        group: dict[str, Any] = {}
        matcher = _matcher(hook.get("matcher"))
        if matcher is not None:
            group["matcher"] = matcher
        group["hooks"] = [action]
        events.setdefault(event, []).append(group)
    return json.dumps(events, indent=2) + "\n"
