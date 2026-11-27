"""Report maths: k/n, verdicts, flip detection, expectations, compare, table."""

from __future__ import annotations

import pytest
from evalkit import run_doc

from cps_harness.eval.cases import Expect
from cps_harness.eval.report import (
    ArmStats,
    arm_stats,
    case_result,
    check_expect,
    compare,
    flip,
    flip_counts,
    markdown,
    table,
)


def runs(*scores):
    return [{"score": s, "error": None} for s in scores]


def test_k_over_n_counts_runs_at_or_above_the_threshold():
    assert arm_stats(runs(1.0, 0.5, 1.0)) == ArmStats(k=2, n=3, errors=0, verdict="pass")
    assert arm_stats(runs(1.0, 0.5, 0.5)) == ArmStats(k=1, n=3, errors=0, verdict="fail")
    assert arm_stats(runs(0.5, 0.5, 0.75), threshold=0.5) == ArmStats(3, 3, 0, "pass")


def test_majority_is_strict():
    assert arm_stats(runs(1.0, 0.0)).verdict == "fail"  # 1 of 2 is not a majority
    assert arm_stats(runs(1.0, 1.0, 0.0, 0.0)).verdict == "fail"
    assert arm_stats(runs(1.0, 1.0, 1.0, 0.0)).verdict == "pass"


def test_errored_runs_are_not_graded():
    stats = arm_stats([{"score": 0.0, "error": "API error 529"}, *runs(1.0, 1.0)])
    assert stats == ArmStats(k=2, n=2, errors=1, verdict="pass")
    assert stats.kn() == "2/2 (1 err)"


def test_an_arm_with_no_graded_runs_has_no_verdict():
    assert arm_stats([{"score": 0.0, "error": "timed out"}]) == ArmStats(0, 0, 1, "none")
    assert arm_stats([]).verdict == "none"


@pytest.mark.parametrize(
    ("with_", "without", "expected"),
    [
        ("pass", "fail", "gain"),
        ("fail", "pass", "loss"),
        ("pass", "pass", "same-pass"),
        ("fail", "fail", "same-fail"),
        ("pass", None, "single-arm"),
        ("none", "pass", "no-data"),
        ("pass", "none", "no-data"),
    ],
)
def test_flip_detection(with_, without, expected):
    w = ArmStats(1, 1, 0, with_)
    wo = None if without is None else ArmStats(1, 1, 0, without)
    assert flip(w, wo) == expected


def test_expectations():
    passing, failing = ArmStats(3, 3, 0, "pass"), ArmStats(0, 3, 0, "fail")
    assert check_expect(Expect("pass", "fail"), passing, failing) == []
    assert check_expect(Expect("pass", "any"), passing, None) == []
    assert check_expect(Expect("pass", "pass"), passing, failing) == [
        "expected without pass, got fail (0/3)"
    ]
    assert check_expect(Expect("pass", "fail"), passing, None) == [
        "expected without fail, but no without-arm ran"
    ]
    assert check_expect(Expect("pass", "any"), ArmStats(0, 0, 2, "none"), None) == [
        "expected with pass, but the with-arm has no graded runs"
    ]


def test_case_result_from_a_result_document():
    doc = run_doc({"greet-fires": ([1.0, 1.0, 0.5], [0.0, 0.5, 1.0])})
    r = case_result("greet-fires", "g", Expect("pass", "fail"), doc["cases"][0])
    assert (r.with_.kn(), r.without.kn(), r.flip, r.met) == ("2/3", "1/3", "gain", True)
    assert r.delta == pytest.approx(2.5 / 3 - 1.5 / 3)


def test_a_case_missing_from_the_result_is_unmet():
    r = case_result("ghost", "g", Expect(), None)
    assert (r.flip, r.met, r.reasons) == ("no-data", False, ["case missing from claude's result"])


def test_compare_flags_regressions_and_fixes():
    doc = run_doc({"a": ([0.0], [0.0]), "b": ([1.0], [0.0]), "c": ([1.0], [1.0])})
    now = [case_result(c["name"], "g", Expect(), c) for c in doc["cases"]]
    before = {
        "cases": [
            {"name": "a", "with": {"verdict": "pass"}},
            {"name": "b", "with": {"verdict": "fail"}},
            {"name": "c", "with": {"verdict": "pass"}},
        ]
    }
    assert compare(now, before) == [
        {"case": "a", "change": "regressed", "was": "pass", "now": "fail"},
        {"case": "b", "change": "fixed", "was": "fail", "now": "pass"},
    ]


def test_table_and_markdown_show_every_case():
    doc = run_doc({"greet-fires": ([1.0], [0.0]), "greet-stays-quiet": ([0.0], [1.0])})
    results = [case_result(c["name"], "g", Expect("pass", "any"), c) for c in doc["cases"]]
    text = table(results)
    lines = text.splitlines()
    assert lines[0].split() == ["CASE", "WITH", "W/OUT", "DELTA", "FLIP", "EXPECT", "OK"]
    assert lines[1].split() == ["greet-fires", "1/1", "0/1", "+1.00", "gain", "pass/any", "yes"]
    assert lines[2].split() == [
        "greet-stays-quiet",
        "0/1",
        "1/1",
        "-1.00",
        "loss",
        "pass/any",
        "NO",
    ]
    assert lines[-1] == "2 case(s): 1 met, 1 unmet; flips: gain 1, loss 1"
    md = markdown(results, {"created": "now", "claude_version": "2.1.332", "threshold": 1.0})
    assert "| `greet-stays-quiet` | 0/1 | 1/1 | -1.00 | loss | pass/any | **no** |" in md
    assert "- `greet-stays-quiet`: expected with pass, got fail (0/1)" in md
    assert flip_counts(results)["gain"] == 1
