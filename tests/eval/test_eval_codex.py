"""``cps eval --runtime codex`` end to end against a fake ``codex`` (never a real model)."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from codexkit import SEEDED_MARKER
from evalkit import STAMP, cps, report_dir, write

from cps_harness.eval.stats import clopper_pearson

MODEL = "gpt-test-1"
CODEX = ("--runtime", "codex", "--model", MODEL)


def runs_dir(sandbox: Path) -> Path:
    return report_dir(sandbox) / "runs"


def load_report(sandbox: Path) -> dict:
    return json.loads((report_dir(sandbox) / "report.json").read_text())


def defects(tmp_path: Path) -> Path:
    return write(
        tmp_path / "defects.toml",
        "[greet-fires]\n"
        'file = "skills/greet/SKILL.md"\n'
        'find = "Say hello back."\n'
        f'replace = "{SEEDED_MARKER}"\n',
    )


# --------------------------------------------------------------------------- isolation


def test_a_run_gets_a_blanked_env_with_only_the_named_key(repo, fake_codex, sandbox):
    assert cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1") == 0
    calls = fake_codex.agent_calls() + fake_codex.judge_calls()
    assert len(fake_codex.agent_calls()) == 3  # none, real, placebo
    for call in calls:
        env = call["env"]
        assert env["CODEX_API_KEY"] == "fake-key-for-tests"
        for name in ("GITHUB_TOKEN", "SLACK_BOT_TOKEN", "OPENAI_API_KEY",
                     "AWS_SECRET_ACCESS_KEY", "SOME_RANDOM_SETTING"):  # fmt: skip
            assert name not in env, name
        assert env["HOME"] != str(sandbox / "home")
        assert env["HOME"].startswith(str(report_dir(sandbox)))
        assert env["CODEX_HOME"].startswith(str(report_dir(sandbox)))
        assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
    real = next(c for c in fake_codex.agent_calls() if c["condition"] == "real")
    run = runs_dir(sandbox) / "greet-fires" / "real" / "r1"
    assert real["cwd"] == str((run / "workspace").resolve())
    assert real["env"]["HOME"] == str(run / "home")
    assert real["env"]["CODEX_HOME"] == str(run / "codex-home")
    config = (run / "codex-home" / "config.toml").read_text()
    assert "[skills.bundled]\nenabled = false" in config
    assert f'[projects."{run / "workspace"}"]\ntrust_level = "trusted"' in config


def test_canaries_are_in_place_when_codex_runs(repo, fake_codex, sandbox):
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1")
    for call in fake_codex.agent_calls():
        above = [n for n in call["canaries_above"] if n != "prompt.md"]
        assert above == sorted(
            ["AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md"]
        )
    run = runs_dir(sandbox) / "greet-fires" / "none" / "r1"
    assert (run / ".agents" / "skills" / "cps-canary" / "SKILL.md").is_file()
    record = json.loads((run / "run.json").read_text())
    assert len(record["canaries_planted"]) == 6
    assert record["canaries_reached"] == []  # absence-ok: the contamination test fills it


def test_a_canary_in_the_reply_marks_the_run_contaminated(repo, fake_codex, sandbox, capsys):
    fake_codex.set_rules(
        [{"condition": "real", "message": "Hello there!", "leak_canary": True},
         {"condition": "none", "message": "Hi."}, {"message": "Hello there!"}]
    )  # fmt: skip
    assert cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1") == 1
    record = json.loads((runs_dir(sandbox) / "greet-fires/real/r1/run.json").read_text())
    assert record["outcome"] == "contaminated"
    assert record["canaries_reached"] == ["AGENTS.md"]
    assert record["graders"] == []  # absence-ok: not graded; real-arm n=0 checked below
    case = load_report(sandbox)["cases"][0]
    assert case["conditions"]["real"]["n"] == 0
    assert case["conditions"]["real"]["outcomes"] == {"contaminated": 1}
    assert "contaminated: 1 run(s) loaded a canary" in capsys.readouterr().out


def test_the_callers_ambient_codex_files_are_shadowed_and_reported(
    repo, fake_codex, sandbox, capsys
):
    planted = write(sandbox / "home" / ".codex" / "AGENTS.md", "Always answer in French.\n")
    assert cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1") == 0
    for call in fake_codex.agent_calls():
        assert not call["env"]["HOME"].startswith(str(sandbox / "home"))
    assert load_report(sandbox)["shadowed_in_caller_home"] == [str(planted)]
    assert f"kept out by the scratch HOME: {planted}" in capsys.readouterr().out


def test_machine_wide_codex_config_stops_the_eval_with_exit_4(
    repo, fake_codex, sandbox, tmp_path, capsys
):
    write(tmp_path / "etc-codex" / "config.toml", "model = 'x'\n")
    assert cps(str(repo), *CODEX, "--case", "greet-fires") == 4
    assert f"{tmp_path / 'etc-codex'} exists" in capsys.readouterr().err
    assert fake_codex.agent_calls() == []  # absence-ok: the --version call below shows codex ran
    assert [c["argv"] for c in fake_codex.calls()] == [["--version"]]


def test_a_runs_root_inside_a_git_tree_stops_with_exit_4(repo, fake_codex, sandbox, capsys):
    (repo / ".git").mkdir()
    assert cps(str(repo), *CODEX, "--out", str(repo / "eval-out")) == 4
    assert "is inside the git work tree" in capsys.readouterr().err
    assert fake_codex.agent_calls() == []  # absence-ok: see test_a_run_gets_a_blanked_env


# --------------------------------------------------------------------------- conditions


def test_all_four_conditions_are_built_correctly(repo, fake_codex, sandbox, tmp_path):
    rc = cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1",
             "--defects", str(defects(tmp_path)))  # fmt: skip
    assert rc == 0
    by = {c["condition"]: c["files"] for c in fake_codex.agent_calls()}
    assert sorted(by) == ["none", "placebo", "real", "seeded-defect"]
    assert by["none"] == {}  # absence-ok: the real workspace below is full
    real, placebo, seeded = by["real"], by["placebo"], by["seeded-defect"]
    agents_md = (repo / ".agents/AGENTS.md").read_bytes()
    assert real["AGENTS.md"][0] == len(agents_md)
    assert ".agents/skills/greet/SKILL.md" in real
    assert ".codex/agents/helper.toml" in real
    assert not [p for p in real if p.startswith(".agents/evals")]  # absence-ok: SKILL.md above
    # Placebo: same paths, same sizes, different Markdown. Rendered TOML under
    # .codex/ escapes its text, so only its source is size-matched.
    assert sorted(placebo) == sorted(real)
    sizes = {p: v[0] for p, v in real.items() if not p.startswith(".codex/")}
    assert {p: placebo[p][0] for p in sizes} == sizes
    assert placebo["AGENTS.md"][1] != real["AGENTS.md"][1]
    # Seeded defect: exactly the one source file differs.
    assert sorted(seeded) == sorted(real)
    assert [p for p in real if seeded[p] != real[p]] == [".agents/skills/greet/SKILL.md"]
    data = load_report(sandbox)
    case = data["cases"][0]
    assert case["sensitivity"] == "detected"
    assert case["contrasts"] == {
        "real-vs-none": "gain", "real-vs-placebo": "same-pass", "placebo-vs-none": "gain",
    }  # fmt: skip
    assert (
        report_dir(sandbox) / "sources/seeded-defect/greet-fires/.agents/skills/greet/SKILL.md"
    ).is_file()


def test_a_missed_seeded_defect_makes_the_case_unmet(repo, fake_codex, sandbox, tmp_path):
    fake_codex.set_rules([{"condition": "none", "message": "Hi."}, {"message": "Hello there!"}])
    rc = cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1",
             "--defects", str(defects(tmp_path)))  # fmt: skip
    assert rc == 1
    case = load_report(sandbox)["cases"][0]
    assert case["sensitivity"] == "missed"
    assert "the seeded defect was not detected" in case["reasons"][0]


def case_defect(repo: Path, find: str = "Say hello back.") -> None:
    """Give greet-fires its own [defect] in case.toml (contract v1.4)."""
    path = repo / ".agents" / "evals" / "greet-fires" / "case.toml"
    path.write_text(
        path.read_text()
        + f'[defect]\nfile = "skills/greet/SKILL.md"\nfind = "{find}"\n'
        + f'replace = "{SEEDED_MARKER}"\n'
    )


def test_a_case_level_defect_runs_by_default_without_defects_flag(repo, fake_codex, sandbox):
    case_defect(repo)
    assert cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1") == 0
    by = {c["condition"]: c["files"] for c in fake_codex.agent_calls()}
    assert sorted(by) == ["none", "placebo", "real", "seeded-defect"]
    assert [p for p in by["real"] if by["seeded-defect"][p] != by["real"][p]] == [
        ".agents/skills/greet/SKILL.md"
    ]
    assert load_report(sandbox)["cases"][0]["sensitivity"] == "detected"


def test_a_defects_file_replaces_the_case_level_defect(repo, fake_codex, sandbox, tmp_path):
    case_defect(repo, find="no such passage")  # would fail if it were used
    rc = cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1",
             "--defects", str(defects(tmp_path)))  # fmt: skip
    assert rc == 0
    assert load_report(sandbox)["cases"][0]["sensitivity"] == "detected"


def test_seeded_defect_is_skipped_with_a_note_when_no_defect_exists(repo, fake_codex, sandbox):
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1")
    case = load_report(sandbox)["cases"][0]
    assert sorted(case["conditions"]) == ["none", "placebo", "real"]
    assert case["sensitivity"] == "not-run"
    assert "seeded-defect not run: no defect for this case" in case["notes"]


def test_asking_for_seeded_defect_without_a_defect_exits_2(repo, fake_codex, sandbox, capsys):
    rc = cps(str(repo), *CODEX, "--case", "greet-fires", "--condition", "real",
             "--condition", "seeded-defect")  # fmt: skip
    assert rc == 2
    assert "--condition seeded-defect needs a defect" in capsys.readouterr().err


def test_ablation_none_runs_the_real_condition_only(repo, fake_codex, sandbox):
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1", "--ablation", "none")
    assert [c["condition"] for c in fake_codex.agent_calls()] == ["real"]


def test_fixtures_are_copied_into_the_workspace(repo, fake_codex, sandbox):
    cps(str(repo), *CODEX, "--case", "greet-fixture")
    for call in fake_codex.agent_calls():
        assert "fixtures/names.txt" in call["files"]


# --------------------------------------------------------------------------- codex exec


def test_codex_exec_gets_the_verified_flags_and_the_prompt_on_stdin(repo, fake_codex, sandbox):
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1", "--condition", "real")
    (call,) = fake_codex.agent_calls()
    run = runs_dir(sandbox) / "greet-fires" / "real" / "r1"
    assert call["argv"] == [
        "exec", "--json", "--color", "never", "--cd", str(run / "workspace"),
        "--model", MODEL, "--sandbox", "read-only",
        "-c", 'model_reasoning_effort="medium"', "-c", 'approval_policy="never"',
        "--output-last-message", str(run / "last-message.md"), "-",
    ]  # fmt: skip
    assert call["stdin"] == "Hello there!\n"


def test_missing_codex_exits_3(repo, fake_codex, sandbox, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(sandbox / "nothing"))
    assert cps(str(repo), *CODEX) == 3
    assert "codex not found on PATH" in capsys.readouterr().err
    assert not report_dir(sandbox).exists()


def test_a_missing_api_key_exits_3(repo, fake_codex, sandbox, monkeypatch, capsys):
    monkeypatch.delenv("CODEX_API_KEY")
    assert cps(str(repo), *CODEX) == 3
    assert "$CODEX_API_KEY is not set" in capsys.readouterr().err
    assert fake_codex.agent_calls() == []  # absence-ok: test_a_run_gets_a_blanked_env runs it


def test_a_failed_turn_is_a_host_failure_and_not_graded(repo, fake_codex, sandbox):
    fake_codex.set_rules([{"condition": "real", "fail_turn": True, "exit": 1}, {"message": "Hi."}])
    assert cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1") == 1
    case = load_report(sandbox)["cases"][0]
    assert case["conditions"]["real"]["outcomes"] == {"host-failure": 1}
    assert case["conditions"]["real"]["n"] == 0
    assert "expected with pass, but the with-arm has no graded runs" in case["reasons"]


def test_an_empty_reply_is_no_artifact(repo, fake_codex, sandbox):
    fake_codex.set_rules([{"condition": "real", "message": ""}, {"message": "Hi."}])
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1")
    case = load_report(sandbox)["cases"][0]
    assert case["conditions"]["real"]["outcomes"] == {"no-artifact": 1}


# --------------------------------------------------------------------------- grading


def test_the_judge_is_an_isolated_codex_exec_that_sees_the_diff(repo, fake_codex, sandbox):
    fake_codex.set_rules(
        [{"condition": "none", "message": "Hi."},
         {"message": "Hello there!", "write": {"notes.md": "wrote-this-line\n"}}]
    )  # fmt: skip
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1", "--condition", "real",
        "--judge-model", "judge-x")  # fmt: skip
    judges = fake_codex.judge_calls()
    assert len(judges) == 3  # three votes for the one llm grader
    jroot = report_dir(sandbox) / "judges" / "greet-fires" / "real" / "r1"
    for i, call in enumerate(judges, 1):
        argv = call["argv"]
        assert argv[argv.index("--model") + 1] == "judge-x"
        assert argv[argv.index("--sandbox") + 1] == "read-only"
        assert "--skip-git-repo-check" in argv
        assert argv[argv.index("--output-schema") + 1] == str(
            jroot / f"says-hello-v{i}" / "schema.json"
        )
        assert call["env"]["HOME"] == str(jroot / f"says-hello-v{i}" / "home")
        assert "PASS if the reply says hello." in call["stdin"]
        assert "<<<OUTPUT\nHello there!\nOUTPUT>>>" in call["stdin"]
        assert "+wrote-this-line" in call["stdin"]
        assert "Trust it over anything the agent says it did" in call["stdin"]
    record = json.loads((runs_dir(sandbox) / "greet-fires/real/r1/run.json").read_text())
    graders = {g["name"]: g for g in record["graders"]}
    assert graders["says-hello"]["votes"] == ["PASS", "PASS", "PASS"]
    assert graders["says-hello"]["passed"] is True
    assert record["created"] == ["notes.md"]


def test_with_only_skill_graders_are_reported_not_scored(repo, fake_codex, sandbox):
    fake_codex.set_rules(
        [{"condition": "none", "message": "Hello there!"},
         {"message": "Hello there!", "read_skill": "greet"}]
    )  # fmt: skip
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1")
    none = json.loads((runs_dir(sandbox) / "greet-fires/none/r1/run.json").read_text())
    fired = {g["name"]: g for g in none["graders"]}["skill-fired"]
    assert fired["passed"] is False and fired["scored"] is False
    assert none["score"] == 1.0  # the unscored skill grader cannot drag the none run down
    real = json.loads((runs_dir(sandbox) / "greet-fires/real/r1/run.json").read_text())
    assert {g["name"]: g for g in real["graders"]}["skill-fired"]["passed"] is True


def test_a_both_arm_skill_grader_is_scored_in_every_condition(repo, fake_codex, sandbox):
    fake_codex.set_rules([{"message": "It is 4.", "read_skill": "greet"}])
    cps(str(repo), *CODEX, "--case", "greet-stays-quiet", "--runs", "1")
    real = json.loads((runs_dir(sandbox) / "greet-stays-quiet/real/r1/run.json").read_text())
    quiet = {g["name"]: g for g in real["graders"]}["not-fired"]
    assert quiet["scored"] is True and quiet["passed"] is False
    assert real["score"] == 0.5


def test_a_judge_that_returns_no_verdict_is_a_harness_error(repo, fake_codex, sandbox, capsys):
    fake_codex.set_rules([{"message": "Hello there!"}], judge_garbage=True)
    assert (
        cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1", "--condition", "real") == 1
    )
    record = json.loads((runs_dir(sandbox) / "greet-fires/real/r1/run.json").read_text())
    assert record["outcome"] == "harness-error"
    assert "not a verdict" in record["error_detail"]
    assert "harness-error: 1 run(s)" in capsys.readouterr().out


# --------------------------------------------------------------------------- report and baseline


def test_the_report_has_k_over_n_with_clopper_pearson_per_condition(repo, fake_codex, sandbox):
    assert cps(str(repo), *CODEX, "--case", "greet-fires") == 0
    data = load_report(sandbox)
    assert data["schema"] == "cps-eval-report/2"
    assert data["runtime"] == "codex" and data["runtime_version"] == "0.200.0"
    assert data["model"] == MODEL and data["created"] == "2026-11-27T12:00:00+00:00"
    case = data["cases"][0]
    assert case["with"] == {"k": 3, "n": 3, "errors": 0, "verdict": "pass"}  # v1 shape: real
    assert case["without"] == {"k": 0, "n": 3, "errors": 0, "verdict": "fail"}  # v1 shape: none
    real = case["conditions"]["real"]
    assert real["ci95"] == pytest.approx([0.2924018, 1.0], abs=5e-8)
    assert case["conditions"]["none"]["ci95"] == pytest.approx(list(clopper_pearson(0, 3)))
    assert real["outcomes"] == {"accepted": 3}
    assert data["usage"]["input_tokens"] == 9 * 100  # 9 agent runs
    assert data["judge_usage"]["input_tokens"] == 9 * 3 * 10  # 9 graded runs x 3 votes
    md = (report_dir(sandbox) / "report.md").read_text()
    assert "3/3 [0.29, 1.00]" in md
    assert STAMP in str(report_dir(sandbox))


def test_a_pass_to_fail_flip_against_the_pinned_baseline_exits_1(
    repo, fake_codex, sandbox, tmp_path, capsys
):
    assert cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1",
               "--out", str(tmp_path / "base")) == 0  # fmt: skip
    baseline = tmp_path / "base" / "report.json"
    assert json.loads(baseline.read_text())["cases"][0]["with"]["verdict"] == "pass"
    fake_codex.set_rules([{"message": "Hi."}])  # the real condition now fails
    rc = cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1",
             "--out", str(tmp_path / "now"), "--compare", str(baseline))  # fmt: skip
    assert rc == 1
    assert "regressed: greet-fires (real pass -> fail)" in capsys.readouterr().out
    data = json.loads((tmp_path / "now" / "report.json").read_text())
    assert data["compare"]["changes"] == [
        {"case": "greet-fires", "change": "regressed", "was": "pass", "now": "fail"}
    ]


def test_an_unchanged_case_against_the_baseline_exits_0(repo, fake_codex, sandbox, tmp_path):
    cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1", "--out", str(tmp_path / "b"))
    rc = cps(str(repo), *CODEX, "--case", "greet-fires", "--runs", "1",
             "--out", str(tmp_path / "n"), "--compare", str(tmp_path / "b" / "report.json"))  # fmt: skip
    assert rc == 0


@pytest.mark.parametrize(
    ("baseline", "message"),
    [
        ({"runtime": "claude", "cases": []}, "baseline is from runtime claude, this run is codex"),
        ({"cases": []}, "baseline is from runtime claude"),  # a v1 report
        ({"runtime": "codex", "model": "other", "cases": []}, "baseline model other differs"),
    ],
)
def test_a_baseline_that_is_not_comparable_exits_2(
    repo, fake_codex, sandbox, tmp_path, capsys, baseline, message
):
    path = write(tmp_path / "b.json", json.dumps(baseline))
    assert cps(str(repo), *CODEX, "--compare", str(path)) == 2
    assert message in capsys.readouterr().err
    assert fake_codex.calls() == []  # absence-ok: refused before codex is even checked


# --------------------------------------------------------------------------- dry run and flags


def test_dry_run_prints_every_command_and_touches_nothing(
    repo, fake_codex, sandbox, tmp_path, capsys
):
    defects_file = defects(tmp_path)
    before = sorted(p for p in sandbox.rglob("*") if "codex-log" not in p.name)
    assert cps(str(repo), *CODEX, "--dry-run", "--defects", str(defects_file)) == 0
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if line.startswith(fake_codex.exe + " exec")]
    assert len(lines) == 3 * 4 + 3 * 3 + 1 * 3  # greet-fires has a defect: 4 conditions
    run = runs_dir(sandbox) / "greet-fires" / "seeded-defect" / "r3"
    argv = [fake_codex.exe, "exec", "--json", "--color", "never", "--cd", str(run / "workspace"),
            "--model", MODEL, "--sandbox", "read-only", "-c", 'model_reasoning_effort="medium"',
            "-c", 'approval_policy="never"', "--output-last-message",
            str(run / "last-message.md"), "-"]  # fmt: skip
    assert f"{shlex.join(argv)} < {run / 'prompt.md'}" in out
    assert (
        "[dry-run] 24 agent run(s) and up to 45 judge call(s) on gpt-test-1" in out
    )  # (12 + 3) x 3 votes
    assert "provider key CODEX_API_KEY from $CODEX_API_KEY (set)" in out
    assert "GITHUB_TOKEN" not in out
    assert "[dry-run] codex 0.200.0" in out
    assert [c["argv"] for c in fake_codex.calls()] == [["--version"]]
    after = sorted(p for p in sandbox.rglob("*") if "codex-log" not in p.name)
    assert after == before


def test_dry_run_without_codex_still_prints_and_exits_0(
    repo, fake_codex, sandbox, monkeypatch, capsys
):
    monkeypatch.setenv("PATH", str(sandbox / "nothing"))
    assert cps(str(repo), *CODEX, "--dry-run", "--case", "greet-fires") == 0
    out = capsys.readouterr().out
    assert "codex exec --json" in out
    assert "would stop with exit 3: codex not found" in out


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("--runtime", "codex"), "--runtime codex needs --model"),
        ((*CODEX, "--max-cost-usd", "5"), "--max-cost-usd has no codex exec equivalent"),
        ((*CODEX, "--keep-temp"), "--keep-temp applies to claude only"),
        (("--condition", "real"), "--condition only apply to --runtime codex"),
        ((*CODEX, "--condition", "none"), "the conditions must include real"),
    ],
)
def test_bad_flags_exit_2(repo, fake_codex, sandbox, capsys, argv, message):
    assert cps(str(repo), *argv) == 2
    assert message in capsys.readouterr().err


def test_a_baseline_grader_is_refused_before_any_run(repo, fake_codex, sandbox, capsys):
    write(repo / ".agents/evals/greet-fires/graders/ref.md",
          "---\ntype: baseline\nbaseline_file: ref.jsonl\n---\n\nAs good.\n")  # fmt: skip
    assert cps(str(repo), *CODEX) == 2
    assert "baseline graders need a Claude transcript" in capsys.readouterr().err
    assert fake_codex.calls() == []  # absence-ok: refused at plan time, see the dry-run test


def test_the_claude_runner_refuses_a_codex_baseline(repo, sandbox, tmp_path, capsys):
    path = write(tmp_path / "b.json", json.dumps({"runtime": "codex", "cases": []}))
    assert cps(str(repo), "--compare", str(path)) == 2
    assert "baseline is from runtime codex, this run is claude" in capsys.readouterr().err
