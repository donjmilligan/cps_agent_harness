"""Check .agents/agents and .agents/rules against docs/adapter-contract.md section 1.

Agents: `name` (kebab-case, equal to the file stem) and `description` are
required; `tools` is a list of Claude Code tool names; `model` is a tier,
never a vendor model ID. Rules: `description` is required; `globs` is a list;
`always` is a bool. Unknown keys fail here even though the contract lets
renderers pass them through: in this repo's own content an unknown key is a
typo (`alwaysApply`, `color`) that every renderer would silently drop.

The scan tests keep the public content project-agnostic: no vendor model IDs,
chat or tracker IDs, permalinks or emails.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cps_harness import frontmatter

REPO = Path(__file__).resolve().parents[2]
DOT_AGENTS = REPO / ".agents"
AGENTS_DIR = DOT_AGENTS / "agents"
RULES_DIR = DOT_AGENTS / "rules"
AGENTS_MD = DOT_AGENTS / "AGENTS.md"

TIERS = {"inherit", "fast", "balanced", "deep"}
AGENT_KEYS = {"name", "description", "tools", "model"}
AGENT_REQUIRED = {"name", "description"}
RULE_KEYS = {"description", "globs", "always"}
CLAUDE_TOOLS = {
    "Agent",
    "Bash",
    "Edit",
    "Glob",
    "Grep",
    "MultiEdit",
    "NotebookEdit",
    "Read",
    "Task",
    "TodoWrite",
    "WebFetch",
    "WebSearch",
    "Write",
}
DESCRIPTION_BUDGET = 250
KEBAB = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")

EXPECTED_AGENTS = {
    "analyst",
    "pm",
    "architect",
    "po",
    "sm",
    "planner",
    "implementer",
    "test-writer",
    "spec-reviewer",
    "code-reviewer",
    "qa",
    "regression",
    "security-reviewer",
    "drift-identifier",
    "inbox-triage",
    "reply-drafter",
    "day-cycle",
}
EXPECTED_RULES = {
    "core-rules",
    "evidence",
    "completion-protocol",
    "git-workflow",
    "task-lifecycle",
    "messaging-safety",
    "secrets-and-public-repo",
    "testing",
    "decision-records",
    "agent-config",
    "delegation",
}

VENDOR_MODEL_ID = re.compile(
    r"\b(?:claude-(?:opus|sonnet|haiku|instant|\d)[\w.-]*"
    r"|gpt-(?:\d|4o)[\w.-]*"
    r"|o[134](?:-mini|-pro|-preview)?"
    r"|gemini-\d[\w.-]*"
    r"|grok-\d[\w.-]*"
    r"|llama-?\d[\w.-]*"
    r"|mistral-(?:large|medium|small)[\w.-]*"
    r"|qwen\d[\w.-]*"
    r"|deepseek-[a-z\d][\w.-]*"
    r"|opus|sonnet|haiku)\b"
)
PRIVATE_PATTERNS = {
    # Slack channel/user/team IDs: a type letter then 8-10 upper-case
    # alphanumerics, at least one of them a digit (so CRITICAL or
    # UNVERIFIABLE do not match). Placeholders like C0TEST are too short.
    "slack id": re.compile(r"\b[CDGTUW](?=[A-Z0-9]*\d)[A-Z0-9]{8,10}\b"),
    "slack permalink": re.compile(r"[a-z0-9-]+\.slack\.com/archives/"),
    "slack token": re.compile(r"\bxox[a-z]-[0-9A-Za-z-]{10,}"),
    "clickup url": re.compile(r"app\.clickup\.com/"),
    "clickup token": re.compile(r"\bpk_\d+_[0-9A-Z]{10,}"),
    # ClickUp workspace, list and user IDs are long digit runs.
    "long numeric id": re.compile(r"(?<![\w.])\d{8,}(?![\w.])"),
    "email": re.compile(r"\b[\w.+-]+@(?!example\.(?:com|invalid)\b)[\w-]+\.[\w.-]+\b"),
}


def agent_files() -> list[Path]:
    return sorted(AGENTS_DIR.glob("*.md"))


def rule_files() -> list[Path]:
    return sorted(RULES_DIR.glob("*.md"))


def content_files() -> list[Path]:
    return [AGENTS_MD, *agent_files(), *rule_files()]


def _rel(path: Path) -> str:
    return str(path.relative_to(REPO))


def validate_agent_frontmatter(text: str, stem: str) -> list[str]:
    meta, _ = frontmatter.split(text)
    if not meta:
        return ["no frontmatter"]
    errors = [f"unknown key {k!r}" for k in sorted(set(meta) - AGENT_KEYS)]
    errors += [f"missing key {k!r}" for k in sorted(AGENT_REQUIRED - set(meta))]
    for key in sorted(AGENT_REQUIRED & set(meta)):
        if not isinstance(meta[key], str) or not meta[key].strip():
            errors.append(f"empty {key!r}")
    name = meta.get("name")
    if name != stem:
        errors.append(f"name {name!r} != file stem {stem!r}")
    if isinstance(name, str) and not KEBAB.match(name):
        errors.append(f"name {name!r} is not kebab-case")
    if len(str(meta.get("description", ""))) > DESCRIPTION_BUDGET:
        errors.append(f"description over {DESCRIPTION_BUDGET} chars")
    if "tools" in meta:
        tools = meta["tools"]
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            errors.append("tools is not a list of strings")
        else:
            errors += [f"unknown tool {t!r}" for t in tools if t not in CLAUDE_TOOLS]
    if "model" in meta and meta["model"] not in TIERS:
        errors.append(f"model {meta['model']!r} is not a tier {sorted(TIERS)}")
    return errors


def validate_rule_frontmatter(text: str) -> list[str]:
    meta, _ = frontmatter.split(text)
    if not meta:
        return ["no frontmatter"]
    errors = [f"unknown key {k!r}" for k in sorted(set(meta) - RULE_KEYS)]
    desc = meta.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append("missing or empty 'description'")
    elif "\n" in desc.strip():
        errors.append("description is not one line")
    if "globs" in meta:
        globs = meta["globs"]
        if not isinstance(globs, list) or not all(isinstance(g, str) and g for g in globs):
            errors.append("globs is not a list of non-empty strings")
    if "always" in meta and not isinstance(meta["always"], bool):
        errors.append("always is not a bool")
    return errors


def scan_private(text: str) -> list[str]:
    hits = [f"vendor model id {m!r}" for m in VENDOR_MODEL_ID.findall(text)]
    for label, pattern in PRIVATE_PATTERNS.items():
        hits += [f"{label} {m!r}" for m in pattern.findall(text)]
    return hits


# --- the real content -------------------------------------------------------


def test_agent_roster_is_the_merged_set():
    assert {p.stem for p in agent_files()} == EXPECTED_AGENTS


def test_rule_roster_is_the_split_set():
    assert {p.stem for p in rule_files()} == EXPECTED_RULES


@pytest.mark.parametrize("path", agent_files(), ids=lambda p: p.stem)
def test_agent_frontmatter_meets_contract(path: Path):
    text = path.read_text()
    meta, _ = frontmatter.split(text)
    assert meta["name"] == path.stem  # presence: the parser found the block
    assert validate_agent_frontmatter(text, path.stem) == []


@pytest.mark.parametrize("path", rule_files(), ids=lambda p: p.stem)
def test_rule_frontmatter_meets_contract(path: Path):
    text = path.read_text()
    meta, _ = frontmatter.split(text)
    assert meta["description"]  # presence: the parser found the block
    assert validate_rule_frontmatter(text) == []


def test_every_rule_either_has_globs_is_always_or_is_on_request():
    modes = {}
    for path in rule_files():
        meta, _ = frontmatter.split(path.read_text())
        modes[path.stem] = (
            "always" if meta.get("always") else "globs" if meta.get("globs") else "request"
        )
    assert {"always", "globs", "request"} == set(modes.values()), modes
    assert modes["completion-protocol"] == "always"
    assert modes["testing"] == "globs"


def test_agents_md_has_no_frontmatter():
    text = AGENTS_MD.read_text()
    assert text.startswith("# ")
    assert frontmatter.split(text) == ({}, text)


@pytest.mark.parametrize("path", content_files(), ids=_rel)
def test_no_vendor_model_ids_or_private_ids(path: Path):
    text = path.read_text()
    assert text.strip()  # presence: the scan read real content
    assert scan_private(text) == []


def test_agents_md_indexes_every_rule_and_agent():
    text = AGENTS_MD.read_text()
    for stem in EXPECTED_RULES:
        assert f"`.agents/rules/{stem}.md`" in text, stem
    agents_section = text.split("**Agents**", 1)[1].split("\n## ", 1)[0]
    named = set(re.findall(r"`([a-z][a-z-]*)`", agents_section))
    assert named == EXPECTED_AGENTS


def test_delegation_rule_routes_to_every_agent():
    text = (RULES_DIR / "delegation.md").read_text()
    named = set(re.findall(r"`([a-z][a-z-]*)`", text))
    assert named >= EXPECTED_AGENTS


def test_rule_cross_references_resolve():
    ref = re.compile(r"`(?:\.agents/rules/)?([a-z][a-z0-9-]*)\.md`")
    seen = set()
    for path in content_files():
        for stem in ref.findall(path.read_text()):
            seen.add(stem)
            assert (RULES_DIR / f"{stem}.md").is_file(), f"{_rel(path)} cites {stem}.md"
    assert {"completion-protocol", "task-lifecycle", "evidence"} <= seen  # control


# --- the validators themselves ----------------------------------------------

GOOD_AGENT = """---
name: demo
description: Use for demos.
tools: [Read, Grep]
model: balanced
---
Body.
"""

GOOD_RULE = """---
description: A demo rule.
globs: ["src/**"]
always: false
---
Body.
"""


def test_validators_accept_known_good_inputs():
    assert frontmatter.split(GOOD_AGENT)[0]["name"] == "demo"
    assert validate_agent_frontmatter(GOOD_AGENT, "demo") == []
    assert validate_rule_frontmatter(GOOD_RULE) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda t: t.replace("model: balanced", "model: sonnet"), "is not a tier"),
        (lambda t: t.replace("model: balanced", "model: claude-x-1"), "is not a tier"),
        (lambda t: t.replace("name: demo\n", "name: demo\ncolor: red\n"), "unknown key 'color'"),
        (lambda t: t.replace("description: Use for demos.\n", ""), "missing key 'description'"),
        (lambda t: t.replace("name: demo", "name: other"), "!= file stem"),
        (lambda t: t.replace("name: demo", "name: Demo_X"), "not kebab-case"),
        (lambda t: t.replace("Use for demos.", "x" * 251), "description over 250"),
        (lambda t: t.replace("[Read, Grep]", "Read, Grep"), "not a list"),
        (lambda t: t.replace("[Read, Grep]", "[Read, grep]"), "unknown tool 'grep'"),
        (lambda t: t.split("---\n", 2)[2], "no frontmatter"),
    ],
)
def test_agent_validator_rejects(mutate, expected):
    errors = validate_agent_frontmatter(mutate(GOOD_AGENT), "demo")
    assert any(expected in e for e in errors), errors


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda t: t.replace("always: false", "alwaysApply: true"), "unknown key 'alwaysApply'"),
        (lambda t: t.replace("always: false", "always: yes-please"), "always is not a bool"),
        (lambda t: t.replace('globs: ["src/**"]', "globs: src/**"), "globs is not a list"),
        (lambda t: t.replace("description: A demo rule.\n", ""), "missing or empty"),
        (lambda t: t.replace("A demo rule.", "|\n  two\n  lines"), "not one line"),
    ],
)
def test_rule_validator_rejects(mutate, expected):
    errors = validate_rule_frontmatter(mutate(GOOD_RULE))
    assert any(expected in e for e in errors), errors


@pytest.mark.parametrize(
    "sample",
    [
        "model: " + "claude-" + "sonnet-4-5",
        "use " + "gpt-" + "4o-mini here",
        "pinned to " + "gemini-" + "2.5-pro",
        "model: " + "son" + "net",
        "channel " + "C0" + "12AB34CD",
        "see https://acme" + ".slack.com/archives/C0TEST/p1",
        "https://app." + "clickup.com/t/abc",
        "list " + "9012" + "34567890",
        "mail " + "someone@" + "acme.io",
    ],
)
def test_private_scan_flags_each_pattern(sample: str):
    assert scan_private(sample) != []


def test_private_scan_passes_placeholders_and_status_words():
    clean = (
        "UNVERIFIABLE DONE_WITH_CONCERNS CRITICAL C0TEST U0TEST "
        "alex@example.com 2026-11-27 path:line 160 chars"
    )
    assert scan_private(clean) == []  # absence-ok: the parametrized test above is the control
