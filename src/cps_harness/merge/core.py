"""Key specs, sub-entry extraction, hashing and the per-entry reconcile table.

A merge entry names one or more **key specs**. Each spec addresses a container
inside the target document, and cps owns individual **sub-entries** of it, never
the container:

* ``"mcpServers"``, ``"mcp_servers"``, ``"mcp.servers"``, ``"hooks"``: a dotted
  path to a table / object. Its sub-entries are its keys (server names, hook
  event names).
* ``"mcp_servers[name]"``: a dotted path to an array of tables / objects whose
  sub-entries are identified by their ``name`` field (Mistral Vibe's
  ``[[mcp_servers]]``).

Everything here is pure: no I/O.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

_SEGMENT = r"[A-Za-z0-9_-]+"
_KEYSPEC = re.compile(rf"^(?P<path>{_SEGMENT}(?:\.{_SEGMENT})*)(?:\[(?P<field>{_SEGMENT})\])?$")

#: Per sub-entry outcomes of ``reconcile`` (see its docstring for the table).
WRITES = frozenset({"create", "restore", "update", "remove"})


class MergeError(Exception):
    """The target cannot be merged into safely; nothing is written."""


@dataclass(frozen=True)
class KeySpec:
    raw: str
    path: tuple[str, ...]
    id_field: str | None = None

    @property
    def is_list(self) -> bool:
        return self.id_field is not None


def parse_keyspec(raw: str) -> KeySpec:
    """``"a.b"`` or ``"a.b[field]"``. Raises ValueError on anything else."""
    match = _KEYSPEC.match(raw) if isinstance(raw, str) else None
    if not match:
        raise ValueError(
            f"key spec {raw!r} must be a dotted path of [A-Za-z0-9_-] segments, "
            'optionally ending in "[<id field>]"'
        )
    return KeySpec(raw, tuple(match["path"].split(".")), match["field"])


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def value_hash(value: Any) -> str:
    """sha256 of a sub-entry's parsed value: formatting and key order do not count."""
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def owned_digest(owned: Mapping[str, Mapping[str, str]]) -> str:
    """One sha256 for everything cps owns in a file (the manifest's ``sha256``)."""
    return hashlib.sha256(canonical(owned).encode("utf-8")).hexdigest()


def _container(doc: Any, spec: KeySpec, *, create: bool = False) -> Any:
    """The object at ``spec.path``; None if missing (unless ``create``)."""
    node = doc
    for depth, key in enumerate(spec.path):
        if not isinstance(node, dict):
            where = ".".join(spec.path[:depth]) or "the top level"
            raise MergeError(f"{where} is not a table/object, so {spec.raw} cannot be merged")
        if key not in node:
            if not create:
                return None
            node[key] = [] if (spec.is_list and depth == len(spec.path) - 1) else {}
        node = node[key]
    want = list if spec.is_list else dict
    if not isinstance(node, want):
        kind = "an array" if spec.is_list else "a table/object"
        raise MergeError(f"{spec.raw} is not {kind}, so cps cannot merge into it")
    return node


def sub_entries(doc: Any, spec: KeySpec) -> dict[str, Any]:
    """Name -> value of every addressable sub-entry under ``spec``, in document order.

    For a list spec, elements without a string id field are the user's and are
    not addressable (they are kept as they are). Two elements with one id are
    ambiguous, so the file is refused."""
    node = _container(doc, spec)
    if node is None:
        return {}
    if not spec.is_list:
        return dict(node)
    out: dict[str, Any] = {}
    for element in node:
        if not isinstance(element, dict) or not isinstance(element.get(spec.id_field), str):
            continue
        name = element[spec.id_field]
        if name in out:
            raise MergeError(f"{spec.raw}: two entries are named {name!r}")
        out[name] = element
    return out


def set_entry(doc: Any, spec: KeySpec, name: str, value: Any) -> None:
    """Replace sub-entry ``name`` in place (keeping its position) or append it."""
    node = _container(doc, spec, create=True)
    if not spec.is_list:
        node[name] = value
        return
    for index, element in enumerate(node):
        if isinstance(element, dict) and element.get(spec.id_field) == name:
            node[index] = value
            return
    node.append(value)


