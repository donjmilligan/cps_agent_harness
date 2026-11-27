"""Runtime-neutral permission rules: ``.agents/permissions.json`` (docs/permissions.md).

The file holds three lists, ``allow``, ``ask`` and ``deny``. Each rule is
``{"tool": ..., "match": ..., "reason": ...}``:

* ``tool`` is a Claude Code tool name (``Bash``, ``Read``, ``Edit``, ``Write``,
  ``WebFetch``) or an MCP tool written ``<server>__<tool>`` (``<server>__*`` for
  every tool of a server). Each runtime adds its own prefix, as for agents.
* ``match`` is optional: the argument pattern, in Claude Code's syntax (a Bash
  command with ``*`` wildcards, a gitignore-style path, ``domain:<host>``).
  An MCP rule has none.
* ``reason`` is required: why the rule exists, for the reviewer and the docs.

This module is the shared helper every renderer reads the file through
(contract v1.4, docs/adapter-contract.md section 3). It validates the file
(:func:`validate`), parses it (:func:`load`), and holds the pieces of the mapping
that are the same for every runtime: the strictness order, the shapes of a Bash
pattern, and :func:`check_translation`, the guard that a runtime's mapping never
writes a rule at a more permissive level than its source.

Pure: no I/O except reading the file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FILE_NAME = "permissions.json"

#: The three levels, least strict first.
LEVELS = ("allow", "ask", "deny")
#: Strictness: a mapping may move a rule up this order, never down.
RANK = {"allow": 0, "ask": 1, "deny": 2}

#: Claude Code built-in tools a rule may name.
BASH = "Bash"
FILE_TOOLS = ("Read", "Edit", "Write")
WEBFETCH = "WebFetch"
BUILTIN_TOOLS = (BASH, *FILE_TOOLS, WEBFETCH)

_RULE_KEYS = frozenset({"tool", "match", "reason"})
_SEGMENT = r"[A-Za-z0-9][A-Za-z0-9_-]*"
#: ``<server>__<tool>`` or ``<server>__*``. A server name never holds ``__``.
_MCP = re.compile(rf"^(?P<server>{_SEGMENT})__(?P<tool>\*|{_SEGMENT})$")
_DOMAIN = re.compile(r"^domain:(\*\.)?[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_REASON = 300


class PermissionsError(ValueError):
    """``.agents/permissions.json`` breaks the schema in docs/permissions.md.

    ``problems`` lists each problem on its own; the message joins them."""

    def __init__(self, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems = list(problems) if problems else [message]


@dataclass(frozen=True)
class Rule:
    """One rule, with the level (list) it came from and its place in that list."""

    level: str
    tool: str
    reason: str
    match: str | None = None
    index: int = 0

    @property
    def is_mcp(self) -> bool:
        return self.tool not in BUILTIN_TOOLS

    @property
    def server(self) -> str | None:
        """The MCP server name, or None for a built-in tool."""
        return self.tool.split("__", 1)[0] if self.is_mcp else None

    @property
    def mcp_tool(self) -> str | None:
        """The MCP tool name (``*`` for every tool), or None for a built-in tool."""
        return self.tool.split("__", 1)[1] if self.is_mcp else None

    @property
    def negated(self) -> bool:
        """A gitignore ``!`` carve-out (file tools only, in ``ask`` and ``deny``)."""
        return self.match is not None and self.match.startswith("!")

    @property
    def family(self) -> str:
        """What a runtime without an ``ask`` level groups rules by (see drop_shadowed)."""
        if self.is_mcp:
            return f"mcp:{self.server}"
        if self.tool in ("Edit", "Write"):
            return "Edit"
        return self.tool

    def claude(self) -> str:
        """The Claude Code string form: ``Bash(git push *)``, ``mcp__slack__reply``."""
        if self.is_mcp:
            return f"mcp__{self.tool}"
        return self.tool if self.match is None else f"{self.tool}({self.match})"

    def where(self) -> str:
        return f"{self.level}[{self.index}] {self.claude()}"


@dataclass(frozen=True)
class Policy:
    rules: tuple[Rule, ...] = ()

    def level(self, level: str) -> tuple[Rule, ...]:
        return tuple(r for r in self.rules if r.level == level)

    def __bool__(self) -> bool:
        return bool(self.rules)


# --------------------------------------------------------------------------- validation


def _check_rule(raw: Any, level: str, index: int, problems: list[str]) -> Rule | None:
    where = f"{level}[{index}]"
    if not isinstance(raw, dict):
        problems.append(f"{where}: must be an object with tool, reason and optional match")
        return None
    unknown = sorted(set(raw) - _RULE_KEYS)
    if unknown:
        problems.append(
            f"{where}: unknown key(s) {', '.join(unknown)}; allowed: match, reason, tool"
        )
    tool = raw.get("tool")
    reason = raw.get("reason")
    match = raw.get("match")
    ok = True
    if not isinstance(tool, str) or not tool:
        problems.append(f"{where}: 'tool' must be a non-empty string")
        return None
    if not isinstance(reason, str) or not reason.strip():
        problems.append(f"{where} {tool}: 'reason' must be a non-empty string")
        ok = False
    elif len(reason) > MAX_REASON or _CONTROL.search(reason):
        problems.append(f"{where} {tool}: 'reason' must be one line of at most {MAX_REASON} chars")
        ok = False
    if match is not None and (not isinstance(match, str) or not match.strip()):
        problems.append(f"{where} {tool}: 'match' must be a non-empty string when present")
        return None
    if isinstance(match, str) and (_CONTROL.search(match) or match != match.strip()):
        problems.append(f"{where} {tool}: 'match' must be one line with no outer spaces")
        return None

    if tool.startswith("mcp__"):
        problems.append(
            f"{where}: write MCP tools as <server>__<tool>, not {tool!r}; "
            "each runtime adds its own prefix"
        )
        return None
    if tool in BUILTIN_TOOLS:
        ok = _check_builtin(tool, match, level, f"{where} {tool}", problems) and ok
    elif _MCP.match(tool) and tool.count("__") == 1:
        if match is not None:
            problems.append(f"{where} {tool}: an MCP rule takes no 'match' (name the tool instead)")
            ok = False
    else:
        problems.append(
            f"{where}: tool {tool!r} is neither one of {', '.join(BUILTIN_TOOLS)} "
            "nor an MCP tool written <server>__<tool> or <server>__* (exactly one '__')"
        )
        return None
    if not ok:
        return None
    return Rule(level=level, tool=tool, reason=reason, match=match, index=index)


def _check_builtin(tool: str, match: str | None, level: str, where: str, problems: list[str]):
    if match is None:
        return True
    if tool == BASH:
        if match.endswith(":*"):
            problems.append(f"{where}: write the trailing wildcard as ' *', not ':*'")
            return False
        if "(" in match or ")" in match:
            problems.append(f"{where}: parentheses in a Bash match are not portable")
            return False
        return True
    if tool == WEBFETCH:
        if not _DOMAIN.match(match):
            problems.append(f"{where}: a WebFetch match must be domain:<host> or domain:*.<host>")
            return False
        return True
    # Read / Edit / Write: a gitignore-style path relative to the project
    path = match.removeprefix("!")
    if match.startswith("!") and level == "allow":
        problems.append(f"{where}: a '!' carve-out is only valid in ask and deny")
        return False
    if not path or path.startswith(("/", "~", "\\")) or "\\" in path:
        problems.append(f"{where}: the path must be relative to the project ('**/x' for any depth)")
        return False
    if ".." in path.split("/") or "(" in path or ")" in path:
        problems.append(f"{where}: the path must not climb with '..' or hold parentheses")
        return False
    return True


def validate(doc: Any) -> list[str]:
    """Every problem with a parsed ``permissions.json`` (empty: valid)."""
    problems: list[str] = []
    if not isinstance(doc, dict):
        return ["the top level must be an object with allow, ask and deny lists"]
    unknown = sorted(set(doc) - set(LEVELS))
    if unknown:
        problems.append(f"unknown top-level key(s) {', '.join(unknown)}; allowed: allow, ask, deny")
    seen: dict[tuple[str, str | None], str] = {}
    for level in LEVELS:
        items = doc.get(level, [])
        if not isinstance(items, list):
            problems.append(f"'{level}' must be a list of rules")
            continue
        for index, raw in enumerate(items):
            rule = _check_rule(raw, level, index, problems)
            if rule is None:
                continue
            key = (rule.tool, rule.match)
            if key in seen:
                problems.append(f"{rule.where()}: the same tool and match is already {seen[key]}")
            else:
                seen[key] = rule.where()
            if rule.negated and not any(
                r.get("tool") == rule.tool
                and isinstance(r.get("match"), str)
                and not r["match"].startswith("!")
                for r in items[:index]
                if isinstance(r, dict)
            ):
                problems.append(
                    f"{rule.where()}: a '!' carve-out must follow a {rule.tool} rule in the "
                    f"same list (it carves out of the rules before it)"
                )
    return problems


def parse(doc: Any, origin: str = FILE_NAME) -> Policy:
    problems = validate(doc)
    if problems:
        raise PermissionsError(f"{origin}: " + "; ".join(problems), problems)
    rules = []
    for level in LEVELS:
        for index, raw in enumerate(doc.get(level, [])):
            rules.append(Rule(level, raw["tool"], raw["reason"], raw.get("match"), index))
    return Policy(tuple(rules))


def load(path: Path) -> Policy:
    """Parse and validate ``path``. Raises PermissionsError (a ValueError)."""
    origin = path.name
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        problem = f"does not parse as JSON ({exc})"
        raise PermissionsError(f"{origin}: {problem}", [problem]) from exc
    return parse(doc, origin)


# --------------------------------------------------------------------------- shapes


@dataclass(frozen=True)
class BashShape:
    """A Bash match, as the runtimes without Claude's glob can take it.

    * ``exact``: no wildcard. Claude matches the whole command.
    * ``prefix``: one wildcard, a trailing `` *``. Claude matches the words
      alone or followed by anything (``git push *`` matches ``git push``).
    * ``glob``: any other wildcard. Only a glob or regex engine can take it.
    """

    kind: str
    words: tuple[str, ...] = ()


def bash_shape(match: str | None) -> BashShape:
    if match is None:
        return BashShape("any")
    if "*" not in match:
        return BashShape("exact", tuple(match.split()))
    if match.endswith(" *") and "*" not in match[:-2] and match[:-2].strip():
        return BashShape("prefix", tuple(match[:-2].split()))
    return BashShape("glob")


# --------------------------------------------------------------------------- mapping


@dataclass(frozen=True)
class Mapped:
    """One native entry a renderer writes: the level it is written at, the source
    rule it comes from, and a stable text that identifies it in the output."""

    level: str
    rule: Rule
    native: str


@dataclass
class Translation:
    mapped: list[Mapped] = field(default_factory=list)
    #: (rule, why): rules the runtime can't express, written nowhere.
    dropped: list[tuple[Rule, str]] = field(default_factory=list)

    def add(self, level: str, rule: Rule, native: str) -> None:
        self.mapped.append(Mapped(level, rule, native))

    def drop(self, rule: Rule, why: str) -> None:
        self.dropped.append((rule, why))

    def at(self, level: str) -> list[Mapped]:
        return [m for m in self.mapped if m.level == level]


def check_translation(policy: Policy, translation: Translation, runtime: str) -> Translation:
    """Refuse a mapping that writes any rule more permissively than its source.

    Every rule must be either mapped (at its own level or a stricter one) or
    dropped with a reason. Raises ValueError, which the engine reports as a
    renderer error, so a broken mapping never reaches a runtime."""
    for m in translation.mapped:
        if RANK[m.level] < RANK[m.rule.level]:
            raise ValueError(
                f"{runtime}: {m.rule.where()} would be written as {m.level} ({m.native}); "
                "a rule may only become stricter"
            )
    accounted = {id(m.rule) for m in translation.mapped} | {id(r) for r, _ in translation.dropped}
    missing = [r.where() for r in policy.rules if id(r) not in accounted]
    if missing:
        raise ValueError(f"{runtime}: rules neither written nor dropped: {', '.join(missing)}")
    return translation


def drop_shadowed(policy: Policy, rules: Iterable[Rule]) -> tuple[list[Rule], list[Rule]]:
    """For a runtime with no ``ask`` level: (kept allow rules, dropped allow rules).

    Such a runtime leaves an ``ask`` rule unwritten, so the runtime's default
    (prompt before running) applies. An ``allow`` rule of the same family
    (the same built-in tool, or the same MCP server) could approve the very
    call the ``ask`` names, so it is dropped as well: an ask never becomes an
    allow, at the price of extra prompts."""
    asked = {r.family for r in policy.level("ask")}
    kept, dropped = [], []
    for rule in rules:
        (dropped if rule.family in asked else kept).append(rule)
    return kept, dropped


def find(agents_dir: Path) -> Path:
    return agents_dir / FILE_NAME
