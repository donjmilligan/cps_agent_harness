"""Frontmatter rules from docs/adapter-contract.md section 1, and the Codex size limit."""

from __future__ import annotations

import pytest

from cps_harness.lint import content
from cps_harness.lint.findings import ERROR

from ._helpers import agent, of, run, skill

VALID = {
    "AGENTS.md": "# Project\n\nPlain Markdown.\n",
    "agents/reviewer.md": agent(
        "reviewer", "Use after a change to review it.", "tools: [Read, Grep]\nmodel: deep\n"
    ),
    "skills/demo/SKILL.md": skill("demo", "Use when a demo is needed."),
    "commands/go.md": '---\ndescription: Run the gates.\nargument-hint: "[path]"\n---\nGo.\n',
    "rules/r.md": '---\ndescription: A rule.\nglobs: ["src/**"]\nalways: false\n---\nR.\n',
    "checks/scope.md": "---\nname: scope\ndescription: Flags creep.\nseverity-default: high\n"
    "---\nC.\n",
}


def test_valid_tree_has_no_frontmatter_findings(tree):
    found = run(tree(VALID))
    assert of(found, "frontmatter") == []  # absence-ok: the next assert proves items loaded
    assert found == [], found


@pytest.mark.parametrize(
    ("rel", "text", "needle"),
    [
        ("agents/a.md", agent("b", "Use when x."), "must equal the file stem 'a'"),
        ("agents/Big.md", agent("Big", "Use when x."), "not kebab-case"),
        ("agents/a.md", "---\ndescription: Use when x.\n---\nB.\n", "`name` is required"),
        ("agents/a.md", agent("a", "Use when x.", "model: gpt-4o\n"), "is not a tier"),
        ("agents/a.md", agent("a", "Use when x.", "tools: Read\n"), "`tools` must be a YAML list"),
        ("skills/s/SKILL.md", skill("t", "Use when x."), "must equal the folder 's'"),
        ("rules/r.md", "---\ndescription: R.\nglobs: src/**\n---\nR.\n", "`globs` must be"),
        ("rules/r.md", "---\ndescription: R.\nalways: yes please\n---\nR.\n", "`always` must"),
        ("commands/c.md", "---\ndescription: C.\nargument-hint: [a]\n---\nC.\n", "argument-hint"),
        ("checks/k.md", "---\ndescription: K.\n---\nK.\n", "`name` is required"),
        ("agents/a.md", "No frontmatter here.\n", "no YAML frontmatter"),
        ("agents/a.md", "---\nname: [unclosed\n---\nB.\n", "does not parse"),
        ("AGENTS.md", "---\ntitle: x\n---\n# P\n", "no frontmatter (contract"),
    ],
)
def test_frontmatter_rule_violations_are_errors(tree, rel, text, needle):
    found = of(run(tree({rel: text})), "frontmatter")
    assert len(found) == 1, found
    assert found[0].severity == ERROR
    assert found[0].path == f".agents/{rel}"
    assert needle in found[0].message


def test_skill_folder_without_skill_md_is_an_error(tree):
    found = of(run(tree({"skills/empty/notes.md": "Notes.\n"})), "frontmatter")
    assert [(f.path, f.message) for f in found] == [
        (".agents/skills/empty/SKILL.md", "SKILL.md is missing")
    ]


def test_skill_name_over_64_characters_is_an_error(tree):
    name = "a" * 65
    found = of(run(tree({f"skills/{name}/SKILL.md": skill(name, "Use when x.")})), "frontmatter")
    assert ["65 characters" in f.message for f in found] == [True]


def test_agents_md_over_32_kib_is_an_error(tree):
    found = of(run(tree({"AGENTS.md": "x" * (content.CODEX_MAX_BYTES + 1)})), "codex-size")
    assert [(f.path, f.severity) for f in found] == [(".agents/AGENTS.md", ERROR)]
    assert "32769 bytes" in found[0].message


def test_agents_md_of_exactly_32_kib_passes(tree):
    root = tree({"AGENTS.md": "x" * content.CODEX_MAX_BYTES})
    assert (root / "AGENTS.md").stat().st_size == 32768  # the boundary, pinned by hand
    assert of(run(root), "codex-size") == []  # absence-ok: boundary of the error above
