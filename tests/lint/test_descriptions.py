"""Description checks: missing, over 1024 characters, no routing cue."""

from __future__ import annotations

import pytest

from cps_harness.lint import content
from cps_harness.lint.findings import ERROR, WARN

from ._helpers import agent, of, run, skill


def test_missing_description_is_an_error(tree):
    found = run(tree({"agents/bare.md": "---\nname: bare\n---\nBody.\n"}))
    [f] = of(found, "description-missing")
    assert (f.path, f.severity) == (".agents/agents/bare.md", ERROR)
    assert "is missing" in f.message


def test_empty_description_on_a_command_is_an_error(tree):
    found = run(tree({"commands/go.md": '---\ndescription: ""\n---\nBody.\n'}))
    [f] = of(found, "description-missing")
    assert f.path == ".agents/commands/go.md"


def test_present_description_is_not_missing(tree):
    found = run(tree({"agents/ok.md": agent("ok", "Use when a test needs an agent.")}))
    assert of(found, "description-missing") == []  # absence-ok: paired with the next line
    assert {f.category for f in found} <= {"description-cue"}, found


def test_description_over_1024_characters_is_an_error(tree):
    text = "Use when testing. " + "x" * (content.DESCRIPTION_MAX - 17)
    assert len(text) == content.DESCRIPTION_MAX + 1
    [f] = of(run(tree({"skills/big/SKILL.md": skill("big", text)})), "description-length")
    assert f.severity == ERROR
    assert "1025 characters" in f.message


def test_description_of_exactly_1024_characters_passes(tree):
    text = "Use when testing. " + "x" * (content.DESCRIPTION_MAX - 18)
    assert len(text) == 1024 == content.DESCRIPTION_MAX
    found = run(tree({"skills/big/SKILL.md": skill("big", text)}))
    assert of(found, "description-length") == []  # absence-ok: boundary of the error above
    assert of(found, "frontmatter") == []  # absence-ok: the file parsed and was checked


def test_no_routing_cue_on_an_agent_is_a_warning(tree):
    found = run(tree({"agents/vague.md": agent("vague", "Reviews code carefully.")}))
    [f] = of(found, "description-cue")
    assert (f.path, f.severity) == (".agents/agents/vague.md", WARN)


def test_no_routing_cue_on_a_skill_is_a_warning(tree):
    found = run(tree({"skills/vague/SKILL.md": skill("vague", "Demonstrates a layout.")}))
    assert [f.path for f in of(found, "description-cue")] == [".agents/skills/vague/SKILL.md"]


def test_routing_cue_is_not_required_of_commands_rules_and_checks(tree):
    root = tree(
        {
            "commands/go.md": "---\ndescription: Runs the gates.\n---\nBody.\n",
            "rules/r.md": "---\ndescription: Never commit secrets.\n---\nBody.\n",
            "checks/c.md": "---\nname: c\ndescription: Flags scope creep.\n---\nBody.\n",
            "agents/vague.md": agent("vague", "Reviews code carefully."),
        }
    )
    cues = [f.path for f in of(run(root), "description-cue")]
    assert cues == [".agents/agents/vague.md"]  # the agent is flagged, the rest are not


@pytest.mark.parametrize(
    "text",
    [
        "Use when a PRD exists.",
        "use for a raw idea.",
        "Use to build one brief.",
        "Use before coding one change.",
        "Use after a bug fix.",
        "Use whenever a message needs an answer.",
        "Trigger when something is broken.",
        "Triggers before drafting any reply.",
        "Invoke this skill when releasing.",
        "Pick this agent for audits.",
        "Review stage 2, only after stage 1 passes.",
        "A helper for when the build is red.",
        "Used if the tracker is down.",
    ],
)
def test_routing_cue_heuristic_accepts(text):
    assert content.ROUTING_CUE.search(text), text


@pytest.mark.parametrize(
    "text",
    [
        "Reviews code carefully.",
        "Review stage 1 for any built diff.",
        "Demonstrates a skill folder with a supporting file.",
        "A useful helper.",  # "useful" is not "use"
        "Users can run it.",
        "Only the best reviews.",
    ],
)
def test_routing_cue_heuristic_rejects(text):
    assert not content.ROUTING_CUE.search(text), text
