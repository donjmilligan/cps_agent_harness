"""Read the named items of a ``.agents/`` tree: agents, skills, commands, rules, checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from cps_harness import frontmatter
from cps_harness.lint.findings import show

#: kind -> folder under .agents/ (docs/adapter-contract.md section 1).
KINDS = {
    "agent": "agents",
    "skill": "skills",
    "command": "commands",
    "rule": "rules",
    "check": "checks",
}


@dataclass(frozen=True)
class Item:
    kind: str
    #: The file stem, or the folder name for a skill.
    name: str
    #: Repo-relative display path of the file that holds the frontmatter.
    path: str
    file: Path
    #: ``None`` when the file is missing, has no frontmatter, or it does not parse.
    meta: dict[str, Any] | None
    #: Why ``meta`` is ``None``.
    problem: str | None = None
    body: str = field(default="", repr=False)


def _read(kind: str, name: str, file: Path, agents_dir: Path) -> Item:
    path = show(agents_dir, file)
    if not file.is_file():
        return Item(kind, name, path, file, None, f"{file.name} is missing")
    text = file.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---\n"):
        return Item(kind, name, path, file, None, "no YAML frontmatter (--- block at the top)")
    try:
        meta, body = frontmatter.split(text)
    except (yaml.YAMLError, TypeError) as exc:
        first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return Item(kind, name, path, file, None, f"frontmatter does not parse: {first}")
    return Item(kind, name, path, file, meta, None, body)


def load_items(agents_dir: Path) -> list[Item]:
    """Every named item, sorted by kind order then name. Hidden names are skipped."""
    out: list[Item] = []
    for kind, folder in KINDS.items():
        base = agents_dir / folder
        if not base.is_dir():
            continue
        if kind == "skill":
            for skill in sorted(p for p in base.iterdir() if p.is_dir()):
                if not skill.name.startswith((".", "_")):
                    out.append(_read(kind, skill.name, skill / "SKILL.md", agents_dir))
        else:
            for file in sorted(base.glob("*.md")):
                if not file.name.startswith("."):
                    out.append(_read(kind, file.stem, file, agents_dir))
    return out
