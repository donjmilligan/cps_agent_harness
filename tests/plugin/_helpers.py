"""Shared helpers for the plugin emitter tests.

Regenerate the golden files with ``CPS_UPDATE_GOLDEN=1 uv run pytest tests/plugin``.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import cli

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "agents_tree"
GOLDEN = Path(__file__).resolve().parent / "golden"
ROOT_VAR = "${CLAUDE_PLUGIN_ROOT}"


def fixture_repo(tmp_path: Path) -> Path:
    """A copy of the shared fixture tree, outside any git repo."""
    repo = tmp_path / "src-repo"
    shutil.copytree(FIXTURE, repo, symlinks=True)
    return repo


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def run(capsys: Any, *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def read_tree(root: Path) -> dict[PurePosixPath, str]:
    return {
        PurePosixPath(p.relative_to(root).as_posix()): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def load(root: Path, rel: str) -> Any:
    return json.loads((root / rel).read_text(encoding="utf-8"))


def assert_golden(group: str, outputs: dict[PurePosixPath, str]) -> None:
    folder = GOLDEN / group
    if os.environ.get("CPS_UPDATE_GOLDEN") == "1":
        if folder.exists():
            shutil.rmtree(folder)
        for rel, text in outputs.items():
            dest = write(folder / rel, text)
            if text.startswith("#!"):  # keep scripts executable, as the build does
                dest.chmod(0o755)
    expected = read_tree(folder)
    assert sorted(outputs) == sorted(expected), "built file set differs from golden"
    for rel, text in outputs.items():
        assert text == expected[rel], f"{group}/{rel} differs from golden"


def fake_claude(bindir: Path, *, stdout: str, exit_code: int, argv_log: Path) -> Path:
    """A stand-in ``claude`` that records its argv and prints a canned report."""
    script = bindir / "claude"
    bindir.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(argv_log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"sys.stdout.write({stdout!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def path_without_claude(bindir: Path) -> str:
    """PATH holding ``bindir`` and git's folder, so git still works for the build."""
    bindir.mkdir(parents=True, exist_ok=True)
    git = shutil.which("git")
    parts = [str(bindir)] + ([str(Path(git).parent)] if git else [])
    return os.pathsep.join(parts)
