"""Test helpers for the claude, codex, copilot and agentsmd adapters.

Owned by the adapters/anthropic-openai slice. It doesn't import the engine.
Regenerate golden files with ``CPS_UPDATE_GOLDEN=1 uv run pytest tests/adapters``.
"""

from __future__ import annotations

import importlib
import json
import os
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness.context import RenderContext

REPO = Path(__file__).resolve().parents[2]
ADAPTERS = REPO / "adapters"
GOLDEN = Path(__file__).resolve().parent / "golden"
FIXTURE = REPO / "tests" / "fixtures" / "agents_tree"
AGENTS = FIXTURE / ".agents"
CHECKED = "2026-11-27"

TOP_KEYS = {"name", "display", "detect", "docs", "unsupported", "also_reads", "project", "global"}
ENTRY_KEYS = {"kind", "source", "target", "renderer", "when", "mode"}
KINDS = {"link-dir", "link-file", "render", "copy"}


def load_adapter(name: str) -> dict[str, Any]:
    with (ADAPTERS / f"{name}.toml").open("rb") as fh:
        return tomllib.load(fh)


def _check_rel(path: Any, where: str) -> None:
    assert isinstance(path, str), f"{where}: not a string"
    assert path, f"{where}: empty"
    assert not path.startswith(("/", "~")), f"{where}: must be relative"
    assert ".." not in PurePosixPath(path).parts, f"{where}: must not climb with .."


def validate_adapter(name: str, data: dict[str, Any]) -> None:
    """Check an adapter TOML against docs/adapter-contract.md section 2."""
    assert set(data) <= TOP_KEYS, f"unknown keys {set(data) - TOP_KEYS}"
    assert data["name"] == name
    assert isinstance(data["display"], str)
    assert data["display"]
    assert data["detect"]
    assert all(isinstance(d, str) and d for d in data["detect"])
    assert data["docs"]
    for doc in data["docs"]:
        assert set(doc) == {"url", "checked"}
        assert doc["url"].startswith("https://")
        assert doc["checked"] == CHECKED
    assert all(isinstance(u, str) for u in data.get("unsupported", []))
    for scope in ("project", "global"):
        targets = []
        for i, entry in enumerate(data.get(scope, [])):
            where = f"{name}.{scope}[{i}]"
            assert set(entry) <= ENTRY_KEYS, f"{where}: unknown keys"
            assert entry["kind"] in KINDS, f"{where}: bad kind"
            _check_rel(entry["source"], f"{where}.source")
            _check_rel(entry["target"], f"{where}.target")
            assert entry["source"].startswith(".agents/"), f"{where}: source outside .agents"
            assert (FIXTURE / entry["source"]).exists(), f"{where}: fixture lacks the source"
            if entry["kind"] == "render":
                module = importlib.import_module(f"cps_harness.renderers.{entry['renderer']}")
                assert callable(module.render), f"{where}: renderer has no render()"
            else:
                assert "renderer" not in entry, f"{where}: renderer on a non-render entry"
            if "when" in entry:
                assert entry["when"] == "exists"
            if "mode" in entry:
                assert entry["mode"] == "dir-per-item"
                assert entry["kind"] in {"copy", "link-dir"}
            targets.append((entry["target"], entry["kind"]))
        links = [t for t, k in targets if k.startswith("link")]
        assert len(links) == len(set(links)), f"{name}.{scope}: two links share a target"


def ctx(runtime: str, root: Path = FIXTURE) -> RenderContext:
    return RenderContext(repo_root=root, agents_dir=root / ".agents", runtime=runtime)


def render(runtime: str, source: str, root: Path = FIXTURE) -> dict[PurePosixPath, str]:
    module = importlib.import_module(f"cps_harness.renderers.{runtime}")
    return module.render(root / source, ctx(runtime, root))


def assert_golden(runtime: str, group: str, outputs: dict[PurePosixPath, str]) -> None:
    """Compare outputs with tests/adapters/golden/<runtime>/<group>/."""
    folder = GOLDEN / runtime / group
    if os.environ.get("CPS_UPDATE_GOLDEN") == "1":
        for rel, text in outputs.items():
            dest = folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
    expected = {
        PurePosixPath(p.relative_to(folder).as_posix()): p.read_text(encoding="utf-8")
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }
    assert sorted(outputs) == sorted(expected), "rendered file set differs from golden"
    for rel, text in outputs.items():
        assert text == expected[rel], f"{runtime}/{group}/{rel} differs from golden"


def entries_snapshot(data: dict[str, Any]) -> str:
    """A stable JSON view of an adapter's entries, for the entries.json golden."""
    view = {scope: data.get(scope, []) for scope in ("project", "global")}
    return json.dumps(view, indent=2, sort_keys=True) + "\n"


def header_line(runtime: str, source_rel: str, comment: str = "<!-- {} -->") -> str:
    return ctx(runtime).header(source_rel, comment)


def assert_md_header_after_frontmatter(text: str, header: str) -> dict[str, Any]:
    """Contract section 3: the header is the first body line, after the frontmatter."""
    meta, body = frontmatter.split(text)
    assert body.splitlines()[0] == header
    assert text.count(header) == 1
    return meta
