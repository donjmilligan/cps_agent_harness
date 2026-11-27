"""The .agents/permissions.json schema (docs/permissions.md) and its validator."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from _perm_support import FIXTURE, REPO

from cps_harness import lint
from cps_harness import permissions as perms

RULE = {"tool": "Bash", "match": "rm -rf *", "reason": "No deletes."}


def problems(doc) -> list[str]:
    return perms.validate(doc)


def test_the_fixture_and_the_repo_files_are_valid():
    for root in (FIXTURE, REPO):
        policy = perms.load(root / ".agents" / perms.FILE_NAME)
        assert policy.level("deny"), root


@pytest.mark.parametrize(
    ("doc", "fragment"),
    [
        ([RULE], "the top level must be an object"),
        ({"deny": [RULE], "block": []}, "unknown top-level key(s) block"),
        ({"deny": RULE}, "'deny' must be a list of rules"),
        ({"deny": ["Bash(rm -rf *)"]}, "deny[0]: must be an object"),
        ({"deny": [{**RULE, "level": "deny"}]}, "unknown key(s) level"),
        ({"deny": [{"match": "x", "reason": "r"}]}, "'tool' must be a non-empty string"),
        ({"deny": [{"tool": "Bash", "match": "rm *"}]}, "'reason' must be a non-empty string"),
        ({"deny": [{**RULE, "reason": "two\nlines"}]}, "'reason' must be one line"),
        ({"deny": [{**RULE, "reason": "x" * 301}]}, "at most 300 chars"),
        ({"deny": [{**RULE, "match": ""}]}, "'match' must be a non-empty string"),
        ({"deny": [{**RULE, "match": " rm *"}]}, "no outer spaces"),
        ({"ask": [{"tool": "mcp__slack__reply", "reason": "r"}]}, "write MCP tools as"),
        ({"ask": [{"tool": "Shell", "reason": "r"}]}, "tool 'Shell' is neither"),
        ({"ask": [{"tool": "slack", "reason": "r"}]}, "tool 'slack' is neither"),
        ({"ask": [{"tool": "a__b__c", "reason": "r"}]}, "exactly one '__'"),
        ({"ask": [{"tool": "slack__reply", "match": "C0TEST", "reason": "r"}]}, "takes no 'match'"),
        ({"deny": [{**RULE, "match": "git push:*"}]}, "not ':*'"),
        ({"deny": [{**RULE, "match": "echo $(rm x)"}]}, "parentheses in a Bash match"),
        ({"deny": [{"tool": "WebFetch", "match": "example.com", "reason": "r"}]}, "domain:<host>"),
        ({"deny": [{"tool": "Read", "match": "/etc/passwd", "reason": "r"}]}, "relative to the"),
        ({"deny": [{"tool": "Read", "match": "~/.ssh/**", "reason": "r"}]}, "relative to the"),
        ({"deny": [{"tool": "Read", "match": "../x", "reason": "r"}]}, "climb with '..'"),
        ({"allow": [{"tool": "Read", "match": "!x", "reason": "r"}]}, "only valid in ask and deny"),
        ({"deny": [{"tool": "Read", "match": "!x", "reason": "r"}]}, "must follow a Read rule"),
        ({"deny": [RULE], "ask": [RULE]}, "is already ask[0]"),
    ],
)
def test_invalid_documents_are_refused_with_a_reason(doc, fragment):
    found = problems(doc)
    assert any(fragment in p for p in found), found
    with pytest.raises(perms.PermissionsError):
        perms.parse(doc)


@pytest.mark.parametrize(
    "rule",
    [
        {"tool": "Bash", "reason": "every command"},
        {"tool": "Bash", "match": "git push * --force*", "reason": "glob"},
        {"tool": "Read", "match": "**/.env", "reason": "any depth"},
        {"tool": "Edit", "match": "src/**/*.lock", "reason": "rooted"},
        {"tool": "WebFetch", "match": "domain:*.example.com", "reason": "subdomains"},
        {"tool": "claude_ai_Slack__slack_send_message", "reason": "underscored server"},
        {"tool": "coord__*", "reason": "whole server"},
    ],
)
def test_valid_rule_shapes_are_accepted(rule):
    assert problems({"deny": [rule]}) == []


def test_a_carve_out_after_its_rule_is_accepted():
    doc = {
        "deny": [
            {"tool": "Read", "match": "**/.env.*", "reason": "r"},
            {"tool": "Read", "match": "!.env.example", "reason": "r"},
        ]
    }
    assert problems(doc) == []
    assert perms.parse(doc).rules[1].negated


def test_load_reports_a_file_that_does_not_parse(tmp_path: Path):
    path = tmp_path / perms.FILE_NAME
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(perms.PermissionsError, match="does not parse as JSON") as info:
        perms.load(path)
    assert len(info.value.problems) == 1


def test_every_problem_is_reported_not_just_the_first():
    doc = {
        "deny": [{"tool": "Shell", "reason": "r"}, {"tool": "Read", "match": "/x", "reason": "r"}]
    }
    with pytest.raises(perms.PermissionsError) as info:
        perms.parse(doc)
    assert len(info.value.problems) == 2


def test_lint_reports_each_problem_as_a_permissions_json_error(tmp_path: Path):
    agents = tmp_path / ".agents"
    agents.mkdir()
    (agents / "AGENTS.md").write_text("# Project\n", encoding="utf-8")
    (agents / perms.FILE_NAME).write_text(
        json.dumps({"deny": [{"tool": "Shell", "reason": "r"}, {"tool": "Read", "reason": ""}]}),
        encoding="utf-8",
    )
    found = [f for f in lint.run(agents) if f.category == "permissions-json"]
    assert [(f.path, f.severity) for f in found] == [(".agents/permissions.json", "error")] * 2
    assert lint.failed(found)


def test_lint_is_quiet_on_a_valid_file():
    found = [f for f in lint.run(FIXTURE / ".agents") if f.category == "permissions-json"]
    assert found == []  # absence-ok: test_lint_reports_each_problem... is the presence side


# --------------------------------------------------------------------------- repo content

REPO_POLICY = perms.load(REPO / ".agents" / perms.FILE_NAME)


def _claude(level: str) -> set[str]:
    return {r.claude() for r in REPO_POLICY.level(level)}


def test_repo_asks_before_every_hosted_connector_write():
    asked = _claude("ask")
    hosted = {
        t for t in asked if t.startswith(("mcp__claude_ai_Slack__", "mcp__claude_ai_ClickUp__"))
    }
    assert len(hosted) == 53  # wall3's 51 plus the two Slack list-comment writes
    for tool in (
        "mcp__claude_ai_Slack__slack_send_message",
        "mcp__claude_ai_ClickUp__clickup_update_task",
        "mcp__claude_ai_ClickUp__clickup_delete_task",
        "mcp__claude_ai_Slack__slack_add_reaction",
    ):
        assert tool in hosted


def test_repo_asks_before_its_own_servers_and_cli_writes():
    asked = _claude("ask")
    for tool in (
        "mcp__slack__post_message",
        "mcp__slack__reply",
        "mcp__clickup__create_task",
        "mcp__clickup__add_comment",
        "mcp__clickup__update_task",
        "mcp__clickup__set_status",
        "Bash(bin/slack send *)",
        "Bash(clickup status *)",
    ):
        assert tool in asked
    assert "mcp__slack__read_thread" not in asked  # reads stay at the runtime default


def test_repo_keeps_the_wall3_denies():
    denied = _claude("deny")
    for rule in (
        "Bash(rm -rf *)",
        "Bash(rm -fr *)",
        "Bash(git push --force*)",
        "Bash(git push -f *)",
        "Bash(git push * --force*)",
        "Bash(git commit * --no-verify*)",
        "Bash(git push * --no-verify*)",
        "Bash(git reset --hard *)",
        "Read(**/.env)",
        "Read(**/.env.*)",
        "Read(!.env.example)",
        "Bash(curl *slack.com/api*)",
        "Bash(curl *api.clickup.com*)",
        "Bash(wget *slack.com/api*)",
        "Bash(wget *api.clickup.com*)",
    ):
        assert rule in denied


def test_repo_file_holds_no_workspace_or_chat_ids():
    text = (REPO / ".agents" / perms.FILE_NAME).read_text(encoding="utf-8")
    assert "mcp__" not in text  # runtime prefixes are added by renderers
    assert re.findall(r"\b[CUTGD][A-Z0-9]{8,}\b|\b\d{6,}\b", text) == []
    assert "slack.com/api" in text  # positive control: the scan reads the real file
