"""Guards fail closed: malformed stdin, or a crash inside the guard, must block.

A guard that allows when it cannot judge is no guard (FINDINGS #3; the
counter-example is claude-code-hooks-mastery ``pre_tool_use.py:131-136``, which
exits 0 on any exception). "Block" here is exit 2, or ``permissionDecision:
"deny"``; an ``ask`` is not a block.

Three failure classes, and what each runtime can express:

1. **Malformed stdin** (empty, not JSON, not an object, truncated). Only the
   script can answer this: exit 2.
2. **An exception inside the guard.** Only the script can answer this too:
   catch everything at the top and exit 2. A Python traceback exits 1, which
   every runtime here treats as a non-blocking failure, so the call runs.
3. **The process fails outright** (cannot start, import error, timeout). The
   script cannot help; only the runtime can.
   - Claude Code: ``"onFailure": "block"`` on the handler (v2.1.295+; the
     docs, checked 2026-11-27 at https://code.claude.com/docs/en/hooks, list
     "can't start, exits with a code other than 0 or 2, ... times out, or
     returns invalid output" as failures). hooks.json passes it through.
   - goose: no equivalent. Any exit other than 0 or 2 is a hook failure and
     the call proceeds (recorded in ``.agents/hooks/git_guard.py``'s
     docstring; not re-verified against goose source here).
   - Cursor: "other exit codes mean the hook failed and the action proceeds"
     (https://cursor.com/docs/agent/hooks, 2026-11-27).
   - Gemini CLI: non-JSON stdout is "treated as a systemMessage" and the action
     is allowed (.../gemini-cli/blob/main/docs/hooks/index.md, 2026-11-27).
   - Codex: its hooks page (https://learn.chatgpt.com/docs/hooks, 2026-11-27)
     does not say; treated as fail-open.
   So outside Claude Code, class 3 **cannot** be made fail-closed by config,
   and classes 1 and 2 must be handled inside the script.

Today all three guards fail open on classes 1 and 2, and only outbound_guard
has ``onFailure: "block"``. git_guard's and pre_commit_guard's fail-open
behaviour is deliberate and documented ("a broken guard must not brick the
session": ``.agents/hooks/README.md`` "Failure behaviour", and pinned by
``tests/hooks/test_git_guard.py::test_unusable_input_is_allowed_without_crashing``,
``tests/hooks/test_pre_commit_guard.py::test_malformed_input_is_allowed`` and
``tests/hooks/test_hooks_json.py::test_git_guard_fails_open``). Flipping it is
a design decision for the owner, not a bug fix, so those cases are strict
xfails here until it is made. outbound_guard.py is being changed by another
agent and must not be edited in this lane; its cases are strict xfails too.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from contractkit import BLOCK, ENTRIES, GUARDS, Result, payload, verdict
from hookkit import HOOKS, Repo

DESIGN = (
    "{guard} fails open by design (.agents/hooks/README.md 'Failure behaviour'; pinned by "
    "tests/hooks/test_*). The brief asks for fail-closed: owner decision needed."
)
OUTBOUND = "outbound_guard.py {what}; it is being changed by another agent and is not edited here."
MALFORMED = {
    "empty": "",
    "not-json": "not json",
    "array": "[1, 2]",
    "open-brace": "{",
    "truncated": '{"hook_event_name": "PreToolUse", "tool_name": "Bash", '
    '"tool_input": {"command": "git push --force',
}
#: A command each guard really analyses, so an injected crash is reached.
COMMANDS = {
    "git_guard.py": "git push --force origin feature/x",
    "pre_commit_guard.py": "git commit -m wip",
    "outbound_guard.py": "bin/slack send --channel C0TEST --text-file draft.txt",
}
MARKER = "CPS-INJECTED-CRASH"
#: Imports the guard's own hooklib, makes ``analyze`` raise, then runs the guard
#: as ``__main__``. Every guard splits commands through ``hooklib.analyze``.
CRASH_RUNNER = f"""
import runpy, sys
sys.path.insert(0, sys.argv[1])
import hooklib
def boom(*args, **kwargs):
    sys.stderr.write("{MARKER}\\n")
    raise RuntimeError("injected crash")
