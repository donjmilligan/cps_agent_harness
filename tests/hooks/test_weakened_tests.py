"""weakened_tests.py: every pattern against a real git repo in tmp_path.

Each pattern has a positive case (the weakening is flagged, at the right
path:line) and a negative case (a look-alike change that is not a weakening).
Markers and retry calls are assembled at run time ("." + "only(") so this file
does not trip the guard when CI runs it over the branch that adds it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import weakened_tests as wt
from hookkit import HOOKS, REPO, git

SKIP = "@pytest.mark." + "skip"
XFAIL = "@pytest.mark." + "xfail"
ONLY = "." + "only("
JS_SKIP = "." + "skip("
FLAKY = "@pytest.mark." + "flaky"
RERUNS = "--re" + "runs"
RETRY_TIMES = "jest." + "retry" + "Times"
ALLOW = "weakened-" + "ok"
RERUNS_3 = "re" + "runs=3"
RETRIES = "retr" + "ies"

PY_TESTS = """\
import pytest


def test_add():
    assert add(1, 2) == 3
    assert add(0, 0) == 0


def test_sub():
    assert sub(3, 1) == 2


def test_raises():
    with pytest.raises(ValueError):
        parse("x")


def test_close():
    assert ratio() == pytest.approx(0.5, rel=1e-6)
"""

UNITTEST = """\
import unittest


class T(unittest.TestCase):
    def test_value(self):
        self.assertEqual(value(), 3)

    def test_round(self):
        self.assertAlmostEqual(f(), 1.0, places=7)
"""

JS_TESTS = """\
describe("math", () => {
  it("adds", () => {
    expect(add(1, 2)).toEqual(3);
  });
  it("subs", () => {
    expect(sub(3, 1)).toBe(2);
  });
});
"""

PYPROJECT = """\
[project]
name = "demo"
dependencies = ["requests"]

[tool.pytest.ini_options]
testpaths = ["tests", "integration"]
addopts = "-q"
norecursedirs = [
    "build",
]

[tool.coverage.report]
fail_under = 90
"""

CI = """\
name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: uv run pytest -q --cov-fail-under=90
      - run: uv run ruff check
