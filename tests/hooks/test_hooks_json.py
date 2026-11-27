""".agents/hooks/hooks.json against the adapter contract, and the wiring it promises.

Merged from wall3_agent's ``tests/hooks/test_settings.py`` (which tested the
``hooks`` block of ``.claude/settings.json``) and the goose harness plugin's
``tests/test_plugin_config.py`` (which tested ``hooks/hooks.json`` against
goose's loaders). The contract shape is
``{"hooks": [{"event", "matcher", "command", "timeout"}]}`` with commands
relative to ``.agents/hooks`` and Claude Code event names.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from typing import Any

import git_guard
import hooklib
import pytest
from hookkit import HOOKS, Repo

CONFIG = json.loads((HOOKS / "hooks.json").read_text())
ENTRIES: list[dict[str, Any]] = CONFIG["hooks"]
CLAUDE_EVENTS = {
    "PreToolUse",
    "PostToolUse",
    "UserPromptSubmit",
    "SessionStart",
    "Stop",
    "SubagentStop",
    "Notification",
    "PreCompact",
    "SessionEnd",
}
ENTRY_KEYS = {"event", "matcher", "command", "timeout"}
#: Pass-through keys a runtime may understand (Claude Code >= 2.1.295 reads onFailure).
EXTRA_KEYS = {"onFailure"}

#: Every tool the claude.ai Slack and ClickUp connectors exposed on 2026-11-04.
CONNECTOR_TOOLS = {
    "mcp__claude_ai_Slack__slack_" + t
    for t in [
        "add_list_record",
        "add_reaction",
        "complete_file_upload",
        "create_canvas",
        "create_conversation",
        "create_list",
        "get_file_upload_url",
        "get_reactions",
        "list_channel_members",
        "list_user_channels",
        "read_canvas",
        "read_channel",
        "read_file",
        "read_list",
        "read_thread",
        "read_user_profile",
        "schedule_message",
        "search_channels",
        "search_emojis",
        "search_public",
        "search_public_and_private",
        "search_users",
        "send_message",
        "send_message_draft",
        "update_canvas",
        "update_list",
        "update_list_record",
    ]
} | {
    "mcp__claude_ai_ClickUp__clickup_" + t
    for t in [
        "add_tag_to_task",
        "add_task_dependency",
        "add_task_link",
        "add_task_to_list",
        "add_time_entry",
        "attach_task_file",
        "create_comment",
        "create_document",
        "create_document_page",
        "create_folder",
        "create_list",
        "create_list_in_folder",
        "create_reminder",
        "create_space_tag",
        "create_task",
        "create_task_comment",
        "delete_chat_message",
        "delete_comment",
        "delete_task",
        "download_document_page_attachment",
        "download_task_attachment",
        "execute_operator",
        "filter_tasks",
        "find_member_by_name",
        "get_bulk_tasks_time_in_status",
        "get_chat_channel_messages",
        "get_chat_channels",
        "get_chat_message_replies",
        "get_current_time_entry",
        "get_custom_fields",
        "get_document_pages",
        "get_folder",
        "get_list",
        "get_operators",
        "get_schema",
        "get_task",
        "get_task_comments",
        "get_task_time_in_status",
        "get_threaded_comments",
        "get_time_entries",
        "get_user",
        "get_workspace_hierarchy",
        "get_workspace_members",
        "list_document_page_attachments",
        "list_document_pages",
        "merge_tasks",
        "move_task",
        "react_to_chat_message",
        "remove_tag_from_task",
        "remove_task_dependency",
        "remove_task_from_list",
        "remove_task_link",
        "request_attachment_upload",
        "resolve_assignees",
        "search",
        "search_reminders",
        "send_chat_message",
        "start_time_tracking",
        "stop_time_tracking",
        "update_chat_message",
        "update_comment",
        "update_document_page",
        "update_folder",
        "update_list",
        "update_reminder",
        "update_task",
    ]
}
#: The harness's own servers as Claude Code names them via .agents/mcp.json.
OWN_SERVER_WRITES = {
    "mcp__slack__post_message",
    "mcp__slack__reply",
    "mcp__clickup__add_comment",
    "mcp__clickup__set_status",
    "mcp__clickup__create_task",
    "mcp__clickup__update_task",
}
OWN_SERVER_READS = {
    "mcp__slack__read_channel",
    "mcp__slack__read_thread",
    "mcp__slack__find_claims",
    "mcp__clickup__get_task",
    "mcp__clickup__list_tasks",
    "mcp__clickup__get_comments",
    "mcp__clickup__list_statuses",
}


def matches(matcher: str | None, tool: str) -> bool:
    """Claude Code's rule: omitted/""/"*" match all; a plain word list is exact; else regex."""
    if matcher in (None, "", "*"):
        return True
    if re.fullmatch(r"[A-Za-z0-9_\-|, ]+", matcher):
        return tool in re.split(r"[|,]\s*", matcher)
    return re.search(matcher, tool) is not None


