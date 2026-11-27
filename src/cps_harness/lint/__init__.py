"""Model-free lint over a ``.agents/`` tree (docs/lint.md).

``run(agents_dir)`` returns :class:`Finding` objects (category, path, message,
severity). Content checks are in ``content.py`` (docs/FINDINGS.md Top 10 #2),
supply-chain checks in ``supply.py`` (#10). Every check only reads files.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from cps_harness import permissions
from cps_harness.lint import content, supply, suppress
from cps_harness.lint.findings import ERROR, SEVERITIES, WARN, Finding, show
from cps_harness.lint.tree import Item, load_items

__all__ = ["CHECKS", "ERROR", "SEVERITIES", "WARN", "Finding", "failed", "run", "text_lines"]

#: Every check id a finding (and so a suppression) can carry.
CHECKS = frozenset(
    {
        "frontmatter",
        "description-missing",
        "description-length",
        "description-cue",
        "description-collision",
        "skill-link",
        "model-pin",
        "codex-size",
        "mcp-unpinned",
        "mcp-json",
        "hook-broad-scope",
        "hooks-json",
        "permissions-json",
        "vendored-skill",
    }
)


def _checks(items: list[Item]) -> list[Callable[[Path], list[Finding]]]:
    return [
        lambda d: content.check_frontmatter(items, d),
        lambda d: content.check_descriptions(items),
        lambda d: content.check_collisions(items),
        content.check_skill_links,
        content.check_model_pins,
        content.check_codex_size,
        supply.check_mcp_launchers,
        supply.check_broad_hooks,
        supply.check_vendored_skills,
        check_permissions,
    ]


def check_permissions(agents_dir: Path) -> list[Finding]:
    """``permissions-json``: ``.agents/permissions.json`` breaks docs/permissions.md."""
    path = permissions.find(agents_dir)
    if not path.is_file():
        return []
    where = show(agents_dir, path)
    try:
        permissions.load(path)
    except permissions.PermissionsError as exc:
        return [Finding("permissions-json", where, problem, ERROR) for problem in exc.problems]
    return []


def run(agents_dir: Path, suppressions_file: Path | None = None) -> list[Finding]:
    """Every finding for ``agents_dir``, sorted, with suppressions applied.

    ``suppressions_file`` defaults to ``.cps-lint.toml`` beside ``agents_dir``.
    """
    items = load_items(agents_dir)
    found: list[Finding] = []
    for check in _checks(items):
        found.extend(check(agents_dir))
    if suppressions_file is None:
        suppressions_file = agents_dir.parent / suppress.FILE_NAME
    rules, problems = suppress.load(suppressions_file, CHECKS)
    found = suppress.apply(found, rules) + problems
    return sorted(found, key=lambda f: (f.path, f.category, f.message))


def failed(findings: list[Finding]) -> bool:
    """True when any unsuppressed error remains; warnings never fail."""
    return any(f.fails for f in findings)


def text_lines(findings: list[Finding]) -> list[str]:
    """Human output for ``cps doctor``: one line per finding, then a summary."""
    lines = []
    for f in findings:
        level = "suppressed" if f.suppressed is not None else f.severity
        why = f" (suppressed: {f.suppressed})" if f.suppressed is not None else ""
        lines.append(f"lint      {level:8} {f.path}: {f.category}: {f.message}{why}")
    errors = sum(f.fails for f in findings)
    warns = sum(f.severity == WARN and f.suppressed is None for f in findings)
    hidden = sum(f.suppressed is not None for f in findings)
    parts = [
        f"{n} {word}"
        for n, word in ((errors, "error"), (warns, "warn"), (hidden, "suppressed"))
        if n
    ]
    if not findings:
        lines.append("lint: clean")
    elif not errors:
        lines.append(f"lint: clean apart from warnings ({', '.join(parts)})")
    else:
        lines.append(f"lint: {', '.join(parts)}")
    return lines
