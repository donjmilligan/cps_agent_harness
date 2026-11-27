"""scripts/check_import_map.py against synthetic git repos (presence AND absence)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_import_map.py"

W = "imports/wall3_agent"
G = "imports/goose_harness"


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout


def repo(root: Path, files: dict[str, str]) -> Path:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.invalid")
    git(root, "config", "user.name", "Test Example")
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "seed")
    return root


def run(root: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *extra],
        capture_output=True,
        text=True,
        check=False,
    )


MAP = """# Import map: example

## imports/wall3_agent

| Source | Destination |
|---|---|
| `CLAUDE.md` § Index | `.agents/AGENTS.md` |
| `bin/{slack,clickup}` | `bin/` |

## Elsewhere

| Source | Destination |
|---|---|
| `.agents/rules/new.md` | new in cps, no source |

| Source | Destination |
|---|---|
| W `clients/slack/src/**` | `clients/slack/src/` |
| G `tests/test_a.py`, `test_b.py`, `.gitignore` | `tests/` |
| G `recipes/` | `.agents/recipes/` |

### Fixture files

- `imports/goose_harness/smoke/run.sh`
- **Not a citation** `imports/goose_harness/smoke/ghost.sh`
"""

SOURCES = {
    f"{W}/CLAUDE.md": "x",
    f"{W}/bin/slack": "x",
    f"{W}/bin/clickup": "x",
    f"{W}/clients/slack/src/pkg/deep/mod.py": "x",
    f"{G}/tests/test_a.py": "x",
    f"{G}/tests/test_b.py": "x",
    f"{G}/tests/.gitignore": "x",
    f"{G}/recipes/a.yaml": "x",
    f"{G}/smoke/run.sh": "x",
}


def test_every_form_of_citation_maps_its_files(tmp_path):
    root = repo(tmp_path, {**SOURCES, "docs/import-map/example.md": MAP})
    result = run(root)
    assert result.returncode == 0, result.stdout
    assert "9 tracked file(s)" in result.stdout
    assert "0 unmapped, 0 stale" in result.stdout


def test_unmapped_file_is_named_and_fails(tmp_path):
    extra = {f"{W}/README.md": "x", f"{G}/smoke/ghost.sh": "x"}
    root = repo(tmp_path, {**SOURCES, **extra, "docs/import-map/example.md": MAP})
    result = run(root)
    assert result.returncode == 1
    assert f"UNMAPPED {W}/README.md" in result.stdout
    # A bullet that does not start with a span is prose, not a citation.
    assert f"UNMAPPED {G}/smoke/ghost.sh" in result.stdout
    assert "2 unmapped" in result.stdout
    assert f"UNMAPPED {W}/CLAUDE.md" not in result.stdout


def test_deleting_one_map_line_unmaps_that_file(tmp_path):
    mutated = MAP.replace("| G `recipes/` | `.agents/recipes/` |\n", "")
    root = repo(tmp_path, {**SOURCES, "docs/import-map/example.md": mutated})
    result = run(root)
    assert result.returncode == 1
    assert f"UNMAPPED {G}/recipes/a.yaml" in result.stdout
    assert "1 unmapped" in result.stdout


def test_heading_scope_ends_at_a_same_level_heading(tmp_path):
    # `.agents/rules/new.md` sits under "## Elsewhere", so it is not read as
    # imports/wall3_agent/.agents/rules/new.md (which would be STALE).
    root = repo(tmp_path, {**SOURCES, "docs/import-map/example.md": MAP})
    result = run(root)
    assert "STALE" not in result.stdout
    assert result.returncode == 0


def test_stale_citation_fails(tmp_path):
    files = {k: v for k, v in SOURCES.items() if k != f"{W}/bin/clickup"}
    root = repo(tmp_path, {**files, "docs/import-map/example.md": MAP})
    result = run(root)
    assert result.returncode == 1
    assert f"STALE docs/import-map/example.md:8: {W}/bin/clickup" in result.stdout


def test_removed_imports_reports_the_removal_commit_and_rev_rechecks(tmp_path):
    root = repo(tmp_path, {**SOURCES, "docs/import-map/example.md": MAP})
    git(root, "rm", "-r", "-q", "imports")
    staged = run(root)
    assert staged.returncode == 0, staged.stdout
    assert "imports removed from the index, not yet committed" in staged.stdout
    git(root, "commit", "-q", "-m", "remove imports")
    sha = git(root, "rev-parse", "--short", "HEAD").strip()

    result = run(root)
    assert result.returncode == 0, result.stdout
    assert f"imports removed at {sha}" in result.stdout

    again = run(root, "--rev", f"{sha}^")
    assert again.returncode == 0, again.stdout
    assert "9 tracked file(s)" in again.stdout

    empty = run(root, "--rev", sha)
    assert empty.returncode == 1
    assert f"no tracked files under imports/ at {sha}" in empty.stdout