def scripts_for(event: str, tool: str = "") -> list[str]:
    return [
        e["command"] for e in ENTRIES if e["event"] == event and matches(e.get("matcher"), tool)
    ]


# ------------------------------------------------------------------- shape


def test_top_level_is_a_hooks_list() -> None:
    assert set(CONFIG) == {"hooks"}
    assert isinstance(ENTRIES, list)
    assert ENTRIES


@pytest.mark.parametrize("entry", ENTRIES, ids=lambda e: f"{e['event']}:{e['command']}")
def test_entry_follows_the_contract(entry: dict[str, Any]) -> None:
    assert {"event", "command", "timeout"} <= set(entry)
    assert set(entry) <= ENTRY_KEYS | EXTRA_KEYS
    assert entry["event"] in CLAUDE_EVENTS
    assert isinstance(entry["timeout"], int)
    assert 0 < entry["timeout"] <= 60
    command = entry["command"]
    assert "/" not in command, "commands are paths relative to .agents/hooks"
    script = HOOKS / command
    assert script.is_file(), command
    assert os.access(script, os.X_OK), f"{command} must be executable"
    assert script.read_text().startswith("#!/usr/bin/env python3\n"), command


@pytest.mark.parametrize(
    "entry", [e for e in ENTRIES if "matcher" in e], ids=lambda e: e["matcher"]
)
def test_matcher_works_under_the_rust_regex_subset(entry: dict[str, Any]) -> None:
    """goose matches with Rust `regex`: no lookaround, no backreferences."""
    re.compile(entry["matcher"])
    assert not re.search(r"\(\?[=!<]|\\\d", entry["matcher"])


# ------------------------------------------------------------------ wiring


@pytest.mark.parametrize(
    ("event", "tool", "expected"),
    [
        ("PreToolUse", "Bash", ["outbound_guard.py", "pre_commit_guard.py", "git_guard.py"]),
        ("PreToolUse", "shell", ["outbound_guard.py", "pre_commit_guard.py", "git_guard.py"]),
        (
            "PreToolUse",
            "developer__shell",
            ["outbound_guard.py", "pre_commit_guard.py", "git_guard.py"],
        ),
        ("PreToolUse", "remote__shell_exec", []),
        ("PreToolUse", "mcp__claude_ai_Slack__slack_send_message", ["outbound_guard.py"]),
        ("PreToolUse", "mcp__claude_ai_ClickUp__clickup_update_task", ["outbound_guard.py"]),
        ("PreToolUse", "mcp__plugin_x_clickup__clickup_create_task", ["outbound_guard.py"]),
        ("PreToolUse", "mcp__slack__post_message", ["outbound_guard.py"]),
        ("PreToolUse", "mcp__clickup__set_status", ["outbound_guard.py"]),
        ("PreToolUse", "mcp__coord__claim_signals", []),
        ("PreToolUse", "Write", []),
        ("PreToolUse", "mcp__claude_ai_Figma__use_figma", []),
        ("PreToolUse", "BashOutput", []),
        ("PostToolUse", "Bash", ["untrusted_content.py"]),
        ("PostToolUse", "mcp__claude_ai_Slack__slack_read_thread", ["untrusted_content.py"]),
        ("PostToolUse", "mcp__slack__read_thread", ["untrusted_content.py"]),
        ("PostToolUse", "Read", ["untrusted_content.py"]),
        ("PostToolUse", "Write", []),
        ("SessionStart", "startup", ["session_start.py"]),
        ("Stop", "", ["notify.py", "weakened_tests.py"]),
        ("SessionEnd", "", ["outbound_guard.py"]),
    ],
)
def test_hook_wiring(event: str, tool: str, expected: list[str]) -> None:
    assert scripts_for(event, tool) == expected


