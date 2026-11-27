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


@pytest.fixture
def fake_codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sandbox: Path):
    """A fake ``codex`` on PATH, a synthetic provider key, and decoy secrets in
    the caller's environment that must never reach a run. Machine-wide Codex
    sites point at a temp folder that does not exist."""
    from codexkit import FakeCodex

    from cps_harness.eval import isolation

    monkeypatch.setattr(isolation, "SYSTEM_SITES", (tmp_path / "etc-codex",))
    monkeypatch.setenv("CODEX_API_KEY", "fake-" + "key-for-tests")
    monkeypatch.setenv("GITHUB_TOKEN", "gh" + "p_decoy")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xo" + "xb-decoy")
    monkeypatch.setenv("OPENAI_API_KEY", "s" + "k-decoy")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "decoy")
    monkeypatch.setenv("SOME_RANDOM_SETTING", "decoy")
    (tmp_path / "home").mkdir(exist_ok=True)
    return FakeCodex(tmp_path, monkeypatch)
