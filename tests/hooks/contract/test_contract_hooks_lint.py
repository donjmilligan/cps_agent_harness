"""Lint for ``.agents/hooks/hooks.json`` against the adapter contract.

``lint_entry`` is one function run over every real entry (each must come back
clean) and over known-bad entries (each must be caught), so the lint is seen
rejecting what it claims to reject. The allowed events are read from the
frozen contract text (section 1), not copied, so a contract revision flows
through without editing this file.

The Claude Code event list below was checked on 2026-11-27 against
https://code.claude.com/docs/en/hooks (34 events). It is used to flag contract
events Claude Code no longer has, and to record the contract gap for
PermissionRequest: Claude Code has it, the contract (v1.1) does not, so no
hooks.json entry may register it and no PermissionRequest coverage exists.
"""

from __future__ import annotations

import os
import re
from typing import Any

import pytest
from contractkit import ENTRIES, contract_events
from hookkit import HOOKS

CLAUDE_CODE_EVENTS = frozenset(
    {
        "SessionStart",
        "Setup",
        "UserPromptSubmit",
        "UserPromptExpansion",
        "PreSkillShellCommand",
        "PreToolUse",
        "PermissionRequest",
        "PermissionDenied",
        "PostToolUse",
        "PostToolUseFailure",
        "PostToolBatch",
        "Notification",
        "MessageDisplay",
        "SubagentStart",
        "SubagentStop",
        "TaskCreated",
        "TaskCompleted",
        "Stop",
        "StopFailure",
        "TeammateIdle",
        "InstructionsLoaded",
        "ConfigChange",
        "CwdChanged",
        "DirectoryAdded",
        "FileChanged",
        "WorktreeCreate",
        "WorktreeRemove",
        "PreCompact",
        "PostCompact",
        "PreModelSwitch",
        "PostModelSwitch",
        "Elicitation",
        "ElicitationResult",
        "SessionEnd",
    }
)
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}
#: Tool names a matcher could legitimately target, across the runtimes we render for.
KNOWN_TOOLS = (
    "Bash",
    "Read",
    "Write",
    "Edit",
    "shell",
    "developer__shell",
    "mcp__slack__post_message",
    "mcp__claude_ai_Slack__slack_send_message",
    "mcp__claude_ai_ClickUp__clickup_update_task",
)
#: Pass-through keys (contract v1.1 (g)) and their allowed values.
EXTRA_KEYS = {"onFailure": {"continue", "block"}}
MAX_TIMEOUT_S = 60


