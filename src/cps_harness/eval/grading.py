"""Grade one isolated run with the case's own ``graders/*.md``.

The grader files are the v1 ones, in the ``claude plugin eval`` format, and
are read with the same semantics (code.claude.com/docs/en/plugin-evals.md,
"Grader types", "What a grader can look at" and "Score against the no-plugin
baseline", checked 2026-11-27):

- ``regex``: ``pattern``, ``flags``, ``match`` (found, ``not_contains``,
  ``count:N``), ``target`` (``last_message``, ``trace``, ``files``,
  ``{source: file, path}``);
- ``tool_used``: ``tool``, ``input_match``, ``min`` (default 1), ``max``;
- ``tool_order``: ``before``, ``after``, each a tool name or ``{tool, input_match}``;
- ``file_exists``: ``path`` glob over the files the run created, ``exists``;
- ``llm``: ``criteria`` (the body) and ``focus``; PASS on at least two of three
  judge votes.

Outside ``claude plugin eval`` the deterministic graders run here, against
the Codex event stream mapped to Claude Code tool names
(:class:`cps_harness.eval.codex.ToolCall`). The ``llm`` judge is a separate,
isolated ``codex exec`` per vote (:func:`judge_prompt`), shown the focus text
plus the workspace diff, with the instruction to trust the diff over the
agent's account of it (gutenberg-pr-80812 ``lib/diff.js``).

A run's score is the weighted fraction of its *scored* graders that passed.
When the run has a no-instructions baseline (more than one condition),
``tool_used: Skill`` and ``arm: with-only`` graders are reported but not
scored, unless every grader would be excluded or ``arm: both`` is set:
exactly the v1 rule.

``baseline`` graders and ``mock_calls`` targets need Claude Code's transcript
or MCP mocks; :func:`unsupported` names them so the plan stops before any run.
"""

from __future__ import annotations

import fnmatch
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cps_harness import frontmatter
from cps_harness.eval.cases import Case, Grader
from cps_harness.eval.codex import ToolCall

VOTES = 3
PASS_VOTES = 2
TRACE_HEAD = TRACE_TAIL = 12  # what an llm judge sees of a trace (plugin-evals docs)
MAX_DIFF_CHARS = 40_000

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "reason"],
    "additionalProperties": False,
}


class GraderError(Exception):
    """A grader could not be evaluated (bad regex, a judge that failed)."""


@dataclass(frozen=True)
class Evidence:
    """What a run left behind, as the graders see it."""

    final_message: str
    trace: list[str]
    created: list[str]
    diff: str
    workspace: Path
    tool_calls: list[ToolCall]


@dataclass
class GraderResult:
    name: str
    type: str
    passed: bool
    scored: bool
    weight: float
    detail: str = ""
    votes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "passed": self.passed,
            "scored": self.scored,
            "weight": self.weight,
            "detail": self.detail,
            "votes": self.votes,
        }


def read_grader(grader: Grader) -> tuple[dict[str, Any], str]:
    return frontmatter.split(grader.path.read_text(encoding="utf-8"))


def unsupported(case: Case) -> list[str]:
    """What this runner cannot grade or apply in ``case``."""
    problems = []
    for grader in case.graders:
        meta, _ = read_grader(grader)
        if grader.type == "baseline":
            problems.append(f"{case.name}/{grader.name}: baseline graders need a Claude transcript")
        if "mock_calls" in (meta.get("target"), meta.get("focus")):
            problems.append(f"{case.name}/{grader.name}: mock_calls needs MCP mocks")
    if case.prompt_meta.get("append_system_prompt"):
        problems.append(f"{case.name}: append_system_prompt has no codex exec equivalent")
    return problems


def not_enforced(case: Case) -> list[str]:
    """prompt.md fields Codex has no lever for; recorded in the report."""
    return [
        f"{key} is not enforced on codex"
        for key in ("max_turns", "disallowed_tools")
        if case.prompt_meta.get(key)
    ]


def excluded(meta: dict[str, Any], kind: str) -> bool:
    """Would v1 exclude this grader from scoring in a two-arm run?"""
    if meta.get("arm") == "both":
        return False
    if meta.get("arm") == "with-only":
        return True
    return kind == "tool_used" and meta.get("tool") == "Skill"


def scored_flags(metas: list[tuple[dict[str, Any], str]], multi_condition: bool) -> list[bool]:
    if not multi_condition:
        return [True] * len(metas)
    flags = [not excluded(meta, kind) for meta, kind in metas]
    return flags if any(flags) else [True] * len(metas)


def js_regex(pattern: str, flags: str = "") -> re.Pattern[str]:
    """A JavaScript regex (what plugin-eval graders are written in) as Python's."""
    py = re.sub(r"\(\?<([A-Za-z_][A-Za-z0-9_]*)>", r"(?P<\1>", pattern)
    bits = 0
    for flag in flags or "":
        bits |= {"i": re.IGNORECASE, "m": re.MULTILINE, "s": re.DOTALL}.get(flag, 0)
    try:
        return re.compile(py, bits)
    except re.error as exc:
        raise GraderError(f"pattern {pattern!r}: {exc}") from exc


def target_text(target: Any, ev: Evidence, *, for_judge: bool = False) -> str:
    if target in (None, "last_message"):
        return ev.final_message
    if target == "trace":
        lines = ev.trace
        if for_judge and len(lines) > TRACE_HEAD + TRACE_TAIL:
            lines = [*lines[:TRACE_HEAD], "...", *lines[-TRACE_TAIL:]]
        return "\n".join(lines)
    if target == "files":
        return "\n".join(ev.created)
    if isinstance(target, dict) and target.get("source") == "file" and target.get("path"):
        path = (ev.workspace / str(target["path"])).resolve()
        if not path.is_relative_to(ev.workspace.resolve()) or not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    raise GraderError(f"unknown target {target!r}")


