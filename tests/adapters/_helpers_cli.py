"""Shared checks for the terminal-agent adapters (gemini, grok, qwen, opencode, amp, vibe, goose).

The engine is written in parallel, so nothing here imports it. Each adapter TOML is
validated against docs/adapter-contract.md section 2, and each ``render`` entry is
run directly on tests/fixtures/agents_tree and compared with golden files under
tests/adapters/golden/<runtime>/<scope>/<target>/.

Absolute paths to the fixture (hook commands) are written as ``<REPO>`` in the golden
files. Regenerate them with ``CPS_UPDATE_GOLDEN=1 uv run pytest tests/adapters``, then
review the diff.
"""

from __future__ import annotations

import importlib
import os
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import merge
from cps_harness.context import RenderContext

ROOT = Path(__file__).resolve().parents[2]
ADAPTERS = ROOT / "adapters"
FIXTURE = ROOT / "tests" / "fixtures" / "agents_tree"
GOLDEN = Path(__file__).resolve().parent / "golden"
RENDERERS = ROOT / "src" / "cps_harness" / "renderers"

KINDS = frozenset({"link-dir", "link-file", "render", "copy", "merge-json", "merge-toml"})
MERGE_KINDS = frozenset({"merge-json", "merge-toml"})
TOP_KEYS = frozenset({"name", "display", "detect", "docs", "unsupported", "also_reads", "project", "global"})
ENTRY_KEYS = frozenset({"kind", "source", "target", "renderer", "when", "mode", "keys"})
CHECKED = "2026-11-27"


def load(name: str) -> dict[str, Any]:
    with (ADAPTERS / f"{name}.toml").open("rb") as fh:
        return tomllib.load(fh)