def lint_entry(entry: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    event = entry.get("event")
    if event not in contract_events():
        problems.append(f"event {event!r} is not allowed by the contract")
    elif event not in CLAUDE_CODE_EVENTS:
        problems.append(f"event {event!r} is not a current Claude Code event")
    matcher = entry.get("matcher")
    if matcher is not None:
        if event not in TOOL_EVENTS:
            problems.append(f"{event} takes no tool matcher")
        try:
            pattern = re.compile(matcher)
        except (re.error, TypeError) as exc:
            problems.append(f"matcher {matcher!r} does not compile: {exc}")
        else:
            if re.search(r"\(\?[=!<]|\\\d", matcher):
                problems.append(f"matcher {matcher!r} needs lookaround/backrefs (not Rust regex)")
            if not any(pattern.search(tool) for tool in KNOWN_TOOLS):
                problems.append(f"matcher {matcher!r} matches no known tool name")
    command = entry.get("command")
    if not isinstance(command, str) or not command:
        problems.append("command is missing")
    else:
        script = (HOOKS / command).resolve()
        if script.parent != HOOKS.resolve():
            problems.append(f"command {command!r} is not a file in .agents/hooks")
        elif not script.is_file():
            problems.append(f"command {command!r} does not exist")
        elif not os.access(script, os.X_OK):
            problems.append(f"command {command!r} is not executable")
        elif not script.read_text().startswith("#!/usr/bin/env python3\n"):
            problems.append(f"command {command!r} has no python3 shebang")
    timeout = entry.get("timeout")
    if timeout is None:
        problems.append("timeout is not set")
    elif not isinstance(timeout, int) or isinstance(timeout, bool) or not 0 < timeout <= 60:
        problems.append(f"timeout {timeout!r} is not an int in 1..{MAX_TIMEOUT_S} seconds")
    for key in set(entry) - {"event", "matcher", "command", "timeout"}:
        if key not in EXTRA_KEYS:
            problems.append(f"unknown key {key!r}")
        elif entry[key] not in EXTRA_KEYS[key]:
            problems.append(f"{key}={entry[key]!r} is not one of {sorted(EXTRA_KEYS[key])}")
    return problems


def test_the_contract_lists_events() -> None:
    """Positive control for every event check below: the parse found the list."""
    events = contract_events()
    assert {"PreToolUse", "PostToolUse", "SessionStart", "Stop"} <= events
    assert len(events) == 9


def test_every_contract_event_still_exists_in_claude_code() -> None:
    assert contract_events() <= CLAUDE_CODE_EVENTS


def test_hooks_json_has_entries() -> None:
    assert len(ENTRIES) >= 8


@pytest.mark.parametrize(
    "entry", ENTRIES, ids=lambda e: f"{e['event']}:{e['command']}:{e.get('matcher', '*')}"
)
def test_hooks_json_entry_is_clean(entry: dict[str, Any]) -> None:
    assert lint_entry(entry) == []


GOOD = {"event": "PreToolUse", "matcher": "^Bash$", "command": "git_guard.py", "timeout": 10}


@pytest.mark.parametrize(
    ("entry", "needle"),
    [
        ({**GOOD, "event": "PermissionRequest"}, "not allowed by the contract"),
        ({**GOOD, "event": "BeforeTool"}, "not allowed by the contract"),
        ({**GOOD, "matcher": "^(Bash"}, "does not compile"),
        # everything-claude-code hooks/hooks.json:6 writes JS expressions as matchers
        ({**GOOD, "matcher": 'tool == "Bash" && tool_input.command'}, "matches no known tool"),
        ({**GOOD, "matcher": "(?<!x)Bash"}, "lookaround"),
        ({**GOOD, "event": "Stop"}, "takes no tool matcher"),
        ({**GOOD, "command": "missing.py"}, "does not exist"),
        ({**GOOD, "command": "../AGENTS.md"}, "not a file in"),
        ({**GOOD, "command": "README.md"}, "not executable"),
        ({**GOOD, "command": "hooklib.py"}, "not executable"),
        ({k: v for k, v in GOOD.items() if k != "timeout"}, "timeout is not set"),
        ({**GOOD, "timeout": 0}, "timeout 0"),
        ({**GOOD, "timeout": "10"}, "timeout '10'"),
        ({**GOOD, "timeout": 600}, "timeout 600"),
        ({**GOOD, "onFailure": "deny"}, "onFailure='deny'"),
        ({**GOOD, "async": True}, "unknown key"),
    ],
)
def test_lint_catches_bad_entries(entry: dict[str, Any], needle: str) -> None:
    problems = lint_entry(entry)
    assert any(needle in p for p in problems), problems


def test_permission_request_is_a_contract_gap() -> None:
    """Claude Code has PermissionRequest; contract v1.1 does not, so nothing covers it.

    When the contract adds it (FINDINGS #3 also asks for PostToolUseFailure,
    SubagentStart and Setup), this test fails: replace it with fixtures and
    output checks for the new events.
    """
    assert "PermissionRequest" in CLAUDE_CODE_EVENTS
    missing = {"PermissionRequest", "PostToolUseFailure", "SubagentStart", "Setup"}
    assert missing & contract_events() == set()
    assert {e["event"] for e in ENTRIES} & missing == set()  # absence-ok: pinned gap
