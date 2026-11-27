"""Hook matcher translation, shared by every renderer that maps hooks.json.

A hooks.json matcher names tools in Claude Code spelling (contract section 1).
It is either a plain list (``Bash|Read``) or an anchored regex over a closed
set of names (``^(Bash|Read)$``). The shell guards' matcher is the second kind
and also lists every runtime's own spelling of the shell tool, because the
guards check payloads against the same pattern (``hooklib.SHELL_TOOL``, pinned
equal by ``tests/hooks/test_hooks_json.py``)::

    ^(Bash|Shell|run_shell_command|(developer__)?shell)$

A runtime's renderer used to pass such a regex through unchanged, so it never
fired for a runtime whose shell tool is named differently: the guards never
ran in Cursor (``Shell``) or Gemini CLI (``run_shell_command``).

``tool_names`` does the part every renderer shares: it reads the closed set of
names a matcher selects, folds each runtime's shell spelling to ``Bash``, and
maps every name through the renderer's own Claude-name table. The renderer
then writes the names in its runtime's matcher syntax. A matcher that is not a
closed set (an MCP pattern such as ``^mcp__.*slack.*__``, any ``.``, ``*`` or
character class) returns None and passes through unchanged, as before.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

#: The shell tool's name in each runtime's hook payloads (checked 2026-11-27):
#: Claude Code https://code.claude.com/docs/en/hooks ("Bash");
#: Codex https://learn.chatgpt.com/docs/hooks (shell and unified exec arrive as "Bash");
#: Cursor https://cursor.com/docs/agent/hooks (preToolUse tool type "Shell");
#: Gemini CLI https://github.com/google-gemini/gemini-cli/blob/main/docs/hooks/reference.md
#: and docs/tools/shell.md ("run_shell_command");
#: goose ``crates/goose/src/hooks/mod.rs`` via ``.agents/hooks/hooklib.py``
#: ("shell"; older builds "developer__shell").
SHELL_TOOLS: dict[str, tuple[str, ...]] = {
    "claude": ("Bash",),
    "codex": ("Bash",),
    "cursor": ("Shell",),
    "gemini": ("run_shell_command",),
    "goose": ("shell", "developer__shell"),
}
#: The Claude Code name every shell spelling above folds to.
SHELL = "Bash"
SHELL_ALIASES = frozenset(name for names in SHELL_TOOLS.values() for name in names)

_PLAIN = re.compile(r"^[A-Za-z0-9_-]+(\|[A-Za-z0-9_-]+)*$")
_LITERAL = re.compile(r"[A-Za-z0-9_-]")
#: A closed matcher selecting more names than this is treated as open.
_MAX_NAMES = 64


def tool_names(matcher: str | None, names: Mapping[str, str]) -> list[str] | None:
    """The runtime's tool names that ``matcher`` selects, in first-seen order.

    ``names`` is the renderer's table from Claude Code names to its runtime's;
    a name it lacks is kept as written. Every spelling in ``SHELL_ALIASES``
    counts as ``Bash`` first, so the shell guards' matcher becomes the
    runtime's one shell name. Returns None when ``matcher`` matches everything
    (None, "", "*") or is not a closed set of names: pass it through.
    """
    if matcher in (None, "", "*"):
        return None
    selected = closed_names(matcher)
    if selected is None:
        return None
    out: list[str] = []
    for name in selected:
        canonical = SHELL if name in SHELL_ALIASES else name
        mapped = names.get(canonical, canonical)
        if mapped not in out:
            out.append(mapped)
    return out


def anchored(names: list[str]) -> str:
    """``^(a|b)$``: a regex selecting exactly ``names`` (valid in Rust, RE2, JS, Python)."""
    return "^(" + "|".join(names) + ")$"


def closed_names(matcher: str) -> list[str] | None:
    """Every tool name ``matcher`` matches, when that set is finite and spelled out.

    Two forms qualify. A plain list (``Bash|Read``), which Claude Code matches
    as exact names. An anchored regex, ``^...$``, built only from name
    characters, ``|``, groups ``(...)`` / ``(?:...)`` and the ``?`` quantifier.
    Anything else returns None.
    """
    if _PLAIN.match(matcher):
        return list(dict.fromkeys(matcher.split("|")))
    if len(matcher) < 3 or not (matcher.startswith("^") and matcher.endswith("$")):
        return None
    parser = _Parser(matcher[1:-1])
    try:
        found = parser.alternation()
    except _Open:
        return None
    if parser.pos != len(parser.text) or len(found) > _MAX_NAMES or "" in found:
        return None
    return found


class _Open(Exception):
    """The regex is not a closed set of names."""


class _Parser:
    """Recursive descent over the tiny regex subset ``closed_names`` accepts."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def peek(self) -> str:
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def alternation(self) -> list[str]:
        found = self.sequence()
        while self.peek() == "|":
            self.pos += 1
            found += [s for s in self.sequence() if s not in found]
        return found

    def sequence(self) -> list[str]:
        found = [""]
        while self.peek() not in ("", "|", ")"):
            atom = self.atom()
            if self.peek() == "?":
                self.pos += 1
                atom = ["", *atom]
            found = list(dict.fromkeys(a + b for a in found for b in atom))
            if len(found) > _MAX_NAMES:
                raise _Open
        return found

    def atom(self) -> list[str]:
        char = self.peek()
        if char == "(":
            self.pos += 1
            if self.text.startswith("?:", self.pos):
                self.pos += 2
            inner = self.alternation()
            if self.peek() != ")":
                raise _Open
            self.pos += 1
            return inner
        if _LITERAL.fullmatch(char):
            self.pos += 1
            return [char]
        raise _Open
