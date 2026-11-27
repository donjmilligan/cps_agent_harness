"""Grading an isolated run and reading Codex's JSON events, without any process."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from evalkit import make_case, write

from cps_harness.eval import codex, grading
from cps_harness.eval.cases import parse_case
from cps_harness.eval.codex import ToolCall

EVENTS = "\n".join(
    json.dumps(e)
    for e in [
        {"type": "thread.started", "thread_id": "t-1"},
        {"type": "turn.started"},
        {"type": "item.started", "item": {"id": "1", "type": "command_execution",
                                          "command": "cat .agents/skills/qa-check/SKILL.md"}},
        {"type": "item.completed", "item": {"id": "1", "type": "command_execution",
                                            "command": "cat .agents/skills/qa-check/SKILL.md",
                                            "status": "completed"}},
        {"type": "item.completed", "item": {"id": "2", "type": "file_change", "changes": []}},
        {"type": "item.completed", "item": {"id": "3", "type": "agent_message", "text": "first"}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}},
        {"type": "item.completed", "item": {"id": "4", "type": "agent_message", "text": "Done."}},
        {"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 1}},
        {"type": "mystery.event"},
    ]
) + "\nnot json\n"  # fmt: skip


def test_parse_events_reads_the_final_message_usage_and_tool_calls():
    t = codex.parse_events(EVENTS)
    assert t.thread_id == "t-1"
    assert t.final_message == "Done."
    assert t.usage == {"input_tokens": 15, "output_tokens": 3}  # summed over turns
    assert [c.tool for c in t.tool_calls] == ["Bash", "Skill", "Edit"]  # completed items only
    assert t.tool_calls[1].input == {"skill": "qa-check"}
    assert t.unparsed == 1
    assert t.failures == []  # absence-ok: the next test fills it


def test_parse_events_records_failures():
    stream = (
        '{"type":"turn.failed","error":{"message":"quota"}}\n{"type":"error","message":"boom"}\n'
    )
    t = codex.parse_events(stream)
    assert t.failures == ['turn.failed: {"message": "quota"}', "error: boom"]
    assert t.final_message is None


def test_sandbox_and_effort_follow_the_case():
    assert codex.sandbox_for(["Read", "Grep", "Skill"]) == "read-only"
    assert codex.sandbox_for(["Read", "Edit"]) == "workspace-write"
    assert codex.sandbox_for(None) == "read-only"
    assert [codex.effort_for(t) for t in ("fast", "balanced", "deep")] == ["low", "medium", "high"]


def evidence(tmp_path: Path, **kw) -> grading.Evidence:
    base = {
        "final_message": "Hello world",
        "trace": ['{"type":"x"}'],
        "created": ["out/a.md"],
        "diff": "",
        "workspace": tmp_path,
        "tool_calls": [],
    }
    base.update(kw)
    return grading.Evidence(**base)


@pytest.mark.parametrize(
    ("meta", "passed"),
    [
        ({"pattern": "hello"}, False),
        ({"pattern": "hello", "flags": "i"}, True),
        ({"pattern": "o", "match": "count:2"}, True),
        ({"pattern": "o", "match": "count:3"}, False),
        ({"pattern": "secret", "match": "not_contains"}, True),
        ({"pattern": "(?<word>wor)ld"}, True),  # a JS named group
        ({"pattern": "a\\.md", "target": "files"}, True),
        ({"pattern": "type", "target": "trace"}, True),
        ({"pattern": "^body$", "flags": "m", "target": {"source": "file", "path": "f.txt"}}, True),
        ({"pattern": "x", "target": {"source": "file", "path": "../escape.txt"}}, False),
    ],
)
def test_regex_graders_follow_the_plugin_eval_semantics(tmp_path, meta, passed):
    write(tmp_path / "f.txt", "head\nbody\n")
    write(tmp_path.parent / "escape.txt", "x\n")
    assert grading._grade_regex(meta, evidence(tmp_path))[0] is passed


def test_tool_used_and_tool_order(tmp_path):
    calls = [ToolCall("Bash", {"command": "ls"}), ToolCall("Skill", {"skill": "greet"}),
             ToolCall("Edit", {"changes": []})]  # fmt: skip
    ev = evidence(tmp_path, tool_calls=calls)
    pattern = '"skill"\\s*:\\s*"(?:[\\w-]+:)?greet"'
    assert grading._grade_tool_used({"tool": "Skill", "input_match": pattern}, ev)[0] is True
    assert grading._grade_tool_used({"tool": "Skill", "min": 0, "max": 0}, ev)[0] is False
    assert grading._grade_tool_used({"tool": "Read"}, ev)[0] is False
    assert grading._grade_tool_order({"before": "Skill", "after": "Edit"}, ev)[0] is True
    assert grading._grade_tool_order({"before": "Edit", "after": "Bash"}, ev)[0] is False
    assert grading._grade_tool_order({"before": "Read", "after": "Edit"}, ev)[0] is False


def test_file_exists_looks_at_created_files(tmp_path):
    ev = evidence(tmp_path)
    assert grading._grade_file_exists({"path": "out/*.md"}, ev)[0] is True
    assert grading._grade_file_exists({"path": "out/*.md", "exists": False}, ev)[0] is False
    assert grading._grade_file_exists({"path": "*.py"}, ev)[0] is False


def test_a_bad_pattern_is_a_grader_error():
    with pytest.raises(grading.GraderError, match="pattern"):
        grading.js_regex("(unclosed")


def test_every_excluded_grader_is_scored_when_nothing_else_is_left():
    metas = [({"arm": "with-only"}, "llm"), ({"tool": "Skill"}, "tool_used")]
    assert grading.scored_flags(metas, multi_condition=True) == [True, True]
    mixed = [
        ({"tool": "Skill"}, "tool_used"),
        ({}, "llm"),
        ({"tool": "Skill", "arm": "both"}, "tool_used"),
    ]
    assert grading.scored_flags(mixed, multi_condition=True) == [False, True, True]
    assert grading.scored_flags(mixed, multi_condition=False) == [True, True, True]


def test_the_score_is_the_weighted_fraction_of_scored_graders():
    results = [
        grading.GraderResult("a", "regex", True, True, 3.0),
        grading.GraderResult("b", "llm", False, True, 1.0),
        grading.GraderResult("c", "tool_used", False, False, 5.0),  # not scored
    ]
    assert grading.score(results) == 0.75


def test_llm_passes_on_two_of_three_votes(tmp_path):
    case = parse_case(make_case(tmp_path / "evals", "c"), tmp_path)
    votes = iter(["PASS", "FAIL", "PASS"])
    results = grading.grade(case, evidence(tmp_path), lambda *_: next(votes), multi_condition=True)
    llm = next(r for r in results if r.type == "llm")
    assert llm.passed is True and llm.votes == ["PASS", "FAIL", "PASS"]
    votes = iter(["PASS", "FAIL", "FAIL"])
    results = grading.grade(case, evidence(tmp_path), lambda *_: next(votes), multi_condition=True)
    assert next(r for r in results if r.type == "llm").passed is False


def test_the_judge_prompt_carries_the_rubric_output_and_diff():
    prompt = grading.judge_prompt("PASS if hi.", "last_message", "hi", "+added line")
    assert "## Rubric\n\nPASS if hi." in prompt
    assert "<<<OUTPUT\nhi\nOUTPUT>>>" in prompt
    assert "<<<DIFF\n+added line\nDIFF>>>" in prompt
    long = grading.judge_prompt("x", "last_message", "y", "z" * (grading.MAX_DIFF_CHARS + 5))
    assert "diff cut at" in long
