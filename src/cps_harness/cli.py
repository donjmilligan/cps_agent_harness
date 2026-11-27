"""cps: link or render one .agents/ tree into every agent runtime.

Exit codes: 0 success; 1 problems found (doctor findings, renderer errors);
2 bad input (adapter files, conflicts, a missing ``.agents/``).
"""

from __future__ import annotations

import argparse
import importlib
import json
import pkgutil
import sys
from pathlib import Path

from cps_harness import __version__, doctor, engine
from cps_harness import lint as content_lint
from cps_harness.adapters import (
    Adapter,
    AdapterError,
    cps_root,
    default_adapters_dir,
    detect_hits,
    is_detected,
    load_adapters,
)
from cps_harness.manifest import (
    Manifest,
    ManifestError,
    global_manifest_path,
    home_dir,
    repo_manifest_path,
)

QUIET_ACTIONS = frozenset({"ok", "same", "forget"})


def _out(text: str = "") -> None:
    sys.stdout.write(text + "\n")


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


# --------------------------------------------------------------------------- helpers


def _adapters(args: argparse.Namespace) -> list[Adapter]:
    directory = Path(args.adapters) if args.adapters else default_adapters_dir()
    return load_adapters(directory)


def _select(
    adapters: list[Adapter],
    args: argparse.Namespace,
    repo: Path | None,
    managed: set[str],
) -> tuple[set[str], bool]:
    """Return (selected adapter names, partial). Default: detected or already managed."""
    names = {a.name for a in adapters}
    if args.only:
        wanted = {n.strip() for n in args.only.split(",") if n.strip()}
        unknown = sorted(wanted - names)
        if unknown:
            raise engine.CpsError(
                f"unknown adapter(s) for --only: {', '.join(unknown)} "
                f"(known: {', '.join(sorted(names)) or 'none'})"
            )
        return wanted, True
    if args.all:
        return names, False
    home = home_dir()
    return {a.name for a in adapters if a.name in managed or is_detected(a, repo, home)}, False


def _managed(manifest: Manifest) -> set[str]:
    return {r for e in manifest.entries.values() for r in e.runtimes}


def _repo(args: argparse.Namespace) -> Path:
    return Path(args.repo or ".").absolute()


def _require_agents(repo: Path) -> None:
    if not (repo / ".agents").is_dir():
        raise engine.CpsError(f"no .agents/ folder in {repo}; run `cps init {repo}` first")


def _print_report(report: engine.Report, args: argparse.Namespace, label: str) -> None:
    prefix = "[dry-run] would " if args.dry_run else ""
    warnings = 0
    for event in report.events:
        if event.action in QUIET_ACTIONS and not args.verbose:
            continue
        text = " ".join(p for p in (event.target, event.detail) if p)
        if event.action in engine.PROBLEMS:
            warnings += 1
            _err(f"{event.action}: {text}")
        elif event.action in engine.CHANGES:
            _out(f"{prefix}{event.action} {text}")
        else:
            _out(f"{event.action} {text}")
    if report.changes == 0:
        _out(f"{label}: nothing to do")
    else:
        verb = "would make" if args.dry_run else "made"
        _out(f"{label}: {verb} {report.changes} change(s)")
    if warnings:
        _out(f"{label}: {warnings} problem(s); see above")


def _project_scope(repo: Path) -> engine.Scope:
    return engine.make_scope("project", repo, repo, repo_manifest_path(repo))


def _global_scope(source_root: Path) -> engine.Scope:
    return engine.make_scope("global", home_dir(), source_root, global_manifest_path())


def _sync_repo(args: argparse.Namespace, repo: Path) -> int:
    adapters = _adapters(args)
    scope = _project_scope(repo)
    manifest = Manifest.load(scope.manifest_path)
    selected, partial = _select(adapters, args, repo, _managed(manifest))
    plan = engine.build_plan(adapters, scope, selected, partial=partial)
    if args.verbose:
        _out(f"adapters: {', '.join(sorted(selected)) or 'none'}")
    report = engine.apply(plan, manifest, dry_run=args.dry_run)
    _print_report(report, args, str(repo))
    return 1 if report.errors else 0


