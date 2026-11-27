"""``cps doctor``: compare the disk with the plan and the manifest.

Categories (docs/adapter-contract.md section 4). For a merge target each
finding names one sub-entry (``~/.codex/config.toml#mcp_servers.coord``):
stale and edited then mean the same for that sub-entry as for a file.

* stale    - sync would change it: the source changed since the last write,
             the output is missing, or no adapter wants it any more;
* edited   - a manifest path whose bytes or link text changed since cps wrote it;
* dangling - a manifest link that does not resolve;
* foreign  - a path cps wants that exists and is not cps's;
* shadowed - one agent, skill or command name in two discovery folders of one
             runtime (a skill and a command sharing a name is intended, so
             names are compared within one kind only);
* collision - a merge target (merge-json / merge-toml) holds a user entry with
             a name cps wants and different content; cps never overwrites it;
* error    - a renderer is missing or failed, or a merge target does not parse;
* double-load - a warning, not a failure (exit 0): one source reaches a runtime
             twice, because another selected adapter writes a path the runtime
             also reads (``also_reads``, contract v1.1 f).

In a project, the ignore block (``ignore`` in ``.cps.toml``, docs/adopt-revert.md)
is checked too: **stale** when it doesn't list exactly what the manifest owns, or
a block an earlier mode left is still there; **error** when ``.cps.toml`` is
wrong or a block's markers are broken.

After these file checks, ``cps doctor`` runs the model-free content lint over
the repo's ``.agents/`` (:func:`lint`, ``cps_harness.lint``, docs/lint.md). Its
findings are reported apart from these, under ``lint`` in ``--json``; a lint
error fails the exit code, a lint warning does not.
"""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from cps_harness import lint as content_lint
from cps_harness import merge
from cps_harness.adapters import LINK_KINDS, MERGE_KINDS, ROOT_TARGET, Adapter
from cps_harness.engine import (
    CpsError,
    Plan,
    Scope,
    disk_state,
    empty_desired,
    ignore_mode,
    ignored,
    is_under,
    keep_owners,
    matches_entry,
    merge_prior,
    plan_ignore,
)
from cps_harness.manifest import Entry, Manifest

CATEGORIES = (
    "stale",
    "edited",
    "dangling",
    "foreign",
    "shadowed",
    "collision",
    "error",
    "double-load",
)
#: Categories that are reported but do not make ``cps doctor`` fail.
WARNINGS = frozenset({"double-load"})
NAMED_KINDS = ("agents", "skills", "commands")


@dataclass(frozen=True)
class Finding:
    category: str
    scope: str
    target: str
    detail: str
    runtimes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["runtimes"] = list(self.runtimes)
        return data


#: reconcile status -> (category, detail); ok and same are not findings.
MERGE_FINDINGS: dict[str, tuple[str, str]] = {
    "create": ("stale", "not merged yet; cps sync adds it"),
    "restore": ("stale", "deleted since cps wrote it; cps sync adds it again"),
    "update": ("stale", "source changed since the last write; cps sync updates it"),
    "remove": ("stale", "no source wants it now; cps sync removes it"),
    "forget": ("stale", "in the manifest but gone; cps sync forgets it"),
    "edited": ("edited", "changed since cps wrote it; edit the source instead"),
    "collision": (
        "collision",
        "a user entry of this name differs from what cps would write; cps leaves it alone",
    ),
}


def _merge_findings(
    scope: Scope,
    target: str,
    desired: merge.Desired,
    entry: Entry | None,
    runtimes: tuple[str, ...],
    add,
) -> None:
    path = scope.base / target
    prior, adopt = merge_prior(entry, path)
    if entry is not None and entry.kind not in MERGE_KINDS:
        add(
            "stale",
            target,
            f"recorded as a whole-file {entry.kind}; cps sync re-records it as a merge",
            runtimes,
        )
    try:
        fp = merge.plan_file(path, desired, prior, adopt_all=adopt)
    except (merge.MergeError, OSError) as exc:
        add("error", target, f"{exc}; cps sync refuses to touch it", runtimes)
        return
    for change in fp.changes:
        if change.status in MERGE_FINDINGS:
            category, detail = MERGE_FINDINGS[change.status]
            add(category, change.target(target), detail, runtimes)


