"""Write classes: the named kinds of outbound write a standing grant can cover.

The default for every outbound write is per-write approval. A grant lifts that
for one named class, for the session or always. The closed list is
``BUILTIN``; a project may add narrower aliases of a built-in in
``.agents/config/approvals.toml`` (``[classes.<name>]``), never wider ones.

``NEVER`` names writes no grant covers at any scope. They are refused when a
grant is made and again when a write is checked.

``.agents/hooks/outbound_guard.py`` carries a stdlib copy of these tables (a hook
cannot import this package); ``tests/hooks/test_outbound_guard_approvals.py``
pins the two equal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class WriteClass:
    name: str
    #: "thread" (CHANNEL:THREAD_TS), "task" (a tracker task id) or None (no target).
    target: str | None
    #: True when a grant must name the statuses it may move a task to.
    statuses: bool
    summary: str


BUILTIN: dict[str, WriteClass] = {
    c.name: c
    for c in (
        WriteClass(
            "claim-post",
            None,
            False,
            "any post (new message or thread reply) to the configured claim channel "
            "($HARNESS_CLAIM_CHANNEL), which is for claims, completions and releases only; "
            "through `slack send` or the harness Slack MCP server",
        ),
        WriteClass(
            "chat-reply",
            "thread",
            False,
            "replies in the named thread(s) only, in a channel on "
            "$HARNESS_SLACK_ALLOWED_CHANNELS or the claim channel",
        ),
        WriteClass(
            "tracker-comment",
            "task",
            False,
            "comments on the named task(s) only, through `clickup comment` or the harness "
            "ClickUp MCP server",
        ),
        WriteClass(
            "tracker-status",
            "task",
            True,
            "status moves of the named task(s) to the named status(es) only, each with its "
            "comment first; never to a Done/Closed-type status",
        ),
    )
}

NEVER: dict[str, str] = {
    "tracker-close": "moving a task to Done or Closed: a human closes a task after QA",
    "delete": "deleting a message, comment or task",
    "direct-message": "a DM or group DM",
    "unlisted-channel-post": "a post to a channel outside the configured channels",
}

#: A status containing any of these words is Done/Closed-like and never grantable.
TERMINAL_WORDS = frozenset(
    {"done", "closed", "complete", "completed", "resolved", "cancelled", "canceled", "archived"}
)

CHANNEL_ID = re.compile(r"^[CG][A-Z0-9]{2,}$")
THREAD_TARGET = re.compile(r"^([CG][A-Z0-9]{2,}):(\d+\.\d+)$")
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
CLASS_NAME = re.compile(r"^[a-z][a-z0-9-]{1,40}$")


def is_terminal_status(status: str) -> bool:
    return any(word in TERMINAL_WORDS for word in re.findall(r"\w+", status.casefold()))


@dataclass(frozen=True)
class ProjectClass:
    """A project's named alias of a built-in class, with fixed targets and statuses."""

    name: str
    base: str
    description: str
    targets: tuple[str, ...] = ()
    statuses: tuple[str, ...] = ()


class GrantError(ValueError):
    """The grant is refused: never grantable, unknown, or badly targeted."""


def check_targets(base: WriteClass, targets: tuple[str, ...], statuses: tuple[str, ...]) -> None:
    """Raise GrantError unless targets and statuses fit the base class."""
    if base.target is None and targets:
        raise GrantError(
            f"{base.name} takes no --target: it is bound to the configured claim channel"
        )
    if base.target is not None and not targets:
        raise GrantError(f"{base.name} needs at least one --target ({_target_help(base)})")
    for target in targets:
        if base.target == "thread":
            match = THREAD_TARGET.match(target)
            if not match:
                if target[:1] in ("D", "U", "W"):
                    raise GrantError(f"{target!r}: never grantable: {NEVER['direct-message']}")
                raise GrantError(f"{target!r} is not CHANNEL:THREAD_TS (for example C0TEST:1.2)")
        elif base.target == "task" and not TASK_ID.match(target):
            raise GrantError(f"{target!r} is not a task id")
    if base.statuses and not statuses:
        raise GrantError(f"{base.name} needs at least one --status (the statuses it may move to)")
    if not base.statuses and statuses:
        raise GrantError(f"{base.name} takes no --status")
    for status in statuses:
        if not status.strip():
            raise GrantError("an empty --status")
        if is_terminal_status(status):
            raise GrantError(f"status {status!r}: never grantable: {NEVER['tracker-close']}")


def _target_help(base: WriteClass) -> str:
    return "CHANNEL:THREAD_TS" if base.target == "thread" else "a task id"


def resolve(name: str, project: dict[str, ProjectClass]) -> tuple[WriteClass, ProjectClass | None]:
    """The built-in base of ``name`` and its project alias, or GrantError."""
    if name in NEVER:
        raise GrantError(f"{name}: never grantable, at any scope: {NEVER[name]}")
    if name in BUILTIN:
        return BUILTIN[name], None
    if name in project:
        alias = project[name]
        return BUILTIN[alias.base], alias
    known = ", ".join([*BUILTIN, *sorted(project)])
    raise GrantError(f"unknown write class {name!r} (known: {known})")


def check_project_class(alias: ProjectClass) -> None:
    if not CLASS_NAME.match(alias.name):
        raise GrantError(f"class name {alias.name!r} must be lowercase words joined by '-'")
    if alias.name in NEVER or alias.name in BUILTIN:
        raise GrantError(f"class name {alias.name!r} is reserved")
    if alias.base in NEVER:
        raise GrantError(f"{alias.name}: base {alias.base!r} is never grantable")
    if alias.base not in BUILTIN:
        raise GrantError(f"{alias.name}: base {alias.base!r} is not a built-in class")
    check_targets(BUILTIN[alias.base], alias.targets, alias.statuses)


def coverage(
    name: str, targets: tuple[str, ...], statuses: tuple[str, ...], alias: ProjectClass | None
) -> list[str]:
    """Lines saying exactly what a grant of this class covers."""
    base = BUILTIN[alias.base if alias else name]
    lines = [f"  class:    {name}" + (f" (project class, base {base.name})" if alias else "")]
    if alias and alias.description:
        lines.append(f"  meaning:  {alias.description}")
    lines.append(f"  covers:   {base.summary}")
    if alias:
        targets, statuses = alias.targets, alias.statuses
    if targets:
        lines.append(f"  targets:  {', '.join(targets)}")
    if statuses:
        lines.append(f"  statuses: {', '.join(statuses)}")
    lines.append(
        "  never:    Done/Closed, deletes, DMs, posts outside the configured channels, "
        "and any other write class"
    )
    return lines
