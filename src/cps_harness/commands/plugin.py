"""``cps plugin build`` and ``cps plugin marketplace`` (docs/plugin.md).

Exit codes follow ``cps``: 0 success (validate passed or skipped, and says
which); 1 ``claude plugin validate`` failed; 2 bad input (no ``.agents/``, a
name Claude Code refuses, an unsafe ``--out``).

The shared ``common`` flags (``--adapters``, ``--only``, ``--all``) select
adapters for ``sync``; a plugin build uses no adapter, so they aren't offered.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cps_harness.plugin import build, marketplace, names, validate
from cps_harness.plugin.tree import Tree, TreeError, write_tree

DEFAULT_BUILD_DIR = Path("dist") / "plugins"
DEFAULT_MARKETPLACE_DIR = Path("dist") / "marketplace"


def _out(text: str) -> None:
    sys.stdout.write(text + "\n")


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


def _repo(args: argparse.Namespace) -> Path:
    return Path(args.repo or ".").resolve()


def _options(args: argparse.Namespace, repo: Path) -> build.Options:
    return build.Options(
        name=args.name or names.default_name(repo),
        version=args.version,
        description=args.description,
        author=args.author,
    )


def _check_out(out: Path, repo: Path) -> None:
    agents = repo / ".agents"
    if out == agents or out.is_relative_to(agents):
        raise TreeError(f"--out {out} is inside .agents/, the source tree")


def _write(out: Path, tree: Tree, label: str, notes: list[str]) -> None:
    removed = write_tree(out, tree)
    for path in removed:
        _out(f"removed {path} (no longer built)")
    for note in notes:
        _out(f"note: {note}")
    _out(f"{label}: wrote {len(tree.files)} file(s) to {out}")


def _validate(args: argparse.Namespace, *targets: Path) -> int:
    """Validate each target in turn. A marketplace run reads no plugin
    component files, so the marketplace command passes the plugin folder too."""
    if not args.validate:
        return 0
    worst = 0
    for target in targets:
        outcome = validate.run(target, strict=args.strict)
        for line in outcome.lines:
            (_err if outcome.failed else _out)(line)
        if outcome.status == "skipped":
            return 0
        worst = max(worst, 1 if outcome.failed else 0)
    return worst


def cmd_build(args: argparse.Namespace) -> int:
    repo = _repo(args)
    try:
        options = _options(args, repo)
        result = build.render_plugin(repo, options)
        out = Path(args.out).resolve() if args.out else repo / DEFAULT_BUILD_DIR / options.name
        _check_out(out, repo)
        _write(out, result.tree, f"plugin {options.name}", result.notes)
    except (build.PluginError, names.PluginNameError, TreeError) as exc:
        _err(f"cps plugin build: error: {exc}")
        return 2
    return _validate(args, out)


def cmd_marketplace(args: argparse.Namespace) -> int:
    repo = _repo(args)
    try:
        options = _options(args, repo)
        result = build.render_plugin(repo, options)
        market = args.marketplace_name or options.name
        tree = marketplace.render_marketplace(
            name=market,
            owner=args.owner or market,
            description=args.marketplace_description
            or f"Self-hosted marketplace for {options.name}, built by cps from .agents/.",
            built=result,
        )
        out = Path(args.out).resolve() if args.out else repo / DEFAULT_MARKETPLACE_DIR
        _check_out(out, repo)
        _write(out, tree, f"marketplace {market}", result.notes)
        _out(f"add it with: claude plugin marketplace add {out}")
        _out(f"then:        claude plugin install {options.name}@{market}")
    except (build.PluginError, names.PluginNameError, TreeError, ValueError) as exc:
        _err(f"cps plugin marketplace: error: {exc}")
        return 2
    return _validate(args, out, out / marketplace.PLUGINS_DIR / options.name)


def _shared(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", nargs="?", metavar="REPO", help="repo holding .agents/ (default: .)")
    p.add_argument("--name", metavar="NAME", help="plugin name, kebab-case (default: repo name)")
    p.add_argument(
        "--version",
        metavar="V",
        help="pin plugin.json version (default: none, "
        "so a git-hosted marketplace versions by commit)",
    )
    p.add_argument("--description", metavar="TEXT", help="plugin description")
    p.add_argument("--author", metavar="NAME", help="plugin author name (default: none)")
    p.add_argument(
        "--validate",
        action="store_true",
        help="run `claude plugin validate --json` on the output; skipped, with a "
        "message, when claude is not on PATH",
    )
    p.add_argument("--strict", action="store_true", help="with --validate: warnings fail too")


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    del common  # no adapter selection here; see the module docstring
    plugin = sub.add_parser(
        "plugin",
        help="build a Claude Code plugin or marketplace from .agents/",
        description="Build a Claude Code plugin or a self-hosted marketplace from .agents/.",
    )
    actions = plugin.add_subparsers(dest="plugin_command", required=True, metavar="ACTION")

    p = actions.add_parser(
        "build",
        help="render .agents/ into a Claude Code plugin folder",
        description="Render .agents/ into a Claude Code plugin folder.",
    )
    _shared(p)
    p.add_argument("--out", metavar="DIR", help="output folder (default: dist/plugins/<name>)")
    p.set_defaults(func=cmd_build)

    p = actions.add_parser(
        "marketplace",
        help="build the plugin into a self-hosted marketplace folder",
        description="Write .claude-plugin/marketplace.json and the plugin under "
        "plugins/<name>, listed by the relative source ./plugins/<name>.",
    )
    _shared(p)
    p.add_argument("--out", metavar="DIR", help="marketplace root (default: dist/marketplace)")
    p.add_argument("--marketplace-name", metavar="NAME", help="marketplace name (default: --name)")
    p.add_argument("--owner", metavar="NAME", help="owner.name (default: the marketplace name)")
    p.add_argument("--marketplace-description", metavar="TEXT", help="marketplace description")
    p.set_defaults(func=cmd_marketplace)
