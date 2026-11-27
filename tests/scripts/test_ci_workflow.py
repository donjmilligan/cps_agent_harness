""".github/workflows/ci.yml: the gates it runs, and how safely it runs them.

Ported from wall3_agent tests/scripts/test_ci_workflow.py (persisted
credentials) and extended for this repo's gate list.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
CI = REPO / ".github" / "workflows" / "ci.yml"
SUBPROJECTS = ["clients/slack", "clients/clickup", "clients/coord", "tools/messaging"]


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
