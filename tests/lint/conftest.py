"""Fixture trees for the lint: each test writes a small synthetic ``.agents/`` in tmp_path."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest


@pytest.fixture
def tree(tmp_path: Path) -> Callable[[dict[str, str]], Path]:
    """Write ``{path under .agents/: text}`` and return the ``.agents`` folder."""

    def make(files: dict[str, str]) -> Path:
        root = tmp_path / "repo" / ".agents"
        root.mkdir(parents=True, exist_ok=True)
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return root

    return make
