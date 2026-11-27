"""``cps eval``: A/B evals for agent instructions (docs/evals.md).

``--runtime claude`` (the default, v1) wraps ``claude plugin eval``.
``--runtime codex`` (v2) is cps's own isolated runner
(:mod:`cps_harness.eval.isolated`).

Exit codes: 0 every case met its expectation; 1 a case missed it, a run was
partial, contaminated or a harness error, ``claude`` produced no result, or
``--compare`` found a regression; 2 bad input (case files, flags, a baseline
that is not comparable); 3 the runtime is missing or too old, or (codex) its
API key is not set; 4 (codex) the isolation preflight refused to start.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shlex
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cps_harness.engine import CpsError
from cps_harness.eval import conditions, isolated, plugin, report, runner
from cps_harness.eval.cases import ABLATIONS, MAX_RUNS, CaseError, load_cases
from cps_harness.manifest import state_home

EXIT_CLAUDE = 3
RUNTIMES = ("claude", "codex")
CODEX_ONLY = ("condition", "defects", "timeout")


def _out(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


def _now() -> datetime:
    return datetime.now(UTC)


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    help_text = (
        "A/B-test .agents/evals cases: with and without the rendered plugin (Claude Code), "
        "or under isolated conditions (--runtime codex)"
    )
    p = sub.add_parser("eval", parents=[common], help=help_text, description=help_text)
    p.add_argument("repo", nargs="?", metavar="REPO", help="repo root (default: .)")
    p.add_argument("--case", action="append", metavar="GLOB", help="only cases matching (repeat)")
    p.add_argument("--runs", type=int, metavar="N", help="runs per arm for every case")
    p.add_argument("--model", help="model ID for every case (default: each case's tier alias)")
    p.add_argument("--judge-model", help="model for llm and baseline graders")
    p.add_argument("--ablation", choices=sorted(ABLATIONS), help="override every case.toml")
    p.add_argument(
        "--threshold",
        type=float,
        default=report.DEFAULT_THRESHOLD,
        help="score at which a run passes (default: 1.0)",
    )
    p.add_argument("--max-cost-usd", type=float, metavar="USD", help="passed to claude")
    p.add_argument("--out", metavar="DIR", help="report folder (default: under the cps state dir)")
    p.add_argument("--compare", metavar="REPORT", help="an earlier report.json to diff against")
    p.add_argument("--keep-temp", action="store_true", help="keep the rendered plugin folder")
    p.add_argument(
        "--runtime",
        choices=RUNTIMES,
        default="claude",
        help="claude (v1, claude plugin eval) or codex (v2, the isolated runner)",
    )
    p.add_argument(
        "--condition",
        action="append",
        choices=conditions.CONDITIONS,
        help="codex: only these conditions (repeat; default: all four)",
    )
    p.add_argument(
        "--defects",
        metavar="FILE",
        help="codex: TOML of one seeded defect per case; replaces a case.toml [defect]",
    )
    p.add_argument(
        "--key-env",
        metavar="NAME",
        default="CODEX_API_KEY",
        help="codex: variable holding the API key passed to codex as CODEX_API_KEY",
    )
    p.add_argument("--timeout", type=float, metavar="S", help="codex: seconds per codex exec")
    p.set_defaults(func=cmd_eval)


def _select(cases: list, globs: list[str] | None) -> list:
    if not globs:
        return cases
    chosen = [c for c in cases if any(fnmatch.fnmatchcase(c.name, g) for g in globs)]
    if not chosen:
        raise CpsError(f"no case matches --case {' '.join(globs)}")
    return chosen


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def cmd_eval(args: argparse.Namespace) -> int:
    repo = Path(args.repo or ".").absolute()
    evals_dir = repo / ".agents" / "evals"
    if args.runs is not None and not 1 <= args.runs <= MAX_RUNS:
        raise CpsError(f"--runs must be from 1 to {MAX_RUNS}")
    if not 0.0 <= args.threshold <= 1.0:
        raise CpsError("--threshold must be from 0 to 1")
    try:
        cases = _select(load_cases(evals_dir), args.case)
    except CaseError as exc:
        raise CpsError(str(exc)) from exc
    previous = None
    if args.compare:
        previous = _read_json(Path(args.compare))
        if previous is None:
            raise CpsError(f"--compare: not a readable report: {args.compare}")

    if args.runtime == "codex":
        return _cmd_codex(args, repo, cases, previous)
    used = [f"--{name.replace('_', '-')}" for name in CODEX_ONLY if getattr(args, name)]
    if used:
        raise CpsError(f"{', '.join(used)} only apply to --runtime codex")
    if previous is not None:
        problems = report.comparable({"runtime": "claude", "threshold": args.threshold}, previous)
        if problems:
            raise CpsError(f"--compare: not a comparable baseline: {'; '.join(problems)}")

    groups = plugin.plan_groups(cases, model=args.model, runs=args.runs, ablation=args.ablation)
    stamp = _now().strftime("%Y%m%dT%H%M%SZ")
    plugin_dir = Path(tempfile.gettempdir()) / f"cps-eval-{stamp}-{os.getpid()}"
    out = Path(args.out).absolute() if args.out else state_home() / "cps" / "eval" / stamp
    files = plugin.build_plugin(repo, groups)

    def command(exe: str, group: plugin.Group) -> list[str]:
        return runner.build_command(
            exe,
            plugin_dir,
            group,
            out / "claude" / f"{group.name}.json",
            out / "claude" / group.name,
            judge_model=args.judge_model,
            max_cost_usd=args.max_cost_usd,
        )

    if args.dry_run:
        try:
            found = runner.check_claude()
            exe, status = found.exe, f"claude {found.version}"
        except runner.ClaudeUnavailable as exc:
            exe, status = runner.find_claude() or "claude", f"would stop with exit 3: {exc}"
        _out(f"[dry-run] would render {len(files)} file(s) into {plugin_dir}")
        for group in groups:
            names = ", ".join(c.name for c in group.cases)
            _out(f"[dry-run] group {group.name}: {names}")
            _out(shlex.join(command(exe, group)))
        _out(f"[dry-run] would write the report to {out}")
        _out(f"[dry-run] {status}")
        return 0

    try:
        claude = runner.check_claude()
    except runner.ClaudeUnavailable as exc:
        _err(f"cps eval: {exc}")
        return EXIT_CLAUDE

    (out / "claude").mkdir(parents=True, exist_ok=True)
    plugin.write_plugin(files, plugin_dir)
    group_meta: list[dict[str, Any]] = []
    results: list[report.CaseResult] = []
    failed_groups = 0
    try:
        for group in groups:
            cmd = command(claude.exe, group)
            _err(f"cps eval: running {group.name} ({len(group.cases)} case(s))")
            proc = runner.run(cmd)
            log = out / "claude" / f"{group.name}.log"
            log.write_text(
                f"$ {shlex.join(cmd)}\nexit {proc.returncode}\n--- stdout\n{proc.stdout}"
                f"\n--- stderr\n{proc.stderr}",
                encoding="utf-8",
            )
            data = _read_json(out / "claude" / f"{group.name}.json")
            meta = {
                "name": group.name,
                "ablation": group.ablation,
                "model": group.model,
                "runs": group.runs,
                "command": cmd,
                "exit_code": proc.returncode,
                "claude_version": data.get("claudeVersion") if data else None,
                "partial": bool(data.get("partial")) if data else None,
                "partial_reason": data.get("partialReason") if data else None,
                "log": str(log),
            }
            group_meta.append(meta)
            if data is None:
                failed_groups += 1
                _err(
                    f"cps eval: {group.name}: claude exited {proc.returncode} with no "
                    f"JSON result; see {log}"
                )
            elif data.get("partial"):
                failed_groups += 1
                _err(f"cps eval: {group.name}: partial result ({data.get('partialReason')})")
            entries = {c.get("name"): c for c in (data or {}).get("cases", [])}
            for case in group.cases:
                results.append(
                    report.case_result(
                        case.name,
                        group.name,
                        case.expect,
                        entries.get(case.name),
                        args.threshold,
                    )
                )
    finally:
        if args.keep_temp:
            _err(f"cps eval: kept the plugin at {plugin_dir}")
        else:
            shutil.rmtree(plugin_dir, ignore_errors=True)

    changes = report.compare(results, previous) if previous else []
    meta = {
        "schema": report.REPORT_SCHEMA,
        "created": _now().isoformat(timespec="seconds"),
        "repo": repo.name,
        "runtime": "claude",
        "claude_version": claude.version,
        "threshold": args.threshold,
        "judge_model": args.judge_model,
        "groups": group_meta,
    }
    payload = {
        **meta,
        "cases": [r.to_dict() for r in results],
        "summary": {
            "cases": len(results),
            "met": sum(r.met for r in results),
            "flips": report.flip_counts(results),
        },
        "compare": {"against": args.compare, "changes": changes} if previous else None,
    }
    (out / "report.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (out / "report.md").write_text(report.markdown(results, meta), encoding="utf-8")

    _out(report.table(results))
    for change in changes:
        _out(f"{change['change']}: {change['case']} (with-arm {change['was']} -> {change['now']})")
    _out(f"report: {out / 'report.md'}")
    regressed = any(c["change"] == "regressed" for c in changes)
    ok = all(r.met for r in results) and not failed_groups and not regressed
    return 0 if ok else 1


def _cmd_codex(args: argparse.Namespace, repo: Path, cases: list, previous: dict | None) -> int:
    """``cps eval --runtime codex``: flags checked here, the run in :mod:`isolated`."""
    if args.max_cost_usd is not None:
        raise CpsError("--max-cost-usd has no codex exec equivalent; cap the cost with --runs")
    if args.keep_temp:
        raise CpsError("--keep-temp applies to claude only; codex run folders are always kept")
    if not args.model:
        raise CpsError(
            "--runtime codex needs --model <id>: an eval pins its model, and the codex "
            "renderer maps tiers to reasoning effort only"
        )
    if args.timeout is not None and args.timeout <= 0:
        raise CpsError("--timeout must be positive")
    # contract v1.4: a case's own [defect]; a --defects table replaces it for that case
    defects = {c.name: c.defect for c in cases if c.defect is not None}
    if args.defects:
        try:
            overrides = conditions.load_defects(Path(args.defects))
        except conditions.ConditionError as exc:
            raise CpsError(str(exc)) from exc
        unknown = sorted(set(overrides) - {c.name for c in load_cases(repo / ".agents" / "evals")})
        if unknown:
            raise CpsError(f"--defects names unknown case(s): {', '.join(unknown)}")
        defects.update(overrides)
    stamp = _now().strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out).absolute() if args.out else state_home() / "cps" / "eval" / stamp
    settings = isolated.Settings(
        repo=repo,
        out=out,
        model=args.model,
        judge_model=args.judge_model or args.model,
        threshold=args.threshold,
        key_source=args.key_env,
        conditions=tuple(args.condition or conditions.CONDITIONS),
        explicit_conditions=bool(args.condition),
        runs=args.runs,
        ablation=args.ablation,
        defects=defects,
        timeout=args.timeout,
    )
    if previous is not None:
        meta = {"runtime": "codex", "model": settings.model, "threshold": settings.threshold}
        problems = report.comparable(meta, previous)
        if problems:
            raise CpsError(f"--compare: not a comparable baseline: {'; '.join(problems)}")
        previous = {**previous, "_path": args.compare}
    try:
        return isolated.run_eval(
            cases,
            settings,
            previous,
            dry=args.dry_run,
            now=_now().isoformat(timespec="seconds"),
        )
    except (isolated.PlanError, conditions.ConditionError) as exc:
        raise CpsError(str(exc)) from exc
