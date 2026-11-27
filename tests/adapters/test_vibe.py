"""adapters/vibe.toml and renderers/vibe.py against the shared fixture."""

from __future__ import annotations

import tomllib

from _helpers_cli import check_golden, contract_errors, load, render_all

NAME = "vibe"


def test_toml_matches_contract():
    assert contract_errors(NAME, load(NAME)) == []


def test_render_matches_golden():
    check_golden(NAME)


def test_agent_is_a_subagent_toml_with_inline_instructions():
    agent = tomllib.loads(render_all(NAME, load(NAME))["project/.vibe/agents/reviewer.toml"])
    assert agent["agent_type"] == "subagent"
    assert agent["enabled_tools"] == ["read_file", "bash"]
    assert agent["instructions"].startswith("You review diffs.")
    assert "active_model" not in agent


def test_mcp_config_is_stdio_array_of_tables():
    config = tomllib.loads(render_all(NAME, load(NAME))["project/.vibe/config.toml"])
    assert config["mcp_servers"] == [
        {
            "name": "coord",
            "transport": "stdio",
            "command": "uv",
            "args": ["run", "harness-coord-mcp"],
        }
    ]


def test_pre_tool_hook_is_strict_and_matches_bash():
    hooks = tomllib.loads(render_all(NAME, load(NAME))["project/.vibe/hooks.toml"])["hooks"]
    assert [h["type"] for h in hooks] == ["pre_tool", "session_start"]
    assert hooks[0]["match"] == "re:bash"
    assert hooks[0]["strict"] is True
    assert "strict" not in hooks[1]