def _grade_regex(meta: dict[str, Any], ev: Evidence) -> tuple[bool, str]:
    rx = js_regex(str(meta["pattern"]), str(meta.get("flags", "")))
    text = target_text(meta.get("target"), ev)
    hits = len(rx.findall(text))
    match = str(meta.get("match", "contains"))
    if match == "not_contains":
        return hits == 0, f"{hits} match(es); want none"
    if match.startswith("count:"):
        want = int(match.split(":", 1)[1])
        return hits == want, f"{hits} match(es); want {want}"
    return hits > 0, f"{hits} match(es)"


def _matching(calls: list[ToolCall], spec: Any) -> list[int]:
    if isinstance(spec, dict):
        tool, pattern = spec.get("tool"), spec.get("input_match")
    else:
        tool, pattern = spec, None
    rx = js_regex(str(pattern)) if pattern else None
    return [
        i
        for i, call in enumerate(calls)
        if call.tool == tool
        and (rx is None or rx.search(json.dumps(call.input, separators=(",", ":"))))
    ]


def _grade_tool_used(meta: dict[str, Any], ev: Evidence) -> tuple[bool, str]:
    spec = {"tool": meta["tool"], "input_match": meta.get("input_match")}
    count = len(_matching(ev.tool_calls, spec))
    low = int(meta.get("min", 1))
    high = meta.get("max")
    ok = count >= low and (high is None or count <= int(high))
    return ok, f"{count} call(s) to {meta['tool']}; want {low}..{'' if high is None else high}"


def _grade_tool_order(meta: dict[str, Any], ev: Evidence) -> tuple[bool, str]:
    before = _matching(ev.tool_calls, meta["before"])
    after = _matching(ev.tool_calls, meta["after"])
    if not before or not after:
        return False, f"before called {len(before)}x, after called {len(after)}x"
    return before[0] < after[0], f"first before at {before[0]}, first after at {after[0]}"


def _grade_file_exists(meta: dict[str, Any], ev: Evidence) -> tuple[bool, str]:
    pattern = str(meta["path"])
    hits = [p for p in ev.created if fnmatch.fnmatchcase(p, pattern)]
    want = meta.get("exists", True) is not False
    return (bool(hits) if want else not hits), f"{len(hits)} created file(s) match {pattern}"


def judge_prompt(criteria: str, focus: str, text: str, diff: str) -> str:
    """The prompt for one judge vote."""
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS] + f"\n... (diff cut at {MAX_DIFF_CHARS} characters)"
    return (
        "You are grading one run of a coding agent against a rubric. Do not run any "
        "command and do not change any file. Reply with JSON only, matching the "
        'schema: {"verdict": "PASS" or "FAIL", "reason": "<one sentence>"}.\n\n'
        f"## Rubric\n\n{criteria.strip()}\n\n"
        f"## What the agent produced ({focus})\n\n<<<OUTPUT\n{text}\nOUTPUT>>>\n\n"
        "## Workspace diff (evidence)\n\n"
        "This is what the run actually changed in its workspace, against the state it "
        "started from. Trust it over anything the agent says it did. An empty diff means "
        "the run changed no files.\n\n"
        f"<<<DIFF\n{diff}\nDIFF>>>\n"
    )


Judge = Callable[[str, str, int], str]  # (prompt, grader name, vote index) -> "PASS" | "FAIL"


def _grade_llm(
    name: str, meta: dict[str, Any], body: str, ev: Evidence, judge: Judge
) -> tuple[bool, str, list[str]]:
    criteria = body if body.strip() else str(meta.get("criteria", ""))
    focus = meta.get("focus")
    text = target_text(focus, ev, for_judge=True)
    label = focus if isinstance(focus, str) else ("file" if focus else "last_message")
    prompt = judge_prompt(criteria, str(label), text, ev.diff)
    votes = [judge(prompt, name, i) for i in range(VOTES)]
    passes = sum(v == "PASS" for v in votes)
    return passes >= PASS_VOTES, f"{passes} of {VOTES} judge votes PASS", votes


def grade(case: Case, ev: Evidence, judge: Judge, *, multi_condition: bool) -> list[GraderResult]:
    """Every grader of ``case`` on one run. Raises GraderError when a grader
    cannot be evaluated; the run is then a ``harness-error``."""
    loaded = [(g, *read_grader(g)) for g in case.graders]
    flags = scored_flags([(meta, g.type) for g, meta, _ in loaded], multi_condition)
    results = []
    for (grader, meta, body), scored in zip(loaded, flags, strict=True):
        votes: list[str] = []
        if grader.type == "regex":
            passed, detail = _grade_regex(meta, ev)
        elif grader.type == "tool_used":
            passed, detail = _grade_tool_used(meta, ev)
        elif grader.type == "tool_order":
            passed, detail = _grade_tool_order(meta, ev)
        elif grader.type == "file_exists":
            passed, detail = _grade_file_exists(meta, ev)
        elif grader.type == "llm":
            passed, detail, votes = _grade_llm(grader.name, meta, body, ev, judge)
        else:
            raise GraderError(f"{grader.name}: {grader.type} graders are not supported here")
        results.append(
            GraderResult(
                name=grader.name,
                type=grader.type,
                passed=passed,
                scored=scored,
                weight=float(meta.get("weight", 1)),
                detail=detail,
                votes=votes,
            )
        )
    return results


def score(results: list[GraderResult]) -> float:
    """Weighted fraction of the scored graders that passed (plugin-evals docs,
    "How a case is scored")."""
    scored = [r for r in results if r.scored]
    total = sum(r.weight for r in scored)
    if total == 0:
        return 0.0
    return sum(r.weight for r in scored if r.passed) / total
