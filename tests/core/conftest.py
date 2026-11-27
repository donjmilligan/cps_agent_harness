"""Sandboxed fixtures for the core engine.

Every test gets a temporary HOME, its own adapters folder and a copy of
tests/fixtures/agents_tree as the repo. The adapters and the ``upper`` renderer
are test-only: nothing here reads adapters/*.toml or the real renderers.
"""

from __future__ import annotations

import os
import shutil
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import pytest

from cps_harness import cli
from cps_harness.context import RenderContext
from cps_harness.frontmatter import split

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "agents_tree"

ALPHA = """
name = "alpha"
display = "Alpha"
detect = [".alpha"]
docs = [{ url = "https://example.invalid/alpha", checked = "2026-11-27" }]

[[project]]
kind = "link-file"
source = ".agents/AGENTS.md"
target = "AGENTS.md"

[[project]]
kind = "link-file"
source = ".agents/AGENTS.md"
target = "ALPHA.md"

[[project]]
kind = "link-dir"
source = ".agents/skills"
target = ".alpha/skills"

[[project]]
kind = "render"
source = ".agents/agents"
target = ".alpha/agents"
renderer = "upper"

[[project]]
kind = "copy"
source = ".agents/hooks"
target = ".alpha/hooks"

[[project]]
kind = "link-dir"
source = ".agents/commands"
target = ".alpha/commands"
mode = "dir-per-item"

[[project]]
kind = "copy"
source = ".agents/recipes"
target = ".alpha/recipes"
mode = "dir-per-item"

[[project]]
kind = "link-file"
source = ".agents/optional.md"
target = ".alpha/optional.md"
when = "exists"

[[global]]
kind = "link-dir"
source = ".agents/skills"
target = ".alpha/skills"

[[global]]
kind = "copy"
source = ".agents/agents"
target = ".alpha/agents"
mode = "dir-per-item"
"""

# Shares the root AGENTS.md entry with alpha; no detect rules, so it always applies.
BETA = """
name = "beta"
display = "Beta"

[[project]]
kind = "link-file"
source = ".agents/AGENTS.md"
target = "AGENTS.md"

[[project]]
kind = "copy"
source = ".agents/rules"
target = ".beta/rules"
"""


def upper_render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Test renderer: one ``<stem>.txt`` per ``.md``, body upper-cased, header first."""
    out = {}
    for path in sorted(src.glob("*.md")):
        _meta, body = split(path.read_text())
        rel = path.relative_to(ctx.repo_root).as_posix()
        out[PurePosixPath(f"{path.stem}.txt")] = f"{ctx.header(rel, '# {}')}\n{body.upper()}"
    return out


@pytest.fixture(autouse=True)
def upper_renderer(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    module = types.ModuleType("cps_harness.renderers.upper")
    module.render = upper_render  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "cps_harness.renderers.upper", module)
    return module


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    return path


@pytest.fixture
def repo(tmp_path: Path, home: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    shutil.copytree(FIXTURE / ".agents", path / ".agents", symlinks=True)
    return path


@pytest.fixture
def adapters_dir(tmp_path: Path) -> Path:
    path = tmp_path / "adapters"
    path.mkdir()
    (path / "alpha.toml").write_text(ALPHA)
    (path / "beta.toml").write_text(BETA)
    return path


@dataclass
class Result:
    code: int
    out: str
    err: str


@pytest.fixture
def cps(adapters_dir: Path, capsys: pytest.CaptureFixture[str]) -> Callable[..., Result]:
    """Run the CLI in-process with the test adapters."""

    def run(*args: str | Path) -> Result:
        argv = [str(a) for a in args]
        code = cli.main([*argv, "--adapters", str(adapters_dir)])
        captured = capsys.readouterr()
        return Result(code, captured.out, captured.err)

    return run


def snapshot(*roots: Path) -> dict[str, tuple]:
    """Every path under the roots with its type and content (links by their text)."""
    state: dict[str, tuple] = {}
    for root in roots:
        if not root.exists():
            continue
        for path in sorted([root, *root.rglob("*")]):
            if path.is_symlink():
                state[str(path)] = ("link", os.readlink(path))
            elif path.is_dir():
                state[str(path)] = ("dir",)
            else:
                st = path.stat()
                state[str(path)] = ("file", path.read_bytes(), st.st_mode, st.st_mtime_ns)
    return state
