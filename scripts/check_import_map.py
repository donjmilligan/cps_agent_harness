#!/usr/bin/env python3
"""Coverage gate: every file once under ``imports/`` is cited by a ``docs/import-map/*.md``.

The two harnesses this repo merged (wall3_agent@07e607a and
goose_agent@11c90591d ``harness/``) were seeded as fresh copies under
``imports/``. Each content slice recorded where every file went in an import
map. This script checks that no file was left out.

Files: the paths git tracks under ``imports/`` at ``--rev`` (default: the
work tree's index, ``git ls-files``). Once ``imports/`` is gone from the
index, the script prints ``imports removed at <sha>`` (or that the removal
is not yet committed) and exits 0; pass
``--rev <sha>^`` to re-run the check against the last tree that had it.

Citations: only the *source* side of each map is read:

* the first cell of every Markdown table row;
* a bullet whose text starts with a backticked span (``- `smoke/x.sh```).

Each backticked span in that position resolves against a root:

* a cell starting ``W `` -> ``imports/wall3_agent/``, ``G `` ->
  ``imports/goose_harness/``;
* otherwise the nearest heading naming ``imports/<path>`` (a heading of the
  same or a higher level that names no ``imports/`` path ends its scope);
* a span that itself starts with ``imports/`` is taken as is.

Within one cell, a later span with no ``/`` before its end (``test_x.py``,
``.gitignore``, ``fixtures/``) is a sibling of the cell's first span, as in
``tests/a.py``, ``b.py``; such a span must look like a file (an extension, a
dotfile or a trailing ``/``). Absolute, ``~``, ``$`` and ``../`` spans are
skipped. ``{a,b}`` is brace-expanded. A span ending in
``/`` or ``/**`` maps the whole directory. Spans with no root are ignored
(destinations, paths in other repos).

Exit 1 when a file is unmapped. A citation that matches no file is reported
as ``STALE`` and also fails, since a typo there can hide a gap.

Usage: python scripts/check_import_map.py [--root DIR] [--rev REV]
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MAP_DIR = Path("docs") / "import-map"
IMPORTS = "imports"
PREFIX_ROOTS = {"W": "imports/wall3_agent/", "G": "imports/goose_harness/"}

SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
HEADING_IMPORT = re.compile(r"imports/[A-Za-z0-9_.\-/]*")
BULLET_SPAN = re.compile(r"^\s*[-*]\s+`")
FILE_LIKE = re.compile(
    r"(\.(md|py|json|jsonl|ya?ml|toml|sh|txt|lock|cfg|ini|example)$)|(^\.[^./][^/]*$)|(/$)"
)
NOT_REPO = ("/", "~", "$", "../")
BRACE = re.compile(r"\{([^{}]*)\}")


@dataclass(frozen=True)
class Citation:
    doc: str
    line: int
    path: str  # repo-relative; a directory entry ends with "/"

    @property
    def is_dir(self) -> bool:
        return self.path.endswith("/")


def expand_braces(span: str) -> list[str]:
    match = BRACE.search(span)
    if not match:
        return [span]
    head, tail = span[: match.start()], span[match.end() :]
    out: list[str] = []
    for option in match.group(1).split(","):
        out += expand_braces(head + option.strip() + tail)
    return out


def normalise(path: str) -> str:
    path = path.strip().removeprefix("./")
    if path.endswith("/**"):
        path = path[:-2]
    return path


def heading_root(text: str) -> str | None:
    match = HEADING_IMPORT.search(text)
    if not match:
        return None
    return match.group(0).rstrip("/") + "/"


def cell_citations(cell: str, root: str | None) -> list[str]:
    """Resolve the backticked spans of one source cell to repo-relative paths."""
    cell = cell.strip()
    for letter, prefix_root in PREFIX_ROOTS.items():
        if cell.startswith(letter + " `"):
            root = prefix_root
            break
    spans = SPAN.findall(cell)
    if not spans:
        return []
    out: list[str] = []
    first_dir: str | None = None
    for index, span in enumerate(spans):
        span = span.strip()
        if any(c.isspace() for c in span) or span.startswith(NOT_REPO):
            continue
        bare = "/" not in span.rstrip("/")
        if index > 0 and bare:
            if first_dir is None or not FILE_LIKE.search(span):
                continue
            candidates = [first_dir + s for s in expand_braces(span)]
        elif span.startswith(IMPORTS + "/"):
            candidates = expand_braces(span)
        elif root is not None:
            candidates = [root + s for s in expand_braces(span)]
        else:
            continue
        if index == 0:
            first = normalise(candidates[0])
            first_dir = first if first.endswith("/") else first.rsplit("/", 1)[0] + "/"
        out += [normalise(c) for c in candidates]
    return out


def citations_in(doc: Path, rel_doc: str) -> list[Citation]:
    found: list[Citation] = []
    root: str | None = None
    root_level = 0
    in_fence = False
    for lineno, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), start=1):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        heading = HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            named = heading_root(heading.group(2))
            if named:
                root, root_level = named, level
            elif root is not None and level <= root_level:
                root, root_level = None, 0
            continue
        if line.lstrip().startswith("|"):
            cells = line.strip().strip("|").split("|")
            paths = cell_citations(cells[0], root)
        elif BULLET_SPAN.match(line):
            paths = cell_citations(line.lstrip()[1:].strip(), root)[:1]
        else:
            continue
        found += [Citation(rel_doc, lineno, p) for p in paths]
    return found


def find_citations(root: Path) -> tuple[list[Path], list[Citation]]:
    docs = sorted((root / MAP_DIR).glob("*.md"))
    cites: list[Citation] = []
    for doc in docs:
        cites += citations_in(doc, doc.relative_to(root).as_posix())
    return docs, cites


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise SystemExit(f"FAIL git {' '.join(args)}: {proc.stderr.strip()}")
    return proc.stdout


def tracked_imports(root: Path, rev: str | None) -> list[str]:
    if rev is None:
        out = git(root, "ls-files", "-z", "--", IMPORTS)
    else:
        out = git(root, "ls-tree", "-r", "-z", "--name-only", rev, "--", IMPORTS)
    return sorted(p for p in out.split("\0") if p)


def removal_sha(root: Path) -> str:
    sha = git(root, "log", "-1", "--format=%h", "--diff-filter=D", "--", IMPORTS).strip()
    return sha or "an unknown commit (no deletion of imports/ in this history)"


def covers(cite: Citation, path: str) -> bool:
    return path.startswith(cite.path) if cite.is_dir else path == cite.path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--rev", help="check imports/ as tracked at this git revision")
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()

    files = tracked_imports(root, args.rev)
    if not files:
        if args.rev is not None:
            print(f"FAIL no tracked files under {IMPORTS}/ at {args.rev}")
            return 1
        if tracked_imports(root, "HEAD"):
            print("imports removed from the index, not yet committed; re-check with --rev HEAD")
        else:
            print(f"imports removed at {removal_sha(root)}; re-check with --rev <that sha>^")
        return 0

    docs, cites = find_citations(root)
    if not docs:
        print(f"FAIL no import maps found under {root / MAP_DIR}")
        return 1

    unmapped = [f for f in files if not any(covers(c, f) for c in cites)]
    stale = [c for c in cites if not any(covers(c, f) for f in files)]
    for path in unmapped:
        print(f"UNMAPPED {path}")
    for cite in stale:
        print(f"STALE {cite.doc}:{cite.line}: {cite.path}")
    print(
        f"import map: {len(files)} tracked file(s), {len(cites)} citation(s) in "
        f"{len(docs)} map(s); {len(unmapped)} unmapped, {len(stale)} stale"
    )
    return 1 if unmapped or stale else 0


if __name__ == "__main__":
    sys.exit(main())
