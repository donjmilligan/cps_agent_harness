"""Shared pieces for tests/permissions: rendering a tree's permissions per runtime,
and reading the rendered files back with parsers written here, independent of
the renderers. Regenerate goldens with ``CPS_UPDATE_GOLDEN=1``."""

from __future__ import annotations

import importlib
import json
import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from cps_harness import permissions as perms
from cps_harness.context import RenderContext

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "agents_tree"
GOLDEN = REPO / "tests" / "adapters" / "golden"


@dataclass(frozen=True)
class Target:
    """Where a runtime's permissions are rendered from, and how to read them back."""

    runtime: str
    source: str  # relative to the repo root: ".agents" or ".agents/permissions.json"
    output: str  # the file under the entry's target that holds the rules
    scope: str  # the scope the golden is rendered in
    parse: Callable[[str], list[tuple[str, str]]]  # text -> [(canonical level, native)]
    effective: str = "strictest"  # how the runtime resolves one native at two levels


def _claude_like(key: str) -> Callable[[str], list[tuple[str, str]]]:
    def parse(text: str) -> list[tuple[str, str]]:
        block = json.loads(text).get(key, {})
        assert set(block) <= set(perms.LEVELS), block
        return [(level, native) for level in perms.LEVELS for native in block.get(level, [])]

    return parse


_CODEX_RULE = re.compile(
    r'^prefix_rule\(\n    pattern = (\[.*\]),\n    decision = "(\w+)",\n', re.MULTILINE
)
_CODEX_LEVELS = {"allow": "allow", "prompt": "ask", "forbidden": "deny"}


def parse_codex(text: str) -> list[tuple[str, str]]:
    found = [(_CODEX_LEVELS[d], json.dumps(json.loads(p))) for p, d in _CODEX_RULE.findall(text)]
    assert text.count("prefix_rule(") == len(found), "a prefix_rule the parser did not read"
    return found


def parse_cursor(text: str) -> list[tuple[str, str]]:
    block = json.loads(text)["permissions"]
    assert set(block) <= {"allow", "deny"}, f"Cursor has no other list: {sorted(block)}"
    return [(level, native) for level in ("allow", "deny") for native in block.get(level, [])]


_GEMINI_LEVELS = {"allow": "allow", "ask_user": "ask", "deny": "deny"}
_GEMINI_MATCH = ("mcpName", "toolName", "commandPrefix", "commandRegex", "argsPattern")


def parse_gemini(text: str) -> list[tuple[str, str]]:
    out = []
    for rule in tomllib.loads(text)["rule"]:
        fields = {k: rule[k] for k in _GEMINI_MATCH if k in rule}
        out.append((_GEMINI_LEVELS[rule["decision"]], json.dumps(fields, sort_keys=True)))
    return out


def gemini_priorities(text: str) -> dict[str, set[int]]:
    seen: dict[str, set[int]] = {}
    for rule in tomllib.loads(text)["rule"]:
        seen.setdefault(_GEMINI_LEVELS[rule["decision"]], set()).add(rule["priority"])
    return seen


def parse_grok(text: str) -> list[tuple[str, str]]:
    block = tomllib.loads(text).get("permission", {})
    return [(level, native) for level in perms.LEVELS for native in block.get(level, [])]


def parse_opencode(text: str) -> list[tuple[str, str]]:
    return [
        (e["effect"], f"{e['action']}\t{e['resource']}")
        for e in json.loads(text).get("permissions", [])
    ]


TARGETS = (
    Target("claude", ".agents", "settings.cps.json", "project", _claude_like("permissions")),
    Target("codex", ".agents/permissions.json", "cps.rules", "project", parse_codex),
    Target("cursor", ".agents/permissions.json", "cli.json", "project", parse_cursor),
    Target("gemini", ".agents/permissions.json", "cps.toml", "global", parse_gemini),
    Target("qwen", ".agents", "settings.json", "project", _claude_like("permissions")),
    Target("grok", ".agents", "config.toml", "project", parse_grok),
    Target("opencode", ".agents", "opencode.json", "project", parse_opencode, effective="last"),
)
BY_RUNTIME = {t.runtime: t for t in TARGETS}


def render(target: Target, root: Path = FIXTURE, scope: str | None = None) -> str | None:
    scope = scope or target.scope
    ctx = RenderContext(
        repo_root=root, agents_dir=root / ".agents", runtime=target.runtime, scope=scope
    )
    module = importlib.import_module(f"cps_harness.renderers.{target.runtime}")
    return module.render(root / target.source, ctx).get(PurePosixPath(target.output))


def translation(target: Target, root: Path = FIXTURE) -> perms.Translation:
    module = importlib.import_module(f"cps_harness.renderers.{target.runtime}")
    return module.permission_translation(perms.load(root / ".agents" / perms.FILE_NAME))


def effective_levels(target: Target, pairs: list[tuple[str, str]]) -> dict[str, str]:
    """native -> the level the runtime applies when the native appears more than once:
    the strictest for every runtime but OpenCode, where the last match wins."""
    out: dict[str, str] = {}
    for level, native in pairs:
        first = native not in out
        if first or target.effective == "last" or perms.RANK[level] > perms.RANK[out[native]]:
            out[native] = level
    return out


def assert_golden(runtime: str, text: str | None) -> None:
    """tests/adapters/golden/permissions/<runtime>/<file>: a folder of its own, since
    each runtime's golden folder holds exactly the files its adapter tests render."""
    target = BY_RUNTIME[runtime]
    path = GOLDEN / "permissions" / runtime / target.output
    if os.environ.get("CPS_UPDATE_GOLDEN") == "1" and text is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert text is not None, f"{runtime} rendered no {target.output}"
    assert text == path.read_text(encoding="utf-8"), f"{runtime} differs from {path}"
