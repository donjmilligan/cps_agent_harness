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
"""

from __future__ import annotations

import contextlib
import importlib
import os
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from cps_harness import mcp, merge
from cps_harness.adapters import LINK_KINDS, MERGE_KINDS, ROOT_TARGET, Adapter, EntrySpec
from cps_harness.context import RenderContext
from cps_harness.manifest import (
    Entry,
    Manifest,
    atomic_symlink,
    atomic_write,
    sha256_bytes,
    sha256_text,
)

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


CHANGES = frozenset({"create", "update", "remove"})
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

    For a merge entry: remove cps's clean sub-entries; the file itself stays."""
    entry = manifest.entries[target]
    if entry.kind in MERGE_KINDS:
        _unmerge(scope, manifest, target, report, dry_run=dry_run)
        return
    path = scope.base / target
    state = disk_state(path)
    shown = scope.show(target)
    if state.kind == "missing":
        report.add("forget", shown, "already gone")
        del manifest.entries[target]
        return
    if not matches_entry(entry, state):
        report.add(
            "edited", shown, "changed since cps wrote it; kept (delete it to let cps manage it)"
        )
        return
    if problem := _guard(scope, target):
        report.add("error", shown, problem)
        return
    if not dry_run:
        path.unlink()
    report.add("remove", shown, f"({entry.kind})")
    del manifest.entries[target]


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
