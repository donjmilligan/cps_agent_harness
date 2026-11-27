"""Shared helpers for the hook tests: run a hook the way a runtime does, JSON on stdin.

Hooks are imported and run by path from ``.agents/hooks`` (the single source of
truth), never through a runtime folder such as ``.claude/``. Merged from
wall3_agent's ``tests/conftest.py`` (Claude Code payloads, ``run_hook``) and the
goose harness plugin's ``tests/conftest.py`` (goose payloads, ``run_script``,
throwaway git repos with a bare origin).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
HOOKS = REPO / ".agents" / "hooks"
#: Variables that would make a hook reach a real service or change its behaviour.
HOOK_ENV_VARS = (
    "SLACK_BOT_TOKEN",
    "HARNESS_CLAIM_CHANNEL",
    "HARNESS_NOTIFY",
    "CPS_HOOK_RUNTIME",
    "CPS_PROJECT_DIR",
    "HARNESS_SLACK_ALLOWED_CHANNELS",
    "CPS_SESSION_ID",
)

if str(HOOKS) not in sys.path:
    sys.path.insert(0, str(HOOKS))


@dataclass
class HookResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def json(self) -> dict[str, Any]:
        return json.loads(self.stdout)


def run_hook(
    name: str,
    payload: dict[str, Any] | str,
    *,
    env: dict[str, str] | None = None,
    cwd: Path | str | None = None,
) -> HookResult:
    """Run ``.agents/hooks/<name>`` as Claude Code does (``CLAUDE_PROJECT_DIR`` = this repo)."""
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    full_env = {**os.environ, "CLAUDE_PROJECT_DIR": str(REPO), **(env or {})}
    proc = subprocess.run(
        [sys.executable, str(HOOKS / name)],
        input=stdin,
        capture_output=True,
        text=True,
        env=full_env,
        cwd=str(cwd) if cwd else None,
        timeout=60,
        check=False,
    )
    return HookResult(proc.returncode, proc.stdout, proc.stderr)


def run_script(
    name: str,
    stdin: str | dict[str, Any],
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``.agents/hooks/<name>`` as goose does: no ``CLAUDE_PROJECT_DIR``."""
    payload = stdin if isinstance(stdin, str) else json.dumps(stdin)
    base = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    return subprocess.run(
        [sys.executable, str(HOOKS / name)],
        input=payload,
        capture_output=True,
        text=True,
        timeout=60,
        env={**base, **(env or {})},
        check=False,
    )


def bash_event(command: str, cwd: str | Path = REPO, event: str = "PreToolUse") -> dict[str, Any]:
    return {
        "session_id": "test-session",
        "transcript_path": "/dev/null",
        "cwd": str(cwd),
        "permission_mode": "default",
        "hook_event_name": event,
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "test"},
        "tool_use_id": "toolu_test",
    }


def mcp_event(
    tool_name: str, tool_input: dict[str, Any], event: str = "PreToolUse"
) -> dict[str, Any]:
    return {
        "session_id": "test-session",
        "cwd": str(REPO),
        "hook_event_name": event,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": "toolu_test",
    }


def goose_shell_event(command: str, working_dir: str | Path) -> dict[str, Any]:
    return {
        "event": "PreToolUse",
        "session_id": "test-session",
        "tool_name": "shell",
        "tool_input": {"command": command},
        "working_dir": str(working_dir),
    }


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


@dataclass
class Repo:
    path: Path
    origin: Path

    def git(self, *args: str) -> str:
        return git(self.path, *args)

    def checkout(self, branch: str) -> None:
        self.git("checkout", "-q", "-B", branch)
