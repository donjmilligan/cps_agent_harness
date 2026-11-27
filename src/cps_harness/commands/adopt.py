"""``cps adopt PATH``: take ownership of a foreign path an adapter entry wants.

The user's version is backed up under ``$XDG_STATE_HOME/cps/backups/<id>/``
and recorded in the manifest; the next ``cps sync`` (or ``cps install`` with
``--global``) writes cps's version. For a merge target (``merge-json`` /
``merge-toml``), every collision in the file, or the one named as
``PATH#<key>.<name>``, becomes a cps-owned sub-entry; the whole file is copied
to the backup and nothing else in it changes. ``cps revert`` puts the user's
version back. See docs/adopt-revert.md.

Exit codes follow ``cps``: 0 adopted (or, with ``--dry-run``, would adopt);
1 nothing adopted (the path isn't foreign, isn't wanted, or can't be merged);
2 bad input.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from cps_harness import cli, engine
from cps_harness.manifest import Manifest, global_manifest_path, home_dir


def _split(raw: str) -> tuple[str, list[tuple[str, str]]]:
    """``path#key.name`` -> (path, [(key, name)]). The name is the last segment."""
    path, sep, sub = raw.partition("#")
    if not sep:
        return path, []
    key, dot, name = sub.rpartition(".")
    if not dot or not key or not name:
        raise engine.CpsError(f"{raw!r}: name a sub-entry as PATH#<key spec>.<name>")
    return path, [(key, name)]


def _target(raw: str, bases: list[Path], scope_name: str) -> str:
    """The path relative to the scope base. The path itself is never resolved (it
    may be the very link cps is to replace); its folder is, as a fallback, so an
    absolute path through a symlinked temp or home folder still matches."""
    text = raw
    if scope_name == "global" and (text == "~" or text.startswith("~/")):
        text = str(bases[0]) + text[1:]
    path = Path(text)
    if not path.is_absolute():
        path = bases[0] / path
    plain = Path(os.path.normpath(path))
    candidates = [plain, Path(os.path.realpath(plain.parent)) / plain.name]
    for candidate in candidates:
        for base in bases:
            if candidate.is_relative_to(base):
                rel = candidate.relative_to(base)
                if rel.as_posix() in {"", "."}:
                    raise engine.CpsError(
                        f"{raw}: name a path inside {base}, not the folder itself"
                    )
                return rel.as_posix()
    where = "$HOME" if scope_name == "global" else str(bases[0])
    raise engine.CpsError(f"{raw} is not under {where}")


def cmd_adopt(args: argparse.Namespace) -> int:
    if args.runtime:
        if args.only and args.only != args.runtime:
            raise engine.CpsError("--runtime and --only name different adapters; use one")
        args.only = args.runtime
    adapters = cli._adapters(args)
    raw_path, names = _split(args.path)
    if args.global_:
        if args.repo:
            raise engine.CpsError("--global adopts under $HOME; drop --repo")
        manifest = Manifest.load(global_manifest_path())
        source = cli._global_source(args, manifest)
        if not (source / ".agents").is_dir():
            raise engine.CpsError(f"no .agents/ folder in {source} (the install source)")
        scope = cli._global_scope(source)
        repo = None
        label, next_step = "global", "cps install"
    else:
        repo = Path(args.repo or ".").absolute()
        cli._require_agents(repo)
        scope = cli._project_scope(repo)
        manifest = Manifest.load(scope.manifest_path)
        label, next_step = str(repo), f"cps sync {repo}"
    unresolved = repo if repo is not None else home_dir()
    target = _target(raw_path, [scope.base, unresolved.absolute()], scope.name)
    selected, partial = cli._select(adapters, args, repo, cli._managed(manifest))
    plan = engine.build_plan(adapters, scope, selected, partial=partial)
    report = engine.adopt(plan, manifest, target, names, dry_run=args.dry_run)
    cli._print_report(report, args, label)
    if report.errors:
        return 1
    if not args.dry_run:
        cli._out(f"next: run `{next_step}` to write cps's version; `cps revert` undoes both")
    return 0


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    p = sub.add_parser(
        "adopt",
        parents=[common],
        help="back up a foreign path an adapter wants and let cps own it",
        description=(
            "Back up a foreign file, link or folder at a path an adapter entry wants "
            "(or the colliding entries of a merge target) and record it as cps's; the "
            "next sync writes cps's version. PATH is relative to the repo (or $HOME "
            "with --global); PATH#<key>.<name> picks one merge sub-entry."
        ),
    )
    p.add_argument("path", metavar="PATH", help="the path to adopt (PATH#<key>.<name>: one entry)")
    p.add_argument("--repo", metavar="REPO", help="repo root (default: .)")
    p.add_argument("--runtime", metavar="R", help="the adapter that wants the path")
    p.add_argument("--global", dest="global_", action="store_true", help="adopt a path under $HOME")
    p.add_argument("--from", dest="source", metavar="DIR", help="with --global: the install source")
    p.set_defaults(func=cmd_adopt)