def delete_entry(doc: Any, spec: KeySpec, name: str) -> None:
    node = _container(doc, spec)
    if node is None:
        return
    if not spec.is_list:
        node.pop(name, None)
        return
    node[:] = [e for e in node if not (isinstance(e, dict) and e.get(spec.id_field) == name)]


def apply_ops(doc: Any, ops: list[Op]) -> Any:
    """A deep copy of ``doc`` with ``ops`` applied (the data the new file must parse to)."""
    out = copy.deepcopy(doc)
    for op in ops:
        if op.delete:
            delete_entry(out, op.spec, op.name)
        else:
            set_entry(out, op.spec, op.name, op.value)
    return out


@dataclass(frozen=True)
class Op:
    """One edit: set ``name`` to ``value`` (with TOML ``text`` to insert), or delete it."""

    spec: KeySpec
    name: str
    value: Any = None
    text: str | None = None
    delete: bool = False


@dataclass
class Desired:
    """What cps wants in one target: per key spec, name -> value (and TOML text)."""

    fmt: str  # "json" | "toml"
    keys: tuple[KeySpec, ...]
    values: dict[str, dict[str, Any]] = field(default_factory=dict)
    texts: dict[str, dict[str, str]] = field(default_factory=dict)

    def hashes(self) -> dict[str, dict[str, str]]:
        return {
            spec.raw: {n: value_hash(v) for n, v in self.values.get(spec.raw, {}).items()}
            for spec in self.keys
        }

    def digest(self) -> str:
        return owned_digest({k: v for k, v in self.hashes().items() if v})


@dataclass(frozen=True)
class Change:
    key: str
    name: str
    status: str  # create restore update remove ok same collision edited forget

    def target(self, shown: str) -> str:
        return f"{shown}#{self.key}.{self.name}"


def reconcile(
    current: dict[str, dict[str, Any]],
    desired: dict[str, dict[str, Any]],
    prior: Mapping[str, Mapping[str, str]],
) -> tuple[list[Change], dict[str, dict[str, str]]]:
    """Decide every sub-entry's fate. Returns (changes, the new owned hashes).

    ``current``: key -> name -> value in the target now. ``desired``: what the
    sources want. ``prior``: key -> name -> hash that cps recorded writing.

    ======================  =====================  =========  ==========
    recorded by cps         in the target now      wanted     status
    ======================  =====================  =========  ==========
    yes                     no                     yes        restore
    yes                     no                     no         forget
    yes                     changed since written  either     edited (kept, still owned)
    yes                     as written             same       ok
    yes                     as written             different  update
    yes                     as written             no         remove
    no                      no                     yes        create
    no                      equal to wanted        yes        same (not owned)
    no                      different              yes        collision (never touched)
    ======================  =====================  =========  ==========
    """
    changes: list[Change] = []
    owned: dict[str, dict[str, str]] = {}
    for key in dict.fromkeys([*desired, *prior]):
        have = current.get(key, {})
        want = desired.get(key, {})
        mine = prior.get(key, {})
        kept: dict[str, str] = {}
        for name in dict.fromkeys([*mine, *want]):
            recorded = mine.get(name)
            if recorded is not None:
                if name not in have:
                    status = "restore" if name in want else "forget"
                elif value_hash(have[name]) != recorded:
                    status = "edited"
                elif name not in want:
                    status = "remove"
                elif value_hash(want[name]) == recorded:
                    status = "ok"
                else:
                    status = "update"
            elif name not in have:
                status = "create"
            elif value_hash(have[name]) == value_hash(want[name]):
                status = "same"
            else:
                status = "collision"
            changes.append(Change(key, name, status))
            if status in {"create", "restore", "update", "ok"}:
                kept[name] = value_hash(want[name])
            elif status == "edited":
                kept[name] = recorded  # type: ignore[assignment]
        if kept:
            owned[key] = kept
    return changes, owned
