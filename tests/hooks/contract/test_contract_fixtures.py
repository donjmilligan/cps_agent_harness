"""Golden stdin fixtures: one per hooks.json event per runtime that receives it.

Which runtime receives which event comes from that runtime's renderer
(``EVENTS`` / ``HOOK_EVENTS`` in ``src/cps_harness/renderers/``), so a renderer
that starts mapping a new event fails here until the fixture exists.

The second half checks the wiring the fixtures imply: in each runtime's
*rendered* config, the shell guards' matcher must fire for the tool name that
runtime really sends, and the guard scripts must recognise that tool name.
Cursor (``Shell``) and Gemini (``run_shell_command``) used to fail both: the
renderers passed the regex matcher through untranslated, and
``hooklib.SHELL_TOOL`` knew only Claude and goose names (FINDINGS.md section 2,
"Matchers need translating per runtime"). ``cps_harness.hookmap`` now narrows
the matcher to each runtime's shell name, and ``hooklib.SHELL_TOOL`` accepts
all of them.
"""

from __future__ import annotations

import json
import re

import hooklib
import pytest
from contractkit import (
    CWD,
    FIXTURES,
    GUARDS,
    HOOKS_JSON,
    RUNTIMES,
    fixture_path,
    hook_events,
    payload,
    rendered_matchers,
    runtimes_for,
)
from hookkit import REPO

from cps_harness import hookmap
from cps_harness.context import RenderContext
from cps_harness.renderers import codex

EXPECTED = sorted((rt.name, event) for event in hook_events() for rt in runtimes_for(event))
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}


def test_every_runtime_event_pair_has_a_fixture_and_nothing_else() -> None:
    present = sorted((path.parent.name, path.stem) for path in FIXTURES.glob("*/*.json"))
    assert present == EXPECTED
    assert len(EXPECTED) >= 2 * len(hook_events())  # positive control: claude + goose at least


@pytest.mark.parametrize(("runtime", "event"), EXPECTED, ids=lambda v: str(v))
def test_fixture_names_the_event_the_way_the_runtime_does(runtime: str, event: str) -> None:
    data = json.loads(fixture_path(runtime, event).read_text())
    name = data.get("event") if runtime == "goose" else data.get("hook_event_name")
    assert name == RUNTIMES[runtime].events[event]
    assert CWD in fixture_path(runtime, event).read_text(), "the payload must carry a directory"
    if event in TOOL_EVENTS:
        assert data["tool_name"] == RUNTIMES[runtime].shell_tool
        assert payload(runtime, event, "/x", "echo hi")["tool_input"]["command"] == "echo hi"


@pytest.mark.parametrize(("runtime", "event"), EXPECTED, ids=lambda v: str(v))
def test_runtime_detection_picks_the_protocol_the_fixture_needs(runtime: str, event: str) -> None:
    """Each payload is answered in its own runtime's protocol (``hooklib.runtime``).

    Codex's SessionStart and SessionEnd carry no ``turn_id`` and read as Claude
    Code's, whose protocol Codex accepts for them; the rendered
    ``CPS_HOOK_RUNTIME=codex`` covers them anyway (next tests).
    """
    event_payload = payload(runtime, event, "/x")
    expected = runtime
    if runtime == "codex" and "turn_id" not in event_payload:
        expected = hooklib.CLAUDE
    assert hooklib.runtime(event_payload) == expected


def test_codex_turn_scoped_fixtures_carry_turn_id() -> None:
    """Positive control for the codex row above: the payload signal really is tested."""
    for event in ("PreToolUse", "PostToolUse", "Stop"):
        assert "turn_id" in payload("codex", event, "/x"), event
    assert "turn_id" not in payload("claude", "PreToolUse", "/x")  # absence-ok: the contrast


@pytest.mark.parametrize("forced", ["codex", "cursor", "gemini", "goose", "claude"])
def test_runtime_variable_overrides_the_payload(
    monkeypatch: pytest.MonkeyPatch, forced: str
) -> None:
    monkeypatch.setenv(hooklib.RUNTIME_VAR, forced)
    assert hooklib.runtime(payload("claude", "PreToolUse", "/x")) == forced


def test_rendered_codex_commands_name_their_runtime() -> None:
    """Every codex hook command sets CPS_HOOK_RUNTIME=codex, as contractkit.run assumes."""
    ctx = RenderContext(repo_root=REPO, agents_dir=REPO / ".agents", runtime="codex")
    hooks = json.loads(next(iter(codex.render(HOOKS_JSON, ctx).values())))["hooks"]
    commands = [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]]
    assert len(commands) >= 8
    assert all(c.startswith("CPS_HOOK_RUNTIME=codex ") for c in commands), commands


@pytest.mark.parametrize(
    ("runtime", "guard"),
    [pytest.param(rt, guard, id=f"{rt}-{guard}") for rt in RUNTIMES for guard in GUARDS],
)
def test_rendered_shell_matcher_fires_for_the_runtime_shell_tool(runtime: str, guard: str) -> None:
    matchers = rendered_matchers(runtime)[guard]
    tool = RUNTIMES[runtime].shell_tool
    assert any(m in (None, "", "*") or re.search(m, tool) for m in matchers), (matchers, tool)


@pytest.mark.parametrize("runtime", ["cursor", "gemini"])
def test_rendered_shell_matcher_is_narrowed_to_the_runtime(runtime: str) -> None:
    """The guards' matcher names only the runtime's own shell tool there."""
    tool = RUNTIMES[runtime].shell_tool
    for guard in GUARDS:
        assert f"^({tool})$" in rendered_matchers(runtime)[guard], guard


@pytest.mark.parametrize("runtime", list(RUNTIMES))
def test_guards_recognise_the_runtime_shell_tool(runtime: str) -> None:
    event = payload(runtime, "PreToolUse", "/x", "git status")
    assert hooklib.bash_command(event) == "git status"


def test_shell_tool_table_matches_the_fixtures() -> None:
    """hookmap's table of shell names agrees with the runtimes the fixtures model."""
    assert {rt: hookmap.SHELL_TOOLS[rt][0] for rt in RUNTIMES} == {
        rt.name: rt.shell_tool for rt in RUNTIMES.values()
    }
    for names in hookmap.SHELL_TOOLS.values():
        assert all(hooklib.SHELL_TOOL.match(name) for name in names), names
