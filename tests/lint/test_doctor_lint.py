"""`cps doctor` runs the lint after its file checks; --no-lint and --lint-only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cps_harness import cli, lint

from ._helpers import agent

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def doctor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    """Run ``cps doctor`` in-process with no adapters, so only the lint can find anything."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    adapters = tmp_path / "adapters"
    adapters.mkdir()

    def run(repo: Path, *args: str) -> tuple[int, str]:
        code = cli.main(["doctor", str(repo), "--adapters", str(adapters), *args])
        return code, capsys.readouterr().out

    return run


def test_lint_error_fails_doctor(tree, doctor):
    root = tree({"recipes/r.yaml": "model: gpt-4o-2024-08-06\n"})
    code, out = doctor(root.parent)
    assert code == 1
    assert "doctor: clean\n" in out  # the file checks passed; the lint failed it
    assert "lint      error    .agents/recipes/r.yaml: model-pin:" in out
    assert out.rstrip().endswith("lint: 1 error")


def test_lint_warning_prints_but_exits_zero(tree, doctor):
    root = tree({"agents/vague.md": agent("vague", "Reviews code.")})
    code, out = doctor(root.parent)
    assert code == 0
    assert "description-cue" in out
    assert "lint: clean apart from warnings (1 warn)" in out


def test_json_reports_lint_beside_findings(tree, doctor):
    root = tree({"recipes/r.yaml": "model: gpt-4o-2024-08-06\n"})
    code, out = doctor(root.parent, "--json")
    payload = json.loads(out)
    assert (code, payload["ok"], payload["findings"]) == (1, False, [])
    assert [(f["category"], f["severity"]) for f in payload["lint"]] == [("model-pin", "error")]


def test_no_lint_skips_the_lint(tree, doctor):
    root = tree({"recipes/r.yaml": "model: gpt-4o-2024-08-06\n"})
    code, out = doctor(root.parent, "--no-lint", "--json")
    payload = json.loads(out)
    assert code == 0 and payload["ok"] is True
    assert "lint" not in payload  # absence-ok: the same tree fails without --no-lint above


def test_lint_only_skips_the_file_checks(tree, doctor, tmp_path):
    root = tree({"agents/a.md": agent("a", "Use when x.")})
    (tmp_path / "adapters" / "solo.toml").write_text(
        'name = "solo"\ndisplay = "Solo"\n\n[[project]]\nkind = "link-file"\n'
        'source = ".agents/AGENTS.md"\ntarget = "AGENTS.md"\n'
    )
    (root / "AGENTS.md").write_text("# P\n")
    code, out = doctor(root.parent, "--all")
    assert code == 1 and "stale" in out  # control: AGENTS.md is not linked yet
    code, out = doctor(root.parent, "--all", "--lint-only")
    assert code == 0
    assert "stale" not in out
    assert "doctor: file checks skipped (--lint-only)" in out
    assert "lint: clean" in out


def test_no_lint_and_lint_only_are_exclusive(tree, doctor):
    root = tree({})
    with pytest.raises(SystemExit) as exc:
        doctor(root.parent, "--no-lint", "--lint-only")
    assert exc.value.code == 2


def test_this_repo_agents_tree_has_no_lint_errors():
    found = lint.run(REPO / ".agents")
    errors = [f for f in found if f.fails]
    assert errors == [], "\n".join(lint.text_lines(errors))
    assert (REPO / ".agents" / "agents").is_dir()  # control: the real tree was read
    assert len(lint.tree.load_items(REPO / ".agents")) >= 30
