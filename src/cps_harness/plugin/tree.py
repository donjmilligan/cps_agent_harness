"""An in-memory output tree, and writing it to disk without clobbering foreign files.

A build is computed in full before anything touches the disk. ``write_tree``
then writes it under ``out`` together with a marker, ``.cps-build.json``, that
lists every path it wrote. On the next build into the same folder, paths in the
old marker that the new tree no longer has are removed. A non-empty folder
without a marker is refused: cps only ever deletes files it wrote itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

MARKER = PurePosixPath(".cps-build.json")
MARKER_KIND = "cps plugin"

#: Never bundled from a source folder: caches, virtualenvs, VCS data and secrets.
SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".cache",
        "node_modules",
    }
)
SKIP_FILES = frozenset({".DS_Store", ".cps-manifest.json"})
ENV_FILES_ALLOWED = frozenset({".env.example", ".env.template"})


class TreeError(Exception):
    """The output folder is unsafe to write, or a source can't be bundled."""


@dataclass
class Tree:
    """Files to write, keyed by POSIX path relative to the output root."""

    files: dict[PurePosixPath, bytes] = field(default_factory=dict)
    executable: set[PurePosixPath] = field(default_factory=set)

    def add(
        self, path: PurePosixPath | str, data: bytes | str, *, executable: bool = False
    ) -> None:
        rel = PurePosixPath(path)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts:
            raise TreeError(f"output path must be relative and inside the root: {rel}")
        if rel in self.files:
            raise TreeError(f"two sources write {rel}")
        self.files[rel] = data.encode("utf-8") if isinstance(data, str) else data
        if executable:
            self.executable.add(rel)

    def graft(self, prefix: PurePosixPath | str, other: Tree) -> None:
        """Add every file of ``other`` under ``prefix``."""
        base = PurePosixPath(prefix)
        for rel, data in other.files.items():
            self.add(base / rel, data, executable=rel in other.executable)


def skipped(name: str, *, is_dir: bool) -> bool:
    if is_dir:
        return name in SKIP_DIRS
    if name in SKIP_FILES or name.endswith((".pyc", ".local.toml")):
        return True
    return (name == ".env" or name.startswith(".env.")) and name not in ENV_FILES_ALLOWED


def git_ignored(root: Path, paths: list[Path]) -> set[Path]:
    """The subset of ``paths`` that git ignores in ``root`` (empty outside git).

    ``.gitignore`` already lists what must never ship (``.env``, message
    caches, virtualenvs), so a bundle honours it on top of ``SKIP_*``. A tracked
    file is never reported as ignored, so it always ships.
    """
    if not paths:
        return set()
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--stdin", "-z"],
            input="\0".join(str(p) for p in paths) + "\0",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if proc.returncode not in (0, 1):  # 128: not a repo, or git failed
        return set()
    return {Path(p) for p in proc.stdout.split("\0") if p}


def copy_dir(src: Path, root: Path) -> Tree:
    """Read every file under ``src`` (byte for byte), minus caches and secrets.

    Skipped: ``SKIP_DIRS``, ``SKIP_FILES``, ``.env*`` other than the example,
    and anything git ignores. A symlink is followed only when it resolves
    inside ``root``; anything else is an error rather than a silent copy of a
    file from outside the repo.
    """
    tree = Tree()
    real_root = root.resolve()
    candidates: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not skipped(d, is_dir=True))
        for name in sorted(filenames):
            if skipped(name, is_dir=False):
                continue
            path = here / name
            resolved = path.resolve()
            if not resolved.is_relative_to(real_root):
                raise TreeError(f"{path} resolves outside {root}; refusing to bundle it")
            if not resolved.is_file():
                continue
            candidates.append(path)
        for name in list(dirnames):
            linked = here / name
            if linked.is_symlink() and not linked.resolve().is_relative_to(real_root):
                raise TreeError(f"{linked} resolves outside {root}; refusing to bundle it")
    ignored = git_ignored(root, candidates)
    for path in candidates:
        if path in ignored:
            continue
        resolved = path.resolve()
        rel = PurePosixPath(path.relative_to(src).as_posix())
        tree.add(rel, resolved.read_bytes(), executable=os.access(resolved, os.X_OK))
    return tree


def _marker_text(tree: Tree) -> str:
    entries = {
        str(rel): hashlib.sha256(data).hexdigest() for rel, data in sorted(tree.files.items())
    }
    return json.dumps({"generator": MARKER_KIND, "files": entries}, indent=2) + "\n"


def _read_marker(out: Path) -> dict[str, str] | None:
    path = out / MARKER
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise TreeError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("generator") != MARKER_KIND:
        raise TreeError(f"{path} was not written by {MARKER_KIND}")
    files = data.get("files", {})
    return files if isinstance(files, dict) else {}


def write_tree(out: Path, tree: Tree) -> list[PurePosixPath]:
    """Write ``tree`` under ``out``; prune files only an earlier build wrote.

    Returns the paths removed. Refuses a non-empty ``out`` that has no marker.
    """
    if out.exists() and not out.is_dir():
        raise TreeError(f"{out} exists and is not a folder")
    previous = _read_marker(out) if out.is_dir() else None
    if previous is None and out.is_dir() and any(out.iterdir()):
        raise TreeError(
            f"{out} is not empty and has no {MARKER}; refusing to write into a folder "
            "cps did not create. Pick an empty or new --out."
        )
    removed: list[PurePosixPath] = []
    for rel in sorted(previous or {}):
        path = PurePosixPath(rel)
        if path in tree.files or path.is_absolute() or ".." in path.parts:
            continue
        target = out / path
        if target.is_file() or target.is_symlink():
            target.unlink()
            removed.append(path)
            _prune_empty_parents(target.parent, out)
    for rel, data in sorted(tree.files.items()):
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        mode = 0o755 if rel in tree.executable else 0o644
        target.chmod(mode)
    (out / MARKER).write_text(_marker_text(tree), encoding="utf-8")
    return removed


def _prune_empty_parents(folder: Path, stop: Path) -> None:
    while folder != stop and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent
