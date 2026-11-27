"""Windsurf (Devin Desktop) adapter: TOML contract, golden renders, headers, activation."""

from __future__ import annotations

import json
from pathlib import PurePosixPath

import pytest
from _helpers_ide import (
    FIXTURE,
    context,
    contract_errors,
    global_render_errors,
    golden_mismatches,
    header_errors,
    hook_coverage_errors,
    load_adapter,
    meta_of,
    render_scope,
    write_source,
)

from cps_harness.renderers import windsurf

NAME = "windsurf"


def test_toml_meets_contract():
    assert contract_errors(NAME, load_adapter(NAME)) == []


def test_project_render_matches_golden():
    assert golden_mismatches(NAME, render_scope(NAME)) == []


def test_global_render_matches_project_render():
    assert global_render_errors(NAME) == []


def test_header_follows_frontmatter():
    assert header_errors(NAME, render_scope(NAME)) == []


def test_glob_rule_uses_glob_trigger():
    meta = meta_of(render_scope(NAME)[".devin/rules/testing.md"])
    assert meta == {
        "description": "Tests ship in the same commit as the code they cover.",
        "trigger": "glob",
        "globs": "src/**/*.py, tests/**/*.py",
    }


def test_always_rule_is_always_on():
    meta = meta_of(render_scope(NAME)[".devin/rules/secrets.md"])
    assert meta == {"description": "Never commit secrets.", "trigger": "always_on"}


def test_on_request_rule_is_model_decision(tmp_path):
    rules = write_source(
        tmp_path, "rules/style.md", "---\ndescription: House style.\n---\nBe terse.\n"
    )
    meta = meta_of(windsurf.render(rules, context(NAME, tmp_path))[PurePosixPath("style.md")])
    assert meta == {"description": "House style.", "trigger": "model_decision"}


def test_hooks_use_devin_schema_and_tool_names():
    hooks = json.loads(render_scope(NAME)[".devin/hooks.v1.json"])
    assert hooks == {
        "PreToolUse": [
            {
                "matcher": "exec",
                "hooks": [{"type": "command", "command": ".agents/hooks/guard.py", "timeout": 10}],
            }
        ],
        "SessionStart": [
            {
                "hooks": [
                    {"type": "command", "command": ".agents/hooks/session_start.py", "timeout": 10}
                ]
            }
        ],
    }


def test_alternation_matcher_maps_each_tool(tmp_path):
    hooks_dir = write_source(
        tmp_path,
        "hooks/hooks.json",
        '{"hooks": [{"event": "PostToolUse", "matcher": "Edit|MultiEdit|Write", "command": "x.py"}]}',
    )
    out = windsurf.render(hooks_dir / "hooks.json", context(NAME, tmp_path))
    assert (
        json.loads(out[PurePosixPath("hooks.v1.json")])["PostToolUse"][0]["matcher"] == "edit|write"
    )


def test_every_contract_event_is_mapped_or_unsupported():
    assert hook_coverage_errors(load_adapter(NAME), set(windsurf.EVENTS)) == []


def test_unknown_source_is_rejected():
    with pytest.raises(ValueError, match="no format"):
        windsurf.render(FIXTURE / ".agents/agents", context(NAME))