def entries(adapter: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [(scope, e) for scope in ("project", "global") for e in adapter.get(scope, [])]


def _relative_ok(path: str) -> bool:
    pure = PurePosixPath(path)
    return bool(path) and not pure.is_absolute() and ".." not in pure.parts


def contract_errors(name: str, adapter: dict[str, Any]) -> list[str]:
    """Every way ``adapter`` breaks the frozen contract. Empty means valid."""
    errors: list[str] = []
    if unknown := set(adapter) - TOP_KEYS:
        errors.append(f"unknown top-level keys {sorted(unknown)}")
    if adapter.get("name") != name:
        errors.append(f"name {adapter.get('name')!r} != file stem {name!r}")
    if not isinstance(adapter.get("display"), str) or not adapter["display"]:
        errors.append("display must be a non-empty string")
    detect = adapter.get("detect")
    if not isinstance(detect, list) or not detect or not all(isinstance(d, str) for d in detect):
        errors.append("detect must be a non-empty list of strings")
    docs = adapter.get("docs")
    if not isinstance(docs, list) or not docs:
        errors.append("docs must be a non-empty list")
    else:
        for doc in docs:
            if set(doc) != {"url", "checked"} or not doc["url"].startswith("https://"):
                errors.append(f"bad docs entry {doc!r}")
            elif doc["checked"] != CHECKED:
                errors.append(f"{doc['url']} checked {doc['checked']!r}, want {CHECKED!r}")
    unsupported = adapter.get("unsupported", [])
    if not isinstance(unsupported, list) or not all(isinstance(u, str) for u in unsupported):
        errors.append("unsupported must be a list of strings")
    if not adapter.get("project") and not adapter.get("global"):
        errors.append("adapter has no project or global entries")
    seen: set[tuple[str, str]] = set()
    for scope, entry in entries(adapter):
        where = f"[[{scope}]] {entry.get('target')!r}"
        if unknown := set(entry) - ENTRY_KEYS:
            errors.append(f"{where}: unknown keys {sorted(unknown)}")
        kind = entry.get("kind")
        if kind not in KINDS:
            errors.append(f"{where}: kind {kind!r}")
        source, target = entry.get("source", ""), entry.get("target", "")
        if not _relative_ok(source) or PurePosixPath(source).parts[0] != ".agents":
            errors.append(f"{where}: source {source!r} must be a relative path under .agents")
        if not _relative_ok(target):
            errors.append(f"{where}: target must be a relative path")
        if kind == "render" and "renderer" not in entry:
            errors.append(f"{where}: renderer is required for render")
        if kind not in {"render", *MERGE_KINDS} and "renderer" in entry:
            errors.append(f"{where}: renderer is only for render and merge entries")
        if (kind in MERGE_KINDS) != bool(entry.get("keys")):
            errors.append(f"{where}: keys is required for merge entries and only for them")
        if "renderer" in entry and not (RENDERERS / f"{entry['renderer']}.py").is_file():
            errors.append(f"{where}: no module renderers/{entry['renderer']}.py")
        if entry.get("when", "exists") != "exists":
            errors.append(f"{where}: when must be 'exists'")
        if "mode" in entry and (
            entry["mode"] != "dir-per-item" or kind not in {"copy", "link-dir"}
        ):
            errors.append(f"{where}: mode dir-per-item applies only to copy and link-dir")
        if (scope, target) in seen and kind != "render":
            errors.append(f"{where}: two entries own the same target")
        seen.add((scope, target))
    return errors


def merged_text(name: str, scope: str, entry: dict[str, Any]) -> str | None:
    """What a merge entry writes into an empty target, from the fixture."""
    ctx = RenderContext(
        repo_root=FIXTURE, agents_dir=FIXTURE / ".agents", runtime=name, scope=scope
    )
    src = FIXTURE / entry["source"]
    if "renderer" in entry:
        module = importlib.import_module(f"cps_harness.renderers.{entry['renderer']}")
        outputs = list(module.render(src, ctx).values())
        assert len(outputs) <= 1, "a merge entry's renderer returns at most one file"
        text = outputs[0] if outputs else None
    else:
        text = src.read_text(encoding="utf-8")
    fmt = merge.FORMATS[entry["kind"]]
    keys = tuple(merge.parse_keyspec(k) for k in entry["keys"])
    marker = ctx.header(entry["source"], "# {}") if fmt == "toml" else None
    desired = merge.desired_from_text(fmt, text, keys, marker)
    return merge.plan_file(FIXTURE / ".no-such-merge-target", desired, {}).new_text


def render_all(name: str, adapter: dict[str, Any]) -> dict[str, str]:
    """Run every render entry on the fixture. Keys are '<scope>/<target>/<file>'.

    A merge entry contributes '<scope>/<target>': what it writes into an empty file."""
    out: dict[str, str] = {}
    for scope, entry in entries(adapter):
        if entry["kind"] in MERGE_KINDS:
            text = merged_text(name, scope, entry)
            if text is not None:
                out[f"{scope}/{entry['target']}"] = text.replace(str(FIXTURE), "<REPO>")
            continue
        if entry["kind"] != "render":
            continue
        src = FIXTURE / entry["source"]
        if not src.exists():
            continue
        ctx = RenderContext(
            repo_root=FIXTURE, agents_dir=FIXTURE / ".agents", runtime=name, scope=scope
        )
        module = importlib.import_module(f"cps_harness.renderers.{entry['renderer']}")
        for rel, text in module.render(src, ctx).items():
            key = f"{scope}/{entry['target']}/{rel}"
            assert key not in out, f"two render entries write {key}"
            out[key] = text.replace(str(FIXTURE), "<REPO>")
    return out


def golden_files(name: str) -> dict[str, str]:
    base = GOLDEN / name
    return {
        p.relative_to(base).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }


def check_golden(name: str) -> None:
    rendered = render_all(name, load(name))
    if os.environ.get("CPS_UPDATE_GOLDEN") == "1":
        for key, text in rendered.items():
            path = GOLDEN / name / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    golden = golden_files(name)
    assert sorted(rendered) == sorted(golden), "rendered file set differs from golden"
    for key, text in rendered.items():
        assert text == golden[key], f"{key} differs from golden"