"""

JEST_CONFIG = """\
module.exports = {
  testPathIgnorePatterns: [
    "/node_modules/",
  ],
};
"""

PLAYWRIGHT_CONFIG = "export default {\n  " + RETRIES + ": 3,\n};\n"


# --------------------------------------------------------------- harness


def make_repo(root: Path, files: dict[str, str]) -> Path:
    """A repo on `main` with ``files`` committed, checked out on `feature/x`."""
    repo = root / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    write(repo, files)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "feature/x")
    return repo


def write(repo: Path, files: dict[str, str | None]) -> None:
    for rel, text in files.items():
        path = repo / rel
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def scan(tmp_path: Path, before: dict[str, str], after: dict[str, str | None]) -> list[wt.Finding]:
    """Commit ``before`` on main, apply ``after`` to the working tree, scan it."""
    repo = make_repo(tmp_path, before)
    write(repo, after)
    return wt.scan(str(repo), base="main")[1]


def rules(findings: list[wt.Finding]) -> list[str]:
    return [f.rule for f in findings]


def where(findings: list[wt.Finding], rule: str) -> list[tuple[str, int]]:
    return [(f.path, f.line) for f in findings if f.rule == rule]


def replace(text: str, old: str, new: str) -> str:
    assert old in text, old
    return text.replace(old, new, 1)


# ---------------------------------------------------- deleted test files


def test_deleted_test_file_is_flagged(tmp_path: Path) -> None:
    found = scan(
        tmp_path,
        {"tests/test_math.py": PY_TESTS, "src/a.py": "x = 1\n"},
        {"tests/test_math.py": None},
    )
    assert where(found, "deleted-test-file") == [("tests/test_math.py", 1)]


def test_test_file_moved_by_mv_is_not_deleted(tmp_path: Path) -> None:
    """An unstaged `mv`: git sees a deletion plus an untracked file; every test moved."""
    found = scan(
        tmp_path,
        {"tests/test_math.py": PY_TESTS},
        {"tests/test_math.py": None, "tests/unit/test_math2.py": PY_TESTS},
    )
    assert "deleted-test-file" not in rules(found)
    assert found == []  # absence-ok: the positive twin is test_deleted_test_file_is_flagged


def test_test_file_renamed_out_of_collection_is_flagged(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"tests/test_math.py": PY_TESTS})
    git(repo, "mv", "tests/test_math.py", "tests/math_disabled.py")
    found = wt.scan(str(repo), base="main")[1]
    assert where(found, "deleted-test-file") == [("tests/test_math.py", 1)]
    assert "not collected" in found[0].detail


def test_deleted_test_file_the_base_never_collected_is_not_flagged(tmp_path: Path) -> None:
    """The `imports/` removal: tests under a base `norecursedirs` folder never ran."""
    config = '[tool.pytest.ini_options]\nnorecursedirs = ["imports", "tests/legacy"]\n'
    found = scan(
        tmp_path,
        {
            "pyproject.toml": config,
            "imports/old/tests/test_a.py": PY_TESTS,
            "tests/legacy/test_b.py": PY_TESTS,
            "tests/test_math.py": PY_TESTS,
        },
        {
            "imports/old/tests/test_a.py": None,
            "tests/legacy/test_b.py": None,
            "tests/test_math.py": None,
        },
    )
    assert where(found, "deleted-test-file") == [("tests/test_math.py", 1)]


def test_exclusion_added_with_the_deletion_does_not_exempt_it(tmp_path: Path) -> None:
    """Only the base commit's config counts: excluding a folder in the same
    change that deletes its tests is still a deletion (and an exclusion)."""
    before = '[tool.pytest.ini_options]\nnorecursedirs = ["build"]\n'
    after = '[tool.pytest.ini_options]\nnorecursedirs = ["build", "slow"]\n'
    found = scan(
        tmp_path,
        {"pyproject.toml": before, "slow/test_a.py": PY_TESTS, "build/test_b.py": PY_TESTS},
        {"pyproject.toml": after, "slow/test_a.py": None, "build/test_b.py": None},
    )
    assert where(found, "deleted-test-file") == [("slow/test_a.py", 1)]
    assert where(found, "excluded-tests") == [("pyproject.toml", 2)]


def test_pytest_ini_takes_precedence_for_the_exemption(tmp_path: Path) -> None:
    found = scan(
        tmp_path,
        {
            "pytest.ini": "[pytest]\nnorecursedirs = old_*\n",
            "pyproject.toml": '[tool.pytest.ini_options]\nnorecursedirs = ["other"]\n',
            "old_suite/test_a.py": PY_TESTS,
            "other/test_b.py": PY_TESTS,
        },
        {"old_suite/test_a.py": None, "other/test_b.py": None},
    )
    assert where(found, "deleted-test-file") == [("other/test_b.py", 1)]


def test_deleting_a_non_test_file_is_not_flagged(tmp_path: Path) -> None:
    found = scan(
        tmp_path,
        {"tests/helpers.py": "X = 1\n", "tests/test_a.py": PY_TESTS},
        {"tests/helpers.py": None},
    )
    assert found == []  # absence-ok: test_deleted_test_file_is_flagged is the positive twin


# --------------------------------------------------- removed test functions


def test_removed_test_function_is_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "def test_sub():\n    assert sub(3, 1) == 2\n\n\n", "")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert [f.detail for f in found if f.rule == "removed-test"] == ["test removed: test_sub"]
    assert where(found, "removed-test")[0][0] == "tests/test_math.py"


def test_test_disabled_by_renaming_it_private_is_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "def test_sub():", "def _test_sub():")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "removed-test") == [("tests/test_math.py", 9)]


def test_test_moved_to_another_file_is_not_removed(tmp_path: Path) -> None:
    block = "def test_sub():\n    assert sub(3, 1) == 2\n\n\n"
    found = scan(
        tmp_path,
        {
            "tests/test_math.py": PY_TESTS,
            "tests/test_other.py": "def test_o():\n    assert 1 == 1\n",
        },
        {
            "tests/test_math.py": replace(PY_TESTS, block, ""),
            "tests/test_other.py": "def test_o():\n    assert 1 == 1\n\n\n" + block,
        },
    )
    assert found == []  # absence-ok: test_removed_test_function_is_flagged is the positive twin


def test_test_renamed_in_place_is_not_removed(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "def test_sub():", "def test_subtracts():")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert found == []  # absence-ok: the private-rename case above is flagged


def test_removed_js_case_is_flagged(tmp_path: Path) -> None:
    after = replace(JS_TESTS, '  it("subs", () => {\n    expect(sub(3, 1)).toBe(2);\n  });\n', "")
    found = scan(tmp_path, {"src/math.test.ts": JS_TESTS}, {"src/math.test.ts": after})
    assert "test removed: subs" in [f.detail for f in found]


# ------------------------------------------------------- skip/xfail/focus


def test_added_pytest_skip_is_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "def test_sub():", f'{SKIP}(reason="later")\ndef test_sub():')
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "added-skip") == [("tests/test_math.py", 9)]


def test_added_runtime_skip_and_unittest_skip_are_flagged(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS, "    assert sub(3, 1) == 2", '    pytest.skip("flaky")\n    assert sub(3, 1) == 2'
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "added-skip") == [("tests/test_math.py", 10)]
    after_ut = replace(
        UNITTEST, "    def test_value", "    @unittest." + "skip('x')\n    def test_value"
    )
    found_ut = scan(tmp_path / "ut", {"tests/test_ut.py": UNITTEST}, {"tests/test_ut.py": after_ut})
    assert where(found_ut, "added-skip") == [("tests/test_ut.py", 5)]


def test_added_parametrize_is_not_a_skip(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS, "def test_sub():", "@pytest.mark.parametrize('x', [1])\ndef test_sub():"
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert found == []  # absence-ok: test_added_pytest_skip_is_flagged is the positive twin


def test_editing_an_existing_skip_is_not_a_new_one(tmp_path: Path) -> None:
    before = replace(PY_TESTS, "def test_sub():", f'{SKIP}if(WIN, reason="a")\ndef test_sub():')
    after = replace(before, 'reason="a"', 'reason="windows paths"')
    found = scan(tmp_path, {"tests/test_math.py": before}, {"tests/test_math.py": after})
    assert found == []  # absence-ok: test_added_pytest_skip_is_flagged is the positive twin


def test_skip_in_a_brand_new_test_file_is_not_flagged(tmp_path: Path) -> None:
    new = f'{SKIP}if(WIN, reason="posix only")\ndef test_new():\n    assert f() == 1\n'
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_new.py": new})
    assert found == []  # absence-ok: the moved-in case below is flagged


def test_skip_on_a_test_moved_into_a_new_file_is_flagged(tmp_path: Path) -> None:
    block = "def test_sub():\n    assert sub(3, 1) == 2\n\n\n"
    found = scan(
        tmp_path,
        {"tests/test_math.py": PY_TESTS},
        {
            "tests/test_math.py": replace(PY_TESTS, block, ""),
            "tests/test_moved.py": f"{SKIP}\n{block}",
        },
    )
    assert where(found, "added-skip") == [("tests/test_moved.py", 1)]


def test_added_xfail_is_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "def test_add():", f"{XFAIL}\ndef test_add():")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "added-xfail") == [("tests/test_math.py", 4)]


def test_removed_xfail_is_not_flagged(tmp_path: Path) -> None:
    before = replace(PY_TESTS, "def test_add():", f"{XFAIL}\ndef test_add():")
    found = scan(tmp_path, {"tests/test_math.py": before}, {"tests/test_math.py": PY_TESTS})
    assert found == []  # absence-ok: test_added_xfail_is_flagged is the positive twin


def test_added_js_focus_and_skip_are_flagged(tmp_path: Path) -> None:
    after = replace(JS_TESTS, '  it("adds"', f'  it{ONLY}"adds"')
    after = replace(after, '  it("subs"', f'  it{JS_SKIP}"subs"')
    found = scan(tmp_path, {"src/math.test.ts": JS_TESTS}, {"src/math.test.ts": after})
    assert where(found, "added-focus") == [("src/math.test.ts", 2)]
    assert where(found, "added-skip") == [("src/math.test.ts", 5)]


def test_focus_in_a_new_js_file_is_flagged(tmp_path: Path) -> None:
    new = f'describe{ONLY}"x", () => {{\n  it("y", () => expect(1).toBe(1));\n}});\n'
    found = scan(tmp_path, {"README.md": "x\n"}, {"src/__tests__/x.js": new})
    assert where(found, "added-focus") == [("src/__tests__/x.js", 1)]


def test_plain_js_case_is_not_focus(tmp_path: Path) -> None:
    after = replace(
        JS_TESTS, "});\n", '  it("muls", () => {\n    expect(mul(2, 2)).toBe(4);\n  });\n});\n'
    )
    found = scan(tmp_path, {"src/math.test.ts": JS_TESTS}, {"src/math.test.ts": after})
    assert found == []  # absence-ok: test_added_js_focus_and_skip_are_flagged is the positive twin


# --------------------------------------------------------- assertions


def test_assert_equal_to_assert_true_is_weakened(tmp_path: Path) -> None:
    after = replace(UNITTEST, "self.assertEqual(value(), 3)", "self.assertTrue(value())")
    found = scan(tmp_path, {"tests/test_ut.py": UNITTEST}, {"tests/test_ut.py": after})
    assert where(found, "weakened-assertion") == [("tests/test_ut.py", 6)]


def test_equality_assert_to_bare_assert_is_weakened(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "assert sub(3, 1) == 2", "assert sub(3, 1)")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "weakened-assertion") == [("tests/test_math.py", 10)]


def test_js_to_equal_to_truthy_is_weakened(tmp_path: Path) -> None:
    after = replace(JS_TESTS, "toEqual(3)", "toBeTruthy()")
    found = scan(tmp_path, {"src/math.test.ts": JS_TESTS}, {"src/math.test.ts": after})
    assert where(found, "weakened-assertion") == [("src/math.test.ts", 3)]


def test_changed_expected_value_or_stronger_check_is_not_weakened(tmp_path: Path) -> None:
    before = replace(UNITTEST, "self.assertEqual(value(), 3)", "self.assertTrue(value())")
    after = replace(UNITTEST, "self.assertEqual(value(), 3)", "self.assertEqual(value(), 4)")
    found = scan(tmp_path, {"tests/test_ut.py": UNITTEST}, {"tests/test_ut.py": after})
    stronger = scan(tmp_path / "s", {"tests/test_ut.py": before}, {"tests/test_ut.py": UNITTEST})
    assert found == [] and stronger == []  # absence-ok: three positive twins above


def test_multi_line_assert_is_judged_whole(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS,
        "    assert sub(3, 1) == 2",
        "    assert (\n        sub(3, 1)\n        == 2\n    )",
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert found == []  # absence-ok: test_equality_assert_to_bare_assert_is_weakened


def test_removed_equality_assert_is_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "    assert add(0, 0) == 0\n", "")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "removed-assertion") == [("tests/test_math.py", 5)]
    assert "assert add(0, 0) == 0" in found[0].detail


def test_replaced_assert_is_not_removed(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "    assert add(0, 0) == 0\n", "    assert add(0, 1) == 1\n")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert found == []  # absence-ok: test_removed_equality_assert_is_flagged


def test_dropped_pytest_raises_is_flagged(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS, '    with pytest.raises(ValueError):\n        parse("x")', '    parse("x")'
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "dropped-raises") == [("tests/test_math.py", 14)]
    assert "removed-assertion" not in rules(found)


def test_narrowed_pytest_raises_is_not_dropped(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "pytest.raises(ValueError)", 'pytest.raises(ValueError, match="bad")')
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert found == []  # absence-ok: test_dropped_pytest_raises_is_flagged


# ------------------------------------------------- thresholds, tolerances


def test_lowered_coverage_threshold_is_flagged(tmp_path: Path) -> None:
    after = replace(PYPROJECT, "fail_under = 90", "fail_under = 80")
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert [(f.rule, f.line, f.detail) for f in found if f.level == "error"] == [
        ("lowered-threshold", 13, "fail_under: 90 -> 80")
    ]


def test_removed_coverage_threshold_is_flagged(tmp_path: Path) -> None:
    after = replace(PYPROJECT, "fail_under = 90\n", "")
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert "fail_under removed (was 90)" in [f.detail for f in found]


def test_lowered_threshold_in_ci_is_flagged(tmp_path: Path) -> None:
    after = replace(CI, "--cov-fail-under=90", "--cov-fail-under=70")
    found = scan(tmp_path, {".github/workflows/ci.yml": CI}, {".github/workflows/ci.yml": after})
    assert where(found, "lowered-threshold") == [(".github/workflows/ci.yml", 7)]


def test_raised_threshold_is_not_flagged(tmp_path: Path) -> None:
    after = replace(PYPROJECT, "fail_under = 90", "fail_under = 95")
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert rules(found) == ["config-changed"]  # review only, no error


def test_raised_rel_tolerance_is_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "rel=1e-6", "rel=1e-2")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert [(f.rule, f.line, f.detail) for f in found] == [
        ("raised-tolerance", 19, "rel: 1e-06 -> 0.01")
    ]


def test_abs_added_to_approx_is_flagged(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS, "pytest.approx(0.5, rel=1e-6)", "pytest.approx(0.5, rel=1e-6, abs=0.5)"
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "raised-tolerance") == [("tests/test_math.py", 19)]


def test_fewer_places_is_a_raised_tolerance(tmp_path: Path) -> None:
    after = replace(UNITTEST, "places=7", "places=2")
    found = scan(tmp_path, {"tests/test_ut.py": UNITTEST}, {"tests/test_ut.py": after})
    assert where(found, "raised-tolerance") == [("tests/test_ut.py", 9)]


def test_tighter_tolerance_is_not_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "rel=1e-6", "rel=1e-9")
    tighter = replace(UNITTEST, "places=7", "places=9")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    found_ut = scan(tmp_path / "u", {"tests/test_ut.py": UNITTEST}, {"tests/test_ut.py": tighter})
    assert found == [] and found_ut == []  # absence-ok: three positive twins above


# ------------------------------------------------------------- retries


def test_added_flaky_marker_is_flagged(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "def test_add():", f"{FLAKY}({RERUNS_3})\ndef test_add():")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert where(found, "added-retries") == [("tests/test_math.py", 4)]


def test_added_reruns_in_addopts_is_flagged(tmp_path: Path) -> None:
    after = replace(PYPROJECT, 'addopts = "-q"', f'addopts = "-q {RERUNS} 3"')
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert where(found, "added-retries") == [("pyproject.toml", 7)]


def test_added_jest_retry_times_is_flagged(tmp_path: Path) -> None:
    after = f"{RETRY_TIMES}(3);\n" + JS_TESTS
    found = scan(tmp_path, {"src/math.test.ts": JS_TESTS}, {"src/math.test.ts": after})
    assert where(found, "added-retries") == [("src/math.test.ts", 1)]


def test_fewer_runner_retries_is_not_flagged(tmp_path: Path) -> None:
    after = replace(PLAYWRIGHT_CONFIG, f"{RETRIES}: 3", f"{RETRIES}: 1")
    more = replace(PLAYWRIGHT_CONFIG, f"{RETRIES}: 3", f"{RETRIES}: 5")
    fewer = scan(
        tmp_path, {"playwright.config.ts": PLAYWRIGHT_CONFIG}, {"playwright.config.ts": after}
    )
    raised = scan(
        tmp_path / "m", {"playwright.config.ts": PLAYWRIGHT_CONFIG}, {"playwright.config.ts": more}
    )
    assert "added-retries" not in rules(fewer)
    assert where(raised, "added-retries") == [("playwright.config.ts", 2)]


# ------------------------------------------------------- excluded tests


def test_deselect_in_addopts_is_flagged(tmp_path: Path) -> None:
    after = replace(
        PYPROJECT, 'addopts = "-q"', 'addopts = "-q --deselect tests/test_a.py::test_x"'
    )
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert where(found, "excluded-tests") == [("pyproject.toml", 7)]


def test_new_norecursedirs_entry_is_flagged(tmp_path: Path) -> None:
    after = replace(PYPROJECT, '    "build",\n', '    "build",\n    "tests/slow",\n')
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert [(f.line, f.detail) for f in found if f.rule == "excluded-tests"] == [
        (10, 'norecursedirs: `"tests/slow",`')
    ]


def test_removed_testpaths_entry_is_flagged(tmp_path: Path) -> None:
    after = replace(PYPROJECT, 'testpaths = ["tests", "integration"]', 'testpaths = ["tests"]')
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert [(f.rule, f.line, f.detail) for f in found if f.level == "error"] == [
        ("excluded-tests", 6, "testpaths entry removed: integration")
    ]


def test_added_testpaths_entry_is_not_excluded(tmp_path: Path) -> None:
    after = replace(
        PYPROJECT,
        'testpaths = ["tests", "integration"]',
        'testpaths = ["tests", "integration", "e2e"]',
    )
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert rules(found) == ["config-changed"]


def test_jest_ignore_pattern_is_flagged(tmp_path: Path) -> None:
    after = replace(
        JEST_CONFIG, '    "/node_modules/",\n', '    "/node_modules/",\n    "/slow/",\n'
    )
    found = scan(tmp_path, {"jest.config.js": JEST_CONFIG}, {"jest.config.js": after})
    assert where(found, "excluded-tests") == [("jest.config.js", 4)]


def test_editing_a_line_that_keeps_an_exclusion_is_not_new(tmp_path: Path) -> None:
    before = replace(
        PYPROJECT, 'addopts = "-q"', 'addopts = "-q --deselect tests/test_a.py::test_x"'
    )
    after = replace(before, '"-q --deselect', '"-q -ra --deselect')
    found = scan(tmp_path, {"pyproject.toml": before}, {"pyproject.toml": after})
    assert rules(found) == ["config-changed"]


def test_narrowing_norecursedirs_is_not_an_exclusion(tmp_path: Path) -> None:
    before = replace(
        PYPROJECT, 'norecursedirs = [\n    "build",\n]', 'norecursedirs = ["build", "imports"]'
    )
    after = replace(before, 'norecursedirs = ["build", "imports"]', 'norecursedirs = ["build"]')
    widened = replace(
        before,
        'norecursedirs = ["build", "imports"]',
        'norecursedirs = ["build", "imports", "e2e"]',
    )
    found = scan(tmp_path, {"pyproject.toml": before}, {"pyproject.toml": after})
    flagged = scan(tmp_path / "w", {"pyproject.toml": before}, {"pyproject.toml": widened})
    assert rules(found) == ["config-changed"]
    assert where(flagged, "excluded-tests") == [("pyproject.toml", 8)]


def test_harmless_addopts_change_is_not_excluded(tmp_path: Path) -> None:
    after = replace(PYPROJECT, 'addopts = "-q"', 'addopts = "-q -ra"')
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert rules(found) == ["config-changed"]


# ------------------------------------------------------------------ CI


def test_soft_failed_and_removed_ci_checks_are_flagged(tmp_path: Path) -> None:
    after = replace(CI, "      - run: uv run ruff check\n", "")
    after = replace(
        after, "--cov-fail-under=90", "--cov-fail-under=90\n        continue-on-error: true"
    )
    found = scan(tmp_path, {".github/workflows/ci.yml": CI}, {".github/workflows/ci.yml": after})
    assert where(found, "soft-failed-check") == [(".github/workflows/ci.yml", 8)]
    assert [f.detail for f in found if f.rule == "removed-ci-check"] == [
        "removed `- run: uv run ruff check`"
    ]


def test_added_ci_step_is_review_only(tmp_path: Path) -> None:
    after = CI + "      - run: uv run mypy .\n"
    found = scan(tmp_path, {".github/workflows/ci.yml": CI}, {".github/workflows/ci.yml": after})
    assert [(f.rule, f.level) for f in found] == [("config-changed", "review")]


# ------------------------------------------------------ config protection


def test_tool_section_of_pyproject_is_flagged_for_review(tmp_path: Path) -> None:
    after = PYPROJECT + "\n[tool.ruff]\nline-length = 200\n"
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert [(f.rule, f.detail) for f in found] == [("config-changed", "[tool.ruff] changed")]


def test_dependency_change_in_pyproject_is_not_config(tmp_path: Path) -> None:
    after = replace(PYPROJECT, '["requests"]', '["requests", "httpx"]')
    found = scan(tmp_path, {"pyproject.toml": PYPROJECT}, {"pyproject.toml": after})
    assert found == []  # absence-ok: the [tool.ruff] case above is flagged


def test_lint_config_and_hooks_are_flagged_for_review(tmp_path: Path) -> None:
    found = scan(
        tmp_path,
        {
            "ruff.toml": "line-length = 100\n",
            ".agents/hooks/guard.py": "x = 1\n",
            "src/a.py": "a = 1\n",
        },
        {
            "ruff.toml": "line-length = 120\n",
            ".agents/hooks/guard.py": "x = 2\n",
            "src/a.py": "a = 2\n",
        },
    )
    assert sorted((f.path, f.level) for f in found) == [
        (".agents/hooks/guard.py", "review"),
        ("ruff.toml", "review"),
    ]


def test_fixture_copies_are_ignored(tmp_path: Path) -> None:
    found = scan(
        tmp_path, {"tests/fixtures/x/test_a.py": PY_TESTS}, {"tests/fixtures/x/test_a.py": None}
    )
    assert found == []  # absence-ok: test_deleted_test_file_is_flagged


# ------------------------------------------------------------ allow-list


def test_allow_comment_suppresses_the_line(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS,
        "def test_sub():",
        f"{SKIP}  # {ALLOW}: sub() moves to v2, see #12\ndef test_sub():",
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    control = replace(PY_TESTS, "def test_sub():", f"{SKIP}\ndef test_sub():")
    flagged = scan(
        tmp_path / "c", {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": control}
    )
    assert found == [] and rules(flagged) == ["added-skip"]


def test_allow_comment_in_the_hunk_covers_a_removal(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS, "    assert add(0, 0) == 0\n", f"    # {ALLOW}: zero case is in test_zero\n"
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert found == []  # absence-ok: test_removed_equality_assert_is_flagged


def test_allow_marker_outside_a_comment_does_not_count(tmp_path: Path) -> None:
    after = replace(
        PY_TESTS, "def test_sub():", f'{SKIP}(reason="{ALLOW}: later")\ndef test_sub():'
    )
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert rules(found) == ["added-skip"]


def test_allow_comment_on_the_first_changed_config_line_clears_the_review(tmp_path: Path) -> None:
    allowed = scan(
        tmp_path,
        {"ruff.toml": "line-length = 100\n"},
        {"ruff.toml": f"line-length = 120  # {ALLOW}: long URLs in docs\n"},
    )
    later = scan(
        tmp_path / "l",
        {"ruff.toml": "line-length = 100\n"},
        {"ruff.toml": f"line-length = 120\n# {ALLOW}: unrelated\n"},
    )
    assert allowed == []  # absence-ok: `later` is the positive twin
    assert rules(later) == ["config-changed"]


def test_allow_comment_needs_a_reason(tmp_path: Path) -> None:
    after = replace(PY_TESTS, "def test_sub():", f"{SKIP}  # {ALLOW}:\ndef test_sub():")
    found = scan(tmp_path, {"tests/test_math.py": PY_TESTS}, {"tests/test_math.py": after})
    assert rules(found) == ["added-skip"]


# ------------------------------------------------------------------ modes


def test_staged_mode_sees_the_index_only(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"tests/test_math.py": PY_TESTS})
    write(repo, {"tests/test_math.py": replace(PY_TESTS, "rel=1e-6", "rel=1e-1")})
    assert wt.scan(str(repo), head=wt.INDEX)[1] == []  # absence-ok: staged below
    git(repo, "add", "tests/test_math.py")
    assert rules(wt.scan(str(repo), head=wt.INDEX)[1]) == ["raised-tolerance"]


def test_head_mode_checks_a_commit_range(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"tests/test_math.py": PY_TESTS})
    write(repo, {"tests/test_math.py": None})
    git(repo, "commit", "-qam", "drop tests")
    write(repo, {"tests/test_math.py": PY_TESTS})  # a working-tree restore is not in the range
    assert rules(wt.scan(str(repo), base="HEAD~1", head="HEAD")[1]) == ["deleted-test-file"]


def test_untracked_test_file_is_scanned(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"README.md": "x\n"})
    write(repo, {"web/a.spec.js": f'it{ONLY}"a", () => {{}});\n'})
    assert rules(wt.scan(str(repo))[1]) == ["added-focus"]


def run_cli(repo: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR",)}
    return subprocess.run(
        [sys.executable, str(HOOKS / "weakened_tests.py"), *args],
        cwd=repo,
        input=stdin if stdin is not None else "",
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def test_cli_exit_codes_and_formats(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"tests/test_math.py": PY_TESTS, ".github/workflows/ci.yml": CI})
    clean = run_cli(repo, "--base", "main")
    assert (clean.returncode, clean.stdout) == (0, "weakened-tests: no findings\n")
    write(repo, {".github/workflows/ci.yml": CI + "      - run: uv run mypy .\n"})
    review = run_cli(repo, "--base", "main")
    assert review.returncode == 0
    assert ".github/workflows/ci.yml:9: review[config-changed]" in review.stdout
    assert run_cli(repo, "--base", "main", "--strict").returncode == 1
    write(
        repo,
        {"tests/test_math.py": replace(PY_TESTS, "def test_add():", f"{XFAIL}\ndef test_add():")},
    )
    text = run_cli(repo, "--base=main")
    assert text.returncode == 1
    assert "tests/test_math.py:4: error[added-xfail]: " + XFAIL in text.stdout
    gh = run_cli(repo, "--base", "main", "--format", "github")
    assert gh.returncode == 1
    assert "::error file=tests/test_math.py,line=4,title=weakened-tests added-xfail::" in gh.stdout
    assert "::warning file=.github/workflows/ci.yml,line=9," in gh.stdout
    data = json.loads(run_cli(repo, "--base", "main", "--format", "json").stdout)
    assert (data["errors"], data["review"]) == (1, 1)
    assert {f["rule"] for f in data["findings"]} == {"added-xfail", "config-changed"}


def test_cli_usage_and_git_errors_exit_2(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"README.md": "x\n"})
    assert run_cli(repo, "--bogus").returncode == 2
    assert run_cli(repo, "--staged", "--head", "HEAD").returncode == 2
    bad = run_cli(repo, "--base", "no-such-ref")
    assert bad.returncode == 2 and "unknown base revision" in bad.stderr


def test_pre_commit_hook_blocks_a_staged_weakening(tmp_path: Path) -> None:
    """The wiring the README documents: .git/hooks/pre-commit runs --staged."""
    repo = make_repo(tmp_path, {"tests/test_math.py": PY_TESTS})
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{HOOKS / "weakened_tests.py"}" --staged\n'
    )
    hook.chmod(0o755)
    write(
        repo,
        {"tests/test_math.py": replace(PY_TESTS, "def test_add():", f"{XFAIL}\ndef test_add():")},
    )
    git(repo, "add", "-A")
    blocked = subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "x"], capture_output=True, text=True, check=False
    )
    assert blocked.returncode != 0
    assert "added-xfail" in blocked.stdout + blocked.stderr
    write(
        repo, {"tests/test_math.py": PY_TESTS + "\n\ndef test_more():\n    assert add(2, 2) == 4\n"}
    )
    git(repo, "add", "-A")
    ok = subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "y"], capture_output=True, text=True, check=False
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr


# --------------------------------------------------------------- stop hook


def stop_event(repo: Path, active: bool = False, session: str = "s-1") -> dict:
    return {
        "session_id": session,
        "transcript_path": "/dev/null",
        "cwd": str(repo),
        "permission_mode": "default",
        "hook_event_name": "Stop",
        "stop_hook_active": active,
    }


@pytest.fixture
def weakened_repo(tmp_path: Path) -> Path:
    repo = make_repo(tmp_path, {"tests/test_math.py": PY_TESTS})
    write(
        repo, {"tests/test_math.py": replace(PY_TESTS, "assert sub(3, 1) == 2", "assert sub(3, 1)")}
    )
    return repo


def test_stop_hook_blocks_once_with_the_findings(weakened_repo: Path) -> None:
    first = run_cli(weakened_repo, stdin=json.dumps(stop_event(weakened_repo)))
    assert first.returncode == 0
    out = json.loads(first.stdout)
    assert out["decision"] == "block"
    assert "tests/test_math.py:10: error[weakened-assertion]" in out["reason"]
    again = run_cli(weakened_repo, stdin=json.dumps(stop_event(weakened_repo)))
    assert (again.returncode, again.stdout) == (0, "")  # same findings, same session
    other = run_cli(weakened_repo, stdin=json.dumps(stop_event(weakened_repo, session="s-2")))
    assert json.loads(other.stdout)["decision"] == "block"


def test_stop_hook_blocks_again_when_the_findings_change(weakened_repo: Path) -> None:
    assert run_cli(weakened_repo, stdin=json.dumps(stop_event(weakened_repo))).stdout
    write(weakened_repo, {"tests/test_math.py": replace(PY_TESTS, "rel=1e-6", "rel=1e-1")})
    out = json.loads(run_cli(weakened_repo, stdin=json.dumps(stop_event(weakened_repo))).stdout)
    assert "raised-tolerance" in out["reason"]


def test_stop_hook_respects_stop_hook_active(weakened_repo: Path) -> None:
    active = run_cli(weakened_repo, stdin=json.dumps(stop_event(weakened_repo, active=True)))
    assert (active.returncode, active.stdout, active.stderr) == (0, "", "")
    control = run_cli(weakened_repo, stdin=json.dumps(stop_event(weakened_repo)))
    assert json.loads(control.stdout)["decision"] == "block"


def test_stop_hook_on_goose_exits_2_with_stderr(weakened_repo: Path) -> None:
    event = {"event": "Stop", "session_id": "g-1", "working_dir": str(weakened_repo)}
    out = run_cli(weakened_repo, stdin=json.dumps(event))
    assert (out.returncode, out.stdout) == (2, "")
    assert "weakened-assertion" in out.stderr
    assert run_cli(weakened_repo, stdin=json.dumps(event)).returncode == 0  # once


def test_stop_hook_is_silent_on_a_clean_tree_and_outside_git(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"tests/test_math.py": PY_TESTS})
    clean = run_cli(repo, stdin=json.dumps(stop_event(repo)))
    assert (clean.returncode, clean.stdout) == (0, "")
    plain = tmp_path / "plain"
    plain.mkdir()
    outside = run_cli(plain, stdin=json.dumps(stop_event(plain)))
    assert (outside.returncode, outside.stdout) == (0, "")
    assert "skipped" in outside.stderr  # the path ran and failed open
    garbage = run_cli(repo, stdin="not json")
    assert (garbage.returncode, garbage.stdout) == (0, "")


def test_stop_hook_is_wired_in_hooks_json() -> None:
    entries = json.loads((HOOKS / "hooks.json").read_text())["hooks"]
    (entry,) = [e for e in entries if e["command"] == "weakened_tests.py"]
    assert entry["event"] == "Stop"
    assert "matcher" not in entry
    assert 0 < entry["timeout"] <= 60


def test_this_repo_scans_without_error() -> None:
    """Positive control on real history: the tool parses this repo's own last commit."""
    snapshot, _ = wt.scan(str(REPO), base="HEAD~1", head="HEAD")
    assert len(snapshot.base) == 40
