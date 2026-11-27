"""YAML frontmatter helpers shared by renderers (docs/adapter-contract.md section 3)."""

from __future__ import annotations

from typing import Any

import yaml

_FENCE = "---"


def split(text: str) -> tuple[dict[str, Any], str]:
    """Return (frontmatter, body). Text without frontmatter returns ({}, text)."""
    if not text.startswith(_FENCE + "\n"):
        return {}, text
    end = text.find("\n" + _FENCE, len(_FENCE))
    if end == -1:
        return {}, text
    raw = text[len(_FENCE) + 1 : end]
    rest = text[end + len(_FENCE) + 1 :]
    rest = rest.removeprefix("\n")
    data = yaml.safe_load(raw) or {}
    if not isinstance(data, dict):
        raise TypeError("frontmatter is not a mapping")
    return data, rest


def join(meta: dict[str, Any], body: str) -> str:
    """Inverse of split. Empty meta returns the body unchanged."""
    if not meta:
        return body
    dumped = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).rstrip("\n")
    return f"{_FENCE}\n{dumped}\n{_FENCE}\n{body}"
