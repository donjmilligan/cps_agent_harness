"""Golden stdin fixtures: one per hooks.json event per runtime that receives it.

Which runtime receives which event comes from that runtime's renderer
(``EVENTS`` / ``HOOK_EVENTS`` in ``src/cps_harness/renderers/``), so a renderer
that starts mapping a new event fails here until the fixture exists.

The second half checks the wiring the fixtures imply: in each runtime's
*rendered* config, the shell guards' matcher must fire for the tool name that
runtime really sends, and the guard scripts must recognise that tool name.
Cursor (``Shell``) and Gemini (``run_shell_command``) fail both today: the
renderers pass the regex matcher ``^(Bash|(developer__)?shell)$`` through
untranslated, and ``hooklib.SHELL_TOOL`` knows only Claude and goose names.
FINDINGS.md section 2 ("Matchers need translating per runtime") predicted
this; the fix is a contract change (a tool-name map per adapter), so these
stay strict xfails until the orchestrator rules on it.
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
    RUNTIMES,
    fixture_path,
    hook_events,
    payload,
    rendered_matchers,
    runtimes_for,
)

EXPECTED = sorted((rt.name, event) for event in hook_events() for rt in runtimes_for(event))
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}
UNTRANSLATED = (
    "the {rt} renderer passes the regex shell matcher through unchanged, so it never "
    "matches {tool!r}: the guards never run in {rt}. Needs a per-adapter tool-name map "
    "(contract change, FINDINGS #3)."
)
UNRECOGNISED = (
    "hooklib.SHELL_TOOL / git_guard.SHELL_TOOL_PATTERN accept only Bash and goose's shell, "
    "so a {rt} payload ({tool!r}) is ignored. Must change together with the hooks.json "
    "matcher (tests/hooks/test_hooks_json.py pins them equal)."
)
GAP_RUNTIMES = {"cursor", "gemini"}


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
    """goose payloads get goose's protocol; every other runtime here is Claude-shaped."""
    expected = hooklib.GOOSE if runtime == "goose" else hooklib.CLAUDE
    assert hooklib.runtime(payload(runtime, event, "/x")) == expected


def _xfail(runtime: str, reason: str) -> list[pytest.MarkDecorator]:
    if runtime not in GAP_RUNTIMES:
        return []
    tool = RUNTIMES[runtime].shell_tool
    return [pytest.mark.xfail(strict=True, reason=reason.format(rt=runtime, tool=tool))]


@pytest.mark.parametrize(
    ("runtime", "guard"),
    [
        pytest.param(rt, guard, id=f"{rt}-{guard}", marks=_xfail(rt, UNTRANSLATED))
        for rt in RUNTIMES
        for guard in GUARDS
    ],
)
def test_rendered_shell_matcher_fires_for_the_runtime_shell_tool(runtime: str, guard: str) -> None:
    matchers = rendered_matchers(runtime)[guard]
    tool = RUNTIMES[runtime].shell_tool
    assert any(m in (None, "", "*") or re.search(m, tool) for m in matchers), (matchers, tool)


@pytest.mark.parametrize(
    "runtime",
    [pytest.param(rt, marks=_xfail(rt, UNRECOGNISED)) for rt in RUNTIMES],
)
def test_guards_recognise_the_runtime_shell_tool(runtime: str) -> None:
    event = payload(runtime, "PreToolUse", "/x", "git status")
    assert hooklib.bash_command(event) == "git status"