def diagnose(plan: Plan, manifest: Manifest) -> list[Finding]:
    scope = plan.scope
    out: list[Finding] = []

    def add(category: str, target: str, detail: str, runtimes: tuple[str, ...] = ()) -> None:
        out.append(Finding(category, scope.name, scope.show(target), detail, runtimes))

    out.extend(Finding("error", scope.name, "", message) for message in plan.errors)

    for target in sorted(plan.items):
        item = plan.items[target]
        entry = manifest.entries.get(target)
        if item.merge is not None:
            _merge_findings(scope, target, item.merge, entry, item.runtimes, add)
            continue
        path = scope.base / target
        state = disk_state(path)
        if state.kind == "missing":
            if manifest.adoptions(target):
                why = "adopted (your version is backed up)"
            else:
                why = "deleted since cps wrote it" if entry else "not written yet"
            add("stale", target, f"{why}; cps sync writes it", item.runtimes)
            continue
        if entry is None:
            if not item.same_as(path, state):
                add(
                    "foreign",
                    target,
                    f"exists and is not managed by cps ({state.kind})",
                    item.runtimes,
                )
            continue
        if not matches_entry(entry, state):
            add(
                "edited",
                target,
                "changed since cps wrote it; edit the source instead",
                item.runtimes,
            )
            continue
        if entry.kind in LINK_KINDS and not path.exists():
            add("dangling", target, f"link -> {os.readlink(path)} does not resolve", item.runtimes)
            continue
        reasons = []
        if item.source_sha is not None and entry.source_sha256 != item.source_sha:
            reasons.append(f"source {item.source} changed since the last write")
        if item.sha != entry.sha256:
            reasons.append("cps sync would write different content")
        if reasons:
            add("stale", target, "; ".join(reasons), item.runtimes)

    for target in sorted(set(manifest.entries) - set(plan.items)):
        entry = manifest.entries[target]
        if keep_owners(plan, entry) is not None:
            continue
        if entry.kind in MERGE_KINDS:
            desired = empty_desired(entry)
            _merge_findings(scope, target, desired, entry, tuple(entry.runtimes), add)
            continue
        path = scope.base / target
        state = disk_state(path)
        runtimes = tuple(entry.runtimes)
        if state.kind == "missing":
            add("stale", target, "in the manifest but gone; cps sync forgets it", runtimes)
        elif not matches_entry(entry, state):
            add("edited", target, "no longer wanted and changed since cps wrote it", runtimes)
        elif entry.kind in LINK_KINDS and not path.exists():
            add("dangling", target, f"link -> {os.readlink(path)} does not resolve", runtimes)
        else:
            add(
                "stale",
                target,
                f"no adapter wants it now (source {entry.source}); sync prunes it",
                runtimes,
            )
    if scope.name == "project":
        out.extend(ignore_findings(scope, manifest))
    return out


def ignore_findings(scope: Scope, manifest: Manifest) -> list[Finding]:
    """The ignore block against the manifest: what ``cps sync`` would change."""
    out: list[Finding] = []
    try:
        mode = ignore_mode(scope.base)
    except CpsError as exc:
        return [Finding("error", scope.name, ".cps.toml", str(exc))]
    checks: list[tuple[str, bool, str]] = []
    recorded = manifest.ignore
    if recorded is not None and recorded.get("mode") != mode:
        checks.append(
            (str(recorded.get("mode")), True, f"left by ignore = {recorded.get('mode')!r}")
        )
    if mode != "none":
        checks.append((mode, False, "does not list exactly the paths cps owns"))
    for check_mode, remove, why in checks:
        try:
            edit = plan_ignore(scope, manifest, check_mode, remove=remove)
        except CpsError as exc:
            out.append(Finding("error", scope.name, "", str(exc)))
            continue
        if edit.new != edit.text:
            detail = f"the cps managed block {why}; cps sync rewrites it"
            out.append(Finding("stale", scope.name, edit.shown, detail))
    return out


def _category(source: str) -> str | None:
    parts = PurePosixPath(source).parts
    if len(parts) >= 2 and parts[0] == ".agents" and parts[1] in NAMED_KINDS:
        return parts[1]
    return None


def _item_name(name: str) -> str:
    """``reviewer.md``, ``reviewer.agent.md`` and ``reviewer.toml`` all name ``reviewer``."""
    return name.split(".", 1)[0]


def _names_in(target: Path, source: Path) -> set[str]:
    if source.is_dir() or (target.is_dir() and not source.is_file()):
        if not target.is_dir():
            return set()
        return {_item_name(p.name) for p in target.iterdir() if not ignored(p.name)}
    if os.path.lexists(target):
        return {_item_name(target.name)}
    return set()


