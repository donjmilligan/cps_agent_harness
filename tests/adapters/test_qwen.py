"""adapters/qwen.toml and renderers/qwen.py against the shared fixture."""

from __future__ import annotations

import json

from _helpers_cli import check_golden, contract_errors, load, render_all

from cps_harness import frontmatter

NAME = "qwen"


def test_toml_matches_contract():
    assert contract_errors(NAME, load(NAME)) == []


def test_render_matches_golden():
    check_golden(NAME)


def test_command_is_markdown_with_args_placeholder():
    meta, body = frontmatter.split(
        render_all(NAME, load(NAME))["project/.qwen/commands/qa-check.md"]
    )
    assert meta == {"description": "Verify the current change before it is reported done."}
    assert "{{args}}" in body
    assert "$ARGUMENTS" not in body


def test_rules_globs_become_paths_and_always_rules_have_none():
    out = render_all(NAME, load(NAME))
    testing, _ = frontmatter.split(out["project/.qwen/rules/testing.md"])
    secrets, _ = frontmatter.split(out["project/.qwen/rules/secrets.md"])
    assert testing["paths"] == ["src/**/*.py", "tests/**/*.py"]
    assert "paths" not in secrets


def test_deep_tier_inherits():
    meta, _ = frontmatter.split(render_all(NAME, load(NAME))["project/.qwen/agents/reviewer.md"])
    assert "model" not in meta
    assert meta["tools"] == ["read_file", "grep_search", "run_shell_command"]


def test_settings_hooks_keep_claude_events_and_seconds():
    settings = json.loads(render_all(NAME, load(NAME))["project/.qwen/settings.json"])
    pre = settings["hooks"]["PreToolUse"][0]
    assert pre["matcher"] == "run_shell_command"
    assert pre["hooks"][0]["timeout"] == 10
    assert pre["hooks"][0]["command"] == "<REPO>/.agents/hooks/guard.py"
