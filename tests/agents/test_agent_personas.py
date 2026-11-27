"""Persona structure and MCP tool references, ported from the goose harness.

Ported from goose_agent `harness/agents/tests/test_frontmatter.py`. What
changed in the port:

- Paths: personas live in `.agents/agents/` (was `harness/agents/`). There is
  no README in that folder any more: every `*.md` there must be an agent.
- `model` is allowed when it is a tier (docs/adapter-contract.md); the tier
  check is in test_agents_contract.py. A vendor ID is still refused there.
- MCP tools are cited by their contract name `<server>__<tool>`, without the
  goose plugin prefix (`agent-harness_`), because each runtime adds its own.
- The review-check validators moved out with `.agents/checks/` (not owned
  by this slice).

The goose facts behind the frontmatter checks, at goose 71dd9a9aa:

- crates/goose/src/sources.rs:20-33 `parse_frontmatter`: `content.split("---")`,
  parts[1] is the YAML, parts[2..] re-joined is the body; fewer than 3 parts
  means "no frontmatter". Our files must parse the same way under it.
- summon.rs:88-94 `AgentMetadata` {name (required), description, model};
  a missing `name` silently makes the file not an agent.
- summon.rs:209-246 every `*.md` in the folder is scanned; the first file to
  claim a name wins, so names must be unique.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from cps_harness import frontmatter

REPO = Path(__file__).resolve().parents[2]
DOT_AGENTS = REPO / ".agents"
AGENTS_DIR = DOT_AGENTS / "agents"
RULES_DIR = DOT_AGENTS / "rules"

CONTRACT_TOOLS = {
    "coord__claim_signals",
    "coord__worktree_create",
    "coord__worktree_list",
    "coord__gen_hash",
    "coord__changed_paths",
    "coord__verify_assertions",
    "clickup__get_task",
    "clickup__list_tasks",
    "clickup__get_comments",
    "clickup__list_statuses",
    "clickup__create_task",
    "clickup__add_comment",
    "clickup__update_task",
    "clickup__set_status",
    "slack__read_channel",
    "slack__read_thread",
    "slack__post_message",
    "slack__reply",
    "slack__find_claims",
}

STATUSES = ("DONE", "DONE_WITH_CONCERNS", "BLOCKED", "NEEDS_CONTEXT")
PERSONA_SECTIONS = ("## Inputs", "## Outputs", "## Hard rules", "## Stop conditions")
COMPLETION_HEADING = "## Completion protocol"

TOOL_REF = re.compile(r"(?<![A-Za-z0-9_-])([a-z][a-z0-9_-]*?__[a-z][a-z0-9_]*)")


def goose_parse_frontmatter(text: str) -> tuple[object, str] | None:
    parts = text.split("---")
    if len(parts) < 3:  # goose sources.rs:20-33
        return None
    return yaml.safe_load(parts[1].strip()), "---".join(parts[2:]).strip()


def tool_refs(text: str) -> set[str]:
    return set(TOOL_REF.findall(text))


def status_present(body: str, status: str) -> bool:
    return re.search(rf"(?<![A-Z_]){status}(?![A-Z_])", body) is not None


def validate_persona_body(text: str) -> list[str]:
    _, body = frontmatter.split(text)
    errors = [f"tool {t!r} not in contract" for t in sorted(tool_refs(body) - CONTRACT_TOOLS)]
    errors += [f"missing section {s!r}" for s in PERSONA_SECTIONS if s not in body]
    h2 = re.findall(r"^## .*$", body, flags=re.MULTILINE)
    if not h2 or h2[-1] != COMPLETION_HEADING:
        errors.append(f"last section is not {COMPLETION_HEADING!r}")
        return errors
    tail = body.split(COMPLETION_HEADING, 1)[1]
    errors += [f"missing status {s}" for s in STATUSES if not status_present(tail, s)]
    if "Evidence rules" not in tail:
        errors.append("missing evidence rules")
    return errors


def persona_files() -> list[Path]:
    return sorted(AGENTS_DIR.glob("*.md"))


GOOD_AGENT = """---
name: demo
description: A demo persona.
---
## Inputs
x
## Outputs
`coord__gen_hash`
## Hard rules
x
## Stop conditions
x
## Completion protocol
DONE, DONE_WITH_CONCERNS, BLOCKED, NEEDS_CONTEXT.
Evidence rules: cite.
"""


@pytest.mark.parametrize("path", persona_files(), ids=lambda p: p.stem)
def test_persona_body_is_valid(path: Path):
    text = path.read_text()
    assert COMPLETION_HEADING in text  # presence: a real persona was read
    assert validate_persona_body(text) == []


@pytest.mark.parametrize("path", persona_files(), ids=lambda p: p.stem)
def test_goose_parser_reads_the_same_frontmatter(path: Path):
    text = path.read_text()
    parsed = goose_parse_frontmatter(text)
    assert parsed is not None
    goose_meta, _ = parsed
    ours, _ = frontmatter.split(text)
    assert goose_meta == ours
    assert goose_meta["name"] == path.stem


def test_names_are_unique():
    names = [frontmatter.split(p.read_text())[0]["name"] for p in persona_files()]
    assert len(names) > 1
    assert len(set(names)) == len(names)


def test_personas_reference_contract_tools():
    refs = set().union(*(tool_refs(p.read_text()) for p in persona_files()))
    assert {"coord__worktree_create", "coord__verify_assertions", "coord__gen_hash"} <= refs
    assert refs <= CONTRACT_TOOLS


#: agent-config.md shows how two runtimes prefix one tool; nothing else may.
PREFIX_EXAMPLES = {"mcp__coord__gen_hash", "agent-harness_coord__gen_hash"}


def test_rules_reference_only_contract_tools():
    texts = {p.stem: p.read_text() for p in sorted(RULES_DIR.glob("*.md"))}
    texts["AGENTS"] = (DOT_AGENTS / "AGENTS.md").read_text()
    refs = {name: tool_refs(text) for name, text in texts.items()}
    assert refs["agent-config"] >= PREFIX_EXAMPLES
    refs["agent-config"] -= PREFIX_EXAMPLES
    every = set().union(*refs.values())
    assert "coord__claim_signals" in every
    assert every <= CONTRACT_TOOLS


def test_no_goose_plugin_prefixed_tool_names_in_bodies():
    """Prefixed names only work in one runtime; agent-config.md allows one example."""
    prefixed = re.compile(r"agent-harness_(?:coord|clickup|slack)__")
    offenders = {p.stem for p in persona_files() if prefixed.search(p.read_text())}
    assert offenders == set()  # absence-ok: the parser test below proves the regex matches
    assert prefixed.search("agent-harness_coord__gen_hash")


def test_personas_call_verify_assertions_with_the_worktree_as_repo():
    """Smoke defect D12: relative paths resolve against `repo`, else the server's cwd."""
    ref = "coord__verify_assertions"
    call = re.compile(r"coord__verify_assertions\(paths=[^()]*?,\s*repo=")
    texts = {p.stem: p.read_text() for p in persona_files()}
    callers = {name for name, text in texts.items() if ref in text}
    assert {"implementer", "qa"} <= callers
    for name in callers:
        assert len(call.findall(texts[name])) == texts[name].count(ref), name


def test_tool_ref_scanner_finds_refs_and_ignores_dunders():
    assert tool_refs("call `coord__nope` then `slack__reply`") == {"coord__nope", "slack__reply"}
    assert tool_refs("def __init__(self): x.__dict__") == set()  # absence-ok: hit case above


def test_validator_accepts_known_good_input():
    assert goose_parse_frontmatter(GOOD_AGENT)[0]["name"] == "demo"
    assert validate_persona_body(GOOD_AGENT) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda t: t.replace("coord__gen_hash", "coord__make_hash"), "'coord__make_hash' not in"),
        (lambda t: t.replace("NEEDS_CONTEXT", "NEEDS_INFO"), "missing status NEEDS_CONTEXT"),
        (lambda t: t.replace("DONE, ", ""), "missing status DONE"),
        (lambda t: t.replace("## Stop conditions\n", ""), "missing section '## Stop conditions'"),
        (lambda t: t + "## Appendix\n", "last section is not"),
        (lambda t: t.replace("Evidence rules", "Notes"), "missing evidence rules"),
    ],
)
def test_persona_validator_rejects(mutate, expected):
    errors = validate_persona_body(mutate(GOOD_AGENT))
    assert any(expected in e for e in errors), errors
