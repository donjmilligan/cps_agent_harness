"""Offline fixtures for cps eval. No test here calls a real model."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from evalkit import FIXED_NOW, FakeClaude, build_repo


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return build_repo(tmp_path)


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated temp dir, HOME and state dir, and a frozen clock."""
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    import cps_harness.commands.eval as eval_cmd

    monkeypatch.setattr(eval_cmd, "_now", lambda: FIXED_NOW)
    return tmp_path


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sandbox: Path) -> FakeClaude:
    return FakeClaude(tmp_path, monkeypatch)
