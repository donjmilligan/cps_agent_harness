"""Suppressions in .cps-lint.toml beside .agents/."""

from __future__ import annotations

from cps_harness import lint
from cps_harness.lint.findings import ERROR, WARN

from ._helpers import agent, of, run

PINNED = {"recipes/r.yaml": "model: gpt-4o-2024-08-06\n"}


def write_suppressions(agents_dir, text: str) -> None:
    (agents_dir.parent / ".cps-lint.toml").write_text(text, encoding="utf-8")


def test_unsuppressed_error_fails(tree):
    found = run(tree(PINNED))
    assert [f.category for f in found] == ["model-pin"]
    assert lint.failed(found) is True


def test_matching_suppression_keeps_the_finding_but_stops_the_failure(tree):
    root = tree(PINNED)
    write_suppressions(
        root,
        '[[suppress]]\ncheck = "model-pin"\npath = ".agents/recipes/*.yaml"\n'
        'reason = "documents an old pin on purpose"\n',
    )
    found = run(root)
    [f] = of(found, "model-pin")
    assert (f.severity, f.suppressed) == (ERROR, "documents an old pin on purpose")
    assert lint.failed(found) is False
    assert "suppressed" in lint.text_lines(found)[-1]


def test_suppression_for_another_check_does_not_apply(tree):
    root = tree(PINNED)
    write_suppressions(
        root, '[[suppress]]\ncheck = "codex-size"\npath = ".agents/**"\nreason = "x"\n'
    )
    found = run(root)
    assert of(found, "model-pin")[0].suppressed is None
    assert [f.severity for f in of(found, "suppression-unused")] == [WARN]
    assert lint.failed(found) is True


def test_suppression_without_a_reason_is_an_error(tree):
    root = tree({"agents/a.md": agent("a", "Use when x.")})
    write_suppressions(root, '[[suppress]]\ncheck = "model-pin"\npath = "x"\n')
    [f] = of(run(root), "suppressions")
    assert (f.path, f.severity) == (".cps-lint.toml", ERROR)
    assert "needs reason" in f.message


def test_suppression_of_an_unknown_check_is_an_error(tree):
    root = tree({"agents/a.md": agent("a", "Use when x.")})
    write_suppressions(root, '[[suppress]]\ncheck = "typo"\npath = "x"\nreason = "y"\n')
    [f] = of(run(root), "suppressions")
    assert "unknown check 'typo'" in f.message


def test_text_lines_summarise_errors_and_warnings(tree):
    root = tree({**PINNED, "agents/vague.md": agent("vague", "Reviews code.")})
    lines = lint.text_lines(run(root))
    assert lines[-1] == "lint: 1 error, 1 warn"
    assert lines[0].startswith("lint      warn     .agents/agents/vague.md: description-cue:")
