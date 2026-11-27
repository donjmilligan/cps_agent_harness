"""Render ``.agents/`` and the eval cases into a temporary Claude Code plugin.

Layout (code.claude.com/docs/en/plugin-evals.md and plugins reference, checked
2026-11-27)::

    <plugin>/
      .claude-plugin/plugin.json
      skills/<name>/...          copied from .agents/skills
      agents/<name>.md           rendered by the Claude renderer (model tier -> alias)
      commands/<name>.md         copied from .agents/commands
      evals/<group>/<case>/      one folder per run group (see :func:`plan_groups`)
        prompt.md                frontmatter: name, runs, model + the case's own fields
        graders/*.md             copied byte for byte
        case.yaml, fixtures/     only when the case has fixtures/

Left out on purpose in v1 (docs/evals.md, "What the plugin carries"): hooks
(they run outside the eval sandbox, and ours include outbound guards and a
notifier), MCP servers (they need mocks), and ``AGENTS.md`` and rules (a plugin
has no slot for project instructions).

:func:`build_plugin` is pure: it reads the sources and returns
``{path: bytes}``. :func:`write_plugin` is the only function that writes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from cps_harness import __version__, frontmatter
from cps_harness.context import RenderContext
from cps_harness.eval.cases import Case
from cps_harness.renderers import claude as claude_renderer

PLUGIN_NAME = "cps-eval"
EVALS_DIR = "evals"
SKIP_NAMES = frozenset({"__pycache__", ".DS_Store"})


@dataclass(frozen=True)
class Group:
    """Cases that share one ``claude plugin eval`` invocation.

    ``claude plugin eval`` takes ``--ablation``, ``--model`` and ``--runs`` once
    per invocation, so cases that differ in any of them run in separate
    invocations, each scoped to its own folder with ``--eval-dir``.
    """

    ablation: str
    model: str
    runs: int
    cases: tuple[Case, ...]

    @property
    def name(self) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", self.model.lower()).strip("-")
        return f"{self.ablation}-{slug}-r{self.runs}"

    @property
    def eval_dir(self) -> str:
        return f"{EVALS_DIR}/{self.name}"


def model_for(case: Case, override: str | None) -> str:
    """The model a case runs on: the override, else its tier's Claude alias."""
    if override:
        return override
    return claude_renderer.TIERS[case.tier]


def plan_groups(
    cases: list[Case],
    *,
    model: str | None = None,
    runs: int | None = None,
    ablation: str | None = None,
) -> list[Group]:
    """Split ``cases`` into run groups; the overrides apply to every case."""
    buckets: dict[tuple[str, str, int], list[Case]] = {}
    for case in cases:
        key = (ablation or case.ablation, model_for(case, model), runs or case.runs)
        buckets.setdefault(key, []).append(case)
    return [
        Group(ablation=a, model=m, runs=r, cases=tuple(sorted(cs, key=lambda c: c.name)))
        for (a, m, r), cs in sorted(buckets.items())
    ]


def _tree(src: Path, prefix: PurePosixPath) -> dict[PurePosixPath, bytes]:
    out: dict[PurePosixPath, bytes] = {}
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if any(part in SKIP_NAMES for part in rel.parts) or path.suffix == ".pyc":
            continue
        if path.is_file():
            out[prefix / rel.as_posix()] = path.read_bytes()
    return out


def _manifest() -> bytes:
    data = {
        "name": PLUGIN_NAME,
        "version": __version__,
        "description": "Temporary plugin rendered by cps eval from .agents/. Not for install.",
    }
    return (json.dumps(data, indent=2) + "\n").encode()


def _case_files(case: Case, group: Group) -> dict[PurePosixPath, bytes]:
    base = PurePosixPath(group.eval_dir, case.name)
    meta = {"name": case.name, "runs": group.runs, "model": group.model, **case.prompt_meta}
    out = {base / "prompt.md": frontmatter.join(meta, case.prompt).encode()}
    for grader in case.graders:
        out[base / "graders" / grader.path.name] = grader.path.read_bytes()
    if case.fixtures is not None:
        out.update(_tree(case.fixtures, base / "fixtures"))
        case_yaml = f'schema_version: "1.1"\nname: {case.name}\ncontext:\n  add_dirs: [fixtures]\n'
        out[base / "case.yaml"] = case_yaml.encode()
    return out


def build_plugin(repo: Path, groups: list[Group]) -> dict[PurePosixPath, bytes]:
    """Every file of the plugin, keyed by its path under the plugin root."""
    agents = repo / ".agents"
    files: dict[PurePosixPath, bytes] = {PurePosixPath(".claude-plugin/plugin.json"): _manifest()}
    if (agents / "skills").is_dir():
        files.update(_tree(agents / "skills", PurePosixPath("skills")))
    if (agents / "agents").is_dir():
        ctx = RenderContext(repo_root=repo, agents_dir=agents, runtime="claude")
        for rel, text in claude_renderer.render(agents / "agents", ctx).items():
            files[PurePosixPath("agents") / rel] = text.encode()
    if (agents / "commands").is_dir():
        for path in sorted((agents / "commands").glob("*.md")):
            files[PurePosixPath("commands", path.name)] = path.read_bytes()
    for group in groups:
        for case in group.cases:
            files.update(_case_files(case, group))
    return files


def write_plugin(files: dict[PurePosixPath, bytes], dest: Path) -> None:
    """Write ``files`` under ``dest``, which must not exist yet."""
    dest.mkdir(parents=True, exist_ok=False)
    for rel, data in sorted(files.items()):
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
