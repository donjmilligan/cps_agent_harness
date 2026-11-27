""".agents/mcp.json: the harness's own MCP servers, in the contract's shape.

Ported from the goose harness plugin's ``.mcp.json.template`` tests. The
template's ``${HARNESS_ROOT}`` placeholder is gone: ``--project`` paths are
relative to the repo root, and adapters resolve them for runtimes that need
absolute paths.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
CONFIG: dict[str, Any] = json.loads((REPO / ".agents" / "mcp.json").read_text())
SERVERS: dict[str, dict[str, Any]] = CONFIG["mcpServers"]
EXPECTED = {
    "slack": ("clients/slack", "harness-slack-mcp"),
    "clickup": ("clients/clickup", "harness-clickup-mcp"),
    "coord": ("clients/coord", "harness-coord-mcp"),
}
SECRET_SHAPE = re.compile(r"xox[abeprs]-|xapp-|pk_\d+_|sk-ant-|ghp_|github_pat_|AKIA[0-9A-Z]{16}")


def test_registers_exactly_the_harness_servers() -> None:
    assert set(SERVERS) == set(EXPECTED)
    assert set(CONFIG) <= {"mcpServers", "x-env-passthrough"}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_server_runs_its_project_console_script_with_uv(name: str) -> None:
    project, script = EXPECTED[name]
    server = SERVERS[name]
    assert set(server) == {"command", "args"}, "no env block: values would be copied literally"
    assert server["command"] == "uv"
    assert server["args"] == ["run", "--quiet", "--project", project, script]
    pyproject = tomllib.loads((REPO / project / "pyproject.toml").read_text())
    assert script in pyproject["project"]["scripts"]


def test_paths_are_relative_to_the_repo_root() -> None:
    for server in SERVERS.values():
        for arg in server["args"]:
            assert not arg.startswith(("/", "~", "$")), arg
            assert "${" not in arg, arg


def test_no_secret_values_anywhere() -> None:
    text = (REPO / ".agents" / "mcp.json").read_text()
    assert not SECRET_SHAPE.search(text)


def test_passthrough_lists_every_variable_the_servers_read() -> None:
    passthrough = set(CONFIG["x-env-passthrough"])
    read = set()
    for project in ("clients/slack", "clients/clickup"):
        for source in (REPO / project / "src").rglob("*.py"):
            read |= set(re.findall(r'"((?:SLACK|CLICKUP|HARNESS)_[A-Z_]+)"', source.read_text()))
    # The CLI-only user token is not the MCP server's.
    assert read - {"SLACK_USER_TOKEN"} <= passthrough, read - passthrough
    assert all(re.fullmatch(r"[A-Z][A-Z0-9_]*", name) for name in passthrough)
