"""Edit a user's TOML file by text surgery, verified by the stdlib parser.

The stdlib has ``tomllib`` (a reader) and no writer, and cps takes no new
dependency for this. Instead of parsing and re-emitting the whole file (which
would drop every comment and reorder the user's tables), cps edits the text:

* the file is split into **blocks**, one per table header (``[a.b]`` or
  ``[[a.b]]``) plus the root block before the first header. A small lexer finds
  the headers; it skips strings (all four kinds), comments and multi-line arrays,
  so a ``[`` inside a value is never taken for a header;
* removing a sub-entry deletes the blocks that define it; adding one inserts the
  renderer's own text for it (so transports are written exactly as the
  project render writes them) after the last block of its container;
* **every result is re-parsed with tomllib and compared with the intended
  data.** Any mismatch (the user wrote the entry as a dotted key or an inline
  table, a lexer edge case, anything) refuses the write. A bug here can make cps
  refuse a file; it cannot make cps write a wrong one.

What is kept: every byte outside the blocks cps adds, replaces or removes:
the user's comments, key order, blank lines, quoting and number formats.
What is not: comment lines inside a cps-owned table (they go with the table)
and blank-line spacing around the tables cps inserts. A sub-entry that is not
written as its own ``[table]`` / ``[[table]]`` (an inline table, or dotted keys
under a parent) can't be edited, so cps reports an error for it and leaves the
file as it is.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from typing import Any

from cps_harness.merge.core import KeySpec, MergeError, Op, apply_ops


def parse(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise MergeError(f"does not parse as TOML ({exc})") from exc


@dataclass(frozen=True)
class Block:
    start: int
    end: int  # exclusive; the next block's start
    path: tuple[str, ...] | None  # None: the root block
    array: bool = False


def _header(line: str) -> tuple[tuple[str, ...], bool]:
    """The key path of one header line, parsed by tomllib itself."""
    node: Any = tomllib.loads(line if line.endswith("\n") else line + "\n")
    path: list[str] = []
    while isinstance(node, dict) and len(node) == 1:
        key, node = next(iter(node.items()))
        path.append(key)
        if isinstance(node, list):
            return tuple(path), True
    return tuple(path), False


def _skip_string(text: str, i: int) -> int:
    """Index just past the string that starts at ``text[i]``."""
    n = len(text)
    for quote in ('"""', "'''"):
        if text.startswith(quote, i):
            j = i + 3
            while j < n:
                if quote == '"""' and text[j] == "\\":
                    j += 2
                    continue
                if text.startswith(quote, j):
                    end = j + 3
                    extra = 0
                    while end < n and text[end] == quote[0] and extra < 2:  # """"a""""
                        end += 1
                        extra += 1
                    return end
                j += 1
            return n
    quote = text[i]
    j = i + 1
    while j < n and text[j] != "\n":
        if quote == '"' and text[j] == "\\":
            j += 2
            continue
        if text[j] == quote:
            return j + 1
        j += 1
    return j


def blocks(text: str) -> list[Block]:
    """Split valid TOML into the root block and one block per table header."""
    heads: list[tuple[int, tuple[str, ...], bool]] = []
    n = len(text)
    i = 0
    depth = 0
    line_start = True
    while i < n:
        if line_start and depth == 0:
            j = i
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] == "[":
                eol = text.find("\n", j)
                eol = n if eol == -1 else eol + 1
                path, array = _header(text[j:eol])
                heads.append((i, path, array))
                i = eol
                continue
            line_start = False
            i = j
            continue
        c = text[i]
        if c == "\n":
            line_start = depth == 0
        elif c == "#":
            eol = text.find("\n", i)
            i = n if eol == -1 else eol
            continue
        elif c in "\"'":
            i = _skip_string(text, i)
            continue
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth = max(0, depth - 1)
        i += 1
    out = [Block(0, heads[0][0] if heads else n, None)]
    for index, (start, path, array) in enumerate(heads):
        end = heads[index + 1][0] if index + 1 < len(heads) else n
        out.append(Block(start, end, path, array))
    return out


def _content_end(text: str, block: Block) -> int:
    """End of the block's last line that is neither blank nor a comment.

    Trailing comments usually describe the *next* table, so they stay with it."""
    lines = text[block.start : block.end].splitlines(keepends=True)
    offset = block.end
    for line in reversed(lines[1:] if block.path is not None else lines):
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            break
        offset -= len(line)
    return max(offset, block.start)


