"""adapters/amp.toml and renderers/amp.py against the shared fixture."""

from __future__ import annotations

import json

from _helpers_cli import check_golden, contract_errors, load, render_all

NAME = "amp"


def test_toml_matches_contract():
    assert contract_errors(NAME, load(NAME)) == []


def test_render_matches_golden():
    check_golden(NAME)


def test_settings_hold_only_amp_mcp_servers():
    settings = json.loads(render_all(NAME, load(NAME))["project/.amp/settings.json"])
    assert settings == {
        "amp.mcpServers": {
            "coord": {"command": "uv", "args": ["run", "harness-coord-mcp"], "env": {}}
        }
    }


def test_no_entries_for_features_amp_reads_natively_or_dropped():
    targets = {e["target"] for e in load(NAME)["project"]}
    assert targets == {"AGENTS.md", ".amp"}
    assert {"commands", "agents"} <= set(load(NAME)["unsupported"])