# --------------------------------------------------------------------------- commands


def cmd_init(args: argparse.Namespace) -> int:
    repo = _repo(args)
    if not repo.is_dir():
        raise engine.CpsError(f"not a folder: {repo}")
    created = engine.scaffold(repo, dry_run=args.dry_run)
    prefix = "[dry-run] would " if args.dry_run else ""
    for path in created:
        _out(f"{prefix}create {path}")
    if args.dry_run and created:
        _out("(sources do not exist yet, so the sync plan below is partial)")
    return _sync_repo(args, repo)


def cmd_sync(args: argparse.Namespace) -> int:
    repo = _repo(args)
    _require_agents(repo)
    return _sync_repo(args, repo)


def _global_source(args: argparse.Namespace, manifest: Manifest | None = None) -> Path:
    if getattr(args, "source", None):
        return Path(args.source).absolute()
    if manifest is not None and manifest.source_root:
        return Path(manifest.source_root)
    return cps_root()


def cmd_install(args: argparse.Namespace) -> int:
    adapters = _adapters(args)
    manifest = Manifest.load(global_manifest_path())
    source = _global_source(args)
    if not (source / ".agents").is_dir():
        raise engine.CpsError(f"no .agents/ folder in {source} (the install source)")
    scope = _global_scope(source)
    selected, partial = _select(adapters, args, None, _managed(manifest))
    plan = engine.build_plan(adapters, scope, selected, partial=partial)
    report = engine.apply(plan, manifest, dry_run=args.dry_run)
    _print_report(report, args, "global")
    return 1 if report.errors else 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    manifest = Manifest.load(global_manifest_path())
    if not manifest.entries and not manifest.dirs:
        _out(f"global: nothing installed (no manifest at {manifest.path})")
        return 0
    only = None
    if args.only:
        only = {n.strip() for n in args.only.split(",") if n.strip()}
    scope = _global_scope(_global_source(args, manifest))
    report = engine.uninstall(scope, manifest, only, dry_run=args.dry_run)
    _print_report(report, args, "global")
    return 1 if report.errors else 0


def cmd_doctor(args: argparse.Namespace) -> int:
    adapters = _adapters(args)
    repo = _repo(args)
    has_repo = (repo / ".agents").is_dir()
    if not has_repo and not args.global_:
        raise engine.CpsError(f"no .agents/ folder in {repo}; pass a repo or --global")
    if not has_repo and args.lint_only:
        raise engine.CpsError(f"no .agents/ folder in {repo} to lint")
    findings: list[doctor.Finding] = []
    scopes: list[engine.Scope] = []
    plans: list[engine.Plan] = []
    selected: set[str] = set()
    if has_repo and not args.lint_only:
        scope = _project_scope(repo)
        manifest = Manifest.load(scope.manifest_path)
        chosen, partial = _select(adapters, args, repo, _managed(manifest))
        selected |= chosen
        plan = engine.build_plan(adapters, scope, chosen, partial=partial)
        findings += doctor.diagnose(plan, manifest)
        scopes.append(scope)
        plans.append(plan)
    if args.global_ and not args.lint_only:
        manifest = Manifest.load(global_manifest_path())
        scope = _global_scope(_global_source(args, manifest))
        chosen, partial = _select(adapters, args, None, _managed(manifest))
        selected |= chosen
        plan = engine.build_plan(adapters, scope, chosen, partial=partial)
        findings += doctor.diagnose(plan, manifest)
        scopes.append(scope)
        plans.append(plan)
    findings += doctor.shadowed([a for a in adapters if a.name in selected], scopes)
    findings += doctor.double_loads(adapters, plans)
    failures = [f for f in findings if doctor.is_failure(f)]
    lint = doctor.lint(repo) if has_repo and not args.no_lint else None
    lint_failed = lint is not None and content_lint.failed(lint)

    if args.json:
        payload = {
            "repo": str(repo) if has_repo else None,
            "global": bool(args.global_),
            "adapters": sorted(selected),
            "ok": not failures and not lint_failed,
            "findings": [f.to_dict() for f in findings],
        }
        if lint is not None:
            payload["lint"] = [f.to_dict() for f in lint]
        _out(json.dumps(payload, indent=2))
    else:
        for f in findings:
            where = f.target or "-"
            owners = f" [{','.join(f.runtimes)}]" if f.runtimes and args.verbose else ""
            _out(f"{f.category:9} {f.scope:8} {where}: {f.detail}{owners}")
        counts = {c: sum(f.category == c for f in findings) for c in doctor.CATEGORIES}
        summary = ", ".join(f"{n} {c}" for c, n in counts.items() if n)
        if args.lint_only:
            _out("doctor: file checks skipped (--lint-only)")
        elif not findings:
            _out("doctor: clean")
        elif not failures:
            _out(f"doctor: clean apart from warnings ({summary})")
        else:
            _out(f"doctor: {summary}")
        for line in content_lint.text_lines(lint) if lint is not None else []:
            _out(line)
    return 1 if failures or lint_failed else 0


