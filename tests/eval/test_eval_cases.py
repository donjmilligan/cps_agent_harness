"""Case format: parsing, defaults and every validation error (docs/evals.md)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from evalkit import JUDGE, make_case, write

from cps_harness.eval.cases import CaseError, Expect, load_cases, parse_case
from cps_harness.eval.conditions import Defect

REPO = Path(__file__).resolve().parents[2]


def test_parses_a_full_case(repo):
    case = parse_case(repo / ".agents" / "evals" / "greet-fixture")
    assert case.name == "greet-fixture"
    assert case.prompt == "\nHello there!\n"
    assert case.prompt_meta == {"allowed_tools": ["Read", "Skill"]}
    assert [(g.name, g.type) for g in case.graders] == [
        ("says-hello", "llm"),
        ("skill-fired", "tool_used"),
    ]
    assert case.fixtures == repo / ".agents" / "evals" / "greet-fixture" / "fixtures"
    assert (case.runs, case.tier, case.ablation) == (1, "fast", "with-without")


def test_defaults_without_case_toml(tmp_path):
    case = parse_case(make_case(tmp_path, "plain"))
    assert (case.runs, case.tier, case.ablation, case.source) == (
        3,
        "balanced",
        "with-without",
        None,
    )
    assert case.expect == Expect(with_="pass", without="any")
    assert case.fixtures is None
    assert case.defect is None


DEFECT = (
    '[defect]\nfile = "skills/greet/SKILL.md"\nfind = "Say hello back."\nreplace = "Say nothing."\n'
)


def test_parses_a_case_defect(tmp_path):
    case = parse_case(make_case(tmp_path, "seeded", toml='ablation = "none"\n' + DEFECT))
    assert case.defect == Defect("skills/greet/SKILL.md", "Say hello back.", "Say nothing.")
    assert case.ablation == "none"  # a defect is allowed beside ablation none


def test_load_cases_sorts_and_reads_expectations(repo):
    cases = load_cases(repo / ".agents" / "evals")
    assert [c.name for c in cases] == ["greet-fires", "greet-fixture", "greet-stays-quiet"]
    assert cases[0].expect == Expect(with_="pass", without="fail")


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda d: make_case(d, "Bad_Name"), "kebab-case"),
        (
            lambda d: write(d / "no-prompt" / "graders" / "x.md", JUDGE).parents[1],
            "prompt.md is missing",
        ),
        (
            lambda d: make_case(d, "runs-in-front", meta="runs: 2\n"),
            "runs and model go in case.toml",
        ),
        (lambda d: make_case(d, "odd-field", meta="colour: red\n"), "unknown field(s) colour"),
        (lambda d: make_case(d, "empty-prompt", prompt="\n"), "prompt (body) is empty"),
        (lambda d: make_case(d, "no-graders", graders={}), "at least one graders"),
        (
            lambda d: make_case(d, "bad-type", graders={"g": "---\ntype: vibes\n---\n"}),
            "type must be",
        ),
        (
            lambda d: make_case(d, "no-pattern", graders={"g": "---\ntype: regex\n---\n"}),
            "needs pattern",
        ),
        (
            lambda d: make_case(d, "empty-llm", graders={"g": "---\ntype: llm\n---\n\n"}),
            "needs criteria",
        ),
        (
            lambda d: make_case(d, "bad-arm", graders={"g": JUDGE.replace("llm", "llm\narm: one")}),
            "arm must be",
        ),
        (
            lambda d: make_case(d, "vendor-model", toml='model = "claude-sonnet-5"\n'),
            "must be a tier",
        ),
        (
            lambda d: make_case(d, "inherit-model", toml='model = "inherit"\n'),
            "inherit is not allowed",
        ),
        (lambda d: make_case(d, "zero-runs", toml="runs = 0\n"), "runs must be an integer"),
        (lambda d: make_case(d, "bool-runs", toml="runs = true\n"), "runs must be an integer"),
        (lambda d: make_case(d, "bad-ablation", toml='ablation = "half"\n'), "ablation must be"),
        (lambda d: make_case(d, "bad-key", toml='colour = "red"\n'), "unknown key(s) colour"),
        (lambda d: make_case(d, "bad-expect", toml='[expect]\nwith = "maybe"\n'), "expect.with"),
        (
            lambda d: make_case(d, "bad-expect-key", toml="[expect]\nfires = true\n"),
            "unknown [expect]",
        ),
        (
            lambda d: make_case(
                d, "one-arm", toml='ablation = "none"\n[expect]\nwithout = "fail"\n'
            ),
            "no without-arm",
        ),
        (lambda d: make_case(d, "bad-toml", toml="runs = \n"), "case.toml"),
        (lambda d: make_case(d, "defect-not-table", toml='defect = "x"\n'), "must be a table"),
        (
            lambda d: make_case(d, "defect-odd-key", toml=DEFECT + 'why = "x"\n'),
            "unknown [defect] key(s) why",
        ),
        (
            lambda d: make_case(
                d, "defect-no-find", toml=DEFECT.replace('find = "Say hello back."\n', "")
            ),
            "[defect] needs find",
        ),
        (
            lambda d: make_case(d, "defect-int", toml=DEFECT.replace('"Say nothing."', "3")),
            "must be strings",
        ),
        (
            lambda d: make_case(d, "defect-abs", toml=DEFECT.replace('"skills/', '"/skills/')),
            "relative to .agents/",
        ),
        (
            lambda d: make_case(
                d, "defect-prefixed", toml=DEFECT.replace('"skills/', '".agents/skills/')
            ),
            "relative to .agents/",
        ),
        (
            lambda d: make_case(d, "defect-climbs", toml=DEFECT.replace('"skills/', '"../skills/')),
            "relative to .agents/",
        ),
        (
            lambda d: make_case(d, "defect-in-evals", toml=DEFECT.replace('"skills/', '"evals/')),
            "must not be under evals/",
        ),
        (
            lambda d: make_case(
                d, "defect-empty-find", toml=DEFECT.replace('"Say hello back."', '""')
            ),
            "find is empty",
        ),
        (
            lambda d: make_case(
                d, "defect-no-change", toml=DEFECT.replace('"Say nothing."', '"Say hello back."')
            ),
            "replace must change the file",
        ),
    ],
)
def test_rejects_a_broken_case(tmp_path, build, message):
    path = build(tmp_path)
    with pytest.raises(CaseError, match=re.escape(message)):
        parse_case(path, tmp_path)


def test_cps_include_expands_a_repo_file(tmp_path):
    write(tmp_path / "data" / "thread.jsonl", '{"text": "hi"}\n\n')
    case = make_case(
        tmp_path / "evals", "inc", prompt="Here:\n{{cps-include: data/thread.jsonl}}\nEnd\n"
    )
    parsed = parse_case(case, repo=tmp_path)
    assert parsed.prompt == '\nHere:\n{"text": "hi"}\nEnd\n'
    assert parsed.includes == ("data/thread.jsonl",)


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("data/missing.jsonl", "does not exist"),
        ("../outside.txt", "outside the repo"),
    ],
)
def test_cps_include_must_name_an_existing_file_in_the_repo(tmp_path, target, message):
    repo = tmp_path / "repo"
    write(tmp_path / "outside.txt", "secret\n")
    case = make_case(repo / "evals", "inc", prompt=f"{{{{cps-include: {target}}}}}\n")
    with pytest.raises(CaseError, match=message):
        parse_case(case, repo=repo)


def test_fixtures_need_read(tmp_path):
    case = make_case(tmp_path, "fx", meta="allowed_tools: [Skill]\n")
    write(case / "fixtures" / "a.txt", "x")
    with pytest.raises(CaseError, match="needs Read in allowed_tools"):
        parse_case(case)


def test_a_folder_without_prompt_is_an_error_not_skipped(repo):
    write(repo / ".agents" / "evals" / "typo" / "promt.md", "Hi\n")
    with pytest.raises(CaseError, match="typo: prompt.md is missing"):
        load_cases(repo / ".agents" / "evals")


def test_an_empty_eval_folder_is_an_error(tmp_path):
    (tmp_path / "evals").mkdir()
    with pytest.raises(CaseError, match="no cases"):
        load_cases(tmp_path / "evals")


# ------------------------------------------------------------------ the seeded suite


def test_every_seeded_case_parses():
    cases = {c.name: c for c in load_cases(REPO / ".agents" / "evals")}
    assert {"qa-check-fires", "qa-check-stays-quiet"} <= set(cases)
    assert len(cases) == 11


def test_every_reply_case_is_ported_and_includes_its_source_thread():
    """evals/replies stays the source data: each ported prompt includes its
    thread rather than copying it, so the two cannot drift."""
    sources = sorted(p.name for p in (REPO / "evals" / "replies" / "cases").iterdir() if p.is_dir())
    assert len(sources) == 9
    for name in sources:
        case = parse_case(REPO / ".agents" / "evals" / f"reply-{name}", repo=REPO)
        assert case.source == f"evals/replies/cases/{name}"
        assert case.includes == (f"evals/replies/cases/{name}/thread.jsonl",)
        thread = (REPO / case.source / "thread.jsonl").read_text(encoding="utf-8").rstrip("\n")
        assert f"```jsonl\n{thread}\n```" in case.prompt
        assert "cps-include" not in case.prompt
        raw = (REPO / ".agents" / "evals" / f"reply-{name}" / "prompt.md").read_text()
        assert '"source": "slack"' not in raw and '"source": "clickup"' not in raw
        types = {g.name: g.type for g in case.graders}
        assert types["skill-fired"] == "tool_used" and types["answer-key"] == "llm"


def test_qa_check_pair_fires_and_stays_quiet():
    import yaml

    def grader(case: str, name: str) -> dict:
        text = (REPO / ".agents" / "evals" / case / "graders" / f"{name}.md").read_text()
        return yaml.safe_load(text.split("---")[1])

    fired = grader("qa-check-fires", "skill-fired")
    quiet = grader("qa-check-stays-quiet", "not-fired")
    assert fired["tool"] == quiet["tool"] == "Skill"
    assert re.search(fired["input_match"], '"skill": "cps-eval:qa-check"')
    assert re.search(quiet["input_match"], '"skill": "qa-check"')
    assert not re.search(quiet["input_match"], '"skill": "cps-eval:reply"')
    assert fired["arm"] == "with-only"
    assert (quiet["min"], quiet["max"], quiet["arm"]) == (0, 0, "both")
    assert parse_case(REPO / ".agents" / "evals" / "qa-check-stays-quiet").expect == Expect(
        with_="pass", without="pass"
    )