def shadowed(adapters: list[Adapter], scopes: list[Scope]) -> list[Finding]:
    """Names that appear in more than one discovery folder of the same runtime.

    The folders compared are the targets of one adapter whose source is
    ``.agents/agents``, ``.agents/skills`` or ``.agents/commands`` (or a child),
    across the given scopes; what is on disk there counts, cps-owned or not.
    """
    out = []
    for adapter in adapters:
        seen: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
        for scope in scopes:
            for spec in adapter.specs(scope.name):
                category = _category(spec.source)
                if category is None or spec.target == ROOT_TARGET:
                    continue  # a file at the root (.roomodes) is not a discovery folder
                target = scope.base / spec.target
                folder = scope.show(spec.target)
                for name in _names_in(target, scope.source_root / spec.source):
                    seen[category, name].setdefault(folder, scope.name)
        for (category, name), folders in sorted(seen.items()):
            if len(folders) > 1:
                where = ", ".join(sorted(folders))
                scope_name = "global" if set(folders.values()) == {"global"} else "project"
                out.append(
                    Finding(
                        "shadowed",
                        scope_name,
                        name,
                        f"{category[:-1]} {name!r} appears in {len(folders)} {adapter.name} "
                        f"folders: {where}",
                        (adapter.name,),
                    )
                )
    return out


def is_failure(finding: Finding) -> bool:
    return finding.category not in WARNINGS


def _overlaps(a: str, b: str) -> bool:
    return is_under(a, b) or is_under(b, a)


def _reads_in(adapter: Adapter, scope: Scope) -> list[str]:
    """The adapter's ``also_reads`` paths for this scope: ``~/x`` is global, the rest project."""
    out = []
    for path in adapter.also_reads:
        is_home = path.startswith("~/")
        if is_home == (scope.name == "global"):
            out.append(path.removeprefix("~/"))
    return out


def double_loads(adapters: list[Adapter], plans: list[Plan]) -> list[Finding]:
    """One source reaching one runtime by two paths (contract v1.1 f).

    A runtime gets a source through its own entries, through a native read
    (an ``also_reads`` path under ``.agents/``), or through another selected
    adapter's output at one of its ``also_reads`` paths. One finding is made
    per ``also_reads`` path whose content the runtime also gets another way.
    The runtime's own entries are never compared with each other.
    """
    out: list[Finding] = []
    for plan in plans:
        scope = plan.scope
        for adapter in (a for a in adapters if a.name in plan.selected):
            own: list[tuple[str, str]] = []  # (source, how it arrives)
            foreign: dict[str, tuple[set[str], set[str]]] = {}  # path -> (sources, writers)
            for item in plan.items.values():
                if adapter.name in item.runtimes:
                    entry = item.entry_target or item.target
                    own.append((item.source, scope.show(entry) if entry != "." else "the root"))
            for path in _reads_in(adapter, scope):
                if path == ".agents" or path.startswith(".agents/"):
                    own.append((path, f"{scope.show(path)} (read natively)"))
                    continue
                for item in plan.items.values():
                    if adapter.name in item.runtimes or not is_under(item.target, path):
                        continue
                    sources, writers = foreign.setdefault(path, (set(), set()))
                    sources.add(item.source)
                    writers.update(r for r in item.runtimes if r != adapter.name)
            for path, (sources, writers) in sorted(foreign.items()):
                twins = {how for src, how in own for s in sources if _overlaps(src, s)}
                twins |= {
                    scope.show(other)
                    for other, (other_sources, _) in foreign.items()
                    if other != path
                    and any(_overlaps(a, b) for a in sources for b in other_sources)
                }
                if not twins:
                    continue
                out.append(
                    Finding(
                        "double-load",
                        scope.name,
                        scope.show(path),
                        f"{adapter.name} also reads this ({', '.join(sorted(writers))} wrote it "
                        f"from {', '.join(sorted(sources))}) and gets the same source via "
                        f"{'; '.join(sorted(twins))}",
                        (adapter.name,),
                    )
                )
    return out


def lint(repo: Path) -> list[content_lint.Finding]:
    """The content lint of ``repo/.agents``, with ``repo/.cps-lint.toml`` suppressions."""
    return content_lint.run(repo / ".agents")
