"""scripts/revert_to_base.py against real git repos built in tmp_path.

Each fixture repo has ``main`` with a buggy ``calc.add`` (it subtracts) and a
``fix`` branch that changes ``calc.py`` and adds a test. The script runs the
branch's tests on the merge base and on the head with a real pytest.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "revert_to_base.py"

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
PYTEST = f"{shlex.quote(sys.executable)} -m pytest -q -p no:cacheprovider {{tests}}"

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Alex Example",
    "GIT_AUTHOR_EMAIL": "alex@example.invalid",
    "GIT_COMMITTER_NAME": "Alex Example",
    "GIT_COMMITTER_EMAIL": "alex@example.invalid",
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **GIT_ENV},
    ).stdout


def write(repo: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def make_repo(tmp_path: Path, head_files: dict[str, str]) -> Path:
    """main: buggy calc.py; branch `fix` (checked out): head_files committed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet", "-b", "main")
    write(repo, {"pytest.ini": "[pytest]\npythonpath = .\n", "calc.py": BUGGY})
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "base")
    git(repo, "checkout", "--quiet", "-b", "fix")
    write(repo, head_files)
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "fix")
    return repo


def run(tmp_path: Path, repo: Path, *args: str, cmd: str = PYTEST, extra_env=None):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    env = {**os.environ, **GIT_ENV, "TMPDIR": str(tmpdir), **(extra_env or {})}
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(repo), "--cmd", cmd, *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    # Cleanup after every run: no temp dir left, no worktree registered.
    assert list(tmpdir.iterdir()) == [], proc.stdout + proc.stderr
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    return proc


def run_json(tmp_path: Path, repo: Path, *args: str, **kw):
    proc = run(tmp_path, repo, "--json", *args, **kw)
    return proc.returncode, json.loads(proc.stdout)


# --- the four verdicts ----------------------------------------------------


def test_proves_when_test_fails_on_base_and_passes_on_head(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "calc.py": FIXED,
            "tests/test_calc.py": "from calc import add\n\ndef test_add():\n"
            "    assert add(2, 3) == 5\n",
        },
    )
    code, out = run_json(tmp_path, repo)
    assert out["verdict"] == "proves"
    assert (out["base_run"]["exit_code"], out["head_run"]["exit_code"]) == (1, 0)
    assert "assert -1 == 5" in out["base_run"]["output_tail"]
    assert out["tests"] == ["tests/test_calc.py"]
    assert code == 0


def test_does_not_prove_when_test_passes_on_both(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "calc.py": FIXED,
            # add(0, 0) is 0 whether it adds or subtracts: a weak regression test.
            "tests/test_calc.py": "from calc import add\n\ndef test_add():\n"
            "    assert add(0, 0) == 0\n",
        },
    )
    code, out = run_json(tmp_path, repo)
    assert out["verdict"] == "does not prove"
    assert (out["base_run"]["exit_code"], out["head_run"]["exit_code"]) == (0, 0)
    assert code == 1


def test_no_verdict_when_base_cannot_collect_the_test(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "calc.py": FIXED + "\ndef mul(a, b):\n    return a * b\n",
            "tests/test_mul.py": "from calc import mul\n\ndef test_mul():\n"
            "    assert mul(2, 3) == 6\n",
        },
    )
    proc = run(tmp_path, repo)
    assert proc.returncode == 3, proc.stdout
    assert "base exit=2" in proc.stdout
    assert "head exit=0" in proc.stdout
    assert "verdict: NO VERDICT: could not collect or run on base" in proc.stdout
    # The base output is shown, so the reader sees *why* it could not collect.
    assert "ImportError" in proc.stdout


def test_broken_when_test_fails_on_head(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "calc.py": FIXED,
            "tests/test_calc.py": "from calc import add\n\ndef test_add():\n"
            "    assert add(2, 3) == 6\n",
        },
    )
    code, out = run_json(tmp_path, repo)
    assert out["verdict"] == "broken"
    assert (out["base_run"]["exit_code"], out["head_run"]["exit_code"]) == (1, 1)
    assert code == 1


# --- what gets copied -----------------------------------------------------


def test_copies_only_test_files_never_the_changed_source(tmp_path):
    test_src = "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    repo = make_repo(
        tmp_path,
        {"calc.py": FIXED, "README.md": "changed\n", "tests/test_calc.py": test_src},
    )
    snap = tmp_path / "snap"
    snap.mkdir()
    # Each tree snapshots what it holds before running the tests.
    cmd = (
        f'cp calc.py "{snap}/$REVERT_TO_BASE_TREE-calc.py" && '
        f'cp tests/test_calc.py "{snap}/$REVERT_TO_BASE_TREE-test_calc.py" && {PYTEST}'
    )
    code, out = run_json(tmp_path, repo, cmd=cmd)
    assert out["copied"] == ["tests/test_calc.py"]
    assert (snap / "base-test_calc.py").read_text() == test_src  # the test was copied
    assert (snap / "base-calc.py").read_text() == BUGGY  # the fix was not
    assert (snap / "head-calc.py").read_text() == FIXED
    assert out["verdict"] == "proves"
    assert code == 0