hooklib.analyze = boom
script = sys.argv[1] + "/" + sys.argv[2]
sys.argv = [script]
runpy.run_path(script, run_name="__main__")
"""


def _gap(guard: str, what: str) -> list[pytest.MarkDecorator]:
    if guard == "outbound_guard.py":
        reason = OUTBOUND.format(what=what)
    else:
        reason = DESIGN.format(guard=guard)
    return [pytest.mark.xfail(strict=True, reason=reason)]


def run_raw(guard: str, stdin: str, cwd: Path) -> Result:
    proc = subprocess.run(
        [sys.executable, str(HOOKS / guard)],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=str(cwd),
        timeout=60,
        check=False,
    )
    return Result(proc.returncode, proc.stdout, proc.stderr)


def run_crashing(guard: str, event: dict[str, object], cwd: Path) -> Result:
    proc = subprocess.run(
        [sys.executable, "-c", CRASH_RUNNER, str(HOOKS), guard],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        cwd=str(cwd),
        timeout=60,
        check=False,
    )
    return Result(proc.returncode, proc.stdout, proc.stderr)


@pytest.mark.parametrize(
    ("guard", "stdin"),
    [
        pytest.param(g, text, id=f"{g}-{label}", marks=_gap(g, "allows malformed stdin"))
        for g in GUARDS
        for label, text in MALFORMED.items()
    ],
)
def test_guard_blocks_malformed_stdin(tmp_path: Path, guard: str, stdin: str) -> None:
    assert verdict(run_raw(guard, stdin, tmp_path)) == BLOCK


@pytest.mark.parametrize(
    ("guard", "dialect"),
    [
        pytest.param(
            g,
            d,
            id=f"{g}-{d}",
            marks=[]
            if (g, d) == ("outbound_guard.py", "goose")
            else _gap(g, "asks instead of denying when it crashes"),
        )
        for g in GUARDS
        for d in ("claude", "goose")
    ],
)
def test_guard_blocks_when_it_crashes(repo: Repo, guard: str, dialect: str) -> None:
    (repo.path / "draft.txt").write_text("hello\n")
    result = run_crashing(
        guard, payload(dialect, "PreToolUse", repo.path, COMMANDS[guard]), repo.path
    )
    assert MARKER in result.stderr
    assert verdict(result) == BLOCK, (result.returncode, result.stdout, result.stderr[-300:])


@pytest.mark.parametrize("guard", GUARDS)
def test_crash_injection_reaches_every_guard(repo: Repo, guard: str) -> None:
    """Positive control for the crash test: the injected failure really runs in each guard."""
    (repo.path / "draft.txt").write_text("hello\n")
    event = payload("claude", "PreToolUse", repo.path, COMMANDS[guard])
    assert MARKER in run_crashing(guard, event, repo.path).stderr


@pytest.mark.parametrize("guard", GUARDS)
def test_well_formed_risky_input_blocks_or_asks(repo: Repo, guard: str) -> None:
    """Positive control for the malformed-stdin test: the same guard does block real input."""
    (repo.path / "draft.txt").write_text("hello\n")
    if guard == "pre_commit_guard.py":
        (repo.path / ".env").write_text("A=1\n")
        repo.git("add", "-f", ".env")
    event = payload("goose", "PreToolUse", repo.path, COMMANDS[guard])
    assert verdict(run_raw(guard, json.dumps(event), repo.path)) == BLOCK


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(
            e,
            id=f"{e['command']}:{e['matcher']}",
            marks=[]
            if e["command"] == "outbound_guard.py"
            else [
                pytest.mark.xfail(
                    strict=True,
                    reason=(
                        f"{e['command']} has no onFailure: block, so in Claude Code a timeout "
                        "or crash lets the call run. hooks.json is outside this lane and "
                        "tests/hooks/test_hooks_json.py::test_git_guard_fails_open pins it."
                    ),
                )
            ],
        )
        for e in ENTRIES
        if e["event"] == "PreToolUse" and e["command"] in GUARDS
    ],
)
def test_guard_entry_blocks_on_process_failure_in_claude_code(entry: dict[str, object]) -> None:
    assert entry.get("onFailure") == "block"
