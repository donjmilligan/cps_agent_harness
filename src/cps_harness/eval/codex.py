"""Find ``codex``, build ``codex exec`` command lines, and read its JSON events.

Flags and event names verified on 2026-11-27 against
learn.chatgpt.com/docs/non-interactive-mode (``codex exec``, ``--json`` events,
``CODEX_API_KEY``), learn.chatgpt.com/docs/developer-commands?surface=cli
(the ``codex exec`` flag table) and learn.chatgpt.com/docs/config-file/
config-reference (the ``config.toml`` keys cps writes). docs/evals.md lists
them. No ``codex`` binary was available to cross-check ``--help``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cps_harness.renderers import codex as codex_renderer

VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
#: The credential ``codex exec`` reads for a non-interactive run
#: (environment-variables reference: "Provides an API key to a
#: non-interactive Codex process").
KEY_NAME = "CODEX_API_KEY"
#: Claude Code tool names that need a writable workspace. A case that allows
#: none of them runs in Codex's read-only sandbox.
WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"})
#: A Codex skill is "used" when its SKILL.md is read (learn.chatgpt.com/docs/
#: build-skills: "When Codex selects a skill, it still reads the full SKILL.md").
SKILL_READ = re.compile(r"\.agents/skills/([A-Za-z0-9_.-]+)/SKILL\.md")


class CodexUnavailable(Exception):
    """``codex`` is missing or won't report a version (exit 3)."""


@dataclass(frozen=True)
class Codex:
    exe: str
    version: str


def find_codex() -> str | None:
    return shutil.which("codex")


def check_codex() -> Codex:
    exe = find_codex()
    if exe is None:
        raise CodexUnavailable(
            "codex not found on PATH; cps eval --runtime codex needs the Codex CLI "
            "(https://learn.chatgpt.com/docs/non-interactive-mode)"
        )
    try:
        proc = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CodexUnavailable(f"could not run {exe} --version: {exc}") from exc
    match = VERSION.search(proc.stdout)
    if proc.returncode != 0 or match is None:
        raise CodexUnavailable(
            f"{exe} --version exited {proc.returncode} without a version: "
            f"{(proc.stdout + proc.stderr).strip()[:200]!r}"
        )
    return Codex(exe=exe, version=".".join(match.groups()))


def effort_for(tier: str) -> str:
    """A case tier as ``model_reasoning_effort``, by the Codex renderer's own map."""
    return codex_renderer.TIERS[tier]


def sandbox_for(allowed_tools: list[str] | None) -> str:
    return "workspace-write" if set(allowed_tools or ()) & WRITE_TOOLS else "read-only"


def _toml_str(value: str) -> str:
    return json.dumps(value)  # a JSON string is a valid TOML basic string


def config_toml(workspace: Path) -> bytes:
    """The only file in a run's scratch ``CODEX_HOME``. Same for every
    condition, apart from the workspace path it trusts."""
    lines = [
        "# Written by cps eval for one isolated run (docs/evals.md).",
        "check_for_update_on_startup = false",
        "",
        "[analytics]",
        "enabled = false",
        "",
        "[feedback]",
        "enabled = false",
        "",
        "[history]",
        'persistence = "none"',
        "",
        "# Bundled system skills are not under test; keep them out of every condition.",
        "[skills.bundled]",
        "enabled = false",
        "",
        "# Project .codex/ layers (the rendered agents) load only in trusted projects.",
        f"[projects.{_toml_str(str(workspace))}]",
        'trust_level = "trusted"',
        "",
    ]
    return "\n".join(lines).encode()


def agent_command(
    exe: str,
    workspace: Path,
    *,
    model: str,
    effort: str,
    sandbox: str,
    last_message: Path,
) -> list[str]:
    """``codex exec`` for one agent run. The prompt goes on stdin (``-``)."""
    return [
        exe,
        "exec",
        "--json",
        "--color",
        "never",
        "--cd",
        str(workspace),
        "--model",
        model,
        "--sandbox",
        sandbox,
        "-c",
        f"model_reasoning_effort={_toml_str(effort)}",
        "-c",
        'approval_policy="never"',
        "--output-last-message",
        str(last_message),
        "-",
    ]


def judge_command(
    exe: str, judge_dir: Path, *, model: str, schema: Path, last_message: Path
) -> list[str]:
    """``codex exec`` for one judge vote: read-only, outside git, and asked for
    a final message that matches ``schema``."""
    return [
        exe,
        "exec",
        "--json",
        "--color",
        "never",
        "--cd",
        str(judge_dir),
        "--skip-git-repo-check",
        "--model",
        model,
        "--sandbox",
        "read-only",
        "-c",
        'approval_policy="never"',
        "--output-schema",
        str(schema),
        "--output-last-message",
        str(last_message),
        "-",
    ]


@dataclass(frozen=True)
class ToolCall:
    """A Codex item mapped to a Claude Code tool name, so ``tool_used`` and
    ``tool_order`` graders written for v1 apply unchanged."""

    tool: str
    input: dict[str, Any]


@dataclass
class Transcript:
    events: list[dict[str, Any]] = field(default_factory=list)
    final_message: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    unparsed: int = 0
    thread_id: str | None = None


def _calls(item: dict[str, Any]) -> list[ToolCall]:
    kind = item.get("type")
    if kind == "command_execution":
        command = str(item.get("command", ""))
        calls = [ToolCall("Bash", {"command": command})]
        calls += [ToolCall("Skill", {"skill": name}) for name in SKILL_READ.findall(command)]
        return calls
    if kind == "file_change":
        return [ToolCall("Edit", {"changes": item.get("changes")})]
    if kind == "mcp_tool_call":
        name = f"mcp__{item.get('server', '')}__{item.get('tool', '')}"
        return [ToolCall(name, {"arguments": item.get("arguments")})]
    if kind == "web_search":
        return [ToolCall("WebSearch", {"query": item.get("query")})]
    return []


def parse_events(stdout: str) -> Transcript:
    """Read a ``codex exec --json`` stream. Unknown event and item types are
    kept in ``events`` and otherwise ignored."""
    out = Transcript()
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            out.unparsed += 1
            continue
        if not isinstance(event, dict):
            out.unparsed += 1
            continue
        out.events.append(event)
        kind = event.get("type")
        if kind == "thread.started":
            out.thread_id = event.get("thread_id")
        elif kind == "turn.completed":
            for key, value in (event.get("usage") or {}).items():
                if isinstance(value, int):
                    out.usage[key] = out.usage.get(key, 0) + value
        elif kind == "turn.failed":
            out.failures.append(f"turn.failed: {json.dumps(event.get('error'))[:300]}")
        elif kind == "error":
            out.failures.append(f"error: {str(event.get('message', event))[:300]}")
        elif kind == "item.completed":
            item = event.get("item") or {}
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                out.final_message = item["text"]
            out.tool_calls += _calls(item)
    return out


@dataclass(frozen=True)
class Result:
    exit_code: int | None  # None: timed out
    stdout: str
    stderr: str


def run(cmd: list[str], *, stdin: str, env: dict[str, str], cwd: Path, timeout: float) -> Result:
    """Run one ``codex exec`` with exactly ``env`` (never the caller's)."""
    try:
        proc = subprocess.run(
            cmd,
            input=stdin,
            capture_output=True,
            text=True,
            env=env,
            cwd=cwd,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:

        def text(raw: object) -> str:
            return raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw or "")

        return Result(None, text(exc.stdout), text(exc.stderr))
    return Result(proc.returncode, proc.stdout, proc.stderr)
