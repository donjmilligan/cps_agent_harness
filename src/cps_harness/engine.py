"""Plan and apply adapter entries (docs/adapter-contract.md sections 2 to 4).

``build_plan`` turns the selected adapters' entries into concrete items: one
per path cps should own, with the bytes or link text it should hold. ``apply``
reconciles the disk with that plan through the manifest, and ``uninstall``
removes what the manifest owns.

Ownership rules, ported from goose_harness/install.sh:

* a path that exists and is not in the manifest is **foreign**: it is reported
  and never touched (unless it already holds exactly what cps would write);
* a manifest path whose bytes or link text changed since cps wrote it is
  **edited**: it is reported and kept;
* a manifest path that no adapter wants any more is pruned, if unchanged;
* nothing is ever written or removed through a folder that resolves inside the
  ``.agents/`` source tree;
* a ``render`` or ``copy`` entry may target ``.``, the root itself (contract
  v1.1 b). Its outputs are files at the root; the engine owns those files
  through the manifest and never owns, links or prunes the root;
* a ``merge-json`` or ``merge-toml`` entry owns named sub-entries inside a file
  the user also owns, never the file (``cps_harness.merge``). A sub-entry the
  user added is never changed or removed; one with a name cps wants is a
  **collision**; a target that does not parse is an error and is not written.

``adopt`` is the one way a foreign path (or a merge collision) becomes cps's:
the user's version is backed up under the state dir and recorded in the
manifest, and the next sync writes cps's. ``revert`` undoes everything the
manifest records: unchanged files, links and owned sub-entries go, adopted
backups come back, empty folders cps made go, and so does the ignore block
(docs/adopt-revert.md).
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import re
import secrets
import shutil
import tomllib
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from cps_harness import mcp, merge
from cps_harness.adapters import LINK_KINDS, MERGE_KINDS, ROOT_TARGET, Adapter, EntrySpec
from cps_harness.context import RenderContext
from cps_harness.manifest import (
    Adoption,
    Entry,
    Manifest,
    atomic_symlink,
    atomic_write,
    backups_root,
    sha256_bytes,
    sha256_text,
)
from cps_harness.merge.core import sub_entries, value_hash

RENDERER_PACKAGE = "cps_harness.renderers"


class CpsError(Exception):
    """A user-facing error that stops the command."""


class ConflictError(CpsError):
    """Two adapters want different things at the same path."""


class RendererError(CpsError):
    """A renderer is missing or failed."""


@dataclass(frozen=True)
class Scope:
    """Where entries are read from and written to.

    ``project``: base and source_root are the repo. ``global``: base is $HOME and
    source_root is the cps checkout (or ``--from``).
    """

    name: str
    base: Path
    source_root: Path
    manifest_path: Path

    @property
    def agents_dir(self) -> Path:
        return self.source_root / ".agents"

    def show(self, target: str) -> str:
        return f"~/{target}" if self.name == "global" else target


def make_scope(name: str, base: Path, source_root: Path, manifest_path: Path) -> Scope:
    return Scope(name, base.resolve(), source_root.resolve(), manifest_path)


# --------------------------------------------------------------------------- files


def ignored(name: str) -> bool:
    """Hidden files (.gitkeep, the manifest), caches and bytecode are never linked or copied."""
    return name.startswith(".") or name == "__pycache__" or name.endswith(".pyc")


def walk_files(root: Path) -> list[Path]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not ignored(d))
        out.extend(Path(dirpath) / f for f in sorted(filenames) if not ignored(f))
    return out


#: ``.agents/config/`` is project-owned (contract v1.1 i): never read, linked or pruned.
PROJECT_CONFIG = "config"
#: ``.agents/evals/`` is read only by ``cps eval`` (contract v1.2): no adapter sources it.
EVALS = "evals"
#: Top-level ``.agents/`` folders no render reads, so they never make one stale.
UNHASHED = frozenset({PROJECT_CONFIG, EVALS})


def tree_sha(path: Path) -> str:
    """sha256 of a file, or of a folder's (relative path, file sha) listing.

    For the whole ``.agents`` folder, ``config/`` and ``evals/`` are left out:
    editing project config or an eval case does not make a render stale."""
    if path.is_file():
        return sha256_bytes(path.read_bytes())
    files = walk_files(path)
    if path.name == ".agents":
        files = [f for f in files if f.relative_to(path).parts[0] not in UNHASHED]
    lines = [f"{f.relative_to(path).as_posix()}\0{sha256_bytes(f.read_bytes())}" for f in files]
    return sha256_text("\n".join(lines))


@dataclass(frozen=True)
class DiskState:
    kind: str  # missing | link | file | dir | other
    sha: str | None = None


def disk_state(path: Path) -> DiskState:
    if path.is_symlink():
        return DiskState("link", sha256_text(os.readlink(path)))
    if not path.exists():
        return DiskState("missing")
    if path.is_file():
        return DiskState("file", sha256_bytes(path.read_bytes()))
    if path.is_dir():
        return DiskState("dir")
    return DiskState("other")


def matches_entry(entry: Entry, state: DiskState) -> bool:
    """True when the path still holds exactly what cps recorded writing."""
    want = "link" if entry.kind in LINK_KINDS else "file"
    return state.kind == want and state.sha == entry.sha256


def is_under(path: str, ancestor: str) -> bool:
    return path == ancestor or path.startswith(ancestor.rstrip("/") + "/")


# --------------------------------------------------------------------------- plan


@dataclass
class Item:
    target: str
    kind: str
    source: str
    source_abs: Path
    runtimes: tuple[str, ...]
    origin: str
    link: str | None = None
    data: bytes | None = None
    file_mode: int | None = None
    source_sha: str | None = None
    entry_target: str = ""  # the adapter entry's target (a folder, the file itself, or ".")
    merge: merge.Desired | None = None  # merge-json / merge-toml: what cps wants inside

    @property
    def sha(self) -> str:
        if self.merge is not None:
            return self.merge.digest()
        if self.link is not None:
            return sha256_text(self.link)
        return sha256_bytes(self.data or b"")

    def same_as(self, path: Path, state: DiskState) -> bool:
        """Does an unowned path already hold what this item would write?"""
        if self.link is not None:
            return state.kind == "link" and Path(os.path.realpath(path)) == self.source_abs
        return state.kind == "file" and state.sha == self.sha


@dataclass
class Plan:
    scope: Scope
    selected: frozenset[str]
    known: frozenset[str]
    partial: bool
    items: dict[str, Item] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    #: (target, source) of entries whose renderer failed: their manifest paths are
    #: kept, not pruned. A root target (".") protects by source, not by folder.
    protected: list[tuple[str, str]] = field(default_factory=list)


RendererFn = Callable[[Path, RenderContext], dict[PurePosixPath, str]]


def load_renderer(name: str) -> RendererFn:
    modname = f"{RENDERER_PACKAGE}.{name}"
    try:
        module = importlib.import_module(modname)
    except ModuleNotFoundError as exc:
        if exc.name in {modname, RENDERER_PACKAGE}:
            raise RendererError(f"renderer {name!r} not found (no module {modname})") from exc
        raise RendererError(f"renderer {name!r} failed to import: {exc}") from exc
    except Exception as exc:
        raise RendererError(f"renderer {name!r} failed to import: {exc!r}") from exc
    render = getattr(module, "render", None)
    if not callable(render):
        raise RendererError(f"renderer module {modname} has no render(src, ctx) function")
    return render


def check_conflicts(adapters: Iterable[Adapter], scope: str) -> None:
    """Different entries for one target are a hard error, whatever is selected,
    when either is a link: a link owns its whole path. Several render or copy
    entries may write into one folder (kiro renders rules and commands into
    .kiro/steering); two of them writing the same file is caught per item in
    build_plan."""
    by_target: dict[str, list[EntrySpec]] = defaultdict(list)
    for adapter in adapters:
        for spec in adapter.specs(scope):
            by_target[spec.target].append(spec)
    for target, specs in sorted(by_target.items()):
        first = specs[0]
        for other in specs[1:]:
            if other.key != first.key and (first.kind in LINK_KINDS or other.kind in LINK_KINDS):
                raise ConflictError(
                    f"conflicting [[{scope}]] entries for target {target!r}: "
                    f"{first.adapter} wants '{first.describe()}' ({first.where}) but "
                    f"{other.adapter} wants '{other.describe()}' ({other.where})"
                )


def dedupe(adapters: Iterable[Adapter], scope: str) -> list[tuple[EntrySpec, tuple[str, ...]]]:
    """Merge identical entries (same kind, source, target, options) across adapters."""
    merged: dict[tuple, list[EntrySpec]] = {}
    for adapter in adapters:
        for spec in adapter.specs(scope):
            merged.setdefault(spec.key, []).append(spec)
    out = []
    for specs in merged.values():
        runtimes = tuple(sorted({s.adapter for s in specs}))
        primary = min(specs, key=lambda s: s.adapter)
        out.append((primary, runtimes))
    return sorted(out, key=lambda pair: pair[0].target)


def _link_text(source_abs: Path, target_abs: Path) -> str:
    """Relative link from the target's physical folder to the source."""
    return os.path.relpath(source_abs, target_abs.parent.resolve())


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _expand(spec: EntrySpec, runtimes: tuple[str, ...], plan: Plan) -> list[Item]:
    scope = plan.scope
    src = scope.source_root / spec.source
    tgt = PurePosixPath(spec.target)  # "." joins to bare names: files at the root

    def item(target: PurePosixPath, source: Path, **kw: object) -> Item:
        return Item(
            target=target.as_posix(),
            kind=spec.kind,
            source=_rel(source, scope.source_root),
            source_abs=source.resolve(),
            runtimes=runtimes,
            origin=spec.where,
            entry_target=spec.target,
            **kw,  # type: ignore[arg-type]
        )

    def link(target: PurePosixPath, source: Path) -> Item:
        text = _link_text(source.resolve(), scope.base / target)
        return item(target, source, link=text)

    def copy(target: PurePosixPath, source: Path) -> Item:
        data = source.read_bytes()
        return item(
            target,
            source,
            data=data,
            file_mode=source.stat().st_mode & 0o777,
            source_sha=sha256_bytes(data),
        )

    if not src.exists():
        if spec.when != "exists":
            plan.warnings.append(
                f"{spec.where}: source {spec.source} does not exist; skipped "
                f'(add when = "exists" if it is optional)'
            )
        return []

    if spec.kind == "link-dir":
        if not src.is_dir():
            plan.warnings.append(f"{spec.where}: link-dir source {spec.source} is not a folder")
            return []
        if spec.mode == "dir-per-item":
            return [
                link(tgt / child.name, child)
                for child in sorted(src.iterdir())
                if not ignored(child.name)
            ]
        return [link(tgt, src)]

    if spec.kind == "link-file":
        if not src.is_file():
            plan.warnings.append(f"{spec.where}: link-file source {spec.source} is not a file")
            return []
        return [link(tgt, src)]

    if spec.kind == "copy":
        if src.is_file():
            return [copy(tgt, src)]
        return [copy(tgt / f.relative_to(src).as_posix(), f) for f in walk_files(src)]

    ctx = RenderContext(
        repo_root=scope.source_root,
        agents_dir=scope.agents_dir,
        runtime=runtimes[0],
        scope="global" if scope.name == "global" else "project",
        target_root=scope.base,
    )
    if spec.kind in MERGE_KINDS:
        return [item(tgt, src, source_sha=tree_sha(src), merge=_desired(spec, src, ctx))]

    # render
    assert spec.renderer is not None
    outputs = _run_renderer(spec, src, ctx)
    source_sha = tree_sha(src)
    items = []
    for rel, text in sorted(outputs.items(), key=lambda kv: str(kv[0])):
        rel_path = PurePosixPath(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts or str(rel_path) in {"", "."}:
            raise RendererError(f"renderer {spec.renderer!r} returned a bad path {str(rel)!r}")
        if not isinstance(text, str):
            raise RendererError(f"renderer {spec.renderer!r} returned non-text for {rel_path}")
        items.append(
            item(
                tgt / rel_path,
                src,
                data=text.encode("utf-8"),
                file_mode=0o644,
                source_sha=source_sha,
            )
        )
    return items


def _run_renderer(spec: EntrySpec, src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    assert spec.renderer is not None
    render = load_renderer(spec.renderer)
    try:
        outputs = render(src, ctx)
    except Exception as exc:
        raise RendererError(f"renderer {spec.renderer!r} failed on {spec.source}: {exc!r}") from exc
    if not isinstance(outputs, dict):
        raise RendererError(
            f"renderer {spec.renderer!r} returned {type(outputs).__name__}, not dict"
        )
    return outputs


def _desired(spec: EntrySpec, src: Path, ctx: RenderContext) -> merge.Desired:
    """What a merge entry wants inside its target.

    With a renderer, its one output file is parsed in the target's format: the
    renderer that writes a runtime's project file also translates the MCP
    transports for the merge, so the two can't drift. Without one, the source
    file itself is the document (``.agents/mcp.json`` is already Claude's shape),
    with its servers scoped by :func:`cps_harness.mcp.document`."""
    fmt = merge.FORMATS[spec.kind]
    keys = tuple(merge.parse_keyspec(k) for k in spec.keys)
    if spec.renderer is not None:
        outputs = _run_renderer(spec, src, ctx)
        if len(outputs) > 1:
            raise RendererError(
                f"renderer {spec.renderer!r} returned {len(outputs)} files for {spec.kind} "
                f"{spec.target}; a merge entry takes exactly one"
            )
        text = next(iter(outputs.values())) if outputs else None
        origin = f"renderer {spec.renderer!r} output"
    elif src.is_file():
        # an mcp.json goes through the same scope rule as a renderer's servers:
        # relative launch paths become absolute in a global merge (cps_harness.mcp)
        if src.name == "mcp.json" and fmt == "json":
            text = mcp.document(src, ctx)
        else:
            text = src.read_text(encoding="utf-8")
        origin = spec.source
    else:
        raise RendererError(f"{spec.kind} source {spec.source} is not a file and has no renderer")
    marker = ctx.header(spec.source, "# {}") if fmt == "toml" else None
    try:
        return merge.desired_from_text(fmt, text, keys, marker)
    except merge.MergeError as exc:
        raise RendererError(f"{origin} for {spec.target}: {exc}") from exc


def build_plan(
    adapters: list[Adapter],
    scope: Scope,
    selected: Iterable[str],
    *,
    partial: bool = False,
) -> Plan:
    """Expand the selected adapters' entries for ``scope``.

    Raises ConflictError for two different entries (or items) at one path.
    A failing renderer is recorded in ``plan.errors`` and its target is
    protected from pruning; other entries still apply.
    """
    check_conflicts(adapters, scope.name)
    chosen = frozenset(selected)
    plan = Plan(scope, chosen, frozenset(a.name for a in adapters), partial)
    owners: dict[str, str] = {}
    for spec, runtimes in dedupe([a for a in adapters if a.name in chosen], scope.name):
        try:
            items = _expand(spec, runtimes, plan)
        except RendererError as exc:
            plan.errors.append(f"{spec.where}: {exc}")
            plan.protected.append((spec.target, spec.source))
            continue
        for it in items:
            if it.target in plan.items:
                raise ConflictError(
                    f"two entries write {scope.show(it.target)}: "
                    f"{owners[it.target]} and {spec.where}"
                )
            plan.items[it.target] = it
            owners[it.target] = spec.where
    for child in sorted(plan.items):
        for parent in (p.as_posix() for p in PurePosixPath(child).parents):
            if parent in plan.items:
                raise ConflictError(
                    f"{scope.show(child)} ({owners[child]}) is inside "
                    f"{scope.show(parent)} ({owners[parent]})"
                )
    return plan


# --------------------------------------------------------------------------- apply


@dataclass(frozen=True)
class Event:
    action: str  # create update remove ok same forget foreign edited error warning
    target: str
    detail: str = ""


CHANGES = frozenset({"create", "update", "remove", "adopt", "backup", "restore"})
PROBLEMS = frozenset({"foreign", "edited", "error", "warning", "collision"})


@dataclass
class Report:
    events: list[Event] = field(default_factory=list)

    def add(self, action: str, target: str, detail: str = "") -> None:
        self.events.append(Event(action, target, detail))

    @property
    def changes(self) -> int:
        return sum(e.action in CHANGES for e in self.events)

    @property
    def errors(self) -> int:
        return sum(e.action == "error" for e in self.events)


def _guard(scope: Scope, target: str) -> str | None:
    """Refuse a path whose folder resolves inside the .agents/ source tree."""
    parent = (scope.base / target).parent.resolve()
    agents = scope.agents_dir.resolve()
    if parent == agents or parent.is_relative_to(agents):
        return f"its folder resolves inside {agents} (the source tree); refusing to touch it"
    return None


def _prepare_parent(scope: Scope, manifest: Manifest, target: str, dry_run: bool) -> str | None:
    if problem := _guard(scope, target):
        return problem
    parent = (scope.base / target).parent
    missing = []
    probe = parent
    while not os.path.lexists(probe):
        missing.append(probe)
        probe = probe.parent
    if not probe.is_dir():
        return f"{probe} is not a folder"
    for d in reversed(missing):
        if not dry_run:
            d.mkdir()
        manifest.dirs.add(_rel(d, scope.base))
    return None


def _write(scope: Scope, item: Item) -> None:
    path = scope.base / item.target
    if item.link is not None:
        atomic_symlink(path, item.link)
    else:
        atomic_write(path, item.data or b"", item.file_mode)


def _record(
    plan: Plan, manifest: Manifest, item: Item, owned: dict[str, dict[str, str]] | None = None
) -> None:
    prior = manifest.entries.get(item.target)
    runtimes = set(item.runtimes)
    if prior is not None:
        runtimes |= {r for r in prior.runtimes if r not in plan.selected}
    manifest.entries[item.target] = Entry(
        target=item.target,
        kind=item.kind,
        runtime=min(runtimes),
        source=item.source,
        sha256=item.sha if owned is None else merge.owned_digest(owned),
        source_sha256=item.source_sha,
        runtimes=sorted(runtimes),
        owned=owned,
    )


def _describe(item: Item) -> str:
    return f"-> {item.link}" if item.link is not None else f"from {item.source}"


# --------------------------------------------------------------------------- merge

#: reconcile status -> (report action, detail)
MERGE_EVENTS: dict[str, tuple[str, str]] = {
    "create": ("create", "(merged from {source})"),
    "restore": ("create", "deleted since cps wrote it; merged again from {source}"),
    "update": ("update", "(merged from {source})"),
    "remove": ("remove", "(merged entry no source wants now)"),
    "ok": ("ok", ""),
    "same": ("same", "already holds what cps would write; not managed by cps"),
    "collision": (
        "collision",
        (
            "a user entry of this name differs from what cps would write; left alone "
            "(rename or remove yours to let cps manage the name)"
        ),
    ),
    "edited": ("edited", "changed since cps wrote it; not overwritten"),
    "forget": ("forget", "already gone"),
}


def merge_prior(entry: Entry | None, path: Path) -> tuple[dict[str, dict[str, str]], bool]:
    """(owned map, adopt_all) for a merge target.

    A target recorded as a whole-file render or copy that nobody edited was
    entirely cps's, so every sub-entry under the keys is adopted: this is how a
    project ``.codex/config.toml`` render becomes a merge without collisions."""
    if entry is None:
        return {}, False
    if entry.kind in MERGE_KINDS:
        return dict(entry.owned or {}), False
    return {}, entry.kind not in LINK_KINDS and matches_entry(entry, disk_state(path))


def empty_desired(entry: Entry) -> merge.Desired:
    """Want nothing: every clean owned sub-entry of ``entry`` is removed."""
    return merge.Desired(merge.FORMATS[entry.kind], ())


def _write_merged(scope: Scope, path: Path, fp: merge.FilePlan) -> None:
    if merge.read_target(path) != fp.original:
        raise merge.MergeError("changed while cps was merging; run the command again")
    if fp.exists:
        mode = path.stat().st_mode & 0o777
    else:  # a new user-level config file may later hold the user's own secrets
        mode = 0o600 if scope.name == "global" else 0o644
    assert fp.new_text is not None
    atomic_write(path, fp.new_text.encode("utf-8"), mode)


def _merge_into(
    scope: Scope,
    manifest: Manifest,
    target: str,
    desired: merge.Desired,
    report: Report,
    *,
    dry_run: bool,
    source: str,
) -> dict[str, dict[str, str]] | None:
    """Reconcile one merge target and write it. Returns the new owned map, or None
    on an error (the manifest entry is then left as it was)."""
    path = scope.base / target
    shown = scope.show(target)
    entry = manifest.entries.get(target)
    prior, adopt = merge_prior(entry, path)
    if entry is not None and entry.kind not in MERGE_KINDS and not adopt:
        report.add(
            "warning",
            shown,
            f"was a cps {entry.kind} and has changed since; cps now merges into it and "
            "treats every entry already in it as yours",
        )
    try:
        fp = merge.plan_file(path, desired, prior, adopt_all=adopt)
        if fp.new_text is not None:
            parent = (
                _prepare_parent(scope, manifest, target, dry_run)
                if not fp.exists
                else _guard(scope, target)
            )
            if parent:
                report.add("error", shown, parent)
                return None
            if not dry_run:
                _write_merged(scope, path, fp)
    except (merge.MergeError, OSError) as exc:
        report.add("error", shown, f"{exc}; not written (cps never resets a file it can't merge)")
        return None
    for change in fp.changes:
        action, detail = MERGE_EVENTS[change.status]
        report.add(action, change.target(shown), detail.format(source=source))
    return fp.owned


def _apply_merge(plan: Plan, manifest: Manifest, item: Item, report: Report, *, dry_run: bool):
    assert item.merge is not None
    entry = manifest.entries.get(item.target)
    owned = _merge_into(
        plan.scope, manifest, item.target, item.merge, report, dry_run=dry_run, source=item.source
    )
    if owned is None:
        if entry is not None:
            entry.runtimes = sorted({*entry.runtimes, *item.runtimes})
    elif owned:
        _record(plan, manifest, item, owned)
    else:
        manifest.entries.pop(item.target, None)


def _unmerge(scope: Scope, manifest: Manifest, target: str, report: Report, *, dry_run: bool):
    entry = manifest.entries[target]
    if manifest.adoptions(target):
        _unmerge_restoring(scope, manifest, target, report, dry_run=dry_run)
        return
    owned = _merge_into(
        scope,
        manifest,
        target,
        empty_desired(entry),
        report,
        dry_run=dry_run,
        source=entry.source,
    )
    if owned is None:
        return
    if owned:
        entry.owned = owned
        entry.sha256 = merge.owned_digest(owned)
    else:
        del manifest.entries[target]


# --------------------------------------------------------------------------- remove


def remove_owned(
    scope: Scope, manifest: Manifest, target: str, report: Report, *, dry_run: bool
) -> None:
    """Remove a manifest path if it is unchanged; keep and report it if edited.

    For a merge entry: remove cps's clean sub-entries; the file itself stays.
    A path cps adopted gets the user's backed-up version back once cps's is
    gone; if that backup is not on this machine, cps's version stays, as theirs."""
    entry = manifest.entries[target]
    if entry.kind in MERGE_KINDS:
        _unmerge(scope, manifest, target, report, dry_run=dry_run)
        return
    path = scope.base / target
    state = disk_state(path)
    shown = scope.show(target)
    adoption = next(iter(manifest.adoptions(target)), None)
    if adoption is not None and not os.path.lexists(backup_payload(adoption)):
        report.add(
            "warning",
            shown,
            f"backup {adoption.backup} is not on this machine, so your original can't come "
            "back; left what is there in place and stopped managing it",
        )
        del manifest.entries[target]
        manifest.adopted.remove(adoption)
        return
    if state.kind == "missing":
        report.add("forget", shown, "already gone")
        del manifest.entries[target]
        if adoption is not None:
            _restore_path(scope, manifest, adoption, report, dry_run=dry_run, freed=True)
        return
    if not matches_entry(entry, state):
        kept = f"; your original stays at {backup_payload(adoption)}" if adoption else ""
        report.add(
            "edited",
            shown,
            f"changed since cps wrote it; kept (delete it to let cps manage it){kept}",
        )
        return
    if problem := _guard(scope, target):
        report.add("error", shown, problem)
        return
    if not dry_run:
        path.unlink()
    report.add("remove", shown, f"({entry.kind})")
    del manifest.entries[target]
    if adoption is not None:
        _restore_path(scope, manifest, adoption, report, dry_run=dry_run, freed=True)


def remove_empty_dirs(scope: Scope, manifest: Manifest, report: Report, *, dry_run: bool) -> None:
    for d in sorted(manifest.dirs, key=lambda s: s.count("/"), reverse=True):
        path = scope.base / d
        if path.is_symlink() or not path.exists():
            manifest.dirs.discard(d)
            continue
        if path.is_dir() and not any(path.iterdir()):
            if not dry_run:
                path.rmdir()
            report.add("remove", scope.show(d) + "/", "(empty folder cps created)")
            manifest.dirs.discard(d)


def is_protected(plan: Plan, entry: Entry) -> bool:
    for target, source in plan.protected:
        if target == ROOT_TARGET:
            if entry.source == source:
                return True
        elif is_under(entry.target, target):
            return True
    return False


def keep_owners(plan: Plan, entry: Entry) -> list[str] | None:
    """None if the entry should be pruned; else the runtimes that still own it."""
    if is_protected(plan, entry):
        return entry.runtimes
    remaining = [r for r in entry.runtimes if r not in plan.selected]
    if any(r in plan.known for r in remaining):
        return remaining
    if remaining and plan.partial:
        return remaining
    return None


def save_manifest(scope: Scope, manifest: Manifest) -> None:
    if manifest.is_empty():
        if manifest.path.exists():
            manifest.delete()
        return
    if scope.name == "global":
        manifest.source_root = str(scope.source_root)
    manifest.save()


def apply(plan: Plan, manifest: Manifest, *, dry_run: bool = False) -> Report:
    scope = plan.scope
    report = Report()
    for message in plan.warnings:
        report.add("warning", "", message)
    for message in plan.errors:
        report.add("error", "", message)

    # Prune first, so a path that changes kind (a link becoming a folder) is free.
    for target in sorted(set(manifest.entries) - set(plan.items)):
        remaining = keep_owners(plan, manifest.entries[target])
        if remaining is not None:
            manifest.entries[target].runtimes = remaining
            continue
        remove_owned(scope, manifest, target, report, dry_run=dry_run)

    for target in sorted(plan.items):
        item = plan.items[target]
        if item.merge is not None:
            _apply_merge(plan, manifest, item, report, dry_run=dry_run)
            continue
        path = scope.base / target
        shown = scope.show(target)
        state = disk_state(path)
        entry = manifest.entries.get(target)

        if state.kind == "missing":
            if problem := _prepare_parent(scope, manifest, target, dry_run):
                report.add("error", shown, problem)
                continue
            if not dry_run:
                _write(scope, item)
            _record(plan, manifest, item)
            report.add("create", shown, _describe(item))
            continue

        if entry is None:
            if item.same_as(path, state):
                report.add("same", shown, "already holds what cps would write; not managed by cps")
            else:
                report.add("foreign", shown, "exists and is not managed by cps; left alone")
            continue

        if not matches_entry(entry, state):
            entry.runtimes = sorted({*entry.runtimes, *item.runtimes})
            report.add("edited", shown, "changed since cps wrote it; not overwritten")
            continue

        if state.sha == item.sha:
            _record(plan, manifest, item)
            report.add("ok", shown)
            continue

        if problem := _prepare_parent(scope, manifest, target, dry_run):
            report.add("error", shown, problem)
            continue
        if not dry_run:
            _write(scope, item)
        _record(plan, manifest, item)
        report.add("update", shown, _describe(item))

    remove_empty_dirs(scope, manifest, report, dry_run=dry_run)
    if scope.name == "project":
        sync_ignore(scope, manifest, report, dry_run=dry_run)
    if not dry_run:
        save_manifest(scope, manifest)
    return report


def uninstall(
    scope: Scope,
    manifest: Manifest,
    only: Iterable[str] | None = None,
    *,
    dry_run: bool = False,
) -> Report:
    """Remove manifest-owned paths that are unchanged. ``only`` limits it to runtimes."""
    report = Report()
    chosen = set(only) if only is not None else None
    for target in sorted(manifest.entries):
        entry = manifest.entries[target]
        if chosen is not None:
            remaining = [r for r in entry.runtimes if r not in chosen]
            if remaining:
                if not dry_run:
                    entry.runtimes = remaining
                continue
        remove_owned(scope, manifest, target, report, dry_run=dry_run)
    remove_empty_dirs(scope, manifest, report, dry_run=dry_run)
    if not dry_run:
        save_manifest(scope, manifest)
    return report


# --------------------------------------------------------------------------- adopt

#: The sidecar beside each backup: where it came from, for a human reading the state dir.
BACKUP_META = ".cps-backup.json"


def backup_payload(adoption: Adoption) -> Path:
    """The backed-up file, link or folder (``<state>/cps/backups/<id>/<name>``)."""
    return backups_root() / adoption.backup / PurePosixPath(adoption.target).name


def _payload_sha(path: Path, kind: str) -> str:
    if kind == "link":
        return sha256_text(os.readlink(path))
    if kind == "dir":  # every file, hidden ones too: this is the user's folder, not a source
        lines = []
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames.sort()
            for name in sorted(filenames):
                f = Path(dirpath) / name
                body = os.readlink(f) if f.is_symlink() else sha256_bytes(f.read_bytes())
                lines.append(f"{f.relative_to(path).as_posix()}\0{body}")
        return sha256_text("\n".join(lines))
    return sha256_bytes(path.read_bytes())


def _describe_path(path: Path, kind: str) -> str:
    if kind == "link":
        return f"your link -> {os.readlink(path)}"
    if kind == "dir":
        count = sum(len(files) for _, _, files in os.walk(path))
        return f"your folder ({count} file(s))"
    size = path.stat().st_size
    return f"your file ({size} bytes, sha256 {_payload_sha(path, kind)[:12]})"


def _make_backup(scope: Scope, manifest: Manifest, target: str, kind: str) -> tuple[str, Path]:
    """A new, empty backup folder with its sidecar. Returns (id, payload path).

    Folders are 0700: an adopted file may hold the user's secrets. For the
    global scope the state dirs this creates are recorded, so that removing the
    last of cps's global state removes them again."""
    root = backups_root()
    missing = []
    probe = root.parent
    while not probe.exists():
        missing.append(probe)
        probe = probe.parent
    if scope.name == "global" and missing:
        manifest.state_dirs = sorted({*manifest.state_dirs, *(str(p) for p in missing)})
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    while True:
        backup_id = secrets.token_hex(8)
        folder = root / backup_id
        try:
            folder.mkdir(mode=0o700)
            break
        except FileExistsError:
            continue
    meta = {
        "version": 1,
        "scope": scope.name,
        "base": str(scope.base),
        "target": target,
        "kind": kind,
    }
    atomic_write(
        folder / BACKUP_META,
        (json.dumps(meta, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        0o600,
    )
    return backup_id, folder / PurePosixPath(target).name


def _drop_backup(manifest: Manifest, adoption: Adoption, *, dry_run: bool) -> None:
    """Forget an adoption whose backup went back (or can't): remove its folder."""
    manifest.adopted.remove(adoption)
    if dry_run:
        return
    folder = backups_root() / adoption.backup
    (folder / BACKUP_META).unlink(missing_ok=True)
    payload = backup_payload(adoption)
    if adoption.kind == "merge":
        payload.unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        folder.rmdir()
    root = backups_root()
    for d in (root, root.parent):  # only ever removed when empty
        with contextlib.suppress(OSError):
            d.rmdir()


def _not_wanted(plan: Plan, target: str) -> str:
    scope = plan.scope
    for parent in (p.as_posix() for p in PurePosixPath(target).parents):
        if parent in plan.items:
            return (
                f"cps wants {scope.show(parent)} itself ({_describe(plan.items[parent])}), "
                "not a path inside it; adopt that"
            )
    inside = [t for t in plan.items if is_under(t, target) and t != target]
    if inside:
        return (
            f"cps wants {len(inside)} path(s) inside it, not the path itself; adopt them "
            f"one by one (e.g. {scope.show(inside[0])})"
        )
    hint = " (a renderer failed; see above)" if plan.errors else ""
    return f"no selected adapter wants this path{hint}; pick one with --runtime R or --all"


def adopt(
    plan: Plan,
    manifest: Manifest,
    target: str,
    names: Iterable[tuple[str, str]] | None = None,
    *,
    dry_run: bool = False,
) -> Report:
    """Back up the user's version of ``target`` and make it cps's.

    A path (file, link or folder) is moved into a backup and recorded as cps's;
    the next sync writes cps's version into the empty place. For a merge target,
    each **collision** (or only ``names``, as (key spec, name)) becomes an owned
    sub-entry recorded with the user's value hash, so the next sync replaces it;
    the whole file is copied to the backup first. Nothing else is touched, and
    nothing at all with ``dry_run``."""
    scope = plan.scope
    report = Report()
    for message in plan.errors:  # another entry's renderer: not this adoption's failure
        report.add("warning", "", message)
    shown = scope.show(target)
    item = plan.items.get(target)
    if item is None:
        report.add("error", shown, _not_wanted(plan, target))
        return report
    if problem := _guard(scope, target):
        report.add("error", shown, problem)
        return report
    if item.merge is not None:
        ok = _adopt_merge(plan, manifest, item, set(names or ()), report, dry_run=dry_run)
    elif names:
        report.add("error", shown, "#<key>.<name> picks a sub-entry of a merge target only")
        return report
    else:
        ok = _adopt_path(plan, manifest, item, report, dry_run=dry_run)
    if ok and not dry_run:
        save_manifest(scope, manifest)
    return report


def _adopt_path(plan: Plan, manifest: Manifest, item: Item, report: Report, *, dry_run: bool):
    scope = plan.scope
    target = item.target
    shown = scope.show(target)
    path = scope.base / target
    state = disk_state(path)
    entry = manifest.entries.get(target)
    if pending := manifest.adoptions(target):
        report.add(
            "error",
            shown,
            f"already adopted (backup {pending[0].backup}); run cps sync to write cps's version",
        )
        return False
    if state.kind == "missing":
        report.add("error", shown, "nothing there to adopt; cps sync writes it")
        return False
    if entry is not None:
        why = (
            "is already cps's; nothing to adopt"
            if matches_entry(entry, state)
            else "is cps's and was edited since cps wrote it, so it is not foreign; "
            "delete it to let cps write it again, or edit the source"
        )
        report.add("error", shown, why)
        return False
    if state.kind == "other":
        report.add("error", shown, "is not a file, link or folder; cps won't move it")
        return False
    if item.link is not None:
        replacement = f"link -> {item.link}"
    else:
        replacement = f"{len(item.data or b'')} bytes from {item.source}"
    report.add(
        "adopt",
        shown,
        f"({_describe_path(path, state.kind)}; the next cps sync replaces it with {replacement})",
    )
    if dry_run:
        report.add("backup", shown, f"to {backups_root()}/<new id>/{path.name} (moved)")
        return True
    sha = _payload_sha(path, state.kind)
    backup_id, payload = _make_backup(scope, manifest, target, state.kind)
    shutil.move(str(path), str(payload))
    report.add("backup", shown, f"to {payload} (moved; cps revert puts it back)")
    manifest.adopted.append(Adoption(target, backup_id, state.kind, sha))
    _record(plan, manifest, item)
    return True


_ABSENT = object()


def _differs(theirs: object, mine: object) -> str:
    if isinstance(theirs, dict) and isinstance(mine, dict):
        keys = sorted(k for k in {*theirs, *mine} if theirs.get(k, _ABSENT) != mine.get(k, _ABSENT))
        return ", ".join(map(str, keys))
    return "the whole value"


def _adopt_merge(
    plan: Plan,
    manifest: Manifest,
    item: Item,
    names: set[tuple[str, str]],
    report: Report,
    *,
    dry_run: bool,
) -> bool:
    assert item.merge is not None
    scope = plan.scope
    target = item.target
    shown = scope.show(target)
    path = scope.base / target
    entry = manifest.entries.get(target)
    prior, adopt_all = merge_prior(entry, path)
    try:
        fp = merge.plan_file(path, item.merge, prior, adopt_all=adopt_all)
    except (merge.MergeError, OSError) as exc:
        report.add("error", shown, f"{exc}; nothing adopted")
        return False
    status = {(c.key, c.name): c.status for c in fp.changes}
    chosen = [c for c in fp.changes if c.status == "collision"]
    if names:
        for key, name in sorted(names - {(c.key, c.name) for c in chosen}):
            why = status.get((key, name), "not an entry cps wants here")
            report.add("error", f"{shown}#{key}.{name}", f"is not a collision ({why})")
        if any((k, n) not in status or status[k, n] != "collision" for k, n in names):
            return False
        chosen = [c for c in chosen if (c.key, c.name) in names]
    if not chosen:
        report.add("error", shown, "no collision to adopt; cps sync already manages what it wants")
        return False
    assert fp.original is not None  # a collision needs an existing file
    doc = merge.parse_value(item.merge.fmt, fp.original.decode("utf-8"))
    current = {c.key: sub_entries(doc, merge.parse_keyspec(c.key)) for c in chosen}
    new_prior = {k: dict(v) for k, v in prior.items()}
    for c in chosen:
        new_prior.setdefault(c.key, {})[c.name] = value_hash(current[c.key][c.name])
    try:  # the next sync must be able to replace each one, or adopting is a trap
        trial = merge.plan_file(path, item.merge, new_prior)
    except merge.MergeError as exc:
        report.add("error", shown, f"cps sync could not then replace it ({exc}); nothing adopted")
        return False
    after = {(c.key, c.name): c.status for c in trial.changes}
    for c in chosen:
        assert after[c.key, c.name] == "update", after
        theirs = current[c.key][c.name]
        mine = item.merge.values[c.key][c.name]
        report.add(
            "adopt",
            f"{shown}#{c.key}.{c.name}",
            f"(your entry, sha256 {value_hash(theirs)[:12]}, differs from cps's in "
            f"{_differs(theirs, mine)}; the next cps sync replaces it with cps's from "
            f"{item.source})",
        )
    if dry_run:
        report.add("backup", shown, f"to {backups_root()}/<new id>/{path.name} (a copy)")
        return True
    backup_id, payload = _make_backup(scope, manifest, target, "merge")
    atomic_write(payload, fp.original, 0o600)
    report.add("backup", shown, f"to {payload} (a copy; cps revert puts your entries back)")
    picked: dict[str, list[str]] = defaultdict(list)
    for c in chosen:
        picked[c.key].append(c.name)
    manifest.adopted.append(
        Adoption(
            target,
            backup_id,
            "merge",
            sha256_bytes(fp.original),
            {k: sorted(v) for k, v in sorted(picked.items())},
        )
    )
    if entry is not None and entry.kind in MERGE_KINDS:
        entry.owned = new_prior
        entry.sha256 = merge.owned_digest(new_prior)
        entry.runtimes = sorted({*entry.runtimes, *item.runtimes})
    else:
        _record(plan, manifest, item, new_prior)
        manifest.entries[target].source_sha256 = None  # not merged yet
    return True


# --------------------------------------------------------------------------- restore


def _restore_path(
    scope: Scope,
    manifest: Manifest,
    adoption: Adoption,
    report: Report,
    *,
    dry_run: bool,
    freed: bool,
) -> None:
    """Move a backed-up file, link or folder back to its place, if the place is free."""
    path = scope.base / adoption.target
    shown = scope.show(adoption.target)
    payload = backup_payload(adoption)
    if not os.path.lexists(payload):
        report.add("warning", shown, f"backup {adoption.backup} is not on this machine ({payload})")
        manifest.adopted.remove(adoption)
        return
    if not freed and os.path.lexists(path):
        report.add(
            "warning", shown, f"is occupied, so your original stays at {payload}; move it by hand"
        )
        return
    if problem := _guard(scope, adoption.target):
        report.add("error", shown, problem)
        return
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(payload), str(path))
    word = "folder" if adoption.kind == "dir" else adoption.kind
    report.add("restore", shown, f"(your {word}, from backup {adoption.backup})")
    _drop_backup(manifest, adoption, dry_run=dry_run)


def _unmerge_restoring(
    scope: Scope, manifest: Manifest, target: str, report: Report, *, dry_run: bool
) -> None:
    """Unmerge a target with adopted sub-entries: put the user's values back.

    cps's clean sub-entries are removed, as in a plain unmerge; each adopted one
    that cps wrote and nobody edited since gets the user's value back from the
    backup (its TOML text exactly as the user wrote it). An edited one is kept,
    with its backup. Every other key in the file is left alone."""
    entry = manifest.entries[target]
    path = scope.base / target
    shown = scope.show(target)
    fmt = merge.FORMATS[entry.kind]
    prior = {k: dict(v) for k, v in (entry.owned or {}).items()}
    adoptions = manifest.adoptions(target)
    raws = list(dict.fromkeys([*prior, *(k for a in adoptions for k in a.names or {})]))
    specs = tuple(merge.parse_keyspec(k) for k in raws)
    values: dict[str, dict] = {k: {} for k in raws}
    texts: dict[str, dict[str, str]] = {k: {} for k in raws}
    origin: dict[tuple[str, str], Adoption] = {}
    unusable: list[Adoption] = []
    for a in adoptions:
        picked = a.names or {}
        try:
            text = backup_payload(a).read_text(encoding="utf-8")
            keys = tuple(merge.parse_keyspec(k) for k in picked)
            backup = merge.desired_from_text(fmt, text, keys)
        except (OSError, UnicodeDecodeError, merge.MergeError) as exc:
            report.add(
                "warning",
                shown,
                f"backup {a.backup} can't be read ({exc}); left cps's version of "
                f"{_names(picked)} in place and stopped managing it",
            )
            for k, ns in picked.items():
                for n in ns:
                    prior.get(k, {}).pop(n, None)
            unusable.append(a)
            continue
        for k, ns in picked.items():
            for n in ns:
                if n not in backup.values.get(k, {}):
                    report.add("warning", f"{shown}#{k}.{n}", f"is not in backup {a.backup}")
                    prior.get(k, {}).pop(n, None)
                    continue
                values[k][n] = backup.values[k][n]
                if n in backup.texts.get(k, {}):
                    texts[k][n] = backup.texts[k][n]
                origin[k, n] = a
    desired = merge.Desired(fmt, specs, values, texts)
    try:
        fp = merge.plan_file(path, desired, {k: v for k, v in prior.items() if v})
        if fp.new_text is not None:
            if problem := _guard(scope, target):
                report.add("error", shown, problem)
                return
            if not dry_run:
                _write_merged(scope, path, fp)
    except (merge.MergeError, OSError) as exc:
        report.add("error", shown, f"{exc}; not written (cps never resets a file it can't merge)")
        return
    edited: set[tuple[str, str]] = set()
    for change in fp.changes:
        where = change.target(shown)
        a = origin.get((change.key, change.name))
        if change.status == "edited":
            edited.add((change.key, change.name))
            kept = f"; your original stays in {backup_payload(a)}" if a else ""
            report.add("edited", where, f"changed since cps wrote it; kept{kept}")
        elif a is not None and change.status in {"update", "restore", "ok"}:
            report.add("restore", where, f"(your entry, from backup {a.backup})")
        elif a is not None:  # "same" / "collision": the user's value is there already
            report.add("same", where, "already holds your entry")
        else:
            action, detail = MERGE_EVENTS[change.status]
            report.add(action, where, detail.format(source=entry.source))
    for a in unusable:
        _drop_backup(manifest, a, dry_run=dry_run)
    for a in manifest.adoptions(target):
        keep = {k: [n for n in ns if (k, n) in edited] for k, ns in (a.names or {}).items()}
        keep = {k: ns for k, ns in keep.items() if ns}
        if keep:
            a.names = keep
        else:
            _drop_backup(manifest, a, dry_run=dry_run)
    owned = {
        k: {n: h for n, h in names.items() if (k, n) in edited} for k, names in fp.owned.items()
    }
    owned = {k: v for k, v in owned.items() if v}
    if owned:
        entry.owned = owned
        entry.sha256 = merge.owned_digest(owned)
    else:
        del manifest.entries[target]


def _names(picked: dict[str, list[str]]) -> str:
    return ", ".join(f"{k}.{n}" for k, ns in sorted(picked.items()) for n in ns)


# --------------------------------------------------------------------------- revert


def revert(scope: Scope, manifest: Manifest, *, dry_run: bool = False) -> Report:
    """Undo everything the manifest records (docs/adopt-revert.md).

    Every cps-owned file, link and merge sub-entry that is unchanged is removed;
    edited ones are kept and reported. Adopted backups come back. Empty
    folders cps created are removed, and in a project so is the ignore block.
    The user's keys in merge targets, and ``.agents/`` itself, are never touched.
    What can't be undone stays in the manifest, so running revert again after
    dealing with it finishes the job."""
    report = Report()
    for target in sorted(manifest.entries):
        remove_owned(scope, manifest, target, report, dry_run=dry_run)
    for adoption in list(manifest.adopted):  # a backup whose entry is gone already
        if adoption.target in manifest.entries:
            continue
        if adoption.kind == "merge":
            report.add(
                "warning",
                scope.show(adoption.target),
                f"cps owns nothing in it any more; your original stays at "
                f"{backup_payload(adoption)}",
            )
            continue
        _restore_path(scope, manifest, adoption, report, dry_run=dry_run, freed=False)
    remove_empty_dirs(scope, manifest, report, dry_run=dry_run)
    if scope.name == "project":
        remove_ignore(scope, manifest, report, dry_run=dry_run)
    if not dry_run:
        save_manifest(scope, manifest)
    return report


# --------------------------------------------------------------------------- ignore

#: Repo-root cps settings, beside ``.cps-lint.toml``. Not under ``.agents/``:
#: changing a setting there would mark every whole-``.agents`` render stale.
CONFIG_FILE = ".cps.toml"
CONFIG_KEYS = frozenset({"ignore"})
IGNORE_MODES = ("none", "gitignore", "exclude")
BLOCK_START = "# >>> cps managed"
BLOCK_END = "# <<< cps managed"


def read_config(base: Path) -> dict[str, object]:
    """``<repo>/.cps.toml``; empty if it is absent. Raises CpsError if it is wrong."""
    path = base / CONFIG_FILE
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise CpsError(f"{CONFIG_FILE} does not parse ({exc})") from exc
    if unknown := sorted(set(data) - CONFIG_KEYS):
        raise CpsError(f"{CONFIG_FILE}: unknown key(s) {', '.join(unknown)} (known: ignore)")
    mode = data.get("ignore", "none")
    if mode not in IGNORE_MODES:
        raise CpsError(
            f"{CONFIG_FILE}: ignore = {mode!r}; use one of {', '.join(map(repr, IGNORE_MODES))}"
        )
    return data


def ignore_mode(base: Path) -> str:
    return str(read_config(base).get("ignore", "none"))


def git_exclude(base: Path) -> tuple[Path, str] | None:
    """(``info/exclude`` of the git checkout holding ``base``, ``base``'s path in it).

    Read from ``.git`` itself, without running git: a ``.git`` folder, or a
    ``.git`` file (a worktree or submodule) whose ``gitdir`` may name a
    ``commondir``. ``info/exclude`` lives in the common dir, so every worktree of
    a repo shares it. None when there is no checkout, or the git dir named has no
    ``HEAD`` (cps never writes into something that isn't a git dir)."""
    probe = base
    while True:
        dotgit = probe / ".git"
        if dotgit.is_dir():
            common = dotgit
            break
        if dotgit.is_file():
            match = re.match(r"gitdir:\s*(.+)", dotgit.read_text(encoding="utf-8").strip())
            if not match:
                return None
            gitdir = (probe / match[1].strip()).resolve()
            pointer = gitdir / "commondir"
            if pointer.is_file():
                common = (gitdir / pointer.read_text(encoding="utf-8").strip()).resolve()
            else:
                common = gitdir
            break
        if probe.parent == probe:
            return None
        probe = probe.parent
    if not (common / "HEAD").is_file():
        return None
    prefix = base.relative_to(probe).as_posix()
    return common / "info" / "exclude", "" if prefix == "." else prefix


def _ignore_file(scope: Scope, mode: str) -> tuple[Path, str, str]:
    """(path, how to show it, prefix for the patterns). Raises CpsError."""
    if mode == "gitignore":
        return scope.base / ".gitignore", ".gitignore", ""
    found = git_exclude(scope.base)
    if found is None:
        raise CpsError(f'ignore = "exclude" needs a git checkout at {scope.base}; none found')
    path, prefix = found
    return path, os.path.relpath(path, scope.base), prefix


def ignore_paths(scope: Scope, manifest: Manifest) -> list[str]:
    """What the block lists: every cps-owned file and link, plus the manifest.

    A merge target is the user's file, so it is never ignored. The manifest
    describes files that are now local to this checkout, so it is local too."""
    paths = [t for t, e in manifest.entries.items() if e.kind not in MERGE_KINDS]
    if paths:
        paths.append(_rel(manifest.path, scope.base))
    return sorted(paths)


def _pattern(path: str, prefix: str) -> str:
    """An anchored gitignore pattern for exactly ``path``: ``/CLAUDE.md`` never
    ignores a ``docs/CLAUDE.md``. Glob characters are escaped, and so are
    trailing spaces (git drops them otherwise)."""
    full = f"{prefix}/{path}" if prefix else path
    escaped = re.sub(r"([\\*?\[])", r"\\\1", full)
    stripped = escaped.rstrip(" ")
    return "/" + stripped + "\\ " * (len(escaped) - len(stripped))


def block_lines(paths: list[str], mode: str, prefix: str) -> list[str]:
    return [
        BLOCK_START,
        f'# Written by cps sync (ignore = "{mode}" in {CONFIG_FILE}). Edit outside this block.',
        *(_pattern(p, prefix) for p in paths),
        BLOCK_END,
    ]


def edit_ignore_text(text: str, block: list[str] | None) -> str:
    """``text`` with the cps block set to ``block`` (None: removed).

    Every line outside the markers is kept byte for byte. An existing block is
    replaced where it stands (extra blocks are dropped); a new one is appended.
    A marker without its partner raises CpsError: cps won't guess where the
    block ends."""
    lines = text.splitlines(keepends=True)
    spans: list[tuple[int, int]] = []
    start: int | None = None
    for i, line in enumerate(lines):
        mark = line.strip()
        if mark == BLOCK_START:
            if start is not None:
                raise CpsError(f"line {i + 1}: a second {BLOCK_START!r} before {BLOCK_END!r}")
            start = i
        elif mark == BLOCK_END:
            if start is None:
                raise CpsError(f"line {i + 1}: {BLOCK_END!r} without {BLOCK_START!r}")
            spans.append((start, i))
            start = None
    if start is not None:
        raise CpsError(f"line {start + 1}: {BLOCK_START!r} has no {BLOCK_END!r}")
    new = [line + "\n" for line in block] if block is not None else []
    out: list[str] = []
    index = 0
    for n, (first, last) in enumerate(spans):
        out.extend(lines[index:first])
        if n == 0:
            out.extend(new)
        index = last + 1
    out.extend(lines[index:])
    if not spans and new:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] += "\n"
        out.extend(new)
    return "".join(out)


@dataclass
class IgnoreEdit:
    path: Path
    shown: str
    exists: bool
    text: str
    new: str


def plan_ignore(scope: Scope, manifest: Manifest, mode: str, *, remove: bool) -> IgnoreEdit:
    """What the ignore file for ``mode`` holds and should hold. Raises CpsError."""
    path, shown, prefix = _ignore_file(scope, mode)
    if path.is_symlink() or (os.path.lexists(path) and not path.is_file()):
        raise CpsError(f"{shown} is not a regular file; cps never writes through a link")
    exists = path.is_file()
    text = path.read_text(encoding="utf-8") if exists else ""
    paths = [] if remove else ignore_paths(scope, manifest)
    block = block_lines(paths, mode, prefix) if paths else None
    try:
        new = edit_ignore_text(text, block)
    except CpsError as exc:
        raise CpsError(f"{shown}: {exc}; fix the cps managed block by hand") from exc
    return IgnoreEdit(path, shown, exists, text, new)


def _write_ignore(edit: IgnoreEdit, *, created: bool, dry_run: bool) -> str:
    """Write (or delete) the ignore file; returns the report action."""
    if created and edit.new == "":
        if not dry_run:
            edit.path.unlink(missing_ok=True)
        return "remove"
    if not dry_run:
        edit.path.parent.mkdir(parents=True, exist_ok=True)
        mode = edit.path.stat().st_mode & 0o777 if edit.exists else 0o644
        atomic_write(edit.path, edit.new.encode("utf-8"), mode)
    return "update" if edit.exists else "create"


def _strip_ignore(
    scope: Scope, manifest: Manifest, mode: str, report: Report, *, dry_run: bool
) -> None:
    recorded = manifest.ignore or {}
    created = bool(recorded.get("created")) and recorded.get("mode") == mode
    try:
        edit = plan_ignore(scope, manifest, mode, remove=True)
    except CpsError as exc:
        if mode == "exclude" and git_exclude(scope.base) is None:
            return  # no checkout, so no block to strip
        report.add("error", "", str(exc))
        return
    if edit.new != edit.text:
        action = _write_ignore(edit, created=created, dry_run=dry_run)
        detail = "(cps created it for its block)" if action == "remove" else "(cps managed block)"
        report.add("remove" if action == "remove" else "update", edit.shown, detail)


def sync_ignore(scope: Scope, manifest: Manifest, report: Report, *, dry_run: bool) -> None:
    """Keep the ignore block in step with the manifest (``ignore`` in ``.cps.toml``).

    ``none`` (the default: generated files are committed, contract v1.1 j) writes
    nothing and removes a block an earlier mode left. Called at the end of
    every project sync, so the block always lists what the manifest owns."""
    recorded = manifest.ignore
    try:
        mode = ignore_mode(scope.base)
    except CpsError as exc:
        report.add("error", CONFIG_FILE, str(exc))
        return
    if recorded is not None and recorded.get("mode") != mode:
        _strip_ignore(scope, manifest, str(recorded.get("mode")), report, dry_run=dry_run)
        manifest.ignore = recorded = None
    if mode == "none":
        return
    try:
        edit = plan_ignore(scope, manifest, mode, remove=False)
    except CpsError as exc:
        report.add("error", "", str(exc))
        return
    created = bool(recorded.get("created")) if recorded is not None else not edit.exists
    if edit.new != edit.text:
        action = _write_ignore(edit, created=created, dry_run=dry_run)
        listed = len(ignore_paths(scope, manifest))
        report.add(action, edit.shown, f"(cps managed block, {listed} path(s))")
    manifest.ignore = {"mode": mode, "created": created} if edit.new else None


def remove_ignore(scope: Scope, manifest: Manifest, report: Report, *, dry_run: bool) -> None:
    """Take the cps block out of ``.gitignore`` and ``info/exclude``, whatever the mode."""
    for mode in ("gitignore", "exclude"):
        _strip_ignore(scope, manifest, mode, report, dry_run=dry_run)
    manifest.ignore = None


AGENTS_FOLDERS = ("agents", "skills", "commands", "rules", "hooks", "recipes", "checks")
AGENTS_STUB = """# Project instructions

Shared instructions for every agent runtime. Edit this file, not the
runtime copies; run `cps sync` after changing anything under `.agents/`.
"""


def scaffold(repo: Path, *, dry_run: bool = False) -> list[str]:
    """Create ``.agents/`` with the contract's folders and a stub AGENTS.md if missing."""
    agents = repo / ".agents"
    if agents.exists():
        return []
    created = [".agents/AGENTS.md", *(f".agents/{d}/" for d in AGENTS_FOLDERS)]
    if dry_run:
        return created
    agents.mkdir(parents=True)
    atomic_write(agents / "AGENTS.md", AGENTS_STUB.encode("utf-8"), 0o644)
    for d in AGENTS_FOLDERS:
        (agents / d).mkdir()
        with contextlib.suppress(FileExistsError):
            (agents / d / ".gitkeep").touch(exist_ok=False)
    return created
