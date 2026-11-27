"""Description collisions: stemmed TF-IDF cosine, >= 0.75 error, >= 0.5 warn."""

from __future__ import annotations

import pytest

from cps_harness.lint import tfidf
from cps_harness.lint.findings import ERROR, WARN

from ._helpers import agent, of, run, skill

BASE = "Use when a pull request diff needs a correctness review with file line findings."
NEAR = "Use when a pull request diff needs a correctness review with severity findings."
HALF = "Use when a pull request diff needs a correctness review for secrets and tokens."
OTHER = "Use when the inbox holds unread chat threads waiting on the user."
DRAFTER = "Use when a reply to a chat thread needs drafting."
PLANNER = "Use before coding to plan atomic tasks."
FILLER = {  # unrelated agents so IDF has a corpus to weigh against
    "agents/drafter.md": agent("drafter", DRAFTER),
    "agents/planner.md": agent("planner", PLANNER),
}


def _sim(a: tuple[str, str], b: tuple[str, str], *rest: tuple[str, str]) -> float:
    items = {"a": a, "b": b, **{f"r{i}": r for i, r in enumerate(rest)}}
    return {(x, y): s for x, y, s in tfidf.similarities(items)}["a", "b"]


def test_stemmer_folds_the_forms_the_source_folds():
    assert [tfidf.stem(w) for w in ("conflicts", "branching", "documentation")] == [
        "conflict",
        "branch",
        "document",
    ]
    assert tfidf.stem("specification") == tfidf.stem("specify") == "specifi"


def test_cosine_of_identical_documents_is_one_and_of_disjoint_is_zero():
    assert _sim(("x", BASE), ("x", BASE), ("o", OTHER)) == pytest.approx(1.0)
    assert _sim(("p", "alpha beta gamma"), ("q", "delta epsilon zeta")) == 0.0


def test_fixture_similarities_sit_in_the_bands_the_tests_rely_on():
    """The same corpora the tree tests below build, scored directly."""
    filler = [("drafter", DRAFTER), ("planner", PLANNER)]
    near = _sim(("rev-a", BASE), ("rev-b", NEAR), *filler)
    half = _sim(("rev-a", BASE), ("rev-c", HALF), *filler)
    assert 0.75 <= near < 0.95, near
    assert 0.5 <= half < 0.75, half


def test_near_duplicate_agent_descriptions_are_an_error(tree):
    root = tree(
        {"agents/rev-a.md": agent("rev-a", BASE), "agents/rev-b.md": agent("rev-b", NEAR), **FILLER}
    )
    [f] = of(run(root), "description-collision")
    assert (f.path, f.severity) == (".agents/agents/rev-a.md", ERROR)
    assert "'rev-a' and 'rev-b'" in f.message and ">= 0.75" in f.message


def test_overlapping_agent_descriptions_are_a_warning(tree):
    root = tree(
        {"agents/rev-a.md": agent("rev-a", BASE), "agents/rev-c.md": agent("rev-c", HALF), **FILLER}
    )
    [f] = of(run(root), "description-collision")
    assert (f.severity, f.path) == (WARN, ".agents/agents/rev-a.md")
    assert ">= 0.5" in f.message


def test_distinct_descriptions_do_not_collide(tree):
    root = tree({"agents/rev-a.md": agent("rev-a", BASE), "agents/in.md": agent("in", OTHER)})
    found = run(root)
    assert of(found, "description-collision") == []  # absence-ok: control is the error test
    assert len(found) == 0, found


def test_skills_collide_with_skills(tree):
    root = tree(
        {
            "skills/rev-a/SKILL.md": skill("rev-a", BASE),
            "skills/rev-b/SKILL.md": skill("rev-b", NEAR),
            "skills/other/SKILL.md": skill("other", OTHER),
        }
    )
    [f] = of(run(root), "description-collision")
    assert f.path == ".agents/skills/rev-a/SKILL.md" and f.severity == ERROR


def test_an_agent_and_a_skill_sharing_a_description_do_not_collide(tree):
    root = tree(
        {
            "agents/rev-a.md": agent("rev-a", BASE),
            "skills/rev-a/SKILL.md": skill("rev-a", BASE),
            "agents/in.md": agent("in", OTHER),
        }
    )
    found = run(root)
    assert of(found, "description-collision") == []  # absence-ok: corpora are per kind
    assert found == [], found
