"""Cline renderer (adapters/cline.toml).

`.agents/rules` -> `<name>.md` rules. Cline's only conditional is `paths:` (a
list of globs); a rule without `paths` is always active. So:

- `always: true`           -> no frontmatter (always active)
- `globs: [...]`           -> `paths: [...]`
- neither (model decision) -> no frontmatter, with a lead line naming when the
  rule applies. Lossy: Cline has no on-request mode, so the rule is always loaded.

Docs: https://docs.cline.bot/customization/cline-rules.md (checked 2026-11-27).
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from cps_harness import frontmatter

if TYPE_CHECKING:
    from cps_harness.context import RenderContext


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    if src.name == "rules":
        files = sorted(p for p in src.glob("*.md") if p.is_file())
        return {PurePosixPath(p.name): _rule(p, ctx) for p in files}
    raise ValueError(f"cline renderer has no format for {src}")


def _rule(path: Path, ctx: RenderContext) -> str:
    meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    header = ctx.header(path.relative_to(ctx.agents_dir.parent).as_posix()) + "\n"
    globs = [str(g) for g in meta.get("globs") or []]
    if meta.get("always") is True:
        return header + body
    if globs:
        return frontmatter.join({"paths": globs}, header + body)
    lead = f"Apply this rule only when it is relevant: {meta.get('description', '')}\n\n"
    return header + lead + body
