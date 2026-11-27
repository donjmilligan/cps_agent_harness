""".github/workflows/ci.yml: the gates it runs, and how safely it runs them.

Ported from wall3_agent tests/scripts/test_ci_workflow.py (persisted
credentials) and extended for this repo's gate list.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
CI = REPO / ".github" / "workflows" / "ci.yml"
SUBPROJECTS = ["clients/slack", "clients/clickup", "clients/coord", "tools/messaging"]
GUARD_RUN = (
    'uv run python .agents/hooks/weakened_tests.py --base "${BASE:-origin/main}" --format github'
)


def workflow() -> dict:
    return yaml.safe_load(CI.read_text())


def steps(job: str) -> list[dict]:
    return workflow()["jobs"][job]["steps"]


def runs(job: str) -> list[str]:
    return [s["run"] for s in steps(job) if "run" in s]


def test_permissions_are_read_only_and_no_secrets_are_used():
    assert workflow()["permissions"] == {"contents": "read"}
    assert "secrets." not in CI.read_text()


def test_every_action_is_pinned_to_a_commit_sha():
    uses = [s["uses"] for job in workflow()["jobs"].values() for s in job["steps"] if "uses" in s]
    assert len(uses) == 4  # positive control: two jobs, checkout + setup-uv each
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref


def test_every_checkout_disables_persisted_credentials():
    checkouts = [
        s
        for job in workflow()["jobs"].values()
        for s in job["steps"]
        if s.get("uses", "").startswith("actions/checkout@")
    ]
    assert len(checkouts) == 2
    assert all(s.get("with", {}).get("persist-credentials") is False for s in checkouts)


def test_root_job_runs_the_gates_and_the_drift_check():
    assert runs("root") == [
        "uv sync --locked",
        "uv run pytest -q",
        "uv run ruff check",
        GUARD_RUN,
        "uv run cps doctor",
        "uv run python scripts/check_harness_refs.py",
        "uv run scripts/check_message_contract.py",
    ]


def test_every_subproject_with_tests_is_in_the_matrix():
    matrix = workflow()["jobs"]["packages"]["strategy"]["matrix"]["package"]
    assert matrix == SUBPROJECTS
    found = sorted(
        p.parent.relative_to(REPO).as_posix()
        for p in [*REPO.glob("clients/*/pyproject.toml"), *REPO.glob("tools/*/pyproject.toml")]
        if (p.parent / "tests").is_dir()
    )
    assert found == sorted(SUBPROJECTS)
    assert any(
        'uv run --locked --directory "${{ matrix.package }}" pytest' in r for r in runs("packages")
    )


def test_weakened_test_guard_runs_against_the_pr_base_with_full_history():
    (step,) = [s for s in steps("root") if s.get("run") == GUARD_RUN]
    assert step["env"] == {"BASE": "${{ github.event.pull_request.base.sha }}"}
    assert "${{" not in step["run"]  # the base reaches the shell as data, not as script
    (checkout,) = [s for s in steps("root") if s.get("uses", "").startswith("actions/checkout@")]
    assert checkout["with"]["fetch-depth"] == 0  # a shallow clone has no merge base
    assert (REPO / ".agents" / "hooks" / "weakened_tests.py").is_file()


def test_weakened_test_guard_step_passes_on_a_clean_checkout(tmp_path):
    """Run the step's command as the runner would, with BASE unset (a push)."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "BASE": "",
    }
    (work / "test_a.py").write_text("def test_a():\n    assert 1 == 1\n")
    for args in (
        ["add", "-A"],
        ["commit", "-qm", "base"],
        ["remote", "add", "origin", str(origin)],
        ["push", "-q", "origin", "main"],
        ["fetch", "-q", "origin"],
    ):
        subprocess.run(["git", "-C", str(work), *args], check=True, env=env)
    script = GUARD_RUN.replace(
        "uv run python .agents/hooks/", f'"{sys.executable}" "{REPO}/.agents/hooks/'
    )
    script = script.replace("weakened_tests.py --base", 'weakened_tests.py" --base')
    ok = subprocess.run(
        ["sh", "-c", script], cwd=work, env=env, capture_output=True, text=True, check=False
    )
    assert (ok.returncode, ok.stdout) == (0, "weakened-tests: no findings\n"), ok.stderr
    (work / "test_a.py").write_text("def test_a():\n    assert 1\n")
    bad = subprocess.run(
        ["sh", "-c", script], cwd=work, env=env, capture_output=True, text=True, check=False
    )
    assert bad.returncode == 1
    assert bad.stdout.startswith(
        "::error file=test_a.py,line=2,title=weakened-tests weakened-assertion::"
    )
