"""The four conditions of an isolated run, built from one ``.agents/`` tree.

``cps eval --runtime codex`` runs each case under up to four conditions
(docs/evals.md, "Conditions"), after eval-coding-agent-harness
``src/workspace-and-conditions/conditions.ts`` (docs/FINDINGS.md section 5.1):

- ``none``: the workspace holds nothing from ``.agents/``;
- ``real``: ``.agents/`` rendered through cps for the runtime;
- ``placebo``: the same files at the same paths and byte sizes, with every
  Markdown body replaced by neutral filler (frontmatter kept byte for byte,
  so skill names and descriptions, and hence routing, are unchanged);
- ``seeded-defect``: ``real`` with one deliberate edit to one file, from a
  defect the caller supplies. It is a positive control: if the case cannot
  tell it from ``real``, the case cannot catch a regression either.

Each condition is first a *source tree* (``{path under .agents: bytes}``),
then goes through the same render path (:func:`render_workspace`), so the
conditions differ only in their sources.

What is left out of every condition, and why:

- ``.agents/evals/``: the graders would leak the answer key;
- ``*.local.*`` files: per-developer settings, never published;
- the adapter's hook and MCP entries: hooks run outside the run's isolation
  and ours include outbound guards and a notifier, and MCP servers need mocks
  (the same reasons as v1, docs/evals.md "What the plugin carries").
"""

from __future__ import annotations

import stat
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from cps_harness.adapters import default_adapters_dir, load_adapters
from cps_harness.engine import build_plan, make_scope

CONDITIONS = ("none", "real", "placebo", "seeded-defect")
#: The conditions that carry ``.agents/`` content.
BEARING = ("real", "placebo", "seeded-defect")

#: Top-level parts of ``.agents/`` no condition carries (module docstring).
EXCLUDED_PARTS = frozenset({"evals"})
SKIP_NAMES = frozenset({"__pycache__", ".DS_Store"})
#: Adapter entry kinds a workspace render uses. Merge kinds only carry MCP
#: servers, which the eval leaves out.
RENDER_KINDS = frozenset({"link-file", "link-dir", "copy", "render"})
EXCLUDED_SOURCES = (".agents/hooks", ".agents/mcp.json")

#: The neutral text a placebo body is made of. It states no rule, workflow or
#: preference, so it can only add length, not guidance.
FILLER = (
    "This paragraph is neutral filler of the same length as the text it replaces. "
    "It describes no rule, no workflow and no preference, and asks for nothing.\n"
)

Tree = dict[PurePosixPath, bytes]


class ConditionError(ValueError):
    """A condition cannot be built (bad input, a defect that does not apply)."""


@dataclass(frozen=True)
class Defect:
    """One deliberate edit: ``find`` must occur exactly once in ``file``
    (a path under ``.agents/``) and is replaced by ``replace``."""

    file: str
    find: str
    replace: str


