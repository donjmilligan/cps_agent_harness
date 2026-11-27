"""Parse and validate ``.agents/evals/<case>/`` (docs/evals.md, "Case format").

A case is a folder with:

- ``prompt.md``: the prompt as the body, plus optional runtime-neutral run
  fields in frontmatter (:data:`PROMPT_FIELDS`);
- ``graders/*.md``: one grader per file, in the ``claude plugin eval`` grader
  format (frontmatter ``type`` plus options, body = rubric);
- ``fixtures/`` (optional): files the agent may read during the run;
- ``case.toml`` (optional): runs, model tier, ablation and expectations.

Everything here is deterministic and model-free, so it is also what
``cps eval --dry-run`` validates.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness.eval.conditions import Defect

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

#: ``{{cps-include: <repo-relative path>}}`` in a prompt body is replaced by that
#: file's text (trailing newlines dropped) when the case is parsed. It lets a
#: case quote source data kept outside ``.agents/`` (the reply threads in
#: ``evals/replies/``) instead of copying it into the published tree.
INCLUDE = re.compile(r"\{\{cps-include:\s*([^}\s]+)\s*\}\}")

#: prompt.md frontmatter keys cps passes through to the runtime. The set is the
#: ``claude plugin eval`` prompt.md fields minus the ones cps owns: ``name`` (the
#: folder), ``runs`` and ``model`` (case.toml), ``plugins`` and
#: ``schema_version`` (the rendered plugin). An unknown key is an error, as it
#: is in Claude Code (code.claude.com/docs/en/plugin-evals.md, checked 2026-11-27).
PROMPT_FIELDS = frozenset(
    {
        "description",
        "tags",
        "expected_outcome",
        "max_turns",
        "timeout_seconds",
        "allowed_tools",
        "disallowed_tools",
        "append_system_prompt",
        "env",
    }
)

#: Grader types and the option each one requires (same source as above).
GRADER_TYPES: dict[str, tuple[str, ...]] = {
    "regex": ("pattern",),
    "tool_used": ("tool",),
    "tool_order": ("before", "after"),
    "file_exists": ("path",),
    "llm": (),  # the body is the criteria
    "baseline": ("baseline_file",),
}
GRADER_ARMS = frozenset({"with-only", "both"})

TIERS = frozenset({"fast", "balanced", "deep"})
ABLATIONS = frozenset({"with-without", "none"})
VERDICTS = frozenset({"pass", "fail", "any"})
CASE_KEYS = frozenset({"runs", "model", "ablation", "source", "expect", "defect"})
#: contract v1.4: the case's own seeded defect (docs/evals.md, "Seeded defects")
DEFECT_KEYS = ("file", "find", "replace")
EXPECT_KEYS = frozenset({"with", "without"})

DEFAULT_RUNS = 3
DEFAULT_TIER = "balanced"
DEFAULT_ABLATION = "with-without"
MAX_RUNS = 50  # claude plugin eval accepts 1 to 50 runs per arm


class CaseError(ValueError):
    """A case folder that breaks the format. The message names the file."""


@dataclass(frozen=True)
class Grader:
    name: str
    type: str
    path: Path


@dataclass(frozen=True)
class Expect:
    with_: str = "pass"
    without: str = "any"


@dataclass(frozen=True)
class Case:
    name: str
    path: Path
    prompt: str  # the body as written, with every cps-include expanded
    prompt_meta: dict[str, Any]
    graders: tuple[Grader, ...]
    fixtures: Path | None
    runs: int = DEFAULT_RUNS
    tier: str = DEFAULT_TIER
    ablation: str = DEFAULT_ABLATION
    source: str | None = None
    expect: Expect = field(default_factory=Expect)
    includes: tuple[str, ...] = ()
    defect: Defect | None = None


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _parse_grader(path: Path, where: str) -> Grader:
    try:
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
    except Exception as exc:  # yaml errors, non-mapping frontmatter
        raise CaseError(f"{where}: bad frontmatter: {exc}") from exc
    kind = meta.get("type")
    if kind not in GRADER_TYPES:
        raise CaseError(f"{where}: type must be one of {', '.join(sorted(GRADER_TYPES))}")
    missing = [key for key in GRADER_TYPES[kind] if key not in meta]
    if missing:
        raise CaseError(f"{where}: a {kind} grader needs {', '.join(missing)}")
    if kind == "llm" and not body.strip() and not meta.get("criteria"):
        raise CaseError(f"{where}: an llm grader needs criteria (the file body)")
    if "arm" in meta and meta["arm"] not in GRADER_ARMS:
        raise CaseError(f"{where}: arm must be with-only or both")
    return Grader(name=path.stem, type=kind, path=path)


def _parse_toml(path: Path, where: str) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise CaseError(f"{where}: {exc}") from exc
    unknown = sorted(set(data) - CASE_KEYS)
    if unknown:
        raise CaseError(f"{where}: unknown key(s) {', '.join(unknown)}")
    return data


def _expand(body: str, repo: Path | None, where: str) -> tuple[str, tuple[str, ...]]:
    found: list[str] = []

    def replace(match: re.Match[str]) -> str:
        rel = match.group(1)
        if repo is None:
            raise CaseError(f"{where}: cps-include needs the repo root")
        target = (repo / rel).resolve()
        if not target.is_relative_to(repo.resolve()):
            raise CaseError(f"{where}: cps-include {rel} is outside the repo")
        if not target.is_file():
            raise CaseError(f"{where}: cps-include {rel} does not exist")
        found.append(rel)
        return target.read_text(encoding="utf-8").rstrip("\n")

    return INCLUDE.sub(replace, body), tuple(found)


def parse_case(path: Path, root: Path | None = None, repo: Path | None = None) -> Case:
    """Parse one case folder.

    ``root`` only shortens paths in error messages. ``repo`` is the repo root
    that ``cps-include`` paths are relative to.
    """
    root = root or path.parent
    name = path.name
    if not NAME.match(name):
        raise CaseError(f"{_rel(path, root)}: case name must be kebab-case")

    prompt_path = path / "prompt.md"
    if not prompt_path.is_file():
        raise CaseError(f"{_rel(path, root)}: prompt.md is missing")
    try:
        meta, body = frontmatter.split(prompt_path.read_text(encoding="utf-8"))
    except Exception as exc:  # yaml errors, non-mapping frontmatter
        raise CaseError(f"{_rel(prompt_path, root)}: bad frontmatter: {exc}") from exc
    unknown = sorted(set(meta) - PROMPT_FIELDS)
    if unknown:
        hint = " (runs and model go in case.toml)" if {"runs", "model"} & set(unknown) else ""
        raise CaseError(f"{_rel(prompt_path, root)}: unknown field(s) {', '.join(unknown)}{hint}")
    if not body.strip():
        raise CaseError(f"{_rel(prompt_path, root)}: the prompt (body) is empty")
    body, includes = _expand(body, repo, _rel(prompt_path, root))

    grader_dir = path / "graders"
    grader_files = sorted(grader_dir.glob("*.md")) if grader_dir.is_dir() else []
    if not grader_files:
        raise CaseError(f"{_rel(path, root)}: needs at least one graders/*.md")
    graders = tuple(_parse_grader(p, _rel(p, root)) for p in grader_files)

    fixtures = path / "fixtures"
    has_fixtures = fixtures.is_dir()
    if has_fixtures and "Read" not in (meta.get("allowed_tools") or []):
        raise CaseError(
            f"{_rel(prompt_path, root)}: a case with fixtures/ needs Read in allowed_tools"
        )

    toml_where = _rel(path / "case.toml", root)
    data = _parse_toml(path / "case.toml", toml_where)
    runs = data.get("runs", DEFAULT_RUNS)
    if not isinstance(runs, int) or isinstance(runs, bool) or not 1 <= runs <= MAX_RUNS:
        raise CaseError(f"{toml_where}: runs must be an integer from 1 to {MAX_RUNS}")
    tier = data.get("model", DEFAULT_TIER)
    if tier not in TIERS:
        raise CaseError(
            f"{toml_where}: model must be a tier (fast, balanced or deep), not {tier!r}; "
            "an eval pins its model, so inherit is not allowed"
        )
    ablation = data.get("ablation", DEFAULT_ABLATION)
    if ablation not in ABLATIONS:
        raise CaseError(f"{toml_where}: ablation must be with-without or none")
    source = data.get("source")
    if source is not None and not isinstance(source, str):
        raise CaseError(f"{toml_where}: source must be a repo-relative path")

    raw_expect = data.get("expect", {})
    if not isinstance(raw_expect, dict):
        raise CaseError(f"{toml_where}: [expect] must be a table")
    unknown = sorted(set(raw_expect) - EXPECT_KEYS)
    if unknown:
        raise CaseError(f"{toml_where}: unknown [expect] key(s) {', '.join(unknown)}")
    expect = Expect(raw_expect.get("with", "pass"), raw_expect.get("without", "any"))
    for arm, value in (("with", expect.with_), ("without", expect.without)):
        if value not in VERDICTS:
            raise CaseError(f"{toml_where}: expect.{arm} must be pass, fail or any")
    if ablation == "none" and expect.without != "any":
        raise CaseError(f"{toml_where}: ablation none has no without-arm to expect")
    defect = _parse_defect(data.get("defect"), toml_where)

    return Case(
        name=name,
        path=path,
        prompt=body,
        prompt_meta=meta,
        graders=graders,
        fixtures=fixtures if has_fixtures else None,
        runs=runs,
        tier=tier,
        ablation=ablation,
        source=source,
        expect=expect,
        includes=includes,
        defect=defect,
    )


def _parse_defect(raw: Any, where: str) -> Defect | None:
    """``[defect]``: ``file`` (a path under ``.agents/``, not under ``evals/``),
    ``find`` and ``replace``. That ``find`` occurs exactly once in ``file`` is
    checked when the condition is built (``conditions.seeded``)."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise CaseError(f"{where}: [defect] must be a table")
    unknown = sorted(set(raw) - set(DEFECT_KEYS))
    if unknown:
        raise CaseError(f"{where}: unknown [defect] key(s) {', '.join(unknown)}")
    missing = [key for key in DEFECT_KEYS if key not in raw]
    if missing:
        raise CaseError(f"{where}: [defect] needs {', '.join(missing)}")
    if not all(isinstance(raw[key], str) for key in DEFECT_KEYS):
        raise CaseError(f"{where}: [defect] file, find and replace must be strings")
    rel = PurePosixPath(raw["file"])
    if (
        not raw["file"]
        or rel.is_absolute()
        or raw["file"].startswith(("~", ".agents/"))
        or ".." in rel.parts
    ):
        raise CaseError(f"{where}: [defect] file must be a path relative to .agents/")
    if rel.parts[0] == "evals":
        raise CaseError(f"{where}: [defect] file must not be under evals/")
    if not raw["find"]:
        raise CaseError(f"{where}: [defect] find is empty")
    if raw["find"] == raw["replace"]:
        raise CaseError(f"{where}: [defect] replace must change the file")
    return Defect(raw["file"], raw["find"], raw["replace"])


def is_case_dir(path: Path) -> bool:
    return path.is_dir() and (path / "prompt.md").is_file()


def load_cases(evals_dir: Path, repo: Path | None = None) -> list[Case]:
    """Every case directly under ``evals_dir``, sorted by name.

    ``repo`` defaults to the folder holding ``.agents/`` (two levels up).

    A folder without ``prompt.md`` is an error rather than skipped: a typo in a
    file name would otherwise drop a case silently.
    """
    if not evals_dir.is_dir():
        raise CaseError(f"no eval folder at {evals_dir}")
    cases = []
    for child in sorted(evals_dir.iterdir()):
        if child.name.startswith(".") or not child.is_dir():
            continue
        cases.append(parse_case(child, evals_dir.parent, repo or evals_dir.parent.parent))
    if not cases:
        raise CaseError(f"no cases in {evals_dir}")
    return cases
