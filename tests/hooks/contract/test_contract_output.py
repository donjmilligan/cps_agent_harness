"""Every hooks.json entry, fed each runtime's golden payload, answers in that runtime's protocol.

For each entry and each runtime whose renderer maps the entry's event, the
script runs on the golden fixture (``fixtures/<runtime>/<Event>.json``) with a
benign and a policy-relevant command, and its result must satisfy:

* the exit code is 0 or 2 (any other code is a non-blocking failure in every
  runtime here, so a guard that exits 1 silently allows);
* exit 2 carries a reason on stderr;
* stdout is empty or valid output for that runtime and event: Claude Code and
  Codex read ``hookSpecificOutput`` JSON (``hookEventName`` equal to the event)
  or, for context events, plain text; goose reads an empty stdout on tool
  events; Cursor and Gemini read only a JSON object;
* no deprecated or unknown keys.

Claude Code output schema checked on 2026-11-27 against
https://code.claude.com/docs/en/hooks:

* PreToolUse decides in ``hookSpecificOutput.permissionDecision``
  (``allow``/``deny``/``ask``/``defer``) with ``permissionDecisionReason``,
  ``updatedInput`` and ``additionalContext``. "PreToolUse previously used
  top-level ``decision`` and ``reason`` fields, but these are deprecated for
  this event ... The deprecated values ``approve`` and ``block`` map to
  ``allow`` and ``deny``." PostToolUse and Stop keep top-level
  ``decision``/``reason`` as their current format.
* Common fields: ``continue``, ``stopReason``, ``suppressOutput``,
  ``systemMessage``, ``terminalSequence``.
* Exit 0: JSON applied; exit 2: blocking error, stderr is the reason; any other
  code: "a non-blocking error. The action goes ahead."

Codex (https://learn.chatgpt.com/docs/hooks, 2026-11-27): Claude-like JSON;
``permissionDecision: "ask"`` is "parsed but not supported yet", and Codex
continues the tool call. Stop: "Plain text is invalid."
Cursor (https://cursor.com/docs/agent/hooks, 2026-11-27): preToolUse answers
``{"permission": "allow"|"deny", "user_message", "agent_message",
"updated_input"}``; exit 2 equals deny.
Gemini (.../gemini-cli/blob/main/docs/hooks/index.md and reference.md,
2026-11-27): stdout must hold only the final JSON object; BeforeTool decides
with top-level ``decision`` (``allow``/``deny``, alias ``block``) and ``reason``.

Known protocol gaps are listed in ``GAPS`` as strict xfails: each must keep
failing until it is fixed. None are open: Codex's outbound "ask" now denies
(``hooklib.NO_ASK``), and session_start.py answers Cursor and Gemini in JSON.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from contractkit import ENTRIES, RUNTIMES, Result, payload, run, with_tool
from hookkit import Repo

COMMON_KEYS = {"continue", "stopReason", "suppressOutput", "systemMessage", "terminalSequence"}
#: hookSpecificOutput keys per event (Claude Code docs, 2026-11-27).
SPECIFIC_KEYS = {
    "PreToolUse": {
        "hookEventName",
        "permissionDecision",
        "permissionDecisionReason",
        "updatedInput",
        "additionalContext",
    },
    "PostToolUse": {"hookEventName", "additionalContext", "updatedToolOutput"},
    "SessionStart": {
        "hookEventName",
        "additionalContext",
        "initialUserMessage",
        "sessionTitle",
        "watchPaths",
        "reloadSkills",
    },
    "Stop": {"hookEventName"},
}
PERMISSION_DECISIONS = {"allow", "deny", "ask", "defer"}
#: Events whose plain-text stdout Claude Code adds to the context.
PLAIN_TEXT_EVENTS = {"claude": {"SessionStart", "UserPromptSubmit"}, "codex": {"SessionStart"}}
CURSOR_PRE_KEYS = {"permission", "user_message", "agent_message", "updated_input"}


def claude_json_problems(event: str, obj: Any, runtime: str) -> list[str]:
    if not isinstance(obj, dict):
        return [f"stdout JSON is a {type(obj).__name__}, not an object"]
    problems = []
    unknown = set(obj) - COMMON_KEYS - {"decision", "reason", "hookSpecificOutput"}
    if unknown:
        problems.append(f"unknown top-level keys {sorted(unknown)}")
    if event == "PreToolUse" and ({"decision", "reason"} & set(obj)):
        problems.append("top-level decision/reason is deprecated for PreToolUse")
    if "decision" in obj and obj["decision"] != "block":
        problems.append(f"decision {obj['decision']!r} is not 'block' (approve is deprecated)")
    specific = obj.get("hookSpecificOutput")
    if specific is not None:
        if not isinstance(specific, dict):
            return [*problems, "hookSpecificOutput is not an object"]
        if specific.get("hookEventName") != event:
            problems.append(f"hookEventName {specific.get('hookEventName')!r} != {event!r}")
        extra = set(specific) - SPECIFIC_KEYS.get(event, {"hookEventName"})
        if extra:
            problems.append(f"unknown hookSpecificOutput keys {sorted(extra)}")
        decision = specific.get("permissionDecision")
        if decision is not None and decision not in PERMISSION_DECISIONS:
            problems.append(f"permissionDecision {decision!r} is not one of {PERMISSION_DECISIONS}")
        if runtime == "codex" and decision == "ask":
            problems.append("Codex does not support permissionDecision 'ask' and runs the call")
    return problems


def protocol_problems(runtime: str, event: str, result: Result) -> list[str]:
    """Why ``result`` is not a valid answer to ``event`` in ``runtime``; [] when it is."""
    problems = []
    if result.returncode not in (0, 2):
        problems.append(f"exit {result.returncode}: neither success nor a block")
    if result.returncode == 2 and not result.stderr.strip():
        problems.append("exit 2 without a reason on stderr")
    out = result.stdout.strip()
    if not out or result.returncode == 2:
        return problems
    try:
        obj = json.loads(out)
    except ValueError:
        obj = None
        if event not in PLAIN_TEXT_EVENTS.get(runtime, set()):
            problems.append(f"{runtime} {event}: stdout is plain text, not JSON: {out[:60]!r}")
    if runtime in ("claude", "codex"):
        if obj is not None:
            problems += claude_json_problems(event, obj, runtime)
    elif runtime == "goose":
        if event != "SessionStart":
            problems.append(f"goose {event}: stdout must stay empty, got {out[:60]!r}")
        elif not isinstance(obj, dict):
            problems.append("goose SessionStart: stdout is not a JSON object")
    elif obj is not None and not isinstance(obj, dict):
        problems.append(f"{runtime}: stdout JSON is not an object")
    elif runtime == "cursor" and event == "PreToolUse" and obj is not None:
        if set(obj) - CURSOR_PRE_KEYS:
            problems.append(f"cursor preToolUse: unknown keys {sorted(set(obj) - CURSOR_PRE_KEYS)}")
    elif (
        runtime == "gemini"
        and event == "PreToolUse"
        and "permissionDecision" in (obj or {}).get("hookSpecificOutput", {})
    ):
        problems.append("gemini BeforeTool ignores permissionDecision")
    return problems


# -------------------------------------------------------------- cases

SLACK_SEND = "bin/slack send --channel C0TEST --text-file draft.txt"
SLACK_READ = "bin/slack messages --channel C0TEST"
#: label -> command, per tool event. Each one makes at least one hook answer.
COMMANDS = {
    "PreToolUse": {
        "benign": "git status",
        "force-push": "git push --force origin feature/x",
        "slack-send": SLACK_SEND,
    },
    "PostToolUse": {"benign": "git status", "slack-read": SLACK_READ},
}
MCP_TOOLS = {
    "PreToolUse": ("mcp__claude_ai_Slack__slack_send_message", {"channel_id": "C0TEST"}),
    "PostToolUse": ("mcp__claude_ai_Slack__slack_read_thread", {"channel_id": "C0TEST"}),
}
#: (runtime, event, script, label) -> why it fails today. Strict: each must fail.
GAPS: dict[tuple[str, str, str, str], str] = {}


def cases() -> list[Any]:
    out = []
    for entry in ENTRIES:
        event, script = entry["event"], entry["command"]
        mcp = (entry.get("matcher") or "").startswith("^mcp__")
        for runtime in RUNTIMES.values():
            if event not in runtime.events:
                continue
            if mcp and runtime.name not in ("claude", "codex"):
                continue  # goose/Cursor/Gemini name MCP tools differently (hooks README)
            labels = ["mcp"] if mcp else list(COMMANDS.get(event, {"payload": ""}))
            for label in labels:
                key = (runtime.name, event, script, label)
                marks = [pytest.mark.xfail(strict=True, reason=GAPS[key])] if key in GAPS else []
                out.append(pytest.param(*key, id="-".join(key), marks=marks))
    return out


def build(runtime: str, event: str, label: str, cwd: Path) -> dict[str, Any]:
    if label == "mcp":
        tool, tool_input = MCP_TOOLS[event]
        return with_tool(payload(runtime, event, cwd), tool, tool_input)
    command = COMMANDS.get(event, {}).get(label, "git status")
    return payload(runtime, event, cwd, command)


@pytest.mark.parametrize(("runtime", "event", "script", "label"), cases())
def test_hook_answers_in_the_runtime_protocol(
    repo: Repo, runtime: str, event: str, script: str, label: str
) -> None:
    (repo.path / "draft.txt").write_text("hello\n")
    result = run(
        script, build(runtime, event, label, repo.path), runtime=runtime, project=repo.path
    )
    assert protocol_problems(runtime, event, result) == [], (result.stdout, result.stderr)


def test_the_cases_reach_every_answer_shape(repo: Repo) -> None:
    """Positive control: the case set produces a block, a JSON decision and context output."""
    (repo.path / "draft.txt").write_text("hello\n")
    seen = set()
    for param in cases():
        runtime, event, script, label = param.values
        result = run(
            script, build(runtime, event, label, repo.path), runtime=runtime, project=repo.path
        )
        if result.returncode == 2:
            seen.add("exit 2")
        if result.stdout.strip().startswith("{"):
            seen.add(f"json {event}")
        elif result.stdout.strip():
            seen.add(f"text {event}")
    assert {"exit 2", "json PreToolUse", "json PostToolUse", "text SessionStart"} <= seen


# ------------------------------------------------- the checker itself


@pytest.mark.parametrize(
    ("runtime", "event", "result", "needle"),
    [
        # hooks-mastery validate_new_file.py: {"result": "block"} and exit 1 never blocks
        ("claude", "Stop", Result(1, '{"result": "block"}', ""), "exit 1"),
        ("claude", "Stop", Result(0, '{"result": "block"}', ""), "unknown top-level keys"),
        # everything-claude-code hooks.json: "BLOCKED" message with exit 1
        ("claude", "PreToolUse", Result(1, "", "BLOCKED"), "exit 1"),
        ("claude", "PreToolUse", Result(0, '{"decision": "approve"}', ""), "deprecated"),
        (
            "claude",
            "PreToolUse",
            Result(0, '{"decision": "block", "reason": "x"}', ""),
            "deprecated",
        ),
        ("claude", "PreToolUse", Result(2, "", ""), "without a reason"),
        (
            "claude",
            "PreToolUse",
            Result(0, '{"hookSpecificOutput": {"hookEventName": "PostToolUse"}}', ""),
            "hookEventName",
        ),
        (
            "claude",
            "PreToolUse",
            Result(
                0,
                '{"hookSpecificOutput": {"hookEventName": "PreToolUse", '
                '"permissionDecision": "block"}}',
                "",
            ),
            "permissionDecision",
        ),
        ("claude", "PreToolUse", Result(0, "ok", ""), "plain text"),
        ("codex", "Stop", Result(0, "done", ""), "plain text"),
        (
            "codex",
            "PreToolUse",
            Result(
                0,
                '{"hookSpecificOutput": {"hookEventName": "PreToolUse", '
                '"permissionDecision": "ask"}}',
                "",
            ),
            "Codex does not support",
        ),
        ("goose", "PreToolUse", Result(0, "{}", ""), "must stay empty"),
        ("gemini", "SessionStart", Result(0, "hello", ""), "plain text"),
        ("cursor", "PreToolUse", Result(0, '{"decision": "deny"}', ""), "unknown keys"),
    ],
)
def test_checker_rejects_known_bad_output(
    runtime: str, event: str, result: Result, needle: str
) -> None:
    problems = protocol_problems(runtime, event, result)
    assert any(needle in p for p in problems), problems


@pytest.mark.parametrize(
    ("runtime", "event", "result"),
    [
        ("claude", "PreToolUse", Result(0, "", "")),
        ("claude", "PreToolUse", Result(2, "", "git_guard: no")),
        (
            "claude",
            "PreToolUse",
            Result(
                0,
                '{"hookSpecificOutput": {"hookEventName": "PreToolUse", '
                '"permissionDecision": "ask", "permissionDecisionReason": "why"}}',
                "",
            ),
        ),
        ("claude", "SessionStart", Result(0, "branch: x", "")),
        ("claude", "Stop", Result(0, '{"decision": "block", "reason": "go on"}', "")),
        ("goose", "SessionStart", Result(0, '{"banner": "hi"}', "")),
        ("gemini", "PreToolUse", Result(0, '{"decision": "deny", "reason": "no"}', "")),
    ],
)
def test_checker_accepts_valid_output(runtime: str, event: str, result: Result) -> None:
    assert protocol_problems(runtime, event, result) == []


@pytest.mark.parametrize("runtime", ["codex", "cursor", "gemini", "goose"])
def test_outbound_denies_where_the_runtime_cannot_ask(repo: Repo, runtime: str) -> None:
    """A write Claude Code would ask about is refused (exit 2) where "ask" is not enforced."""
    (repo.path / "draft.txt").write_text("hello\n")
    event = payload(runtime, "PreToolUse", repo.path, SLACK_SEND)
    result = run("outbound_guard.py", event, runtime=runtime, project=repo.path)
    assert (result.returncode, result.stdout) == (2, "")
    assert "cannot ask from a hook" in result.stderr


def test_outbound_still_asks_in_claude_code(repo: Repo) -> None:
    """Positive control for the deny test: the same write asks in Claude Code."""
    (repo.path / "draft.txt").write_text("hello\n")
    event = payload("claude", "PreToolUse", repo.path, SLACK_SEND)
    result = run("outbound_guard.py", event, runtime="claude", project=repo.path)
    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"


@pytest.mark.parametrize(
    ("runtime", "key"),
    [("cursor", "additional_context"), ("gemini", "hookSpecificOutput"), ("goose", "banner")],
)
def test_session_start_answers_json_runtimes_in_json(repo: Repo, runtime: str, key: str) -> None:
    result = run(
        "session_start.py",
        payload(runtime, "SessionStart", repo.path),
        runtime=runtime,
        project=repo.path,
    )
    obj = json.loads(result.stdout)
    text = obj[key]["additionalContext"] if key == "hookSpecificOutput" else obj[key]
    assert text.startswith("cps harness session start")
    if key == "hookSpecificOutput":
        assert obj[key]["hookEventName"] == "SessionStart"


def test_session_start_stays_plain_text_for_claude_and_codex(repo: Repo) -> None:
    for runtime in ("claude", "codex"):
        result = run(
            "session_start.py",
            payload(runtime, "SessionStart", repo.path),
            runtime=runtime,
            project=repo.path,
        )
        assert result.stdout.startswith("cps harness session start"), runtime