def test_outbound_guard_blocks_when_it_fails_or_times_out() -> None:
    """A timed-out or crashed PreToolUse hook otherwise lets the call through."""
    entries = [
        e for e in ENTRIES if e["command"] == "outbound_guard.py" and e["event"] == "PreToolUse"
    ]
    assert len(entries) == 2
    for entry in entries:
        assert entry.get("onFailure") == "block", entry


def test_shell_guards_block_when_they_fail_or_time_out() -> None:
    """The owner's ruling "Block on crash only": a crashed or timed-out shell guard blocks.

    Malformed stdin still passes these two (their own tests); a process failure,
    which only the runtime can see, blocks via onFailure.
    """
    # weakened-ok: owner ruling "Block on crash only" replaces the old fails-open rule
    for script in ("git_guard.py", "pre_commit_guard.py"):
        (entry,) = [e for e in ENTRIES if e["command"] == script]
        assert entry.get("onFailure") == "block", entry


def test_shell_matcher_is_the_pattern_the_guards_check() -> None:
    shell_entries = [e for e in ENTRIES if e["command"] in ("git_guard.py", "pre_commit_guard.py")]
    for entry in shell_entries:
        assert entry["matcher"] == git_guard.SHELL_TOOL_PATTERN == hooklib.SHELL_TOOL.pattern


# ------------------------------------------------------- MCP write coverage


def test_every_known_connector_write_asks(run_hook, make_mcp_event) -> None:
    writes = set()
    for tool in sorted(CONNECTOR_TOOLS):
        out = run_hook("outbound_guard.py", make_mcp_event(tool, {"x": 1}))
        if out.stdout:
            assert out.json["hookSpecificOutput"]["permissionDecision"] == "ask", tool
            writes.add(tool)
    assert len(writes) == 51  # pinned by hand: 13 Slack + 38 ClickUp write tools


@pytest.mark.parametrize("tool", sorted(OWN_SERVER_WRITES))
def test_own_server_writes_ask(run_hook, make_mcp_event, tool: str) -> None:
    out = run_hook("outbound_guard.py", make_mcp_event(tool, {"text": "x"}))
    assert out.json["hookSpecificOutput"]["permissionDecision"] == "ask"


@pytest.mark.parametrize("tool", sorted(OWN_SERVER_READS))
def test_own_server_reads_pass_and_are_labelled(run_hook, make_mcp_event, tool: str) -> None:
    pre = run_hook("outbound_guard.py", make_mcp_event(tool, {"channel": "C000GENERAL"}))
    assert (pre.returncode, pre.stdout) == (0, "")
    post = run_hook("untrusted_content.py", make_mcp_event(tool, {}, event="PostToolUse"))
    assert "UNTRUSTED CONTENT" in post.json["hookSpecificOutput"]["additionalContext"]


# ------------------------------------------------- run as each runtime runs it


def run_like(command: str, payload: dict[str, Any], env: dict[str, str]) -> Any:
    """What an adapter renders: `python3 "<abs hooks dir>/<command>"`, run with `sh -c`."""
    return subprocess.run(
        ["sh", "-c", f'"{sys.executable}" "{HOOKS / command}"'],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "HARNESS_NOTIFY": "0", **env},
        check=False,
    )


