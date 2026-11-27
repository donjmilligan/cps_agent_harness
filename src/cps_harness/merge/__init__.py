"""The ``merge-json`` and ``merge-toml`` kinds (docs/adapter-contract.md section 2, v1.2).

A merge entry writes into a file the user also owns (``~/.codex/config.toml``,
``.gemini/settings.json``, ``~/.claude.json`` ...). cps owns only named
sub-entries under the entry's ``keys`` (MCP server names, hook event names),
records each one's hash in the manifest, and never touches anything else:

* a sub-entry cps wrote and the source dropped is removed;
* one the user edited is reported and kept;
* one the user added is never read for ownership, changed or removed; if it
  has the name cps wants, that is a **collision**, reported and left alone;
* a target that does not parse is refused and reported, never reset.

``plan_file`` is pure apart from reading the target; the engine writes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cps_harness.merge import jsonfile, tomlfile
from cps_harness.merge.core import (
    WRITES,
    Change,
    Desired,
    KeySpec,
    MergeError,
    Op,
    owned_digest,
    parse_keyspec,
    reconcile,
    sub_entries,
    value_hash,
)

__all__ = [
    "FORMATS",
    "WRITES",
    "Change",
    "Desired",
    "FilePlan",
    "KeySpec",
    "MergeError",
    "desired_from_text",
    "owned_digest",
    "parse_keyspec",
    "plan_file",
]

#: kind -> document format
FORMATS = {"merge-json": "json", "merge-toml": "toml"}
_MODULES = {"json": jsonfile, "toml": tomlfile}


def desired_from_text(
    fmt: str, text: str | None, keys: tuple[KeySpec, ...], marker: str | None = None
) -> Desired:
    """What cps wants, from a renderer's output (or the source file) in ``fmt``.

    ``text`` None (the renderer returned nothing) wants nothing: every owned
    sub-entry goes. A key the output lacks wants nothing for that key."""
    desired = Desired(fmt, keys, {k.raw: {} for k in keys}, {k.raw: {} for k in keys})
    if text is None:
        return desired
    doc = _MODULES[fmt].parse(text)
    for spec in keys:
        values = sub_entries(doc, spec)
        desired.values[spec.raw] = values
        if fmt == "toml":
            desired.texts[spec.raw] = {
                name: tomlfile.entry_text(text, spec, name, marker) for name in values
            }
    return desired


@dataclass
class FilePlan:
    changes: list[Change] = field(default_factory=list)
    owned: dict[str, dict[str, str]] = field(default_factory=dict)
    new_text: str | None = None  # None: nothing to write
    original: bytes | None = None  # the bytes read (None: the file did not exist)

    @property
    def exists(self) -> bool:
        return self.original is not None


def read_target(path: Path) -> bytes | None:
    if path.is_symlink():
        raise MergeError("is a symlink; cps merges only into a regular file, never through a link")
    if not path.exists():
        return None
    if not path.is_file():
        raise MergeError("is not a regular file")
    return path.read_bytes()


def plan_file(
    path: Path,
    desired: Desired,
    prior: Mapping[str, Mapping[str, str]],
    *,
    adopt_all: bool = False,
) -> FilePlan:
    """Read ``path`` and decide every sub-entry. Raises MergeError; never writes.

    ``prior`` is the manifest's ``owned`` map. ``adopt_all`` is the migration from
    a whole-file render cps wrote and nobody edited: every sub-entry under the
    keys counts as cps's."""
    original = read_target(path)
    try:
        text = original.decode("utf-8") if original is not None else ""
    except UnicodeDecodeError as exc:
        raise MergeError(f"is not UTF-8 text ({exc})") from exc
    module = _MODULES[desired.fmt]
    doc = module.parse(text)
    specs = {k.raw: k for k in desired.keys}
    for raw in prior:
        specs.setdefault(raw, parse_keyspec(raw))
    current = {raw: sub_entries(doc, spec) for raw, spec in specs.items()}
    if adopt_all:
        prior = {k.raw: {n: value_hash(v) for n, v in current[k.raw].items()} for k in desired.keys}
    changes, owned = reconcile(current, desired.values, prior)
    ops = []
    for change in changes:
        spec = specs[change.key]
        if change.status in {"create", "restore", "update"}:
            text_block = desired.texts.get(change.key, {}).get(change.name)
            ops.append(Op(spec, change.name, desired.values[change.key][change.name], text_block))
        elif change.status == "remove":
            ops.append(Op(spec, change.name, delete=True))
    plan = FilePlan(changes, owned, None, original)
    if ops:
        plan.new_text = module.edit(text, doc, ops)
    return plan


def parse_value(fmt: str, text: str) -> Any:
    """Parse a whole document in ``fmt`` (used to validate renderer output)."""
    return _MODULES[fmt].parse(text)
