"""Where grants live, and how they are read, added and removed.

Two scopes, two stores:

* **session**: ``$XDG_STATE_HOME/cps/approvals/<session>.json`` (default
  ``~/.local/state``), outside every repo. Keyed by the runtime's session id.
  It ends when the session ends (the SessionEnd hook deletes the file) or at a
  TTL backstop, whichever is first: ``SESSION_TTL`` for a keyed session,
  ``NO_SESSION_TTL`` for ``_no-session.json`` (runtimes whose hook payload has
  no session id).
* **always**: ``.agents/config/approvals.toml`` in the project, tracked in git.
  The guard honours an always grant only while it is present **both** in the
  committed file (``HEAD``) and in the working tree: adding one takes effect
  when it is committed (so it is reviewed like any other policy change);
  removing one takes effect at once. ``*.local.toml`` is never read.

A file that does not parse, or names an unknown or never-grantable class,
counts as no grants at all: the guard asks, as it would with no file.

``.agents/hooks/outbound_guard.py`` reads the same files with its own stdlib
reader; ``tests/hooks/test_outbound_guard_approvals.py`` checks that grants
written here are honoured there.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .classes import BUILTIN, GrantError, ProjectClass, check_project_class, check_targets, resolve

#: Chosen, not sourced: one working day for a keyed session that never sent
#: SessionEnd (a crash), and half a day's block for a session with no id.
SESSION_TTL = 24 * 3600
NO_SESSION_TTL = 4 * 3600
NO_SESSION_KEY = "_no-session"
ALWAYS_PATH = Path(".agents") / "config" / "approvals.toml"
VERSION = 1

_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_GRANT_KEYS = {"class", "targets", "statuses"}
_CLASS_KEYS = {"base", "description", "targets", "statuses"}
_HEADER = re.compile(r"^\[")
_GIT_TIMEOUT = 3


class StoreError(ValueError):
    """An approvals file is malformed. Its grants do not count."""


# ------------------------------------------------------------------ session


def state_dir(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    xdg = env.get("XDG_STATE_HOME", "")
    if xdg and Path(xdg).is_absolute():
        base = Path(xdg)
    else:
        base = Path(env.get("HOME") or Path.home()) / ".local" / "state"
    return base / "cps" / "approvals"


def session_key(session_id: str | None) -> str:
    """The file stem for a session id: the id itself when it is filename-safe, else a hash."""
    if not session_id:
        return NO_SESSION_KEY
    if _SESSION_ID.match(session_id):
        return session_id
    return "sha-" + hashlib.sha256(session_id.encode()).hexdigest()[:32]


def session_file(session_id: str | None, env: dict[str, str] | None = None) -> Path:
    return state_dir(env) / f"{session_key(session_id)}.json"


@dataclass(frozen=True)
class Grant:
    cls: str
    targets: tuple[str, ...] = ()
    statuses: tuple[str, ...] = ()
    project: str = ""
    granted_at: int = 0
    expires_at: int = 0

    def key(self) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        return (self.cls, self.targets, self.statuses)

    def to_json(self) -> dict[str, Any]:
        return {
            "class": self.cls,
            "targets": list(self.targets),
            "statuses": list(self.statuses),
            "project": self.project,
            "granted_at": self.granted_at,
            "expires_at": self.expires_at,
        }


def _strs(value: Any, what: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise StoreError(f"{what} must be a list of strings")
    return tuple(sorted(set(value)))


def read_session(path: Path) -> list[Grant]:
    """Every grant in a session file (expired ones included). StoreError if malformed."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise StoreError(f"{path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise StoreError(f"{path}: not a version-{VERSION} approvals file")
    grants = data.get("grants")
    if not isinstance(grants, list):
        raise StoreError(f"{path}: `grants` must be a list")
    out = []
    for raw in grants:
        if not isinstance(raw, dict):
            raise StoreError(f"{path}: a grant must be a table")
        try:
            grant = Grant(
                cls=str(raw["class"]),
                targets=_strs(raw.get("targets"), "targets"),
                statuses=_strs(raw.get("statuses"), "statuses"),
                project=str(raw["project"]),
                granted_at=int(raw["granted_at"]),
                expires_at=int(raw["expires_at"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise StoreError(f"{path}: bad grant {raw!r}: {exc}") from exc
        out.append(grant)
    return out


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_session(path: Path, session_id: str | None, grants: list[Grant]) -> None:
    if not grants:
        path.unlink(missing_ok=True)
        return
    _write_json(
        path,
        {"version": VERSION, "session": session_id, "grants": [g.to_json() for g in grants]},
    )


def ttl_for(session_id: str | None) -> int:
    return SESSION_TTL if session_id else NO_SESSION_TTL


def live(grant: Grant, session_id: str | None, now: float) -> bool:
    """Not expired: before its own expiry and inside the TTL for its kind of session."""
    return now < min(grant.expires_at, grant.granted_at + ttl_for(session_id))


def add_session_grant(
    session_id: str | None,
    cls: str,
    targets: tuple[str, ...],
    statuses: tuple[str, ...],
    project: str,
    *,
    now: float | None = None,
    env: dict[str, str] | None = None,
) -> tuple[Grant, Path]:
    """Add (or extend) a session grant; returns it and the file it is in."""
    now = time.time() if now is None else now
    path = session_file(session_id, env)
    grant = Grant(
        cls=cls,
        targets=tuple(sorted(set(targets))),
        statuses=tuple(sorted(set(statuses))),
        project=project,
        granted_at=int(now),
        expires_at=int(now) + ttl_for(session_id),
    )
    kept = [
        g
        for g in read_session(path)
        if live(g, session_id, now) and not (g.project == project and g.key() == grant.key())
    ]
    write_session(path, session_id, [*kept, grant])
    return grant, path


# ------------------------------------------------------------------- always


@dataclass
class AlwaysFile:
    grants: list[Grant] = field(default_factory=list)
    classes: dict[str, ProjectClass] = field(default_factory=dict)


def parse_always(text: str, where: str = "approvals.toml") -> AlwaysFile:
    """Parse and validate the always file. StoreError on anything malformed."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise StoreError(f"{where}: {exc}") from exc
    unknown = set(data) - {"version", "grant", "classes"}
    if unknown:
        raise StoreError(f"{where}: unknown keys {sorted(unknown)}")
    if data.get("version") != VERSION:
        raise StoreError(f"{where}: `version = {VERSION}` is required")
    out = AlwaysFile()
    classes = data.get("classes", {})
    if not isinstance(classes, dict):
        raise StoreError(f"{where}: [classes] must be a table")
    for name, raw in classes.items():
        if not isinstance(raw, dict) or set(raw) - _CLASS_KEYS or "base" not in raw:
            raise StoreError(f"{where}: [classes.{name}] needs `base` and only {_CLASS_KEYS}")
        alias = ProjectClass(
            name=name,
            base=str(raw["base"]),
            description=str(raw.get("description", "")),
            targets=_strs(raw.get("targets"), f"classes.{name}.targets"),
            statuses=_strs(raw.get("statuses"), f"classes.{name}.statuses"),
        )
        try:
            check_project_class(alias)
        except GrantError as exc:
            raise StoreError(f"{where}: {exc}") from exc
        out.classes[name] = alias
    grants = data.get("grant", [])
    if not isinstance(grants, list):
        raise StoreError(f"{where}: grants are [[grant]] tables")
    for raw in grants:
        if not isinstance(raw, dict) or set(raw) - _GRANT_KEYS or "class" not in raw:
            raise StoreError(f"{where}: a [[grant]] needs `class` and only {_GRANT_KEYS}")
        grant = Grant(
            cls=str(raw["class"]),
            targets=_strs(raw.get("targets"), "targets"),
            statuses=_strs(raw.get("statuses"), "statuses"),
        )
        try:
            validate(grant.cls, grant.targets, grant.statuses, out.classes)
        except GrantError as exc:
            raise StoreError(f"{where}: {exc}") from exc
        out.grants.append(grant)
    return out


def validate(
    cls: str, targets: tuple[str, ...], statuses: tuple[str, ...], classes: dict[str, ProjectClass]
) -> ProjectClass | None:
    """GrantError unless this grant is allowed. Returns the project alias, if any."""
    base, alias = resolve(cls, classes)
    if alias is not None:
        if targets or statuses:
            raise GrantError(f"{cls} is a project class: its targets are fixed in approvals.toml")
        return alias
    check_targets(base, targets, statuses)
    return None


def _toml_list(values: tuple[str, ...]) -> str:
    return "[" + ", ".join(json.dumps(v) for v in values) + "]"


def grant_block(grant: Grant) -> str:
    lines = ["[[grant]]", f"class = {json.dumps(grant.cls)}"]
    if grant.targets:
        lines.append(f"targets = {_toml_list(grant.targets)}")
    if grant.statuses:
        lines.append(f"statuses = {_toml_list(grant.statuses)}")
    return "\n".join(lines) + "\n"


NEW_FILE = f"""\
# Standing ("always") approvals for outbound writes. Project policy, tracked in git.
# A grant takes effect once it is committed; removing one takes effect at once.
# Written by `cps approve --always` and `cps revoke --always`; see
# .agents/rules/messaging-safety.md. No secrets here.
version = {VERSION}
"""


def read_always_text(project: Path) -> str | None:
    try:
        return (project / ALWAYS_PATH).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def add_always_grant(project: Path, grant: Grant) -> tuple[bool, Path]:
    """Append a [[grant]] block (comments elsewhere are kept). False if already present."""
    path = project / ALWAYS_PATH
    text = read_always_text(project)
    current = parse_always(text, str(path)) if text is not None else AlwaysFile()
    if any(g.key() == grant.key() for g in current.grants):
        return False, path
    new = (text if text is not None else NEW_FILE).rstrip("\n") + "\n\n" + grant_block(grant)
    parse_always(new, str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new, encoding="utf-8")
    return True, path


def _segments(text: str) -> list[str]:
    """The file cut at each top-level table header, so a [[grant]] block can be dropped."""
    out: list[str] = []
    current: list[str] = []
    for line in text.splitlines(keepends=True):
        if _HEADER.match(line) and current:
            out.append("".join(current))
            current = []
        current.append(line)
    if current:
        out.append("".join(current))
    return out


def remove_always(project: Path, keep: Any) -> list[Grant]:
    """Drop every [[grant]] block for which ``keep(grant)`` is False; return the dropped ones.

    ``keep`` may also return a replacement Grant (a narrowed target list).
    """
    path = project / ALWAYS_PATH
    text = read_always_text(project)
    if text is None:
        return []
    classes = parse_always(text, str(path)).classes
    dropped: list[Grant] = []
    pieces: list[str] = []
    for piece in _segments(text):
        if not piece.startswith("[[grant]]"):
            pieces.append(piece)
            continue
        grant = parse_always(f"version = {VERSION}\n" + piece, str(path)).grants
        if not grant:
            pieces.append(piece)
            continue
        verdict = keep(grant[0])
        if verdict is True:
            pieces.append(piece)
            continue
        dropped.append(grant[0])
        if isinstance(verdict, Grant):
            pieces.append(grant_block(verdict) + "\n")
    new = "".join(pieces)
    check = parse_always(new, str(path))
    if check.classes != classes:
        raise StoreError(f"{path}: revoking would change [classes]; edit the file by hand")
    if dropped:
        path.write_text(new, encoding="utf-8")
    return dropped


def committed_always_text(project: Path) -> str | None:
    """The always file as committed at HEAD, or None (no git, not committed)."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(project), "show", f"HEAD:{ALWAYS_PATH.as_posix()}"],
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


@dataclass
class AlwaysState:
    """What the guard will honour, and what is waiting for a commit."""

    active: list[Grant] = field(default_factory=list)
    pending: list[Grant] = field(default_factory=list)  # in the working tree, not committed
    classes: dict[str, ProjectClass] = field(default_factory=dict)
    error: str | None = None


def always_state(project: Path) -> AlwaysState:
    text = read_always_text(project)
    if text is None:
        return AlwaysState()
    try:
        work = parse_always(text, str(project / ALWAYS_PATH))
    except StoreError as exc:
        return AlwaysState(error=str(exc))
    head_text = committed_always_text(project)
    try:
        head = parse_always(head_text, "HEAD:" + ALWAYS_PATH.as_posix()) if head_text else None
    except StoreError as exc:
        return AlwaysState(pending=work.grants, classes=work.classes, error=str(exc))
    if head is None:
        return AlwaysState(pending=work.grants, classes=work.classes)
    classes = {
        name: alias for name, alias in work.classes.items() if head.classes.get(name) == alias
    }
    committed = {g.key() for g in head.grants}
    state = AlwaysState(classes=classes)
    for grant in work.grants:
        alias_ok = grant.cls in BUILTIN or grant.cls in classes
        (state.active if grant.key() in committed and alias_ok else state.pending).append(grant)
    return state


def find_project(start: Path) -> Path:
    """The nearest directory at or above ``start`` holding ``.agents/``; else ``start``."""
    start = start.resolve()
    for candidate in (start, *start.parents):
        if (candidate / ".agents").is_dir():
            return candidate
    return start
