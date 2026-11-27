"""adapters/gemini.toml and renderers/gemini.py against the shared fixture."""

from __future__ import annotations

import json
import tomllib

from _helpers_cli import check_golden, contract_errors, load, render_all

NAME = "gemini"


def test_toml_matches_contract():
    assert contract_errors(NAME, load(NAME)) == []


def test_render_matches_golden():
    check_golden(NAME)


def test_command_args_placeholder_is_gemini_syntax():
    out = render_all(NAME, load(NAME))
    command = tomllib.loads(out["project/.gemini/commands/qa-check.toml"])
    assert command["description"] == "Verify the current change before it is reported done."
    assert "{{args}}" in command["prompt"]
    assert "$ARGUMENTS" not in command["prompt"]


def test_agent_tools_translated_and_model_dropped():
    text = render_all(NAME, load(NAME))["project/.gemini/agents/reviewer.md"]
    assert "tools:\n- read_file\n- grep_search\n- run_shell_command\n" in text
    assert "model:" not in text


def test_settings_hooks_and_mcp():
    settings = json.loads(render_all(NAME, load(NAME))["project/.gemini/settings.json"])
    assert "type" not in settings["mcpServers"]["coord"]
    before = settings["hooks"]["BeforeTool"][0]
    assert before["matcher"] == "run_shell_command"
    assert before["hooks"][0]["timeout"] == 10000
    assert set(settings["hooks"]) == {"BeforeTool", "SessionStart"}


def test_instructions_link_to_gemini_md():
    links = [e for e in load(NAME)["project"] if e["kind"] == "link-file"]
    assert links == [
        {
            "kind": "link-file",
            "source": ".agents/AGENTS.md",
            "target": "GEMINI.md",
            "when": "exists",
        }
    ]


def test_contract_check_is_not_vacuous():
    broken = load(NAME)
    broken["name"] = "other"
    broken["project"][0]["kind"] = "symlink"
    broken["project"][1].pop("renderer")
    errors = contract_errors(NAME, broken)
    assert len(errors) == 3, errors
