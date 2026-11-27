"""Load and validate ``adapters/*.toml`` (docs/adapter-contract.md section 2)."""

from __future__ import annotations

import os
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

KINDS = ("link-dir", "link-file", "render", "copy")
LINK_KINDS = frozenset({"link-dir", "link-file"})
SCOPES = ("project", "global")

_TOP_KEYS = frozenset({"name", "display", "detect", "docs", "unsupported", *SCOPES})
_REQUIRED_TOP = ("name", "display")
_ENTRY_KEYS = frozenset({"kind", "source", "target", "renderer", "when", "mode"})
_REQUIRED_ENTRY = ("kind", "source", "target")
_RENDERER_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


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

    @property
    def key(self) -> tuple[str, str, str, str | None, str | None, str | None]:
        """Identity used to dedupe the same entry declared by several adapters."""
        return (self.kind, self.source, self.target, self.renderer, self.when, self.mode)

    @property
    def where(self) -> str:
        return f"adapters/{self.adapter}.toml [[{self.scope}]] #{self.index + 1}"

    def describe(self) -> str:
        extra = "".join(
            f" {k}={v}"
            for k, v in (("renderer", self.renderer), ("when", self.when), ("mode", self.mode))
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
    entries: dict[str, tuple[EntrySpec, ...]] = field(default_factory=dict)

    def specs(self, scope: str) -> tuple[EntrySpec, ...]:
        return self.entries.get(scope, ())


def _clean_rel(value: Any, where: str, key: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AdapterError(f"{where}: '{key}' must be a non-empty string")
    if value.startswith(("/", "~")) or "\\" in value:
        raise AdapterError(f"{where}: '{key}' must be a relative POSIX path, got {value!r}")
    parts = PurePosixPath(value).parts
    if ".." in parts:
        raise AdapterError(f"{where}: '{key}' must not contain '..', got {value!r}")
    clean = PurePosixPath(*parts).as_posix()
    if clean in {"", "."}:
        raise AdapterError(f"{where}: '{key}' must name a path below the root, got {value!r}")
    return clean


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
    target = _clean_rel(raw["target"], where, "target")
    if scope == "project" and PurePosixPath(target).parts[0] == ".agents":
        raise AdapterError(f"{where}: target {target!r} is inside .agents/, the source tree")

    renderer = raw.get("renderer")
    if kind == "render":
        if not isinstance(renderer, str) or not _RENDERER_NAME.match(renderer):
            raise AdapterError(
                f"{where}: kind 'render' needs 'renderer' = a module name under "
                f"cps_harness.renderers, got {renderer!r}"
            )
    elif renderer is not None:
        raise AdapterError(f"{where}: 'renderer' is only valid with kind 'render'")

    when = raw.get("when")
    if when is not None and when != "exists":
        raise AdapterError(f"{where}: 'when' must be \"exists\", got {when!r}")
    mode = raw.get("mode")
    if mode is not None:
        if mode != "dir-per-item":
            raise AdapterError(f"{where}: 'mode' must be \"dir-per-item\", got {mode!r}")
        if kind not in {"copy", "link-dir"}:
            raise AdapterError(f"{where}: mode 'dir-per-item' is only valid for copy and link-dir")
    return EntrySpec(adapter, scope, index, kind, source, target, renderer, when, mode)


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
        unsupported=_str_list(raw, "unsupported", where),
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
