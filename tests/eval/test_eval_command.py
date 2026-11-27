"""``cps eval`` end to end against a fake ``claude`` on PATH (never a real model)."""

from __future__ import annotations

import json
import shlex

from evalkit import STAMP, cps, plugin_dir, report_dir, run_doc

from cps_harness.eval.cases import load_cases
from cps_harness.eval.plugin import build_plugin, plan_groups

GOOD = {
    "with-without-sonnet-r3": run_doc(
        {
            "greet-fires": ([1.0, 1.0, 0.5], [0.0, 0.5, 0.0]),
            "greet-stays-quiet": ([1.0, 1.0, 1.0], [1.0, 1.0, 1.0]),
        }
    ),
    "with-without-haiku-r1": run_doc({"greet-fixture": ([1.0], [0.0])}),
}


def expected_argv(sandbox, group: str, runs: str, model: str) -> list[str]:
    out = report_dir(sandbox) / "claude"
    return [
        "plugin", "eval", str(plugin_dir(sandbox)),
        "--eval-dir", f"evals/{group}",
        "--ablation", "with-without",
        "--runs", runs,
        "--model", model,
        "--trust-plugin",
        "--no-publish",
        "--output-dir", str(out / group),
        "--json", str(out / f"{group}.json"),
    ]  # fmt: skip


def test_runs_one_claude_per_group_with_the_exact_flags(repo, fake_claude, sandbox, capsys):
    fake_claude.set_results(GOOD)
    assert cps(str(repo)) == 0
    calls = fake_claude.calls()
    assert calls[0]["argv"] == ["--version"]
    assert [c["argv"] for c in fake_claude.evals()] == [
        expected_argv(sandbox, "with-without-haiku-r1", "1", "haiku"),
        expected_argv(sandbox, "with-without-sonnet-r3", "3", "sonnet"),
    ]
    out = capsys.readouterr().out
    assert "3 case(s): 3 met, 0 unmet; flips: gain 2, same-pass 1" in out


def test_the_plugin_exists_while_claude_runs_and_is_removed_after(repo, fake_claude, sandbox):
    fake_claude.set_results(GOOD)
    cps(str(repo))
    tree = fake_claude.evals()[1]["tree"]
    for path in (
        ".claude-plugin/plugin.json",
        "skills/greet/SKILL.md",
        "agents/helper.md",
        "commands/hello.md",
        "evals/with-without-sonnet-r3/greet-fires/prompt.md",
        "evals/with-without-sonnet-r3/greet-fires/graders/skill-fired.md",
        "evals/with-without-haiku-r1/greet-fixture/case.yaml",
    ):
        assert path in tree
    assert not plugin_dir(sandbox).exists()


def test_keep_temp_keeps_the_plugin(repo, fake_claude, sandbox):
    fake_claude.set_results(GOOD)
    cps(str(repo), "--keep-temp")
    assert (plugin_dir(sandbox) / ".claude-plugin" / "plugin.json").is_file()


def test_writes_the_report_with_flips_and_versions(repo, fake_claude, sandbox):
    fake_claude.set_results(GOOD)
    cps(str(repo))
    data = json.loads((report_dir(sandbox) / "report.json").read_text())
    assert data["schema"] == "cps-eval-report/1"
    assert data["claude_version"] == "2.1.332"
    assert data["created"] == "2026-11-27T12:00:00+00:00"
    by_name = {c["name"]: c for c in data["cases"]}
    assert by_name["greet-fires"]["with"] == {"k": 2, "n": 3, "errors": 0, "verdict": "pass"}
    assert by_name["greet-fires"]["without"] == {"k": 0, "n": 3, "errors": 0, "verdict": "fail"}
    assert by_name["greet-fires"]["flip"] == "gain"
    assert by_name["greet-stays-quiet"]["flip"] == "same-pass"
    assert data["summary"]["flips"]["gain"] == 2
    groups = {g["name"]: g for g in data["groups"]}
    assert groups["with-without-sonnet-r3"]["claude_version"] == "2.1.332"
    assert groups["with-without-sonnet-r3"]["exit_code"] == 1  # recorded, not trusted
    assert (report_dir(sandbox) / "report.md").read_text().startswith("# cps eval report")
    log = (report_dir(sandbox) / "claude" / "with-without-sonnet-r3.log").read_text()
    assert "fake claude ran with-without-sonnet-r3" in log


def test_an_unmet_expectation_exits_1(repo, fake_claude, sandbox, capsys):
    results = dict(GOOD)
    results["with-without-sonnet-r3"] = run_doc(
        {
            "greet-fires": ([1.0, 1.0, 1.0], [1.0, 1.0, 1.0]),  # expected without: fail
            "greet-stays-quiet": ([1.0, 1.0, 1.0], [1.0, 1.0, 1.0]),
        }
    )
    fake_claude.set_results(results)
    assert cps(str(repo)) == 1
    assert "greet-fires" in capsys.readouterr().out


def test_no_json_result_exits_1(repo, fake_claude, sandbox, capsys):
    fake_claude.set_results({"with-without-haiku-r1": GOOD["with-without-haiku-r1"]})
    assert cps(str(repo)) == 1
    err = capsys.readouterr().err
    assert "with-without-sonnet-r3: claude exited 1 with no JSON result" in err


