"""Kiro adapter: TOML contract, golden renders, headers, inclusion mapping, agents, hooks."""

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

from cps_harness.renderers import kiro

NAME = "kiro"


def test_toml_meets_contract():
    assert contract_errors(NAME, load_adapter(NAME)) == []


def test_project_render_matches_golden():
    assert golden_mismatches(NAME, render_scope(NAME)) == []


def test_global_render_matches_project_render():
    assert global_render_errors(NAME) == []


def test_header_follows_frontmatter():
    assert header_errors(NAME, render_scope(NAME)) == []


def test_glob_rule_is_file_match():
    meta = meta_of(render_scope(NAME)[".kiro/steering/testing.md"])
    assert meta == {"inclusion": "fileMatch", "fileMatchPattern": ["src/**/*.py", "tests/**/*.py"]}


def test_always_rule_is_always_included():
    meta = meta_of(render_scope(NAME)[".kiro/steering/secrets.md"])
    assert meta == {"inclusion": "always"}


def test_on_request_rule_is_auto(tmp_path):
    rules = write_source(
        tmp_path, "rules/style.md", "---\ndescription: House style.\n---\nBe terse.\n"
    )
    meta = meta_of(kiro.render(rules, context(NAME, tmp_path))[PurePosixPath("style.md")])
    assert meta == {"inclusion": "auto", "name": "style", "description": "House style."}


def test_command_is_manual_steering():
    text = render_scope(NAME)[".kiro/steering/qa-check.md"]
    assert meta_of(text) == {"inclusion": "manual"}


def test_agent_tools_map_to_kiro_tags():
    meta = meta_of(render_scope(NAME)[".kiro/agents/reviewer.md"])
    assert meta == {
        "name": "reviewer",
        "description": "Reviews a diff for correctness bugs. Use after any non-trivial change.",
        "tools": ["read", "shell"],
    }


def test_agent_without_tools_gets_everything(tmp_path):
    agents = write_source(
        tmp_path, "agents/doer.md", "---\nname: doer\ndescription: Does.\nmodel: deep\n---\nDo.\n"
    )
    meta = meta_of(kiro.render(agents, context(NAME, tmp_path))[PurePosixPath("doer.md")])
    assert meta == {"name": "doer", "description": "Does.", "tools": ["*"], "includeMcpJson": True}


def test_hooks_file_shape():
    hooks = json.loads(render_scope(NAME)[".kiro/hooks/cps-hooks.json"])
    assert hooks == {
        "version": "v1",
        "hooks": [
            {
                "name": "cps PreToolUse guard.py [shell]",
                "trigger": "PreToolUse",
                "matcher": "shell",
                "action": {"type": "command", "command": ".agents/hooks/guard.py"},
                "timeout": 10,
            },
            {
                "name": "cps SessionStart session_start.py",
                "trigger": "SessionStart",
                "action": {"type": "command", "command": ".agents/hooks/session_start.py"},
                "timeout": 10,
            },
        ],
    }


def test_alternation_matcher_becomes_one_hook_per_tag(tmp_path):
    hooks_dir = write_source(
        tmp_path,
        "hooks/hooks.json",
        '{"hooks": [{"event": "PreToolUse", "matcher": "Edit|Write|Bash", "command": "x.py"}]}',
    )
    out = kiro.render(hooks_dir / "hooks.json", context(NAME, tmp_path))
    hooks = json.loads(out[PurePosixPath("cps-hooks.json")])["hooks"]
    assert [h["matcher"] for h in hooks] == ["write", "shell"]


def test_every_contract_event_is_mapped_or_unsupported():
    assert hook_coverage_errors(load_adapter(NAME), set(kiro.EVENTS)) == []


def test_unknown_source_is_rejected():
    with pytest.raises(ValueError, match="no format"):
        kiro.render(FIXTURE / ".agents/checks", context(NAME))
