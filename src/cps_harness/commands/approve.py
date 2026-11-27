"""``cps approve``, ``cps approvals`` and ``cps revoke``: standing approvals for outbound writes.

Per-write approval stays the default. ``cps approve <class>`` lifts it for one
write class, for this session (``--session <id>``) or always (``--always``,
project config, active once committed). Every grant prints exactly what it
covers. ``cps approvals`` lists what is in force; ``cps revoke`` removes it.
The rule: .agents/rules/messaging-safety.md, "Standing approval".
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from cps_harness.approvals import store
from cps_harness.approvals.classes import BUILTIN, NEVER, GrantError, coverage

SESSION_ENV = "CPS_SESSION_ID"
NO_SESSION = "none"


def _out(line: str = "") -> None:
    sys.stdout.write(line + "\n")


def _err(line: str) -> None:
    sys.stderr.write(line + "\n")


def _when(epoch: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(epoch))


def _project(args: argparse.Namespace) -> Path:
    return store.find_project(Path(args.project) if args.project else Path.cwd())


def _session_arg(value: str | None) -> tuple[bool, str | None]:
    """(given, session id or None for 'none'). Falls back to $CPS_SESSION_ID."""
    if value is None:
        value = os.environ.get(SESSION_ENV) or None
        if value is None:
            return False, None
    return True, (None if value == NO_SESSION else value)


def _classes(project: Path) -> dict:
    text = store.read_always_text(project)
    return store.parse_always(text).classes if text is not None else {}


# ------------------------------------------------------------------ approve


def cmd_approve(args: argparse.Namespace) -> int:
    project = _project(args)
    targets = tuple(args.target or ())
    statuses = tuple(args.status or ())
    try:
        classes = _classes(project)
        alias = store.validate(args.write_class, targets, statuses, classes)
    except (GrantError, store.StoreError) as exc:
        _err(f"cps approve: refused: {exc}")
        return 2
    lines = coverage(args.write_class, targets, statuses, alias)
    if args.always:
        grant = store.Grant(args.write_class, tuple(sorted(targets)), tuple(sorted(statuses)))
        try:
            added, path = store.add_always_grant(project, grant)
        except store.StoreError as exc:
            _err(f"cps approve: refused: {exc}")
            return 2
        verb = "ADDED" if added else "ALREADY PRESENT"
        _out(f"{verb}: always (until revoked), in {path}:")
        for line in lines:
            _out(line)
        _out(f"  project:  {project}")
        _out(
            "Not in force until committed: the guard honours an always grant only while it is "
            "in both the committed file and the working tree. Review the diff, then commit "
            f"{store.ALWAYS_PATH.as_posix()}."
        )
        _out("Covered writes are still logged with their exact text; anything else still asks.")
        return 0
    given, session_id = _session_arg(args.session)
    if not given:
        _err(
            "cps approve: refused: no session id. Pass --session <id> (the approval prompt and "
            f"the guard's messages name it), set ${SESSION_ENV}, use --session {NO_SESSION} for "
            "a runtime whose hooks get no session id, or --always."
        )
        return 2
    grant, path = store.add_session_grant(
        session_id, args.write_class, targets, statuses, str(project)
    )
    if session_id:
        until = f"the session ends ({_when(grant.expires_at)} at the latest)"
        who = f"session {session_id}"
    else:
        until, who = _when(grant.expires_at), "runtimes that send no session id"
    _out(f"GRANTED: for {who}, until {until}:")
    for line in lines:
        _out(line)
    _out(f"  project:  {project}")
    _out(f"  stored:   {path}")
    _out(
        f"Covered writes are still logged with their exact text to {store.state_dir() / 'log.jsonl'}"
        "; anything else still asks. Revoke: cps revoke " + args.write_class
    )
    return 0


# ---------------------------------------------------------------- approvals


def _session_files() -> list[Path]:
    root = store.state_dir()
    return sorted(root.glob("*.json")) if root.is_dir() else []


def _session_of(path: Path) -> str | None:
    return None if path.stem == store.NO_SESSION_KEY else path.stem


def cmd_approvals(args: argparse.Namespace) -> int:
    project = _project(args)
    now = time.time()
    _out(f"Standing approvals for {project} (default: every write asks)")
    _out("")
    _out("session grants:")
    count = 0
    for path in _session_files():
        try:
            grants = store.read_session(path)
        except store.StoreError as exc:
            _out(f"  MALFORMED (ignored, writes ask): {exc}")
            continue
        session_id = _session_of(path)
        for grant in grants:
            if grant.project != str(project) or not store.live(grant, session_id, now):
                continue
            count += 1
            who = session_id or "(no session id)"
            _out(f"  {grant.cls:<16} session {who}, until {_when(grant.expires_at)}")
            for label, values in (("targets", grant.targets), ("statuses", grant.statuses)):
                if values:
                    _out(f"  {'':<16} {label}: {', '.join(values)}")
    if not count:
        _out("  none")
    _out("")
    _out(f"always grants ({store.ALWAYS_PATH.as_posix()}):")
    state = store.always_state(project)
    if state.error:
        _out(f"  MALFORMED (no always grant is honoured, writes ask): {state.error}")
    for label, grants in (
        ("in force", state.active),
        ("NOT IN FORCE until committed", state.pending),
    ):
        for grant in grants:
            extra = [", ".join(v) for v in (grant.targets, grant.statuses) if v]
            _out(f"  {grant.cls:<16} {label}" + (f" ({'; '.join(extra)})" if extra else ""))
    if not (state.active or state.pending or state.error):
        _out("  none")
    _out("")
    _out(
        "classes: "
        + ", ".join(BUILTIN)
        + (", " + ", ".join(state.classes) if state.classes else "")
    )
    _out("never grantable: " + ", ".join(NEVER))
    return 0


# ------------------------------------------------------------------- revoke


def _narrow(grant: store.Grant, cls: str, targets: tuple[str, ...]) -> bool | store.Grant:
    """True keeps the grant; False drops it; a Grant replaces it (targets removed)."""
    if cls != "all" and grant.cls != cls:
        return True
    if not targets:
        return False
    left = tuple(t for t in grant.targets if t not in targets)
    if left == grant.targets:
        return True
    if not left:
        return False
    return store.Grant(
        grant.cls, left, grant.statuses, grant.project, grant.granted_at, grant.expires_at
    )


def cmd_revoke(args: argparse.Namespace) -> int:
    project = _project(args)
    targets = tuple(args.target or ())
    removed: list[str] = []
    if not args.always:
        if args.session is None:
            files = _session_files()
        else:
            files = [store.session_file(None if args.session == NO_SESSION else args.session)]
        for path in files:
            try:
                grants = store.read_session(path)
            except store.StoreError as exc:
                _err(f"cps revoke: {exc}; delete the file to clear it")
                continue
            kept: list[store.Grant] = []
            for grant in grants:
                verdict = (
                    _narrow(grant, args.write_class, targets)
                    if (grant.project == str(project))
                    else True
                )
                if verdict is True:
                    kept.append(grant)
                    continue
                removed.append(f"session {_session_of(path) or '(no id)'}: {grant.cls}")
                if isinstance(verdict, store.Grant):
                    kept.append(verdict)
            if kept != grants:
                store.write_session(path, _session_of(path), kept)
    if args.always or args.session is None:
        try:
            dropped = store.remove_always(project, lambda g: _narrow(g, args.write_class, targets))
        except store.StoreError as exc:
            _err(f"cps revoke: {exc}")
            return 2
        removed += [f"always: {g.cls}" for g in dropped]
    if not removed:
        _out(f"nothing to revoke for {args.write_class!r} in {project}")
        return 0
    _out("REVOKED (in force at once):")
    for line in removed:
        _out(f"  {line}" + (f" (targets {', '.join(targets)})" if targets else ""))
    if any(r.startswith("always") for r in removed):
        _out(f"Commit {store.ALWAYS_PATH.as_posix()} so the revocation is shared.")
    return 0


# ----------------------------------------------------------------- register


def register(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    del common  # these commands take none of the sync flags
    p = sub.add_parser(
        "approve",
        help="grant standing approval for one outbound write class",
        description=(
            "Grant standing approval for one write class. Default scope: the session "
            f"(--session <id>, or ${SESSION_ENV}). --always writes project config."
        ),
    )
    p.add_argument("write_class", metavar="CLASS", help=", ".join(BUILTIN) + ", or a project class")
    scope = p.add_mutually_exclusive_group()
    scope.add_argument(
        "--session", metavar="ID", help=f"this session's id ({NO_SESSION!r}: no session id)"
    )
    scope.add_argument("--always", action="store_true", help="persist in approvals.toml")
    p.add_argument("--target", action="append", metavar="T", help="CHANNEL:THREAD_TS or task id")
    p.add_argument("--status", action="append", metavar="S", help="tracker-status: allowed status")
    p.add_argument("--project", metavar="DIR", help="project root (default: nearest .agents/)")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("approvals", help="list standing approvals in force for this project")
    p.add_argument("--project", metavar="DIR", help="project root (default: nearest .agents/)")
    p.set_defaults(func=cmd_approvals)

    p = sub.add_parser(
        "revoke",
        help="revoke standing approvals",
        description="Revoke a class ('all' for every class). No scope flag: every scope.",
    )
    p.add_argument("write_class", metavar="CLASS")
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--session", metavar="ID", help=f"only this session ({NO_SESSION!r})")
    scope.add_argument("--always", action="store_true", help="only approvals.toml")
    p.add_argument("--target", action="append", metavar="T", help="remove only these targets")
    p.add_argument("--project", metavar="DIR", help="project root (default: nearest .agents/)")
    p.set_defaults(func=cmd_revoke)
