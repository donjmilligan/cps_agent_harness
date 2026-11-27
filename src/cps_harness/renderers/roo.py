"""Roo Code renderer (adapters/roo.toml).

One module serves every `render` entry of the roo adapter:

- `.agents/rules`  -> `<name>.md` plain rules. Roo has no frontmatter and no
  conditional activation: every rule file is always loaded. Glob and
  on-request rules get a lead line that scopes them in prose (lossy).
- `.agents/agents` -> `.roomodes` (YAML `customModes`), one custom mode per agent.

Docs: https://roocodeinc.github.io/Roo-Code/features/custom-instructions,
https://roocodeinc.github.io/Roo-Code/features/custom-modes (checked 2026-11-27).
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

import yaml

from cps_harness import frontmatter

if TYPE_CHECKING:
    from cps_harness.context import RenderContext

# Claude Code tool name -> Roo mode tool group.
GROUPS: dict[str, str] = {
    "Read": "read",
    "Grep": "read",
    "Glob": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "edit",
    "NotebookEdit": "edit",
    "Bash": "command",
}
_ALL_GROUPS = ["read", "edit", "command", "mcp"]


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    if src.name == "rules":
        return {PurePosixPath(p.name): _rule(p, ctx) for p in _md_files(src)}
    if src.name == "agents":
        if not _md_files(src):
            return {}
        return {PurePosixPath(".roomodes"): _modes(src, ctx)}
    raise ValueError(f"roo renderer has no format for {src}")


def _md_files(src: Path) -> list[Path]:
    return sorted(p for p in src.glob("*.md") if p.is_file())


def _source_rel(path: Path, ctx: RenderContext) -> str:
    return path.relative_to(ctx.agents_dir.parent).as_posix()


def _rule(path: Path, ctx: RenderContext) -> str:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    header = ctx.header(_source_rel(path, ctx)) + "\n"
    globs = [str(g) for g in meta.get("globs") or []]
    if meta.get("always") is True:
        return header + body
    if globs:
        lead = f"Apply this rule only to files matching: {', '.join(globs)}\n\n"
    else:
        lead = f"Apply this rule only when it is relevant: {meta.get('description', '')}\n\n"
    return header + lead + body


def _groups(tools: list[Any] | None) -> list[str]:
    if tools is None:
        return list(_ALL_GROUPS)
    names = [str(t) for t in tools]
    wanted = {GROUPS[t] for t in names if t in GROUPS}
    if any(t.startswith("mcp__") for t in names):
        wanted.add("mcp")
    return [g for g in _ALL_GROUPS if g in wanted]


def _mode(path: Path) -> dict[str, Any]:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    slug = str(meta.get("name", path.stem))
    description = str(meta.get("description", ""))
    return {
        "slug": slug,
        "name": slug.replace("-", " ").title(),
        "description": description,
        "roleDefinition": body.strip(),
        "whenToUse": description,
        "groups": _groups(meta.get("tools")),
    }


def _modes(src: Path, ctx: RenderContext) -> str:
    modes = [_mode(p) for p in _md_files(src)]
    header = ctx.header(_source_rel(src, ctx), "# {}") + "\n"
    dumped = yaml.safe_dump({"customModes": modes}, sort_keys=False, allow_unicode=True)
    return header + dumped
