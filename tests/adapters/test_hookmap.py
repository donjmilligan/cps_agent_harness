"""cps_harness.hookmap: the hook-matcher translation every hook renderer shares."""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath

import pytest

from cps_harness import hookmap
from cps_harness.context import RenderContext
from cps_harness.renderers import codex, cursor, gemini, goose

REPO = Path(__file__).resolve().parents[2]
#: The shell guards' matcher in .agents/hooks/hooks.json, written out by hand.
SHELL = "^(Bash|Shell|run_shell_command|(developer__)?shell)$"
MCP = "^mcp__.*([Ss]lack|[Cc]lick[Uu]p).*__"


@pytest.mark.parametrize(
    ("matcher", "names"),
    [
        (SHELL, ["Bash", "Shell", "run_shell_command", "shell", "developer__shell"]),
        ("^(Bash|Read)$", ["Bash", "Read"]),
        ("^Bash$", ["Bash"]),
        ("^(?:Edit|Write)$", ["Edit", "Write"]),
        ("^(a|b)(c|d)?$", ["a", "ac", "ad", "b", "bc", "bd"]),
        ("Bash|Read", ["Bash", "Read"]),
    ],
)
def test_closed_names_reads_the_finite_set(matcher: str, names: list[str]) -> None:
    assert hookmap.closed_names(matcher) == names


@pytest.mark.parametrize(
    "matcher",
    [MCP, "^Ba.h$", "^(Bash$", "^()$", "^Bash", "Bash$", "^[ab]$", "^(a|b)*$", "^a+$", "^\\w$"],
)
def test_open_or_broken_regexes_are_not_translated(matcher: str) -> None:
    assert hookmap.closed_names(matcher) is None
    assert hookmap.tool_names(matcher, {"Bash": "X"}) is None


@pytest.mark.parametrize("matcher", [None, "", "*"])
def test_match_all_is_left_to_the_renderer(matcher: str | None) -> None:
    assert hookmap.tool_names(matcher, {"Bash": "X"}) is None


def test_every_shell_spelling_folds_to_the_runtime_shell() -> None:
    assert hookmap.tool_names(SHELL, {"Bash": "Shell"}) == ["Shell"]
    assert hookmap.tool_names(SHELL, {}) == ["Bash"]  # a runtime that calls it Bash
    assert hookmap.tool_names("^(Bash|Read)$", {"Bash": "x", "Read": "y"}) == ["x", "y"]
    assert hookmap.tool_names("^(Bash|Glob)$", {"Bash": "x"}) == ["x", "Glob"]  # unmapped kept


def test_the_shell_matcher_is_the_one_in_hooks_json() -> None:
    """The tests above use the real matcher, so a change to it shows up here first."""
    spec = json.loads((REPO / ".agents" / "hooks" / "hooks.json").read_text())
    shell = {e["matcher"] for e in spec["hooks"] if e["command"] == "git_guard.py"}
    assert shell == {SHELL}


@pytest.mark.parametrize("runtime", sorted(hookmap.SHELL_TOOLS))
def test_the_shell_matcher_matches_every_runtime_shell(runtime: str) -> None:
    assert all(re.search(SHELL, name) for name in hookmap.SHELL_TOOLS[runtime])


@pytest.mark.parametrize(
    ("translate", "expected"),
    [
        (lambda m: cursor._matcher(m), "^(Shell)$"),
        (lambda m: gemini._matcher(m), "^(run_shell_command)$"),
        (lambda m: goose._matcher(m), "^(developer__)?(shell)$"),
        (lambda m: codex.map_matcher("PreToolUse", m), "^(?:Bash)$"),
    ],
    ids=["cursor", "gemini", "goose", "codex"],
)
def test_renderers_narrow_the_shell_matcher_and_keep_mcp_patterns(translate, expected) -> None:
    assert translate(SHELL) == expected
    assert translate(MCP) == MCP


def test_post_tool_regex_is_translated_too() -> None:
    assert cursor._matcher("^(Bash|Read)$") == "^(Shell|Read)$"
    assert gemini._matcher("^(Bash|Read)$") == "^(run_shell_command|read_file)$"


def test_codex_commands_carry_the_runtime(tmp_path: Path) -> None:
    hooks = tmp_path / ".agents" / "hooks"
    hooks.mkdir(parents=True)
    entry = {"event": "PreToolUse", "matcher": SHELL, "command": "g.py"}
    (hooks / "hooks.json").write_text(json.dumps({"hooks": [entry]}))
    ctx = RenderContext(repo_root=tmp_path, agents_dir=tmp_path / ".agents", runtime="codex")
    out = json.loads(codex.render(hooks / "hooks.json", ctx)[PurePosixPath("hooks.json")])
    handler = out["hooks"]["PreToolUse"][0]
    assert handler["matcher"] == "^(?:Bash)$"
    assert handler["hooks"][0]["command"].startswith("CPS_HOOK_RUNTIME=codex ")
