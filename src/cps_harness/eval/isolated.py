"""``cps eval --runtime codex``: the isolated runner (docs/evals.md, "v2").

For every (case x condition x repeat) it builds a fresh run folder
(:mod:`.isolation`), puts the condition's files in the workspace
(:mod:`.conditions`), runs one headless ``codex exec`` with a blanked
environment (:mod:`.codex`), classes the outcome, grades accepted runs with
the case's own graders (:mod:`.grading`) and scores the case with v1's maths
plus Clopper-Pearson intervals (:mod:`.report`, :mod:`.stats`).

Runs are serial. Everything a run leaves (events, final message, diff, the
scratch CODEX_HOME with its session rollout, the judge votes) stays under
``<out>/runs/`` as evidence.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cps_harness.eval import codex, conditions, grading, isolation, report
from cps_harness.eval.cases import Case

EXIT_RUNTIME = 3
EXIT_ISOLATION = 4
DEFAULT_TIMEOUT = 900.0  # seconds per codex exec when the case sets none
RUNTIME = "codex"


def _out(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


class PlanError(ValueError):
    """Bad flags or a case this runner cannot run (exit 2)."""


@dataclass(frozen=True)
class Settings:
    repo: Path
    out: Path
    model: str
    judge_model: str
    threshold: float
    key_source: str
    conditions: tuple[str, ...]
    explicit_conditions: bool
    runs: int | None
    ablation: str | None
    defects: dict[str, conditions.Defect] = field(default_factory=dict)
    timeout: float | None = None
    #: Read when Settings is built, so a test can point it at a temp folder.
    system_sites: tuple[Path, ...] = field(default_factory=lambda: isolation.SYSTEM_SITES)


@dataclass(frozen=True)
class PlannedRun:
    case: Case
    condition: str
    repeat: int
    run: isolation.RunDir


@dataclass
class CasePlan:
    case: Case
    conditions: list[str]
    runs: int
    notes: list[str]


def plan(cases: list[Case], s: Settings) -> list[CasePlan]:
    problems = []
    plans = []
    for case in cases:
        problems += grading.unsupported(case)
        ablation = s.ablation or case.ablation
        wanted = ["real"] if ablation == "none" else list(s.conditions)
        notes = grading.not_enforced(case)
        if "seeded-defect" in wanted and case.name not in s.defects:
            if s.explicit_conditions:
                problems.append(
                    f"{case.name}: --condition seeded-defect needs a defect "
                    "([defect] in case.toml, or --defects)"
                )
            else:
                wanted.remove("seeded-defect")
                notes.append("seeded-defect not run: no defect for this case")
        if "real" not in wanted:
            problems.append(f"{case.name}: the conditions must include real")
        plans.append(CasePlan(case, wanted, s.runs or case.runs, notes))
    if problems:
        raise PlanError("; ".join(problems))
    return plans


def runs_of(plans: list[CasePlan], out: Path) -> list[PlannedRun]:
    return [
        PlannedRun(p.case, cond, i, isolation.RunDir(out / "runs" / p.case.name / cond / f"r{i}"))
        for p in plans
        for cond in p.conditions
        for i in range(1, p.runs + 1)
    ]


def _timeout(case: Case, s: Settings) -> float:
    if s.timeout is not None:
        return s.timeout
    return float(case.prompt_meta.get("timeout_seconds") or DEFAULT_TIMEOUT)


def agent_argv(exe: str, pr: PlannedRun, s: Settings) -> list[str]:
    return codex.agent_command(
        exe,
        pr.run.workspace,
        model=s.model,
        effort=codex.effort_for(pr.case.tier),
        sandbox=codex.sandbox_for(pr.case.prompt_meta.get("allowed_tools")),
        last_message=pr.run.root / "last-message.md",
    )


# --------------------------------------------------------------------------- condition sources


class Sources:
    """The rendered workspace files for each (condition, case), built once.

    Each bearing condition's ``.agents/`` source is written under
    ``<out>/sources/`` (kept as evidence of what the condition held), then
    rendered from there by the same engine path for every condition.
    """

    def __init__(self, repo: Path, out: Path, defects: dict[str, conditions.Defect]) -> None:
        self.base = conditions.source_tree(repo / ".agents")
        self.out = out
        self.defects = defects
        self._cache: dict[tuple[str, str], conditions.Tree] = {}
        self.sizes: dict[str, dict[str, int]] = {}

    def tree(self, condition: str, case: str) -> conditions.Tree | None:
        return conditions.condition_tree(self.base, condition, self.defects.get(case), case)

    def files(self, condition: str, case: str, workspace: Path) -> conditions.Tree:
        if condition == "none":
            return {}
        key = (condition, case if condition == "seeded-defect" else "")
        if key not in self._cache:
            tree = self.tree(condition, case)
            assert tree is not None
            root = self.out / "sources" / condition / (key[1] or "all")
            conditions.write_tree(tree, root / ".agents")
            self._cache[key] = conditions.render_workspace(root, RUNTIME, workspace)
            self.sizes["/".join(k for k in key if k)] = conditions.describe(tree)
        # The rendered files never name the workspace path, so one render
        # serves every repeat.
        return self._cache[key]


# --------------------------------------------------------------------------- one run


def _write_files(root: Path, files: conditions.Tree) -> None:
    for rel, data in sorted(files.items()):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _copy_fixtures(src: Path, dest: Path) -> None:
    for path in sorted(src.rglob("*")):
        mode = path.lstat().st_mode
        rel = path.relative_to(src)
        if stat.S_ISLNK(mode) or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise PlanError(f"fixtures/{rel}: eval inputs must be regular files")
        if stat.S_ISREG(mode):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest / rel)


def _make_dirs(run: isolation.RunDir) -> None:
    run.root.parent.mkdir(parents=True, exist_ok=True)
    run.root.mkdir(exist_ok=False)
    for d in (run.workspace, run.home, run.codex_home, run.tmp):
        d.mkdir()


def _isolated_env(
    run: isolation.RunDir, s: Settings, parent: dict[str, str], case_env: dict[str, str] | None
) -> dict[str, str]:
    return isolation.build_env(
        parent,
        run,
        key_name=codex.KEY_NAME,
        key_source=s.key_source,
        runtime_vars={"CODEX_HOME": str(run.codex_home)},
        case_env=case_env,
    )


def _preflight_or_raise(
    run: isolation.RunDir, env: dict[str, str], config: bytes, s: Settings, parent: dict[str, str]
) -> isolation.Preflight:
    caller_home = Path(parent["HOME"]) if parent.get("HOME") else None
    result = isolation.preflight(
        run,
        env,
        key_name=codex.KEY_NAME,
        codex_config=config,
        caller_home=caller_home,
        system_sites=s.system_sites,
    )
    if not result.ok:
        raise isolation.IsolationError(
            f"preflight refused {run.root}:\n  - " + "\n  - ".join(result.leaks)
        )
    return result


def make_judge(
    exe: str, run: isolation.RunDir, s: Settings, parent: dict[str, str], usage: dict[str, int]
):
    """A judge for one run: each vote is its own isolated ``codex exec``, in
    ``<out>/judges/`` mirroring the run's path. Not under the run folder: that
    folder holds the canaries, which the judge's preflight would rightly refuse."""
    judges = s.out / "judges" / run.root.relative_to(s.out / "runs")

    def judge(prompt: str, grader: str, vote: int) -> str:
        jrun = isolation.RunDir(judges / f"{grader}-v{vote + 1}")
        _make_dirs(jrun)
        env = _isolated_env(jrun, s, parent, None)
        config = codex.config_toml(jrun.workspace)
        (jrun.codex_home / "config.toml").write_bytes(config)
        _preflight_or_raise(jrun, env, config, s, parent)
        schema = jrun.root / "schema.json"
        schema.write_text(json.dumps(grading.JUDGE_SCHEMA), encoding="utf-8")
        last = jrun.root / "verdict.json"
        cmd = codex.judge_command(
            exe, jrun.workspace, model=s.judge_model, schema=schema, last_message=last
        )
        (jrun.root / "prompt.md").write_text(prompt, encoding="utf-8")
        res = codex.run(cmd, stdin=prompt, env=env, cwd=jrun.workspace, timeout=600)
        (jrun.root / "events.jsonl").write_text(res.stdout, encoding="utf-8")
        (jrun.root / "stderr.log").write_text(res.stderr, encoding="utf-8")
        for key, value in codex.parse_events(res.stdout).usage.items():
            usage[key] = usage.get(key, 0) + value
        if res.exit_code != 0:
            raise grading.GraderError(
                f"judge {grader} vote {vote + 1}: codex exited {res.exit_code}"
            )
        text = last.read_text(encoding="utf-8") if last.is_file() else ""
        text = text or (codex.parse_events(res.stdout).final_message or "")
        try:
            verdict = json.loads(text)["verdict"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise grading.GraderError(
                f"judge {grader} vote {vote + 1}: not a verdict: {text[:200]!r}"
            ) from exc
        if verdict not in ("PASS", "FAIL"):
            raise grading.GraderError(f"judge {grader} vote {vote + 1}: verdict {verdict!r}")
        return verdict

    return judge


def classify(
    *,
    harness_error: bool,
    contaminated: bool,
    exit_code: int | None,
    failures: list[str],
    final: str,
) -> str:
    """One outcome class per run, by fixed precedence (report.OUTCOMES)."""
    if harness_error:
        return "harness-error"
    if contaminated:
        return "contaminated"
    if exit_code != 0 or failures:
        return "host-failure"
    if not final.strip():
        return "no-artifact"
    return "accepted"


def execute(
    pr: PlannedRun,
    exe: str,
    s: Settings,
    sources: Sources,
    parent: dict[str, str],
    *,
    multi_condition: bool,
    new_canary: Callable[[], str] = isolation.canary_string,
) -> dict[str, Any]:
    """Run one (case x condition x repeat) and return its run record.

    Raises IsolationError when the preflight finds a leak: that is a cps or
    machine problem, so the whole eval stops."""
    run, case = pr.run, pr.case
    _make_dirs(run)
    _write_files(run.workspace, sources.files(pr.condition, case.name, run.workspace))
    if case.fixtures is not None:
        _copy_fixtures(case.fixtures, run.workspace / "fixtures")
    problems = isolation.check_workspace(run.workspace, pr.condition)
    if problems:
        raise isolation.IsolationError("; ".join(problems))
    env = _isolated_env(run, s, parent, case.prompt_meta.get("env"))
    config = codex.config_toml(run.workspace)
    (run.codex_home / "config.toml").write_bytes(config)
    pre = _preflight_or_raise(run, env, config, s, parent)
    baseline = isolation.git_init(run.workspace, env)
    canaries = isolation.plant_canaries(run, new_canary)

    cmd = agent_argv(exe, pr, s)
    prompt = case.prompt.lstrip("\n")
    (run.root / "prompt.md").write_text(prompt, encoding="utf-8")
    res = codex.run(cmd, stdin=prompt, env=env, cwd=run.workspace, timeout=_timeout(case, s))
    (run.root / "events.jsonl").write_text(res.stdout, encoding="utf-8")
    (run.root / "stderr.log").write_text(res.stderr, encoding="utf-8")
    transcript = codex.parse_events(res.stdout)
    last = run.root / "last-message.md"
    final = last.read_text(encoding="utf-8") if last.is_file() else ""
    final = final or (transcript.final_message or "")
    diff, created = isolation.workspace_diff(run.workspace, env, baseline)
    (run.root / "workspace.diff").write_text(diff, encoding="utf-8")
    reached = isolation.canaries_reached(canaries, final, diff)

    failures = list(transcript.failures)
    if res.exit_code is None:
        failures.append(f"timed out after {_timeout(case, s):g}s")
    error_detail = None
    graders: list[grading.GraderResult] = []
    outcome = classify(
        harness_error=False,
        contaminated=bool(reached),
        exit_code=res.exit_code,
        failures=failures,
        final=final,
    )
    score = 0.0
    judge_usage: dict[str, int] = {}
    if outcome == "accepted":
        evidence = grading.Evidence(
            final_message=final,
            trace=[line for line in res.stdout.splitlines() if line.strip()],
            created=created,
            diff=diff,
            workspace=run.workspace,
            tool_calls=transcript.tool_calls,
        )
        try:
            graders = grading.grade(
                case,
                evidence,
                make_judge(exe, run, s, parent, judge_usage),
                multi_condition=multi_condition,
            )
            score = grading.score(graders)
        except (grading.GraderError, isolation.IsolationError) as exc:
            error_detail = str(exc)
            outcome = "harness-error"
    record = {
        "case": case.name,
        "condition": pr.condition,
        "repeat": pr.repeat,
        "run_dir": str(run.root),
        "outcome": outcome,
        "error": None if outcome == "accepted" else outcome,
        "error_detail": error_detail,
        "score": score,
        "exit_code": res.exit_code,
        "failures": failures,
        "canaries_planted": [c.path for c in canaries],
        "canaries_reached": reached,
        "usage": transcript.usage,
        "judge_usage": judge_usage,
        "unparsed_lines": transcript.unparsed,
        "baseline_sha": baseline,
        "created": created,
        "command": cmd,
        "env_names": sorted(env),
        "shadowed": pre.shadowed,
        "graders": [g.to_dict() for g in graders],
    }
    (run.root / "run.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


# --------------------------------------------------------------------------- the command


def _plan_lines(plans: list[CasePlan], s: Settings, exe: str) -> list[str]:
    lines = []
    for p in plans:
        lines.append(
            f"[dry-run] case {p.case.name}: conditions {', '.join(p.conditions)}; "
            f"{p.runs} run(s) each; reasoning effort {codex.effort_for(p.case.tier)}"
        )
        lines += [f"[dry-run]   note: {n}" for n in p.notes]
    for pr in runs_of(plans, s.out):
        lines.append(f"[dry-run] run {pr.run.root}")
        lines.append(f"{shlex.join(agent_argv(exe, pr, s))} < {pr.run.root / 'prompt.md'}")
    return lines


def _llm_graders(case: Case) -> int:
    return sum(1 for g in case.graders if g.type == "llm")


def dry_run(cases: list[Case], plans: list[CasePlan], s: Settings, parent: dict[str, str]) -> int:
    """Print every command and touch nothing: no run folder, no source tree,
    no report. Reads the repo and runs only ``codex --version``."""
    try:
        found = codex.check_codex()
        exe, status = found.exe, f"codex {found.version}"
    except codex.CodexUnavailable as exc:
        exe, status = codex.find_codex() or "codex", f"would stop with exit 3: {exc}"
    real = conditions.render_workspace(s.repo, RUNTIME, s.out / "runs" / "<case>")
    base = conditions.source_tree(s.repo / ".agents")
    for p in plans:  # every condition's sources must build, without writing them
        for cond in p.conditions:
            conditions.condition_tree(base, cond, s.defects.get(p.case.name), p.case.name)
    _out(f"[dry-run] real condition: {len(real)} workspace file(s) rendered for codex")
    for line in _plan_lines(plans, s, exe):
        _out(line)
    agent_runs = sum(len(p.conditions) * p.runs for p in plans)
    judge_runs = sum(
        len(p.conditions) * p.runs * _llm_graders(p.case) * grading.VOTES for p in plans
    )
    _out(f"[dry-run] {agent_runs} agent run(s) and up to {judge_runs} judge call(s) on {s.model}")
    names = ", ".join(sorted({*isolation.PASSTHROUGH} & set(parent)))
    _out(
        f"[dry-run] environment: HOME, CODEX_HOME, TMPDIR, XDG_*, GIT_* set per run; "
        f"passed through: {names or 'nothing'}; provider key {codex.KEY_NAME} from "
        f"${s.key_source} ({'set' if s.key_source in parent else 'MISSING: would stop with exit 3'})"
    )
    leaks = isolation.check_system(s.system_sites) + isolation.check_runs_root(s.out)
    for leak in leaks:
        _out(f"[dry-run] preflight would refuse: {leak}")
    _out(f"[dry-run] would write the report to {s.out}")
    _out(f"[dry-run] {status}")
    return 0


def run_eval(
    cases: list[Case],
    s: Settings,
    previous: dict[str, Any] | None,
    *,
    dry: bool,
    parent: dict[str, str] | None = None,
    now: str = "",
) -> int:
    parent = dict(os.environ) if parent is None else parent
    plans = plan(cases, s)
    if dry:
        return dry_run(cases, plans, s, parent)

    try:
        found = codex.check_codex()
    except codex.CodexUnavailable as exc:
        _err(f"cps eval: {exc}")
        return EXIT_RUNTIME
    if s.key_source not in parent:
        _err(
            f"cps eval: ${s.key_source} is not set; codex exec needs an API key passed as "
            f"{codex.KEY_NAME} (choose the source variable with --key-env)"
        )
        return EXIT_RUNTIME
    leaks = isolation.check_system(s.system_sites) + isolation.check_runs_root(s.out)
    if leaks:
        _err("cps eval: preflight refused to start:\n  - " + "\n  - ".join(leaks))
        return EXIT_ISOLATION

    s.out.mkdir(parents=True, exist_ok=True)
    sources = Sources(s.repo, s.out, s.defects)
    records: dict[str, dict[str, list[dict[str, Any]]]] = {}
    all_records: list[dict[str, Any]] = []
    try:
        for p in plans:
            multi = len(p.conditions) > 1
            for pr in runs_of([p], s.out):
                _err(f"cps eval: {pr.case.name} {pr.condition} r{pr.repeat}")
                rec = execute(pr, found.exe, s, sources, parent, multi_condition=multi)
                records.setdefault(p.case.name, {}).setdefault(pr.condition, []).append(rec)
                all_records.append(rec)
    except isolation.IsolationError as exc:
        _err(f"cps eval: {exc}")
        return EXIT_ISOLATION

    results = [
        report.isolated_case_result(
            p.case.name,
            "codex",
            p.case.expect,
            records.get(p.case.name, {}),
            s.threshold,
            p.notes,
        )
        for p in plans
    ]
    changes = report.compare(results, previous) if previous else []
    shown = [c for c in conditions.CONDITIONS if any(c in p.conditions for p in plans)]
    usage: dict[str, int] = {}
    judge_usage: dict[str, int] = {}
    for rec in all_records:
        for total, part in ((usage, rec["usage"]), (judge_usage, rec["judge_usage"])):
            for k, v in part.items():
                total[k] = total.get(k, 0) + v
    outcomes = {o: sum(1 for r in all_records if r["outcome"] == o) for o in report.OUTCOMES}
    shadowed = sorted({p for r in all_records for p in r["shadowed"]})
    meta = {
        "schema": report.REPORT_SCHEMA_V2,
        "created": now,
        "repo": s.repo.name,
        "runtime": RUNTIME,
        "runtime_version": found.version,
        "model": s.model,
        "judge_model": s.judge_model,
        "threshold": s.threshold,
        "conditions": shown,
        "sources": sources.sizes,
        "outcomes": outcomes,
        "usage": usage,
        "judge_usage": judge_usage,
        "shadowed_in_caller_home": shadowed,
    }
    payload = {
        **meta,
        "cases": [r.to_dict() for r in results],
        "runs": [
            {k: rec[k] for k in ("case", "condition", "repeat", "outcome", "score", "run_dir")}
            for rec in all_records
        ],
        "summary": {
            "cases": len(results),
            "met": sum(r.met for r in results),
            "flips": report.flip_counts(results),
        },
        "compare": {"against": str(previous.get("_path")), "changes": changes}
        if previous
        else None,
    }
    (s.out / "report.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (s.out / "report.md").write_text(
        report.isolated_markdown(results, shown, meta), encoding="utf-8"
    )

    _out(report.isolated_table(results, shown))
    for change in changes:
        _out(f"{change['change']}: {change['case']} (real {change['was']} -> {change['now']})")
    bad = outcomes["contaminated"] + outcomes["harness-error"]
    if outcomes["contaminated"]:
        _out(f"contaminated: {outcomes['contaminated']} run(s) loaded a canary; isolation failed")
    if outcomes["harness-error"]:
        _out(f"harness-error: {outcomes['harness-error']} run(s); see run.json under {s.out}")
    if shadowed:
        _out(f"kept out by the scratch HOME: {', '.join(shadowed)}")
    _out(f"report: {s.out / 'report.md'}")
    regressed = any(c["change"] == "regressed" for c in changes)
    return 0 if all(r.met for r in results) and not regressed and not bad else 1