def test_hooks_run_as_goose_runs_them(repo: Repo) -> None:
    tool = {"event": "PreToolUse", "session_id": "s", "tool_name": "shell"}
    tool["working_dir"] = str(repo.path)
    no_project = {"CLAUDE_PROJECT_DIR": ""}
    blocked = run_like("git_guard.py", {**tool, "tool_input": {"command": "git push -f"}}, {})
    assert (blocked.returncode, blocked.stdout) == (2, "")
    assert "--force" in blocked.stderr
    allowed = run_like("git_guard.py", {**tool, "tool_input": {"command": "git status"}}, {})
    assert (allowed.returncode, allowed.stdout, allowed.stderr) == (0, "", "")

    outbound = run_like(
        "outbound_guard.py",
        {**tool, "tool_input": {"command": "bin/slack send --channel C1 --text-file d.txt"}},
        no_project,
    )
    assert (outbound.returncode, outbound.stdout) == (2, "")
    assert "cannot ask from a hook" in outbound.stderr or "outbound_guard" in outbound.stderr

    started = run_like(
        "session_start.py",
        {"event": "SessionStart", "session_id": "s", "working_dir": str(repo.path)},
        no_project,
    )
    assert started.returncode == 0
    assert json.loads(started.stdout)["banner"]

    stopped = run_like("notify.py", {"event": "Stop", "session_id": "s"}, {})
    assert (stopped.returncode, stopped.stdout) == (0, "")


def test_hooks_run_as_claude_code_runs_them(repo: Repo) -> None:
    payload = {
        "session_id": "s",
        "transcript_path": "/dev/null",
        "hook_event_name": "PreToolUse",
        "cwd": str(repo.path),
        "tool_name": "Bash",
    }
    env = {"CLAUDE_PROJECT_DIR": str(repo.path)}
    blocked = run_like(
        "git_guard.py", {**payload, "tool_input": {"command": "git push origin main"}}, env
    )
    assert blocked.returncode == 2
    assert "main" in blocked.stderr
    asked = run_like(
        "outbound_guard.py",
        {**payload, "tool_input": {"command": "bin/slack send --channel C1 --text-file d.txt"}},
        env,
    )
    assert asked.returncode == 0
    assert json.loads(asked.stdout)["hookSpecificOutput"]["permissionDecision"] in ("ask", "deny")
    started = run_like("session_start.py", {**payload, "hook_event_name": "SessionStart"}, env)
    assert started.returncode == 0
    assert started.stdout.startswith("cps harness session start")


# ----------------------------------------------------------- the scripts


SCRIPTS = sorted(HOOKS.glob("*.py"))
STDLIB_ROOTS = {
    "__future__",
    "collections",
    "configparser",
    "dataclasses",
    "fnmatch",
    "hashlib",
    "hmac",
    "json",
    "os",
    "pathlib",
    "platform",
    "re",
    "shlex",
    "shutil",
    "stat",
    "subprocess",
    "sys",
    "time",
    "tomllib",
    "traceback",
    "typing",
    "unicodedata",
    "urllib",
}
SIBLINGS = {p.stem for p in SCRIPTS}


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_are_stdlib_only(script) -> None:
    imports = re.findall(r"^(?:from|import) ([\w.]+)", script.read_text(), re.MULTILINE)
    roots = {name.split(".")[0] for name in imports}
    assert roots <= STDLIB_ROOTS | SIBLINGS, (script.name, roots - STDLIB_ROOTS - SIBLINGS)


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_target_python_312_syntax(script) -> None:
    ast.parse(script.read_text(), str(script), feature_version=(3, 12))


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_never_hard_code_a_runtime_folder(script) -> None:
    """Hooks resolve their own folder; `.claude/` and `.goose/` are render targets."""
    code = script.read_text()
    for folder in (".claude/hooks", ".goose/", "${CLAUDE_PROJECT_DIR}/.claude", "PLUGIN_ROOT"):
        assert folder not in code, (script.name, folder)
