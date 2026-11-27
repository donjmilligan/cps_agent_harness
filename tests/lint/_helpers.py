"""Shared builders for the lint tests. All content is synthetic."""

from __future__ import annotations

from pathlib import Path

from cps_harness import lint
from cps_harness.lint import Finding


def agent(name: str, description: str, extra: str = "") -> str:
    return f"---\nname: {name}\ndescription: {description}\n{extra}---\nBody.\n"


def skill(name: str, description: str, body: str = "Body.\n") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}"


def of(findings: list[Finding], category: str) -> list[Finding]:
    return [f for f in findings if f.category == category]


def run(agents_dir: Path) -> list[Finding]:
    return lint.run(agents_dir)