def _spans(text: str, spec: KeySpec, doc: dict[str, Any]) -> tuple[dict[str, list[Block]], int]:
    """Name -> the blocks that define it, and where a new sub-entry goes.

    The insertion point is the end of the last block under the container, or the
    end of the file when the container has no table of its own."""
    found: dict[str, list[Block]] = {}
    anchor: Block | None = None
    p = spec.path
    all_blocks = blocks(text)
    if spec.is_list:
        container = doc
        for key in p:
            container = container.get(key, {}) if isinstance(container, dict) else {}
        elements = container if isinstance(container, list) else []
        index = -1
        current: str | None = None
        for block in all_blocks:
            if block.path == p and block.array:
                index += 1
                element = elements[index] if index < len(elements) else {}
                name = element.get(spec.id_field) if isinstance(element, dict) else None
                current = name if isinstance(name, str) else None
                if current is not None:
                    found.setdefault(current, []).append(block)
                anchor = block
            elif block.path is not None and block.path[: len(p)] == p and len(block.path) > len(p):
                if current is not None:
                    found[current].append(block)  # a sub-table of the current element
                anchor = block
            else:
                current = None
    else:
        for block in all_blocks:
            if block.path is None or block.path[: len(p)] != p:
                continue
            anchor = block
            if len(block.path) > len(p):
                found.setdefault(block.path[len(p)], []).append(block)
    where = _content_end(text, anchor) if anchor is not None else len(text)
    return found, where


def _clean(snippet: str) -> str:
    return snippet.strip("\n") + "\n"


def _insert(text: str, at: int, snippet: str) -> str:
    before, after = text[:at], text[at:]
    if before and not before.endswith("\n"):
        before += "\n"
    lead = "\n" if before.strip() else ""
    tail = "" if not after or after.startswith("\n") else "\n"
    return before + lead + _clean(snippet) + tail + after


def _remove(text: str, block: Block) -> str:
    """Delete one block's content, plus the blank lines right after it."""
    end = _content_end(text, block)
    while end < len(text) and text[end] == "\n":
        end += 1
    before = text[: block.start]
    if end == len(text) and before.strip():
        before = before.rstrip("\n") + "\n"  # the last table: drop the blank line before it
    return before + text[end:]


def _apply_one(text: str, op: Op) -> str:
    doc = tomllib.loads(text)
    found, where = _spans(text, op.spec, doc)
    mine = sorted(found.get(op.name, []), key=lambda b: b.start, reverse=True)
    if op.delete:
        for block in mine:
            text = _remove(text, block)
        return text
    assert op.text is not None
    if not mine:
        return _insert(text, where, op.text)
    if len(mine) > 1:
        for block in mine[:-1]:  # later blocks first, so earlier offsets stay valid
            text = _remove(text, block)
        found, _ = _spans(text, op.spec, tomllib.loads(text))
        mine = sorted(found[op.name], key=lambda b: b.start, reverse=True)
    first = mine[-1]
    return text[: first.start] + _clean(op.text) + text[_content_end(text, first) :]


def edit(text: str, doc: dict[str, Any], ops: list[Op]) -> str:
    """Apply ``ops`` to the text; refuse unless the result parses to exactly the intent."""
    want = apply_ops(doc, ops)
    try:
        out = text
        for op in ops:
            out = _apply_one(out, op)
        got = tomllib.loads(out)
    except tomllib.TOMLDecodeError as exc:
        raise MergeError(
            f"cps could not edit it safely (the result would not parse: {exc}); nothing written"
        ) from exc
    if got != want:
        names = ", ".join(sorted({f"{op.spec.raw}.{op.name}" for op in ops}))
        raise MergeError(
            f"cps could not edit it safely ({names} is not written as its own "
            "[table] / [[table]], so a text edit would change other data); nothing written"
        )
    return out


def entry_text(text: str, spec: KeySpec, name: str, marker: str | None = None) -> str:
    """The text of sub-entry ``name`` in a renderer's TOML output, with a marker comment
    after its first header line."""
    found, _ = _spans(text, spec, tomllib.loads(text))
    chunks = []
    for block in sorted(found.get(name, []), key=lambda b: b.start):
        chunks.append(text[block.start : _content_end(text, block)].strip("\n"))
    if not chunks:
        raise MergeError(f"renderer output has no [table] for {spec.raw}.{name}")
    if marker:
        head, sep, rest = chunks[0].partition("\n")
        chunks[0] = f"{head}\n{marker}{sep}{rest}" if sep else f"{head}\n{marker}"
    return "\n\n".join(chunks) + "\n"