def cmd_adapters(args: argparse.Namespace) -> int:
    adapters = _adapters(args)
    repo = _repo(args)
    home = home_dir()
    repo_arg = repo if (repo / ".agents").is_dir() else None
    managed = _managed(Manifest.load(repo_manifest_path(repo))) if repo_arg else set()
    rows = []
    for a in adapters:
        detected = is_detected(a, repo_arg, home)
        hits = detect_hits(a, repo_arg, home)
        why = ", ".join(hits) if hits else ("no detect rules" if not a.detect else "-")
        rows.append(
            (
                a.name,
                a.display,
                "yes" if detected else "no",
                "yes" if a.name in managed else "no",
                f"{len(a.specs('project'))}/{len(a.specs('global'))}",
                why,
            )
        )
    header = ("name", "display", "detected", "managed", "proj/glob", "detected by")
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]
    for row in [header, *rows]:
        _out("  ".join(str(c).ljust(w) for c, w in zip(row, widths, strict=True)).rstrip())
    if not adapters:
        _out("(no adapters found)")
    return 0


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--adapters", metavar="DIR", help="adapter folder (default: the cps checkout's adapters/)"
    )
    common.add_argument("--only", metavar="A,B", help="only these adapters (ignores detect)")
    common.add_argument("--all", action="store_true", help="every adapter, ignoring detect")
    common.add_argument("--dry-run", action="store_true", help="print the plan; touch nothing")
    common.add_argument("-v", "--verbose", action="store_true", help="also show unchanged paths")

    parser = argparse.ArgumentParser(prog="cps", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version=f"cps {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(
        name: str, func: object, help_text: str, *, repo: bool = True
    ) -> argparse.ArgumentParser:
        p = sub.add_parser(name, parents=[common], help=help_text, description=help_text)
        if repo:
            p.add_argument("repo", nargs="?", metavar="REPO", help="repo root (default: .)")
        p.set_defaults(func=func)
        return p

    add("init", cmd_init, "scaffold .agents/ if missing, then sync")
    add("sync", cmd_sync, "link or render .agents/ into each detected runtime's folders")
    p = add("doctor", cmd_doctor, "report stale, edited, dangling, foreign and shadowed paths")
    p.add_argument(
        "--global", dest="global_", action="store_true", help="also check global installs"
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    only = p.add_mutually_exclusive_group()
    only.add_argument("--no-lint", action="store_true", help="skip the content lint")
    only.add_argument("--lint-only", action="store_true", help="run only the content lint")
    p = add("install", cmd_install, "apply [[global]] entries under $HOME", repo=False)
    p.add_argument(
        "--from", dest="source", metavar="DIR", help="source tree (default: the cps checkout)"
    )
    add("uninstall", cmd_uninstall, "remove unchanged global paths cps installed", repo=False)
    add("adapters", cmd_adapters, "list adapters and whether each is detected")
    _register_plugins(sub, common)
    return parser


def _register_plugins(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    """Load every ``cps_harness.commands.<name>`` module and let it add subcommands."""
    from cps_harness import commands

    for info in sorted(pkgutil.iter_modules(commands.__path__), key=lambda m: m.name):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{commands.__name__}.{info.name}")
        module.register(sub, common)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (AdapterError, ManifestError, engine.CpsError) as exc:
        _err(f"cps: error: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
