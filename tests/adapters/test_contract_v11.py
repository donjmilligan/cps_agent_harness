"""Contract v1.1 on the shipped renderers: (a) scope-aware paths, (g) extra hook keys.

Renders this repo's own ``.agents/`` (whose hooks.json carries ``onFailure``)
through every shipped adapter.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path, PurePosixPath

import pytest

from cps_harness.adapters import default_adapters_dir, load_adapters
from cps_harness.context import RenderContext

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / ".agents"
ADAPTERS = load_adapters(default_adapters_dir())


def _renders(scope: str) -> list[tuple[str, str, dict[PurePosixPath, str]]]:
    out = []
    for adapter in ADAPTERS:
        for spec in adapter.specs(scope):
            src = ROOT / spec.source
            # merge entries with a renderer run the same render() (their transport hook)
            if spec.renderer is None or not src.exists():
                continue
            ctx = RenderContext(
                repo_root=ROOT,
                agents_dir=AGENTS,
                runtime=adapter.name,
                scope=scope,  # type: ignore[arg-type]
                target_root=ROOT if scope == "project" else Path("/home/someone"),
            )
            module = importlib.import_module(f"cps_harness.renderers.{spec.renderer}")
            out.append((adapter.name, spec.target, module.render(src, ctx)))
    return out


PROJECT = _renders("project")
GLOBAL = _renders("global")


@pytest.mark.parametrize(
    ("runtime", "target", "outputs"), PROJECT, ids=[f"{r}:{t}" for r, t, _ in PROJECT]
)
def test_project_renders_hold_no_absolute_path(runtime, target, outputs):
    """Project output is committed: it must work in every clone (contract v1.1 a)."""
    leaks = [str(rel) for rel, text in outputs.items() if str(ROOT) in text]
    assert leaks == []


def test_global_hook_renders_name_absolute_scripts():
    hooks_dir = str(AGENTS / "hooks")
    by_runtime: dict[str, str] = {}
    for runtime, target, outputs in GLOBAL:
        for rel, text in outputs.items():
            if "hook" in f"{target}/{rel}":
                by_runtime[runtime] = by_runtime.get(runtime, "") + text
    assert {"codex", "cursor", "goose", "grok", "vibe"} <= set(by_runtime)
    for runtime, text in by_runtime.items():
        assert hooks_dir in text, runtime


def test_claude_project_hooks_use_the_project_dir_variable():
    outputs = dict(next(o for r, t, o in PROJECT if r == "claude" and t == ".claude" and o))
    settings = json.loads(outputs[PurePosixPath("settings.cps.json")])
    commands = [
        h["command"] for groups in settings["hooks"].values() for g in groups for h in g["hooks"]
    ]
    assert commands
    assert all(
        c.startswith('python3 "${CLAUDE_PROJECT_DIR}/.agents/hooks/') and c.endswith('.py"')
        for c in commands
    ), commands


def test_claude_passes_extra_hook_keys_through_and_others_ignore_them():
    """onFailure (contract v1.1 g) reaches Claude Code; renderers without it drop it."""
    spec = json.loads((AGENTS / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert any("onFailure" in h for h in spec["hooks"]), "fixture lost its onFailure entry"
    texts = {
        runtime: "".join(outputs.values())
        for runtime, target, outputs in PROJECT
        if any("hook" in str(rel) or "settings" in str(rel) for rel in outputs)
    }
    claude = json.loads(texts["claude"])["hooks"]["PreToolUse"]
    # all four guard entries: outbound x2, pre_commit, git (owner ruling "Block on crash only")
    assert [h.get("onFailure") for g in claude for h in g["hooks"]].count("block") == 4
    assert [r for r, text in texts.items() if "onFailure" in text] == ["claude"]
