"""Suppressions: ``.cps-lint.toml`` at the repo root, beside ``.agents/``.

```toml
[[suppress]]
check  = "description-cue"                    # a check id (required)
path   = ".agents/agents/spec-reviewer.md"    # repo-relative path or fnmatch glob (required)
reason = "Routed by its stage, not a cue"     # why (required, non-empty)
```

The file lives outside ``.agents/`` on purpose: a file under ``.agents/`` would
change the folder hash that ``source = ".agents"`` renders use for staleness
(contract v1.1 d), and ``.agents/config/`` is project-owned, which cps never
reads (contract v1.1 i). A suppression that matches nothing is reported, so
the list cannot rot quietly.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path

from cps_harness.lint.findings import ERROR, WARN, Finding

FILE_NAME = ".cps-lint.toml"


@dataclass(frozen=True)
class Suppression:
    check: str
    path: str
    reason: str

    def matches(self, finding: Finding) -> bool:
        return finding.category == self.check and fnmatchcase(finding.path, self.path)


def load(path: Path, known_checks: frozenset[str]) -> tuple[list[Suppression], list[Finding]]:
    """The suppressions in ``path`` and the problems found reading it."""
    if not path.is_file():
        return [], []
    where = path.name
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        return [], [Finding("suppressions", where, f"does not parse: {exc}", ERROR)]
    entries = data.get("suppress", [])
    if not isinstance(entries, list):
        return [], [Finding("suppressions", where, "`suppress` must be [[suppress]] tables", ERROR)]
    out: list[Suppression] = []
    problems: list[Finding] = []
    for index, entry in enumerate(entries):
        label = f"suppress[{index}]"
        if not isinstance(entry, dict):
            problems.append(Finding("suppressions", where, f"{label} is not a table", ERROR))
            continue
        check, glob, reason = entry.get("check"), entry.get("path"), entry.get("reason")
        missing = [
            key
            for key, value in (("check", check), ("path", glob), ("reason", reason))
            if not isinstance(value, str) or not value.strip()
        ]
        if missing:
            problems.append(
                Finding("suppressions", where, f"{label} needs {', '.join(missing)}", ERROR)
            )
            continue
        assert isinstance(check, str) and isinstance(glob, str) and isinstance(reason, str)
        if check not in known_checks:
            problems.append(
                Finding("suppressions", where, f"{label}: unknown check {check!r}", ERROR)
            )
            continue
        out.append(Suppression(check, glob, reason.strip()))
    return out, problems


def apply(findings: list[Finding], suppressions: list[Suppression]) -> list[Finding]:
    """Mark matched findings suppressed; report suppressions that matched nothing."""
    used: set[int] = set()
    out: list[Finding] = []
    for finding in findings:
        hit = next((i for i, s in enumerate(suppressions) if s.matches(finding)), None)
        if hit is None:
            out.append(finding)
        else:
            used.add(hit)
            out.append(replace(finding, suppressed=suppressions[hit].reason))
    for i, s in enumerate(suppressions):
        if i not in used:
            out.append(
                Finding(
                    "suppression-unused",
                    FILE_NAME,
                    f"suppression of {s.check!r} for {s.path!r} matches nothing; remove it",
                    WARN,
                )
            )
    return out