def load_defects(path: Path) -> dict[str, Defect]:
    """``--defects FILE``: one ``[<case>]`` table per case, each with
    ``file``, ``find`` and ``replace`` (docs/evals.md, "Seeded defects")."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConditionError(f"--defects {path}: {exc}") from exc
    out: dict[str, Defect] = {}
    for case, table in sorted(data.items()):
        if not isinstance(table, dict):
            raise ConditionError(f"--defects {path}: [{case}] must be a table")
        unknown = sorted(set(table) - {"file", "find", "replace"})
        missing = [k for k in ("file", "find", "replace") if k not in table]
        if unknown or missing:
            raise ConditionError(
                f"--defects {path}: [{case}] needs exactly file, find and replace"
                + (f" (unknown: {', '.join(unknown)})" if unknown else "")
            )
        if not all(isinstance(table[k], str) for k in ("file", "find", "replace")):
            raise ConditionError(f"--defects {path}: [{case}] values must be strings")
        out[case] = Defect(table["file"], table["find"], table["replace"])
    return out


def source_tree(agents_dir: Path) -> Tree:
    """Every file under ``agents_dir`` a condition may carry, keyed by its path
    under ``.agents/``. Refuses symlinks, devices and FIFOs, as the reference
    harness does: a link could point a run at a file outside its inputs."""
    out: Tree = {}
    for path in sorted(agents_dir.rglob("*")):
        rel = path.relative_to(agents_dir)
        if rel.parts[0] in EXCLUDED_PARTS or any(p in SKIP_NAMES for p in rel.parts):
            continue
        if path.suffix == ".pyc" or ".local." in path.name:
            continue
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            raise ConditionError(f".agents/{rel.as_posix()}: a symlink; eval inputs must be files")
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            raise ConditionError(f".agents/{rel.as_posix()}: not a regular file")
        out[PurePosixPath(rel.as_posix())] = path.read_bytes()
    return out


def filler(size: int) -> bytes:
    """Exactly ``size`` bytes of :data:`FILLER`, repeated and cut."""
    unit = FILLER.encode()
    return (unit * (size // len(unit) + 1))[:size]


def _split_md(data: bytes) -> tuple[bytes, bytes]:
    """(frontmatter including both ``---`` lines, body). No frontmatter: (b"", data)."""
    if not data.startswith(b"---\n"):
        return b"", data
    close = data.find(b"\n---\n", 3)
    if close == -1:
        return b"", data
    return data[: close + 5], data[close + 5 :]


def placebo(tree: Tree) -> Tree:
    """Every Markdown body replaced by same-size filler; frontmatter and all
    other files kept byte for byte."""
    out: Tree = {}
    for rel, data in tree.items():
        if rel.suffix == ".md":
            head, body = _split_md(data)
            out[rel] = head + filler(len(body))
        else:
            out[rel] = data
    return out


def seeded(tree: Tree, defect: Defect, case: str) -> Tree:
    """``tree`` with ``defect`` applied. The passage must occur exactly once."""
    rel = PurePosixPath(defect.file)
    if rel not in tree:
        raise ConditionError(f"defect for {case}: .agents/{defect.file} is not in the tree")
    text = tree[rel].decode("utf-8")
    if not defect.find:
        raise ConditionError(f"defect for {case}: find is empty")
    count = text.count(defect.find)
    if count != 1:
        raise ConditionError(
            f"defect for {case}: the passage occurs {count} times in .agents/{defect.file}, "
            "not exactly once"
        )
    changed = text.replace(defect.find, defect.replace)
    if changed == text:
        raise ConditionError(f"defect for {case}: the seeded file equals the real one")
    out = dict(tree)
    out[rel] = changed.encode("utf-8")
    return out


def condition_tree(tree: Tree, condition: str, defect: Defect | None, case: str) -> Tree | None:
    """The source tree for one condition; None for ``none``."""
    if condition == "none":
        return None
    if condition == "real":
        return dict(tree)
    if condition == "placebo":
        return placebo(tree)
    if condition == "seeded-defect":
        if defect is None:
            raise ConditionError(
                f"{case}: seeded-defect needs a defect ([defect] in case.toml, or --defects)"
            )
        return seeded(tree, defect, case)
    raise ConditionError(f"unknown condition {condition!r}")


def write_tree(tree: Tree, agents_dir: Path) -> None:
    """Write a source tree as an ``.agents/`` folder (must not exist yet)."""
    agents_dir.mkdir(parents=True, exist_ok=False)
    for rel, data in sorted(tree.items()):
        path = agents_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _workspace_adapter(runtime: str):
    adapters = {a.name: a for a in load_adapters(default_adapters_dir())}
    if runtime not in adapters:
        raise ConditionError(f"no adapter for runtime {runtime!r}")
    adapter = adapters[runtime]
    specs = tuple(
        s
        for s in adapter.specs("project")
        if s.kind in RENDER_KINDS
        and not any(s.source == x or s.source.startswith(x + "/") for x in EXCLUDED_SOURCES)
    )
    return replace(adapter, entries={"project": specs})


def _item_files(item) -> Tree:
    """An engine plan item as plain files. Links become copies: a run must
    never hold a link back into the source tree it could write through."""
    target = PurePosixPath(item.target)
    if item.link is None:
        return {target: item.data or b""}
    src = Path(item.source_abs)
    if src.is_file():
        return {target: src.read_bytes()}
    return {
        target / p.relative_to(src).as_posix(): p.read_bytes()
        for p in sorted(src.rglob("*"))
        if p.is_file() and not any(part in SKIP_NAMES for part in p.relative_to(src).parts)
    }


def render_workspace(source_root: Path, runtime: str, workspace: Path) -> Tree:
    """The workspace files for a condition whose sources sit at
    ``source_root/.agents``: the ``.agents/`` tree itself (Codex reads
    ``.agents/skills`` natively) plus the runtime adapter's project entries,
    expanded by the engine's planner (``cps sync``'s own code path) and
    limited to :data:`RENDER_KINDS` minus hooks and MCP.

    Reads only; returns ``{path in the workspace: bytes}``.
    """
    agents = source_root / ".agents"
    files: Tree = {
        PurePosixPath(".agents") / rel: data for rel, data in source_tree(agents).items()
    }
    scope = make_scope("project", workspace, source_root, workspace / ".cps-manifest-unused")
    plan = build_plan([_workspace_adapter(runtime)], scope, [runtime])
    if plan.errors:
        raise ConditionError("; ".join(plan.errors))
    for target in sorted(plan.items):
        files.update(_item_files(plan.items[target]))
    return files


def describe(tree: Tree | None) -> dict[str, int]:
    """Files and bytes of a source tree, for the report."""
    if tree is None:
        return {"files": 0, "bytes": 0}
    return {"files": len(tree), "bytes": sum(len(v) for v in tree.values())}


def frontmatter_of(data: bytes) -> bytes:
    """The frontmatter block of a Markdown file (tests compare it across conditions)."""
    return _split_md(data)[0]
