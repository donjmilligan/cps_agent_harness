"""Edit a user's JSON file: parse, change only cps's sub-entries, write back.

What is kept: every key and value, the order of keys (a replaced sub-entry keeps
its place, a new one goes last), the indent (detected from the file: spaces or a
tab; a one-line file stays on one line), non-ASCII text as written, and whether
the file ended with a newline. What is not: hand alignment, compact arrays
inside an indented file, and escapes such as ``\\u00e9`` (written back as
``é``). JSON has no comments; a file with comments (JSONC) does not parse, so
cps refuses it rather than strip them.
"""

from __future__ import annotations

import json
import re
from typing import Any

from cps_harness.merge.core import MergeError, Op, apply_ops

_INDENT = re.compile(r"^([ \t]+)\S", re.MULTILINE)


def parse(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise MergeError(f"does not parse as JSON ({exc})") from exc
    if not isinstance(doc, dict):
        raise MergeError(f"holds a JSON {type(doc).__name__}, not an object")
    return doc


def _indent(text: str) -> int | str | None:
    if text.strip() and "\n" not in text.strip():
        return None  # a one-line file stays one line
    match = _INDENT.search(text)
    if match is None:
        return 2
    lead = match.group(1)
    return "\t" if lead.startswith("\t") else len(lead)


def edit(text: str, doc: dict[str, Any], ops: list[Op]) -> str:
    new = apply_ops(doc, ops)
    out = json.dumps(new, indent=_indent(text), ensure_ascii=False)
    if not text or text.endswith("\n"):
        out += "\n"
    if json.loads(out) != new:  # cannot happen for parsed JSON; kept as the same guard as TOML
        raise MergeError("cps could not write it back faithfully; nothing written")
    return out