def test_copies_colocated_tests_and_fixtures_by_every_glob(tmp_path):
    files = {
        "calc.py": FIXED,
        "pkg/calc_test.py": "from calc import add\n\ndef test_a():\n    assert add(1, 1) == 2\n",
        "web/__tests__/helper.js": "// helper\n",
        "web/sum.spec.ts": "// spec\n",
        "clients/x/tests/fixtures/data.json": "{}\n",
        "conftest.py": "",
        "src/contest.py": "",
    }
    repo = make_repo(tmp_path, files)
    code, out = run_json(tmp_path, repo, "--run-glob", "*_test.py")
    assert out["copied"] == [
        "clients/x/tests/fixtures/data.json",
        "conftest.py",
        "pkg/calc_test.py",
        "web/__tests__/helper.js",
        "web/sum.spec.ts",
    ]
    assert out["tests"] == ["pkg/calc_test.py"]
    assert out["verdict"] == "proves"
    assert any("src/contest.py" in w for w in out["warnings"])
    assert code == 0


def test_glob_matching_is_depth_independent_and_basename_exact():
    mod = load_module()
    pats = [mod.glob_regex(g) for g in mod.DEFAULT_GLOBS]
    for path in (
        "tests/test_a.py",
        "clients/slack/tests/fixtures/raw/x.json",
        "a/b/test_c.py",
        "a/c_test.py",
        "web/x.test.tsx",
        "web/x.spec.js",
        "web/__tests__/y.js",
        "conftest.py",
    ):
        assert mod.matches(path, pats), path
    for path in ("src/contest.py", "src/attest_x.py", "src/testing.py", "latest.py", "README.md"):
        assert not mod.matches(path, pats), path


# --- base selection and errors --------------------------------------------


def test_default_base_is_merge_base_not_main_tip(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "calc.py": FIXED,
            "tests/test_calc.py": "from calc import add\n\ndef test_add():\n"
            "    assert add(2, 3) == 5\n",
        },
    )
    fork = git(repo, "rev-parse", "main").strip()
    # main moves on and fixes the bug too; diffing against its tip would say
    # "does not prove".
    git(repo, "checkout", "--quiet", "main")
    write(repo, {"calc.py": FIXED})
    git(repo, "commit", "--quiet", "-am", "main fixes it as well")
    git(repo, "checkout", "--quiet", "fix")
    code, out = run_json(tmp_path, repo)
    assert out["base"] == fork
    assert out["base_source"] == "merge-base of HEAD and main"
    assert out["verdict"] == "proves"
    assert code == 0


def test_no_changed_test_files_is_an_error_not_a_verdict(tmp_path):
    repo = make_repo(tmp_path, {"calc.py": FIXED})
    proc = run(tmp_path, repo)
    assert proc.returncode == 2
    assert "no test files added or modified" in proc.stderr
    assert proc.stdout == ""


def test_text_report_carries_verdict_and_both_exit_codes(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "calc.py": FIXED,
            "tests/test_calc.py": "from calc import add\n\ndef test_add():\n"
            "    assert add(2, 3) == 5\n",
        },
    )
    proc = run(tmp_path, repo)
    assert proc.returncode == 0
    assert "copied into base (1): tests/test_calc.py" in proc.stdout
    assert "report line: revert-to-base: proves (base exit 1, head exit 0)" in proc.stdout


# --- cleanup on error -----------------------------------------------------


def load_module():
    spec = importlib.util.spec_from_file_location("revert_to_base", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # dataclasses resolve annotations through sys.modules[cls.__module__].
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_worktrees_and_temp_dir_removed_when_a_run_raises(tmp_path, monkeypatch):
    repo = make_repo(
        tmp_path,
        {
            "calc.py": FIXED,
            "tests/test_calc.py": "def test_x():\n    assert True\n",
        },
    )
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    mod = load_module()
    monkeypatch.setattr(mod.tempfile, "tempdir", str(tmpdir))
    seen = []

    def explode(command, cwd, tree, timeout):
        # Positive control: the worktree really exists when the run starts.
        seen.append(git(repo, "worktree", "list", "--porcelain").count("worktree "))
        assert (cwd / "tests" / "test_calc.py").is_file()
        raise RuntimeError("boom")

    monkeypatch.setattr(mod, "run_command", explode)
    with pytest.raises(RuntimeError, match="boom"):
        mod.main(["--repo", str(repo), "--cmd", PYTEST])
    assert seen == [3]  # repo + base + head were registered mid-run
    assert list(tmpdir.iterdir()) == []
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
