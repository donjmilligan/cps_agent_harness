"""adapters/opencode.toml and renderers/opencode.py against the shared fixture."""

from __future__ import annotations

import json

from _helpers_cli import check_golden, contract_errors, load, render_all

from cps_harness import frontmatter

NAME = "opencode"


def test_toml_matches_contract():
    assert contract_errors(NAME, load(NAME)) == []


def test_render_matches_golden():
    check_golden(NAME)


def test_config_uses_v2_mcp_shape_and_lists_always_rules():
    config = json.loads(render_all(NAME, load(NAME))["project/.opencode/opencode.json"])
    assert config["mcp"]["servers"]["coord"] == {
        "type": "local",
        "command": ["uv", "run", "harness-coord-mcp"],
    }
    assert config["instructions"] == ["<REPO>/.agents/rules/secrets.md"]


def test_agent_is_subagent_without_tier_or_tools():
    meta, _ = frontmatter.split(
        render_all(NAME, load(NAME))["project/.opencode/agents/reviewer.md"]
    )
    assert meta == {
        "description": "Reviews a diff for correctness bugs. Use after any non-trivial change.",
        "mode": "subagent",
    }


def test_command_keeps_arguments_placeholder():
    _, body = frontmatter.split(
        render_all(NAME, load(NAME))["project/.opencode/commands/qa-check.md"]
    )
    assert "$ARGUMENTS" in body
