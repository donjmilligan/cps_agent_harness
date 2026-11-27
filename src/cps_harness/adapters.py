"""Load and validate ``adapters/*.toml`` (docs/adapter-contract.md section 2)."""

from __future__ import annotations

import os
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness.merge.core import parse_keyspec

KINDS = ("link-dir", "link-file", "render", "copy", "merge-json", "merge-toml")
LINK_KINDS = frozenset({"link-dir", "link-file"})
#: Kinds that own named sub-entries inside a file the user also owns.
MERGE_KINDS = frozenset({"merge-json", "merge-toml"})
SCOPES = ("project", "global")

_TOP_KEYS = frozenset({"name", "display", "detect", "docs", "unsupported", "also_reads", *SCOPES})
_REQUIRED_TOP = ("name", "display")
_ENTRY_KEYS = frozenset({"kind", "source", "target", "renderer", "when", "mode", "keys"})
_REQUIRED_ENTRY = ("kind", "source", "target")
_RENDERER_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")

#: The repo root (project) or $HOME (global) as a file-style target (contract v1.1 b).
ROOT_TARGET = "."
ROOT_TARGET_KINDS = frozenset({"render", "copy"})

#: Contract v1.1 (e): each ``unsupported`` entry is ``<feature>[:<detail>]``.
#: ``permissions`` (``.agents/permissions.json``) is proposed in
#: docs/contract-changes/permissions.md.
FEATURES = frozenset(
    {
        "instructions",
        "agents",
        "skills",
        "commands",
        "rules",
        "hooks",
        "mcp",
        "recipes",
        "checks",
        "permissions",
    }
)
HOOK_EVENTS = frozenset(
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
_DETAIL_TOKEN = re.compile(r"^(\$ARGUMENTS|[a-z][a-z0-9-]{0,23})$")


class AdapterError(Exception):
    """An adapter file does not follow the contract."""


def cps_root() -> Path:
    """The cps checkout this module runs from (``src/cps_harness/..`` up two)."""
    return Path(__file__).resolve().parents[2]


def default_adapters_dir() -> Path:
    return cps_root() / "adapters"


@dataclass(frozen=True)
class EntrySpec:
    """One ``[[project]]`` or ``[[global]]`` table of one adapter."""

    adapter: str
    scope: str
    index: int
    kind: str
    source: str
    target: str
    renderer: str | None = None
    when: str | None = None
    mode: str | None = None
    keys: tuple[str, ...] = ()

    @property
    def key(self) -> tuple:
        """Identity used to dedupe the same entry declared by several adapters."""
        return (self.kind, self.source, self.target, self.renderer, self.when, self.mode, self.keys)

    @property
    def where(self) -> str:
        return f"adapters/{self.adapter}.toml [[{self.scope}]] #{self.index + 1}"

    def describe(self) -> str:
        extra = "".join(
            f" {k}={v}"
            for k, v in (
                ("renderer", self.renderer),
                ("when", self.when),
                ("mode", self.mode),
                ("keys", ",".join(self.keys)),
            )
            if v
        )
        return f"{self.kind} {self.source} -> {self.target}{extra}"


@dataclass(frozen=True)
class Adapter:
    name: str
    display: str
    path: Path
    detect: tuple[str, ...] = ()
    docs: tuple[dict[str, Any], ...] = ()
    unsupported: tuple[str, ...] = ()
    also_reads: tuple[str, ...] = ()
    entries: dict[str, tuple[EntrySpec, ...]] = field(default_factory=dict)

    def specs(self, scope: str) -> tuple[EntrySpec, ...]:
        return self.entries.get(scope, ())


def _clean_rel(value: Any, where: str, key: str, *, root_ok: bool = False) -> str:
    """A relative POSIX path. ``root_ok`` also allows ``.`` (the root itself)."""
    if not isinstance(value, str) or not value.strip():
        raise AdapterError(f"{where}: '{key}' must be a non-empty string")
    if value.startswith(("/", "~")) or "\\" in value:
        raise AdapterError(f"{where}: '{key}' must be a relative POSIX path, got {value!r}")
    parts = PurePosixPath(value).parts
    if ".." in parts:
        raise AdapterError(f"{where}: '{key}' must not contain '..', got {value!r}")
    if not parts and root_ok:
        return ROOT_TARGET
    clean = PurePosixPath(*parts).as_posix()
    if clean in {"", "."}:
        hint = " ('.' is allowed only as the target of render and copy)" if key == "target" else ""
        raise AdapterError(f"{where}: '{key}' must name a path below the root, got {value!r}{hint}")
    return clean


def unsupported_error(item: str) -> str | None:
    """Why ``item`` breaks the contract v1.1 vocabulary, or None if it is valid."""
    feature, sep, detail = item.partition(":")
    if feature not in FEATURES:
        return f"feature {feature!r} is not one of {', '.join(sorted(FEATURES))}"
    if not sep:
        return None
    if detail in HOOK_EVENTS or detail in {"global", "project"}:
        return None
    if feature == "hooks":
        return f"hooks detail {detail!r} must be a contract event name, global or project"
    if not _DETAIL_TOKEN.match(detail):
        return (
            f"detail {detail!r} must be a contract hook event, global, project, "
            "or a short lowercase token"
        )
    return None


def _parse_entry(raw: Any, adapter: str, scope: str, index: int) -> EntrySpec:
    where = f"adapters/{adapter}.toml [[{scope}]] #{index + 1}"
    if not isinstance(raw, dict):
        raise AdapterError(f"{where}: must be a table")
    unknown = sorted(set(raw) - _ENTRY_KEYS)
    if unknown:
        raise AdapterError(
            f"{where}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(sorted(_ENTRY_KEYS))}"
        )
    missing = [k for k in _REQUIRED_ENTRY if k not in raw]
    if missing:
        raise AdapterError(f"{where}: missing required key(s) {', '.join(missing)}")
    kind = raw["kind"]
    if kind not in KINDS:
        raise AdapterError(f"{where}: unknown kind {kind!r}; expected one of {', '.join(KINDS)}")
    source = _clean_rel(raw["source"], where, "source")
    if source == ".agents/config" or source.startswith(".agents/config/"):
        raise AdapterError(
            f"{where}: source {source!r} is project-owned config; cps never reads it"
        )
    if source == ".agents/evals" or source.startswith(".agents/evals/"):
        raise AdapterError(
            f"{where}: source {source!r} holds eval cases; only cps eval reads them"
        )
    target = _clean_rel(raw["target"], where, "target", root_ok=kind in ROOT_TARGET_KINDS)
    if scope == "project" and target != ROOT_TARGET and PurePosixPath(target).parts[0] == ".agents":
        raise AdapterError(f"{where}: target {target!r} is inside .agents/, the source tree")

    renderer = raw.get("renderer")
    if kind == "render":
        if not isinstance(renderer, str) or not _RENDERER_NAME.match(renderer):
            raise AdapterError(
                f"{where}: kind 'render' needs 'renderer' = a module name under "
                f"cps_harness.renderers, got {renderer!r}"
            )
    elif kind in MERGE_KINDS:
        if renderer is not None and (
            not isinstance(renderer, str) or not _RENDERER_NAME.match(renderer)
        ):
            raise AdapterError(f"{where}: 'renderer' must be a module name, got {renderer!r}")
    elif renderer is not None:
        raise AdapterError(f"{where}: 'renderer' is only valid with kinds render and merge-*")

    keys: tuple[str, ...] = ()
    if kind in MERGE_KINDS:
        raw_keys = raw.get("keys")
        if not isinstance(raw_keys, list) or not raw_keys:
            raise AdapterError(
                f"{where}: kind {kind!r} needs 'keys', a non-empty list of key specs "
                '(for example ["mcpServers"] or ["mcp_servers[name]"])'
            )
        for item in raw_keys:
            try:
                parse_keyspec(item)
            except ValueError as exc:
                raise AdapterError(f"{where}: {exc}") from exc
        if len(set(raw_keys)) != len(raw_keys):
            raise AdapterError(f"{where}: 'keys' lists a key spec twice")
        keys = tuple(raw_keys)
    elif "keys" in raw:
        raise AdapterError(f"{where}: 'keys' is only valid with kinds merge-json and merge-toml")

    when = raw.get("when")
    if when is not None and when != "exists":
        raise AdapterError(f"{where}: 'when' must be \"exists\", got {when!r}")
    mode = raw.get("mode")
    if mode is not None:
        if mode != "dir-per-item":
            raise AdapterError(f"{where}: 'mode' must be \"dir-per-item\", got {mode!r}")
        if kind not in {"copy", "link-dir"}:
            raise AdapterError(f"{where}: mode 'dir-per-item' is only valid for copy and link-dir")
    return EntrySpec(adapter, scope, index, kind, source, target, renderer, when, mode, keys)


def _str_list(raw: dict[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise AdapterError(f"{where}: '{key}' must be a list of strings")
    return tuple(value)


def parse_adapter(path: Path) -> Adapter:
    where = f"adapters/{path.name}"
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise AdapterError(f"{where}: invalid TOML: {exc}") from exc
    unknown = sorted(set(raw) - _TOP_KEYS)
    if unknown:
        raise AdapterError(
            f"{where}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(sorted(_TOP_KEYS))}"
        )
    missing = [k for k in _REQUIRED_TOP if k not in raw]
    if missing:
        raise AdapterError(f"{where}: missing required key(s) {', '.join(missing)}")
    name = raw["name"]
    if name != path.stem:
        raise AdapterError(f"{where}: name {name!r} must equal the file stem {path.stem!r}")
    if not isinstance(raw["display"], str):
        raise AdapterError(f"{where}: 'display' must be a string")
    docs = raw.get("docs", [])
    if not isinstance(docs, list) or not all(isinstance(d, dict) and "url" in d for d in docs):
        raise AdapterError(f"{where}: 'docs' must be a list of tables with a 'url'")
    unsupported = _str_list(raw, "unsupported", where)
    for item in unsupported:
        if problem := unsupported_error(item):
            raise AdapterError(f"{where}: unsupported entry {item!r}: {problem}")
    also_reads = _str_list(raw, "also_reads", where)
    for item in also_reads:
        rel = item.removeprefix("~/")
        _clean_rel(rel, where, "also_reads")
    entries: dict[str, tuple[EntrySpec, ...]] = {}
    for scope in SCOPES:
        tables = raw.get(scope, [])
        if not isinstance(tables, list):
            raise AdapterError(f"{where}: '{scope}' must be an array of tables ([[{scope}]])")
        entries[scope] = tuple(_parse_entry(t, name, scope, i) for i, t in enumerate(tables))
    return Adapter(
        name=name,
        display=raw["display"],
        path=path,
        detect=_str_list(raw, "detect", where),
        docs=tuple(docs),
        unsupported=unsupported,
        also_reads=also_reads,
        entries=entries,
    )


def load_adapters(directory: Path) -> list[Adapter]:
    if not directory.is_dir():
        raise AdapterError(f"adapters directory not found: {directory} (pass --adapters DIR)")
    return [parse_adapter(p) for p in sorted(directory.glob("*.toml"))]


def detect_hits(adapter: Adapter, repo: Path | None, home: Path) -> list[str]:
    """Detect rules that match. ``bin:x`` checks PATH, ``~/x`` checks $HOME only,
    any other path checks the repo and then $HOME."""
    hits = []
    for rule in adapter.detect:
        if rule.startswith("bin:"):
            if shutil.which(rule.removeprefix("bin:")):
                hits.append(rule)
            continue
        if rule.startswith("~/"):
            bases = [home]
            rel = rule.removeprefix("~/")
        else:
            bases = [b for b in (repo, home) if b is not None]
            rel = rule
        if any(os.path.lexists(base / rel) for base in bases):
            hits.append(rule)
    return hits


def is_detected(adapter: Adapter, repo: Path | None, home: Path) -> bool:
    """An adapter with no detect rules always applies (for example plain AGENTS.md)."""
    if not adapter.detect:
        return True
    return bool(detect_hits(adapter, repo, home))