def test_a_partial_result_exits_1(repo, fake_claude, sandbox, capsys):
    results = dict(GOOD)
    doc = dict(GOOD["with-without-sonnet-r3"], partial=True, partialReason="cost_ceiling")
    results["with-without-sonnet-r3"] = doc
    fake_claude.set_results(results)
    assert cps(str(repo)) == 1
    assert "partial result (cost_ceiling)" in capsys.readouterr().err


def test_overrides_reach_the_command_line(repo, fake_claude, sandbox):
    fake_claude.set_results({"*": run_doc({"greet-fires": ([1.0], None)})})
    cps(
        str(repo), "--case", "greet-fires", "--model", "claude-x-1", "--runs", "2",
        "--ablation", "none", "--judge-model", "judge-x", "--max-cost-usd", "2.5",
    )  # fmt: skip
    (call,) = fake_claude.evals()
    argv = call["argv"]
    assert argv[argv.index("--model") + 1] == "claude-x-1"
    assert argv[argv.index("--runs") + 1] == "2"
    assert argv[argv.index("--ablation") + 1] == "none"
    assert argv[argv.index("--judge-model") + 1] == "judge-x"
    assert argv[argv.index("--max-cost-usd") + 1] == "2.5"
    assert argv[-2] == "--json"
    assert "evals/none-claude-x-1-r2/greet-fires/prompt.md" in call["tree"]
    assert "evals/none-claude-x-1-r2/greet-stays-quiet/prompt.md" not in call["tree"]


def test_compare_reports_a_regression_and_exits_1(repo, fake_claude, sandbox, tmp_path, capsys):
    previous = tmp_path / "previous.json"
    previous.write_text(
        json.dumps({"cases": [{"name": "greet-fixture", "with": {"verdict": "pass"}}]})
    )
    results = dict(GOOD)
    results["with-without-haiku-r1"] = run_doc({"greet-fixture": ([0.0], [0.0])})
    fake_claude.set_results(results)
    assert cps(str(repo), "--compare", str(previous)) == 1
    assert "regressed: greet-fixture (with-arm pass -> fail)" in capsys.readouterr().out


def test_missing_claude_exits_3_and_writes_nothing(repo, sandbox, monkeypatch, capsys):
    empty = sandbox / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert cps(str(repo)) == 3
    assert "claude not found on PATH" in capsys.readouterr().err
    assert list((sandbox / "tmp").iterdir()) == []  # absence-ok: next check pins the path
    assert not report_dir(sandbox).exists()


def test_old_claude_exits_3_before_running_any_eval(
    repo, fake_claude, sandbox, monkeypatch, capsys
):
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.268 (Claude Code)")
    assert cps(str(repo)) == 3
    assert "claude 2.1.268 is older than 2.1.269" in capsys.readouterr().err
    assert [c["argv"] for c in fake_claude.calls()] == [["--version"]]


def test_a_claude_without_a_version_exits_3(repo, fake_claude, sandbox, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "something odd")
    assert cps(str(repo)) == 3
    assert "without a version" in capsys.readouterr().err


def test_the_minimum_version_itself_is_accepted(repo, fake_claude, sandbox, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.269 (Claude Code)")
    fake_claude.set_results(GOOD)
    assert cps(str(repo)) == 0


def test_dry_run_prints_the_exact_command_and_touches_nothing(repo, fake_claude, sandbox, capsys):
    before = sorted(p for p in sandbox.rglob("*") if "claude-log" not in p.name)
    assert cps(str(repo), "--dry-run") == 0
    out = capsys.readouterr().out
    for group, runs, model in (
        ("with-without-haiku-r1", "1", "haiku"),
        ("with-without-sonnet-r3", "3", "sonnet"),
    ):
        assert shlex.join([fake_claude.exe, *expected_argv(sandbox, group, runs, model)]) in out
    files = build_plugin(repo, plan_groups(load_cases(repo / ".agents" / "evals")))
    assert f"[dry-run] would render {len(files)} file(s) into {plugin_dir(sandbox)}" in out
    assert "[dry-run] claude 2.1.332" in out
    assert fake_claude.evals() == []  # absence-ok: the --version call below shows claude ran
    assert [c["argv"] for c in fake_claude.calls()] == [["--version"]]
    after = sorted(p for p in sandbox.rglob("*") if "claude-log" not in p.name)
    assert after == before
    assert STAMP in out


def test_dry_run_without_claude_still_prints_and_exits_0(repo, sandbox, monkeypatch, capsys):
    empty = sandbox / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert cps(str(repo), "--dry-run") == 0
    out = capsys.readouterr().out
    assert "claude plugin eval " in out
    assert "would stop with exit 3: claude not found" in out


def test_a_broken_case_exits_2(repo, fake_claude, sandbox, capsys):
    (repo / ".agents/evals/greet-fires/case.toml").write_text('model = "gpt-9"\n')
    assert cps(str(repo)) == 2
    assert "must be a tier" in capsys.readouterr().err
    assert fake_claude.calls() == []  # absence-ok: test_runs_one_claude_per_group shows calls log


def test_an_unmatched_case_filter_exits_2(repo, fake_claude, sandbox, capsys):
    assert cps(str(repo), "--case", "nope-*") == 2
    assert "no case matches --case nope-*" in capsys.readouterr().err


def test_bad_runs_exits_2(repo, fake_claude, sandbox, capsys):
    assert cps(str(repo), "--runs", "0") == 2
    assert "--runs must be from 1 to 50" in capsys.readouterr().err
