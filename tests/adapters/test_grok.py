"""adapters/grok.toml and renderers/grok.py against the shared fixture."""

from __future__ import annotations

import json
import tomllib

from _helpers_cli import ADAPTERS, GOLDEN, check_golden, contract_errors, load, render_all

from cps_harness import frontmatter

NAME = "grok"


def test_toml_matches_contract():
    assert contract_errors(NAME, load(NAME)) == []


def test_render_matches_golden():
    check_golden(NAME)


def test_header_names_the_official_tool_not_the_community_cli():
    text = (ADAPTERS / "grok.toml").read_text(encoding="utf-8")
    assert "OFFICIAL" in text
    assert "superagent-ai/grok-cli" in text


def test_hooks_keep_claude_shape_and_matcher():
    hooks = json.loads(render_all(NAME, load(NAME))["project/.grok/hooks/cps.json"])["hooks"]
    assert hooks["PreToolUse"] == [
        {
            "matcher": "Bash",
            "hooks": [
                {"type": "command", "command": ".agents/hooks/guard.py", "timeout": 10}
            ],
        }
    ]


def test_mcp_config_toml():
    config = tomllib.loads(render_all(NAME, load(NAME))["project/.grok/config.toml"])
    # the project config.toml also carries [permission] (tests/permissions/); the
    # whole parsed document is pinned against the reviewed golden, not a key subset
    golden = GOLDEN / NAME / "project" / ".grok" / "config.toml"
    assert config == tomllib.loads(golden.read_text(encoding="utf-8"))
    assert set(config) == {"mcp_servers", "permission"}
    assert config["mcp_servers"] == {
        "coord": {"command": "uv", "args": ["run", "harness-coord-mcp"]}
    }
    assert config["permission"]["deny"][0] == "Bash(rm -rf *)"


def test_glob_rule_names_its_globs_in_the_body():
    _, body = frontmatter.split(render_all(NAME, load(NAME))["project/.grok/rules/testing.md"])
    assert "`src/**/*.py`, `tests/**/*.py`" in body
