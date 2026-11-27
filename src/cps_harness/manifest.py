"""Ownership manifest (docs/adapter-contract.md section 4).

Each entry records one path cps wrote, relative to the manifest's base (the
repo root for ``.agents/.cps-manifest.json``, $HOME for the global manifest):

    {"target", "kind", "runtime", "source", "sha256", "source_sha256"}

plus ``runtimes``, the full list of adapters that want the path when several
declare the same entry (``runtime`` is the first of them). For links,
``sha256`` is the hash of the link text and ``source_sha256`` is null: a link is
live, so it cannot go stale.

A merge entry (``merge-json`` / ``merge-toml``) also has ``owned``: key spec ->
sub-entry name -> sha256 of the value cps wrote, for example
``{"mcpServers": {"coord": "<sha>"}}``. Its ``sha256`` is a digest of that map,
not of the file, which the user also edits. ``owned`` is left out of every
other entry, so manifests without merge entries are unchanged.

Top level also keeps ``dirs`` (directories cps created under the base, removed
again only when empty) and, for the global manifest, ``source_root`` and
``state_dirs``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

MANIFEST_VERSION = 1
REPO_MANIFEST = ".cps-manifest.json"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def repo_manifest_path(repo: Path) -> Path:
    return repo / ".agents" / REPO_MANIFEST


def home_dir() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def state_home() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME", "")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg)
    return home_dir() / ".local" / "state"


def global_manifest_path() -> Path:
    return state_home() / "cps" / "manifest.json"


@dataclass
class Entry:
    target: str
    kind: str
    runtime: str
    source: str
    sha256: str
    source_sha256: str | None
    runtimes: list[str] = field(default_factory=list)
    owned: dict[str, dict[str, str]] | None = None

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        if self.owned is None:
            del data["owned"]
        return data

    def __post_init__(self) -> None:
        if not self.runtimes:
            self.runtimes = [self.runtime]
        self.runtimes = sorted(set(self.runtimes))
        self.runtime = self.runtimes[0]


class ManifestError(Exception):
    """The manifest file exists but cannot be read."""


@dataclass
class Manifest:
    path: Path
    entries: dict[str, Entry] = field(default_factory=dict)
    dirs: set[str] = field(default_factory=set)
    source_root: str | None = None
    state_dirs: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> Manifest:
        if not path.exists():
            return cls(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            entries = {e["target"]: Entry(**e) for e in raw.get("entries", [])}
        except (ValueError, TypeError, KeyError) as exc:
            raise ManifestError(f"cannot read manifest {path}: {exc}") from exc
        return cls(
            path,
            entries,
            set(raw.get("dirs", [])),
            raw.get("source_root"),
            list(raw.get("state_dirs", [])),
        )

    def to_json(self) -> str:
        data: dict[str, object] = {"version": MANIFEST_VERSION}
        if self.source_root is not None:
            data["source_root"] = self.source_root
        if self.state_dirs:
            data["state_dirs"] = self.state_dirs
        data["dirs"] = sorted(self.dirs)
        data["entries"] = [self.entries[t].to_dict() for t in sorted(self.entries)]
        return json.dumps(data, indent=2) + "\n"

    def is_empty(self) -> bool:
        return not self.entries and not self.dirs

    def save(self) -> None:
        """Write atomically (only if changed); record state directories created for it."""
        if self.path.is_file() and self.path.read_text(encoding="utf-8") == self.to_json():
            return
        parent = self.path.parent
        if not parent.exists():
            missing = []
            probe = parent
            while not probe.exists():
                missing.append(probe)
                probe = probe.parent
            parent.mkdir(parents=True)
            self.state_dirs = sorted({*self.state_dirs, *(str(p) for p in missing)})
        atomic_write(self.path, self.to_json().encode("utf-8"))

    def delete(self) -> None:
        """Remove the manifest file and any now-empty state dirs it created."""
        self.path.unlink(missing_ok=True)
        for d in sorted(self.state_dirs, key=len, reverse=True):
            with contextlib.suppress(OSError):
                Path(d).rmdir()


def atomic_write(path: Path, data: bytes, mode: int | None = None) -> None:
    """Write via a temp file in the same folder, then rename over ``path``."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".cps-tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if mode is not None:
            Path(tmp).chmod(mode)
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def atomic_symlink(path: Path, link: str) -> None:
    """Point ``path`` at ``link`` by renaming a fresh symlink over it."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".cps-tmp")
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        tmp_path.unlink()
        tmp_path.symlink_to(link)
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
