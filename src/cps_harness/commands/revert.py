"""``cps revert [REPO] [--global]``: undo what cps did, driven by the manifest.

Removes every cps-owned file, link and merge sub-entry that is unchanged since
cps wrote it; keeps and reports the edited ones; puts adopted backups back;
removes the empty folders cps created and, in a repo, the cps managed block in
``.gitignore`` or ``.git/info/exclude``. The user's own keys in merge targets,
and ``.agents/``, are never touched. See docs/adopt-revert.md.

Exit codes follow ``cps``: 0 everything was undone (or, with ``--dry-run``,
would be); 1 something was kept (an edited file, an occupied path) or failed,
and stays in the manifest so that running revert again finishes the job;
2 bad input.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from cps_harness import cli, engine
from cps_harness.manifest import Manifest, global_manifest_path


def cmd_revert(args: argparse.Namespace) -> int:
    if args.global_:
        if args.repo:
            raise engine.CpsError("--global reverts the install under $HOME; drop REPO")
        manifest = Manifest.load(global_manifest_path())
        scope = cli._global_scope(cli._global_source(args, manifest))
        label = "global"
    else:
        repo = Path(args.repo or ".").absolute()
        cli._require_agents(repo)
        scope = cli._project_scope(repo)
        manifest = Manifest.load(scope.manifest_path)
        label = str(repo)
    report = engine.revert(scope, manifest, dry_run=args.dry_run)
    cli._print_report(report, args, label)
    if report.errors:
        return 1
    if args.dry_run:
        return 0
    left = len(manifest.entries) + len(manifest.adopted)
    if left:
        cli._out(f"{label}: {left} item(s) kept in the manifest; deal with them, then revert again")
        return 1
    return 0


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    p = sub.add_parser(
        "revert",
        parents=[common],
        help="remove what cps wrote and restore adopted backups",
        description=(
            "Undo cps in a repo (or, with --global, under $HOME): remove every unchanged "
            "file, link and merge entry the manifest records, keep edited ones, restore "
            "adopted backups, remove empty folders cps made and the ignore block. "
            ".agents/ is left as it is."
        ),
    )
    p.add_argument("repo", nargs="?", metavar="REPO", help="repo root (default: .)")
    p.add_argument(
        "--global", dest="global_", action="store_true", help="revert the install under $HOME"
    )
    p.set_defaults(func=cmd_revert)
