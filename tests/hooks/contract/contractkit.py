"""Shared pieces of the hook contract tests: runtimes, golden payloads, verdicts.

A unique module name (like ``hookkit``) so ``from contractkit import ...`` never
resolves to another directory's helper.

Runtimes covered are the ones whose renderer in ``src/cps_harness/renderers/``
maps ``.agents/hooks/hooks.json``: Claude Code, goose, Codex, Cursor and Gemini
CLI. Each renderer's own event table is the source of which events reach that
runtime, so a renderer that gains or drops an event changes the fixture set
these tests demand.

Golden payloads live in ``fixtures/<runtime>/<Event>.json`` (contract spelling
of the event), in the shape that runtime writes to a hook's stdin. ``__CWD__``
and ``__COMMAND__`` are filled in by ``payload()``. All values are synthetic.
Where each shape comes from (checked 2026-11-27):

* claude: https://code.claude.com/docs/en/hooks (common fields, Bash
  ``tool_input``, PostToolUse ``tool_response``, SessionStart ``source``).
* goose: ``crates/goose/src/hooks/mod.rs`` ``HookContext`` as recorded in
  ``.agents/hooks/hooklib.py`` and the existing goose guard tests. The
  PostToolUse result field is not recorded there, so that fixture carries only
  the confirmed fields.
* codex: https://learn.chatgpt.com/docs/hooks (common fields incl. ``model``;
  ``turn_id`` on turn-scoped events, PreToolUse/PostToolUse/Stop here; shell
  and unified exec arrive as ``Bash`` with ``tool_input.command``).
* cursor: https://cursor.com/docs/agent/hooks (common fields; preToolUse
  ``tool_name: "Shell"``; sessionStart; stop ``status``/``loop_count``).
* gemini: https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md
  (base fields incl. ``timestamp``; BeforeTool ``run_shell_command``; AfterAgent).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hookkit import HOOKS, REPO

from cps_harness.context import RenderContext
from cps_harness.renderers import claude, codex, cursor, gemini, goose

FIXTURES = Path(__file__).resolve().parent / "fixtures"
HOOKS_JSON = HOOKS / "hooks.json"
ENTRIES: list[dict[str, Any]] = json.loads(HOOKS_JSON.read_text())["hooks"]
CONTRACT = REPO / "docs" / "adapter-contract.md"

#: The PreToolUse scripts that enforce policy. The other hooks never block.
GUARDS = ("git_guard.py", "pre_commit_guard.py", "outbound_guard.py")

#: Placeholders in the golden fixtures, replaced when a payload is built.
CWD = "__CWD__"
COMMAND = "__COMMAND__"


@dataclass(frozen=True)
class Runtime:
    name: str
    #: contract event (Claude Code spelling) -> the runtime's event name
    events: dict[str, str]
    #: what the runtime puts in ``tool_name`` for a shell command
    shell_tool: str
    #: True when stdout may only ever hold one JSON object (or nothing)
    json_only_stdout: bool


def _identity(names: frozenset[str] | set[str]) -> dict[str, str]:
    return {name: name for name in sorted(names)}


#: Shell tool names, each from the runtime's hooks docs (checked 2026-11-27):
#: Claude Code https://code.claude.com/docs/en/hooks ("Bash");
#: goose ``crates/goose/src/hooks/mod.rs`` via ``.agents/hooks/hooklib.py`` ("shell");
#: Codex https://learn.chatgpt.com/docs/hooks (shell and unified exec match as "Bash");
#: Cursor https://cursor.com/docs/agent/hooks (preToolUse tool type "Shell");
#: Gemini https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md
#: ("run_shell_command").
RUNTIMES: dict[str, Runtime] = {
    # The Claude renderer maps every contract event unchanged (renderers/claude.py).
    "claude": Runtime("claude", _identity({e["event"] for e in ENTRIES}), "Bash", False),
    "goose": Runtime("goose", _identity(goose.EVENTS), "shell", False),
    "codex": Runtime("codex", _identity(codex.HOOK_EVENTS), "Bash", False),
    "cursor": Runtime("cursor", dict(cursor.EVENTS), "Shell", True),
    "gemini": Runtime("gemini", dict(gemini.EVENTS), "run_shell_command", True),
}


def contract_events() -> set[str]:
    """The event names contract section 1 allows, read from the frozen contract text."""
    text = CONTRACT.read_text()
    m = re.search(r"Event names use Claude Code spelling \(([^)]*)\)", text)
    assert m, "contract section 1 no longer lists the event names in the expected sentence"
    return set(re.findall(r"`([A-Za-z]+)`", m.group(1)))


def hook_events() -> list[str]:
    """Every event hooks.json registers, in first-seen order."""
    return list(dict.fromkeys(e["event"] for e in ENTRIES))


def runtimes_for(event: str) -> list[Runtime]:
    return [rt for rt in RUNTIMES.values() if event in rt.events]


def fixture_path(runtime: str, event: str) -> Path:
    return FIXTURES / runtime / f"{event}.json"


def payload(
    runtime: str, event: str, cwd: Path | str, command: str = "git status"
) -> dict[str, Any]:
    """The golden fixture for ``runtime``/``event`` with its placeholders filled in."""
    raw = fixture_path(runtime, event).read_text()
    raw = raw.replace(CWD, str(cwd)).replace(COMMAND, json.dumps(command)[1:-1])
    return json.loads(raw)


def with_tool(event: dict[str, Any], tool_name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    return {**event, "tool_name": tool_name, "tool_input": tool_input}


# ---------------------------------------------------------------- running


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str


def run(script: str, stdin: str | dict[str, Any], *, runtime: str, project: Path | str) -> Result:
    """Run ``.agents/hooks/<script>`` with stdin, as ``runtime`` would.

    Claude Code sets ``CLAUDE_PROJECT_DIR``; the others do not (Gemini sets its
    own ``GEMINI_PROJECT_DIR``, which the hooks do not read). Codex gets
    ``CPS_HOOK_RUNTIME=codex``, which the codex renderer writes before every
    command (``test_rendered_codex_commands_name_their_runtime`` pins that).
    """
    text = stdin if isinstance(stdin, str) else json.dumps(stdin)
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    env["HARNESS_NOTIFY"] = "0"
    if runtime == "claude":
        env["CLAUDE_PROJECT_DIR"] = str(project)
    if runtime == "gemini":
        env["GEMINI_PROJECT_DIR"] = str(project)
    if runtime == "codex":
        env["CPS_HOOK_RUNTIME"] = "codex"
    proc = subprocess.run(
        [sys.executable, str(HOOKS / script)],
        input=text,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(project),
        timeout=60,
        check=False,
    )
    return Result(proc.returncode, proc.stdout, proc.stderr)


#: Verdicts. "block" is exit 2 or a ``deny``; "ask" is a Claude Code prompt.
ALLOW, ASK, BLOCK = "allow", "ask", "block"


def verdict(result: Result) -> str:
    if result.returncode == 2:
        return BLOCK
    if result.returncode != 0:
        return f"exit {result.returncode}"  # neither: a non-blocking failure, i.e. allowed
    out = result.stdout.strip()
    if not out:
        return ALLOW
    decision = json.loads(out).get("hookSpecificOutput", {}).get("permissionDecision")
    return {"deny": BLOCK, "ask": ASK, "allow": ALLOW, None: ALLOW}.get(decision, decision)


# --------------------------------------------------------------- renders


def rendered_matchers(runtime: str) -> dict[str, list[str | None]]:
    """script -> the matchers its tool-event hooks get in ``runtime``'s rendered config.

    Renders the real ``.agents`` tree with the runtime's renderer (pure; no files
    written), so this is what ``cps sync`` would commit.
    """
    agents = REPO / ".agents"
    ctx = RenderContext(repo_root=REPO, agents_dir=agents, runtime=runtime)
    pre = RUNTIMES[runtime].events["PreToolUse"]
    if runtime == "claude":
        groups = json.loads(next(iter(claude.render(HOOKS_JSON, ctx).values())))["hooks"][pre]
    elif runtime == "codex":
        groups = json.loads(next(iter(codex.render(HOOKS_JSON, ctx).values())))["hooks"][pre]
    elif runtime == "gemini":
        text = gemini.render(agents, ctx)[next(p for p in gemini.render(agents, ctx))]
        groups = json.loads(text)["hooks"][pre]
    elif runtime == "goose":
        files = goose.render(agents, ctx)
        text = next(t for p, t in files.items() if p.as_posix() == "hooks/hooks.json")
        groups = json.loads(text)["hooks"][pre]
    else:  # cursor: flat entries, one command each
        flat = json.loads(next(iter(cursor.render(HOOKS_JSON, ctx).values())))["hooks"][pre]
        groups = [{"matcher": e.get("matcher"), "hooks": [e]} for e in flat]
    out: dict[str, list[str | None]] = {}
    for group in groups:
        for handler in group["hooks"]:
            script = re.search(r"([\w-]+\.py)", handler["command"])
            assert script, handler
            out.setdefault(script.group(1), []).append(group.get("matcher"))
    return out
