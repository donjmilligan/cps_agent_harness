"""Shared helpers for the IDE adapter tests (cursor, windsurf, cline, roo, kiro).

These tests don't import the engine. They load each adapter TOML with tomllib,
check it against docs/adapter-contract.md section 2, and call each renderer's
`render()` directly on the shared fixture tree.

Regenerate golden files with `CPS_UPDATE_GOLDEN=1 uv run pytest tests/adapters`.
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
FIXTURE = REPO / "tests" / "fixtures" / "agents_tree"
GOLDEN = Path(__file__).resolve().parent / "golden"
CHECKED = "2026-11-27"

EVENTS = frozenset(
    {
        "PreToolUse",
        "PostToolUse",
        "UserPromptSubmit",
        "SessionStart",
        "Stop",
        "SubagentStop",
        "Notification",
        "PreCompact",
        "SessionEnd",
    }
)
_TOP_KEYS = {"name", "display", "detect", "docs", "unsupported", "also_reads", "project", "global"}
_ENTRY_KEYS = {"kind", "source", "target", "renderer", "when", "mode", "keys"}
#: contract v1.2 (b) added the merge kinds; their `keys` is required, `renderer` optional
_MERGE_KINDS = {"merge-json", "merge-toml"}
_KINDS = {"link-dir", "link-file", "render", "copy", *_MERGE_KINDS}


def load_adapter(name: str) -> dict[str, Any]:
    with (ADAPTERS / f"{name}.toml").open("rb") as fh:
        return tomllib.load(fh)


def contract_errors(name: str, data: dict[str, Any]) -> list[str]:
    """Return every way `data` breaks the adapter contract (empty list = valid)."""
    errors: list[str] = []
    if unknown := set(data) - _TOP_KEYS:
        errors.append(f"unknown top-level keys {sorted(unknown)}")
    if data.get("name") != name:
        errors.append("name must equal the file stem")
    if not isinstance(data.get("display"), str) or not data["display"]:
        errors.append("display must be a non-empty string")
    detect = data.get("detect")
    if not detect or not all(isinstance(d, str) and d for d in detect):
        errors.append("detect must be a non-empty list of strings")
    docs = data.get("docs") or []
    if not docs:
        errors.append("docs must list at least one URL")
    for doc in docs:
        if set(doc) != {"url", "checked"}:
            errors.append(f"doc entry keys must be url+checked: {doc}")
        if not str(doc.get("url", "")).startswith("https://"):
            errors.append(f"doc url must be https: {doc}")
        if doc.get("checked") != CHECKED:
            errors.append(f"doc checked must be {CHECKED}: {doc}")
    unsupported = data.get("unsupported", [])
    if not all(isinstance(u, str) and u for u in unsupported):
        errors.append("unsupported must be a list of strings")
    for item in unsupported:
        feature, _, detail = item.partition(":")
        if feature == "hooks" and detail not in EVENTS | {"global"}:
            errors.append(f"unsupported hook {item!r} is not a contract event")
    for scope in ("project", "global"):
        for entry in data.get(scope, []):
            errors.extend(f"{scope}: {e}" for e in _entry_errors(entry))
    if not data.get("project"):
        errors.append("at least one [[project]] entry is required")
    return errors


def _entry_errors(entry: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if unknown := set(entry) - _ENTRY_KEYS:
        errors.append(f"unknown entry keys {sorted(unknown)} in {entry}")
    kind = entry.get("kind")
    if kind not in _KINDS:
        errors.append(f"bad kind {kind!r}")
    source = str(entry.get("source", ""))
    if not source.startswith(".agents"):
        errors.append(f"source must live under .agents: {source!r}")
    elif not (FIXTURE / source).exists():
        errors.append(f"source {source!r} is missing from the fixture tree")
    target = PurePosixPath(str(entry.get("target", "")))
    if not str(target) or target.is_absolute() or ".." in target.parts:
        errors.append(f"target must be a relative path inside the root: {target}")
    if kind in _MERGE_KINDS:
        keys = entry.get("keys")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            errors.append(f"a merge entry needs keys, a non-empty list of key specs: {entry}")
    elif "keys" in entry:
        errors.append(f"keys is valid on merge entries only: {entry}")
    if kind not in _MERGE_KINDS and (kind == "render") != ("renderer" in entry):
        errors.append(f"renderer is required for render entries only: {entry}")
    if "renderer" in entry:
        module = importlib.import_module(f"cps_harness.renderers.{entry['renderer']}")
        if not callable(getattr(module, "render", None)):
            errors.append(f"renderer {entry['renderer']} has no render()")
    if entry.get("when", "exists") != "exists":
        errors.append(f"bad when {entry['when']!r}")
    if "mode" in entry and (entry["mode"] != "dir-per-item" or kind not in {"copy", "link-dir"}):
        errors.append(f"bad mode in {entry}")
    return errors


def context(runtime: str, root: Path = FIXTURE) -> RenderContext:
    return RenderContext(repo_root=root, agents_dir=root / ".agents", runtime=runtime)


def write_source(root: Path, rel: str, text: str) -> Path:
    """Write one source file under root/.agents and return its folder."""
    path = root / ".agents" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path.parent


def global_render_errors(name: str) -> list[str]:
    """Global render entries must produce the same files as their project twins."""
    project = render_scope(name, "project")
    return [
        f"global {k} differs from the project render"
        for k, v in render_scope(name, "global").items()
        if project.get(k) != v
    ]


def render_scope(name: str, scope: str = "project") -> dict[str, str]:
    """Render every `render` entry of one scope. Keys are target-relative output paths."""
    data = load_adapter(name)
    out: dict[str, str] = {}
    for entry in data.get(scope, []):
        if entry["kind"] != "render":
            continue
        module = importlib.import_module(f"cps_harness.renderers.{entry['renderer']}")
        rendered = module.render(FIXTURE / entry["source"], context(name))
        for rel, text in rendered.items():
            key = (PurePosixPath(entry["target"]) / rel).as_posix()
            assert key not in out, f"two render entries write {key}"
            out[key] = text
    return out


def golden_mismatches(name: str, rendered: dict[str, str]) -> list[str]:
    """Compare `rendered` with tests/adapters/golden/<name>/. Rewrites it when
    CPS_UPDATE_GOLDEN=1."""
    root = GOLDEN / name
    if os.environ.get("CPS_UPDATE_GOLDEN") == "1":
        for old in sorted(root.rglob("*"), reverse=True) if root.exists() else []:
            if old.is_file():
                old.unlink()
        for rel, text in rendered.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    on_disk = {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in root.rglob("*")
        if p.is_file()
    }
    problems = [f"missing golden file {k}" for k in sorted(set(rendered) - set(on_disk))]
    problems += [f"stale golden file {k}" for k in sorted(set(on_disk) - set(rendered))]
    problems += [
        f"{k} differs from golden"
        for k in sorted(set(rendered) & set(on_disk))
        if rendered[k] != on_disk[k]
    ]
    return problems


def header_errors(name: str, rendered: dict[str, str]) -> list[str]:
    """Contract section 3: header after frontmatter for .md/.mdc, `# ` for YAML/TOML,
    none for JSON."""
    ctx = context(name)
    errors: list[str] = []
    for rel, text in rendered.items():
        if rel.endswith(".json"):
            json.loads(text)
            if "generated by cps" in text:
                errors.append(f"{rel}: JSON must carry no header")
            continue
        if rel.endswith((".md", ".mdc")):
            meta, body = frontmatter.split(text)
            if text.startswith("---\n") and not meta:
                errors.append(f"{rel}: unreadable frontmatter")
            first = body.splitlines()[0] if body else ""
            if not (
                first.startswith("<!-- generated by cps from .agents/") and first.endswith("-->")
            ):
                errors.append(f"{rel}: first line after frontmatter is not the header: {first!r}")
            continue
        first = text.splitlines()[0]
        expected = ctx.header("", "# {}").split(" from ")[0]
        if not first.startswith(expected + " from .agents/"):
            errors.append(f"{rel}: YAML/TOML must open with a '# ' header: {first!r}")
    return errors


def meta_of(text: str) -> dict[str, Any]:
    return frontmatter.split(text)[0]


def hook_coverage_errors(data: dict[str, Any], mapped: set[str]) -> list[str]:
    """Every contract event is either mapped by the renderer or listed as unsupported."""
    unsupported = {
        u.split(":", 1)[1] for u in data.get("unsupported", []) if u.startswith("hooks:")
    }
    errors = [
        f"{e} is neither mapped nor unsupported" for e in sorted(EVENTS - mapped - unsupported)
    ]
    errors += [f"{e} is both mapped and unsupported" for e in sorted(mapped & unsupported)]
    return errors
