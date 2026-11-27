"""Fixtures for the hook tests. Helpers live in ``hookkit`` (a unique module name,
so ``from hookkit import ...`` never resolves to another directory's conftest)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hookkit import HOOK_ENV_VARS, Repo, bash_event, git, mcp_event, run_hook


@pytest.fixture(autouse=True)
def isolated_env(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's global git config and Slack env out of every test."""
    gitconfig = tmp_path_factory.mktemp("home") / ".gitconfig"
    gitconfig.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{key}_NAME", "t")
        monkeypatch.setenv(f"GIT_{key}_EMAIL", "t@example.com")
    for key in HOOK_ENV_VARS:
        monkeypatch.delenv(key, raising=False)
    # Standing-approval grants live under XDG_STATE_HOME: never the developer's own.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


@pytest.fixture(name="run_hook")
def _run_hook() -> Callable[..., Any]:
    return run_hook


@pytest.fixture
def make_bash_event() -> Callable[..., dict[str, Any]]:
    return bash_event


@pytest.fixture
def make_mcp_event() -> Callable[..., dict[str, Any]]:
    return mcp_event


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """A clone on `feature/x` whose bare origin has `main` as its default."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    git(work, "remote", "add", "origin", str(origin))
    (work / "README.md").write_text("hi\n")
    git(work, "add", "README.md")
    git(work, "commit", "-q", "-m", "init")
    git(work, "push", "-q", "origin", "main")
    git(work, "remote", "set-head", "origin", "main")
    git(work, "checkout", "-q", "-b", "feature/x")
    return Repo(path=work, origin=origin)
