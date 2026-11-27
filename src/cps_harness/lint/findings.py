"""The lint finding shape, shared by every check."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

ERROR = "error"
WARN = "warn"
SEVERITIES = (ERROR, WARN)


@dataclass(frozen=True)
class Finding:
    """One problem in a ``.agents/`` tree.

    ``category`` is the check id (``description-cue``, ``mcp-unpinned``, ...),
    ``path`` is repo-relative POSIX (``.agents/agents/qa.md``), ``severity`` is
    ``error`` or ``warn``. ``suppressed`` holds the reason when a suppression
    in ``.cps-lint.toml`` matched; a suppressed finding never fails.
    """

    category: str
    path: str
    message: str
    severity: str
    suppressed: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @property
    def fails(self) -> bool:
        return self.severity == ERROR and self.suppressed is None


def show(agents_dir: Path, path: Path) -> str:
    """``path`` relative to the folder holding ``agents_dir``: ``.agents/skills/x/SKILL.md``."""
    return PurePosixPath(path.relative_to(agents_dir.parent)).as_posix()
