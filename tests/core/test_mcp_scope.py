"""MCP launch paths by scope (contract v1.2, cps_harness.mcp).

A global render or merge (``~/.claude.json``, ``~/.codex/config.toml`` ...) is
read from any folder, so ``--project``/``--directory`` paths must be absolute
under the source checkout. Project output is committed, so it keeps them
relative and never holds an absolute path.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cps_harness import cli, mcp
from cps_harness.adapters import default_adapters_dir
from cps_harness.context import RenderContext

REPO = Path(__file__).resolve().parents[2]
REAL = ["--adapters", str(default_adapters_dir())]
#: Every adapter with a global MCP entry (a merge or a render), plus goose's plugin.
GLOBAL_MCP = ["claude", "codex", "gemini", "qwen", "opencode", "vibe", "grok", "goose"]
SERVERS = {
    "mcpServers": {
        "slack": {
            "command": "uv",
            "args": ["run", "--quiet", "--project", "clients/slack", "harness-slack-mcp"],
        },
        "msg": {"command": "uv", "args": ["run", "--directory=tools/messaging", "msg-mcp"]},
    }
}


def ctx(root: Path, scope: str) -> RenderContext:
    return RenderContext(repo_root=root, agents_dir=root / ".agents", runtime="t", scope=scope)  # type: ignore[arg-type]


# ----------------------------------------------------------------- the helper


def test_global_scope_makes_project_and_directory_paths_absolute(tmp_path: Path):
    args = ["run", "--project", "clients/slack", "--directory=tools/x", "--project", "./a/../b"]
    assert mcp.globalize_args(args, tmp_path) == [
        "run",
        "--project",
        f"{tmp_path}/clients/slack",
        f"--directory={tmp_path}/tools/x",
        "--project",
        f"{tmp_path}/b",
    ]


def test_absolute_home_and_variable_paths_and_other_args_are_kept(tmp_path: Path):
    args = ["--project", "/opt/srv", "--directory", "~/srv", "--project=${ROOT}/x", "clients/a"]
    assert mcp.globalize_args(args, tmp_path) == args


def test_project_scope_returns_the_servers_as_written(tmp_path: Path):
    src = tmp_path / "mcp.json"
    src.write_text(json.dumps(SERVERS))
    assert mcp.servers(src, ctx(tmp_path, "project")) == SERVERS["mcpServers"]
    assert mcp.document(src, ctx(tmp_path, "project")) == src.read_text()
    scoped = mcp.servers(src, ctx(tmp_path, "global"))
    assert scoped["slack"]["args"][3] == f"{tmp_path}/clients/slack"
    assert scoped["msg"]["args"][1] == f"--directory={tmp_path}/tools/messaging"


# ------------------------------------------------------------- through cps


@pytest.fixture
def mcp_repo(repo: Path) -> Path:
    (repo / ".agents" / "mcp.json").write_text(json.dumps(SERVERS, indent=2) + "\n")
    return repo


def _texts(root: Path) -> dict[Path, str]:
    out = {}
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            try:
                out[path] = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
    return out


def test_global_install_writes_absolute_launch_paths(mcp_repo: Path, home: Path):
    (home / ".claude.json").write_text('{"numStartups": 3}\n')  # user-owned: merged into
    assert cli.main(["install", "--only", ",".join(GLOBAL_MCP), "--from", str(mcp_repo), *REAL]) == 0
    absolute = f"{mcp_repo}/clients/slack"
    texts = {p: t for p, t in _texts(home).items() if "clients/slack" in t}
    holders = {p.relative_to(home).as_posix() for p in texts}
    for expected in (
        ".claude.json",
        ".codex/config.toml",
        ".gemini/settings.json",
        ".qwen/settings.json",
        ".config/opencode/opencode.json",
        ".vibe/config.toml",
        ".grok/config.toml",
        ".agents/plugins/cps/.mcp.json",
    ):
        assert expected in holders, (expected, sorted(holders))
    for path, text in texts.items():
        relative = text.replace(absolute, "")
        assert "clients/slack" not in relative, f"{path} keeps a relative --project"
        assert f"{mcp_repo}/tools/messaging" in text, path
    claude = json.loads((home / ".claude.json").read_text())
    assert claude["numStartups"] == 3  # the user's keys are kept
    assert claude["mcpServers"]["slack"]["args"][3] == absolute


def test_project_sync_keeps_launch_paths_relative(mcp_repo: Path):
    assert cli.main(["sync", str(mcp_repo), "--all", *REAL]) == 0
    manifest = json.loads((mcp_repo / ".agents" / ".cps-manifest.json").read_text())
    targets = [mcp_repo / e["target"] for e in manifest["entries"]]
    holders = []
    for target in targets:
        for path, text in (_texts(target) if target.is_dir() else _texts_of(target)).items():
            assert str(mcp_repo) not in text, f"{path} holds an absolute path"
            if '"clients/slack"' in text or "'clients/slack'" in text:
                holders.append(path)
    assert any(p.name == "config.toml" and p.parent.name == ".codex" for p in holders), holders
    assert any(p.name == "settings.json" and p.parent.name == ".gemini" for p in holders), holders


def _texts_of(path: Path) -> dict[Path, str]:
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        return {path: path.read_text(encoding="utf-8")}
    except UnicodeDecodeError:
        return {}


def test_committed_outputs_hold_no_absolute_path():
    """Every file this repo's manifest records is committed (contract v1.1 j)."""
    manifest = json.loads((REPO / ".agents" / ".cps-manifest.json").read_text())
    checked = 0
    for entry in manifest["entries"]:
        for path, text in _texts_of(REPO / entry["target"]).items():
            checked += 1
            assert str(REPO) not in text, path
            assert str(Path.home()) not in text, path
    assert checked > 20  # the scan read the real rendered files
