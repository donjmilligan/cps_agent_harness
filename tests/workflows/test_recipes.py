"""Static checks on the goose recipes in .agents/recipes/.

Ported from goose_harness `recipes/tests/test_recipes.py`. The fan-out,
start-day, end-day and qa-check recipes are now goose bindings of the skills
of the same name, so their checks moved from "the recipe names these MCP
tools" to "the recipe points at its skill, and the skill holds the rule".
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path, PurePosixPath

import pytest
import yaml

from . import recipe_schema as rs

REPO = Path(__file__).resolve().parents[2]
AGENTS = REPO / ".agents"
RECIPES_DIR = AGENTS / "recipes"
SKILLS_DIR = AGENTS / "skills"
AGENTS_DIR = AGENTS / "agents"
EXPECTED_RECIPES = {
    "bmad-plan",
    "bmad-shard",
    "bmad-story",
    "fan-out",
    "start-day",
    "end-day",
    "qa-check",
}
SKILL_BACKED = {"fan-out", "start-day", "end-day", "qa-check"}
RECIPE_PATHS = sorted(RECIPES_DIR.glob("*.yaml"))

WRITE_TOOLS = {
    "cps_clickup__create_task",
    "cps_clickup__add_comment",
    "cps_clickup__update_task",
    "cps_clickup__set_status",
    "cps_slack__post_message",
    "cps_slack__reply",
    "cps_coord__worktree_create",
}


def load(name: str) -> tuple[dict, str]:
    text = (RECIPES_DIR / f"{name}.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text), text


def skill_text(name: str) -> str:
    return (SKILLS_DIR / name / "SKILL.md").read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def validate_text(text: str, recipe_dir: Path = RECIPES_DIR) -> list[str]:
    return rs.validate_recipe(yaml.safe_load(text), text, recipe_dir)


def test_every_expected_recipe_exists_and_nothing_else():
    assert {p.stem for p in RECIPE_PATHS} == EXPECTED_RECIPES


@pytest.mark.parametrize("path", RECIPE_PATHS, ids=lambda p: p.stem)
def test_recipe_is_valid(path):
    text = path.read_text(encoding="utf-8")
    document = yaml.safe_load(text)
    assert document["title"] and document["description"]
    assert rs.validate_recipe(document, text, path.parent) == []


@pytest.mark.parametrize("path", RECIPE_PATHS, ids=lambda p: p.stem)
def test_recipe_declares_exactly_the_parameters_it_uses(path):
    text = path.read_text(encoding="utf-8")
    declared = {p["key"] for p in yaml.safe_load(text).get("parameters", [])}
    used, errors = rs.template_variables(text)
    assert errors == []
    assert declared, "every recipe takes at least one parameter"
    assert used - rs.BUILT_IN_PARAMS == declared


# --- skill-backed recipes: one procedure, in the skill ------------------------


@pytest.mark.parametrize("name", sorted(SKILL_BACKED))
def test_skill_backed_recipe_reads_its_skill_and_the_skill_exists(name):
    document, text = load(name)
    instructions = document["instructions"]
    pointer = f"{{{{recipe_dir}}}}/../skills/{name}/SKILL.md"
    assert pointer in instructions
    assert f"load the `{name}` skill by name" in flat(instructions)
    assert "stop and say so" in instructions
    # The pointer resolves from the source layout: recipes/ and skills/ are siblings.
    assert (RECIPES_DIR / ".." / "skills" / name / "SKILL.md").resolve().is_file()
    assert "recipe_dir" in rs.template_variables(text)[0]


@pytest.mark.parametrize("name", sorted(SKILL_BACKED))
def test_skill_backed_recipe_stays_a_thin_binding(name):
    # Guard against the recipe growing back into a second copy of the skill.
    document, _ = load(name)
    recipe_lines = len(document["instructions"].splitlines())
    skill_lines = len(skill_text(name).splitlines())
    assert recipe_lines < skill_lines / 2, (recipe_lines, skill_lines)


def test_fan_out_recipe_reads_the_brief_and_backends_too():
    document, _ = load("fan-out")
    for support in ("agent-brief.md", "backends.md"):
        assert f"{{{{recipe_dir}}}}/../skills/fan-out/{support}" in document["instructions"]
        assert (SKILLS_DIR / "fan-out" / support).is_file()


# Each recipe's delegate sources, exactly. A presence check, so the absence
# check inside validate_recipe (unknown persona) is not vacuous.
EXPECTED_SOURCES = {
    "bmad-plan": {"analyst", "pm", "architect"},
    "bmad-shard": {"po"},
    "bmad-story": {"sm", "implementer", "qa"},
    "fan-out": {"implementer", "qa", "regression", "security-reviewer"},
    "start-day": set(),
    "end-day": set(),
    "qa-check": set(),
}


@pytest.mark.parametrize("name", sorted(EXPECTED_SOURCES))
def test_delegate_sources_are_personas(name):
    _, text = load(name)
    sources = rs.source_references(text)
    assert sources == EXPECTED_SOURCES[name]
    assert sources <= rs.PERSONAS


# `goose run --max-turns` does not reach delegates, which otherwise run up to
# 1000 turns. Builders get 60, reviewers 30.
EXPECTED_MAX_TURNS = {
    "bmad-plan": {"analyst": 40, "pm": 40, "architect": 40},
    "bmad-shard": {"po": 60},
    "bmad-story": {"sm": 30, "implementer": 60, "qa": 30},
    "fan-out": {"implementer": 60, "qa": 30, "regression": 30, "security-reviewer": 30},
}


@pytest.mark.parametrize("name", sorted(EXPECTED_SOURCES))
def test_every_delegate_call_passes_its_turn_cap(name):
    _, text = load(name)
    calls = rs.delegate_max_turns(text)
    expected = EXPECTED_MAX_TURNS.get(name, {})
    assert {source for source, _ in calls} == set(expected)
    for source, cap in calls:
        assert cap == expected[source], (source, cap)
    assert rs.delegate_turn_cap_errors(text) == []


def test_bmad_plan_delegates_in_order_analyst_pm_architect():
    _, text = load("bmad-plan")
    order = [m.group(1) for m in rs.SOURCE_REF_RE.finditer(text)]
    assert order == ["analyst", "pm", "architect"]


# The bmad recipes still call MCP tools. Paired with validate_recipe's check
# that every reference is in the contract.
REQUIRED_TOOLS = {
    "bmad-shard": {"cps_clickup__list_tasks", "cps_clickup__create_task"},
    "bmad-story": {
        "cps_coord__worktree_create",
        "cps_coord__worktree_list",
        "cps_coord__claim_signals",
        "cps_coord__changed_paths",
        "cps_coord__verify_assertions",
        "cps_clickup__add_comment",
        "cps_clickup__set_status",
        "cps_clickup__list_statuses",
    },
}


@pytest.mark.parametrize("name", sorted(REQUIRED_TOOLS))
def test_recipe_references_its_contract_tools(name):
    _, text = load(name)
    refs = rs.tool_references(text)
    assert REQUIRED_TOOLS[name] <= refs
    assert rs.tool_reference_errors(text) == []


@pytest.mark.parametrize("name", sorted(SKILL_BACKED))
def test_skill_backed_recipes_call_no_mcp_tools(name):
    # They follow the skill's shell commands, so they work without the plugin.
    _, text = load(name)
    assert rs.tool_references(text) == set()
    assert rs.tool_references("x cps_coord__gen_hash y") == {
        "cps_coord__gen_hash"
    }


VERIFY_REF = "cps_coord__verify_assertions"
VERIFY_CALL_RE = re.compile(r"cps_coord__verify_assertions\(paths=[^()]*?,\s*repo=")


def test_recipe_tool_prefix_is_the_goose_plugin_the_adapter_renders():
    """The recipes call MCP tools as `<plugin>_<server>__<tool>`. The plugin is
    the one adapters/goose.toml renders, so its name, its install folder and the
    recipes' prefix must move together."""
    from cps_harness.renderers import goose as renderer

    assert renderer.PLUGIN["name"] == renderer.PLUGIN_NAME
    assert rs.PLUGIN_KEY_PREFIX == f"{renderer.PLUGIN_NAME}_"
    adapter = tomllib.loads((REPO / "adapters" / "goose.toml").read_text(encoding="utf-8"))
    plugin_targets = [
        e["target"] for e in adapter["global"] if e["kind"] == "render" and e["source"] == ".agents"
    ]
    assert plugin_targets == [f".agents/plugins/{renderer.PLUGIN_NAME}"]
    rendered = renderer.render(AGENTS, _plugin_ctx())
    servers = set(json.loads(rendered[PurePosixPath(".mcp.json")])["mcpServers"])
    called = set()
    for path in RECIPE_PATHS:
        for ref in rs.tool_references(path.read_text(encoding="utf-8")):
            key = ref.split("__", 1)[0]
            assert key.startswith(rs.PLUGIN_KEY_PREFIX), f"{path.name}: {ref}"
            called.add(key.removeprefix(rs.PLUGIN_KEY_PREFIX))
    assert called, "no recipe calls a plugin tool, so the prefix is untested"
    assert called <= servers


def _plugin_ctx():
    from cps_harness.context import RenderContext

    return RenderContext(repo_root=REPO, agents_dir=AGENTS, runtime="goose", scope="global")


def test_verify_assertions_is_always_called_with_the_worktree_as_repo():
    # Without repo, the repo-relative paths changed_paths returns resolve
    # against the MCP server's cwd, the session's directory.
    document, _ = load("bmad-story")
    instructions = document["instructions"]
    mentions = instructions.count(VERIFY_REF)
    assert mentions >= 1
    assert len(VERIFY_CALL_RE.findall(instructions)) == mentions


def test_start_day_writes_nothing():
    document, text = load("start-day")
    assert rs.tool_references(text) & WRITE_TOOLS == set()
    assert "**Write nothing.**" in document["instructions"]
    assert "- **Write nothing.**" in skill_text("start-day")
    assert "**Do not claim work.**" in skill_text("start-day")


def test_end_day_never_changes_a_status_or_merges():
    document, text = load("end-day")
    assert "cps_clickup__set_status" not in text
    assert "gh pr merge --" not in text
    for source in (document["instructions"], skill_text("end-day")):
        assert "**Never merge.**" in source
        assert "**Never change an item's status.**" in source
        assert "**Never delete without confirmation.**" in source


def test_bmad_story_status_change_follows_a_comment():
    _, text = load("bmad-story")
    comments = [m.start() for m in re.finditer(r"cps_clickup__add_comment", text)]
    statuses = [m.start() for m in re.finditer(r"cps_clickup__set_status", text)]
    assert comments and statuses
    assert comments[0] < statuses[0]
    assert "never set done or closed" in text.lower()


def test_fan_out_caps_concurrency_at_five_and_forbids_merges():
    document, text = load("fan-out")
    cap = next(p for p in document["parameters"] if p["key"] == "max_agents")
    assert int(cap["default"]) <= 5
    assert "**No merges and no PRs.**" in text
    assert "**Plan before any write.**" in text
    assert "**Rulings stop work.**" in text
    assert text.index("Present the plan and") < text.index("worktree add")
    assert text.index("worktree add") < text.index('delegate(source: "implementer"')


def test_fan_out_recipe_and_skill_agree_on_the_worktree_location():
    _, text = load("fan-out")
    assert "{{project_dir}}.wt/<slug>" in text
    assert "<repo-parent>/<repo>.wt/<slug>" in skill_text("fan-out")


def test_bmad_story_completion_protocol_schema():
    document, _ = load("bmad-story")
    schema = document["response"]["json_schema"]
    assert schema["properties"]["status"]["enum"] == [
        "DONE",
        "DONE_WITH_CONCERNS",
        "BLOCKED",
        "NEEDS_CONTEXT",
    ]
    assert {"status", "branch", "sha", "evidence"} <= set(schema["required"])
    evidence = set(schema["properties"]["evidence"]["required"])
    assert {"gate", "mutation", "verify_assertions", "qa"} <= evidence


def test_bmad_story_retry_runs_gate_and_verify_assertions_in_the_worktree():
    document, _ = load("bmad-story")
    commands = [c["command"] for c in document["retry"]["checks"]]
    assert len(commands) == 2
    assert all(c.startswith('cd "{{project_dir}}.wt/{{slug}}" && ') for c in commands)
    assert commands[0].endswith("{{gate_command}}")
    assert "{{harness_coord}} verify-assertions $files" in commands[1]
    assert "git diff --name-only --diff-filter=AM" in commands[1]


def test_interactive_recipes_have_no_response_schema():
    # goose injects a continuation message at every turn end until
    # final_output is called (ops_recipe.rs), so a recipe with
    # response.json_schema cannot pause for a human. These recipes pause.
    for name in EXPECTED_RECIPES - {"bmad-story"}:
        document, _ = load(name)
        assert "response" not in document, name
    document, _ = load("bmad-story")
    assert "json_schema" in document["response"]


def test_no_recipe_uses_sub_recipes_or_hardcodes_server_commands():
    assert RECIPE_PATHS
    for path in RECIPE_PATHS:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert "sub_recipes" not in document, path.stem
        assert "extensions" not in document, path.stem


# --- the fan-out skill's coordination backends -------------------------------

BACKENDS = ("local", "github", "slack+clickup")


def test_fan_out_config_example_parses_and_names_every_backend():
    config = tomllib.loads((SKILLS_DIR / "fan-out" / "config.example.toml").read_text())
    assert config["backend"] == "local"
    assert 1 <= config["max_agents"] <= 10
    assert config["approval"] == "per-write"
    assert {"local", "github", "slack", "clickup", "gates"} <= set(config)
    # Placeholders only: every id-like value is a <placeholder>.
    assert config["slack"]["claim_channel"].startswith("<")
    assert config["clickup"]["list"].startswith("<")


def test_fan_out_backends_doc_covers_every_backend_and_operation():
    text = (SKILLS_DIR / "fan-out" / "backends.md").read_text(encoding="utf-8")
    for backend in BACKENDS:
        assert f"## `{backend}`" in text, backend
    for operation in ("Read claims", "Claim", "Batch header", "Complete", "Release"):
        assert f"**{operation}" in text, operation
    skill = skill_text("fan-out")
    for backend in BACKENDS:
        assert f"`{backend}`" in skill, backend


def test_fan_out_github_backend_comments_before_it_labels():
    text = (SKILLS_DIR / "fan-out" / "backends.md").read_text(encoding="utf-8")
    github = text[text.index("## `github`") : text.index("## `slack+clickup`")]
    assert github.index("gh issue comment") < github.index("gh issue edit")
    assert "Never close the issue" in github


def test_fan_out_skill_keeps_the_method_core():
    skill = flat(skill_text("fan-out"))
    for phrase in (
        "EnterPlanMode",
        "git -C <repo> ls-remote --heads origin",
        "git -C <repo> worktree list",
        "Find overlaps by file",
        "rolling pool",
        "Continuous run",
        "agent-brief.md",
        "Re-run a mutation",
        "Questions never stop the run.",
        "No merges, and no PRs unless the human asks for them.",
        "<repo-parent>/<repo>.wt/<slug>",
        "Never use a runtime feature that nests the worktree inside the repo",
        "SendMessage",
        "Sequential fallback",
        "summon",
    ):
        assert phrase in skill, phrase


# --- cross-slice checks: run once the sibling slices are in the same tree ----


def _frontmatter_name(path: Path) -> str | None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return None
    meta = yaml.safe_load(text.split("---", 2)[1])
    return meta.get("name") if isinstance(meta, dict) else None


def _agent_files() -> list[Path]:
    files = sorted(AGENTS_DIR.glob("*.md")) if AGENTS_DIR.is_dir() else []
    if not files:
        pytest.skip(".agents/agents/ has no agents yet (slice 5 not merged)")
    return files


def test_personas_exist_as_agent_files_when_present():
    names = {_frontmatter_name(p) for p in _agent_files()}
    assert rs.PERSONAS <= names


def _mcp_tool_names(root: Path) -> set[str]:
    names = set()
    for path in root.rglob("*.py"):
        if ".venv" in path.parts or "tests" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for deco in node.decorator_list:
                    target = deco.func if isinstance(deco, ast.Call) else deco
                    if isinstance(target, ast.Attribute) and target.attr == "tool":
                        names.add(node.name)
    return names


SERVER_ROOTS = {
    "coord": ("tools/coord/src", "coord/src"),
    "clickup": ("clients/clickup/src",),
    "slack": ("clients/slack/src",),
}


@pytest.mark.parametrize("ext", sorted(SERVER_ROOTS))
def test_contract_matches_the_real_mcp_server_when_present(ext):
    roots = [REPO / r for r in SERVER_ROOTS[ext] if (REPO / r).is_dir()]
    if not roots:
        pytest.skip(f"no {ext} server in this tree (slice 7 not merged)")
    names = _mcp_tool_names(roots[0])
    if not names:
        pytest.skip(f"{roots[0]} defines no MCP tools (CLI only)")
    assert names == rs.CONTRACT_TOOLS[ext]


def _step(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find("\n  ## ", start + len(heading))
    return text[start : end if end != -1 else len(text)]


def _persona(name: str) -> str:
    path = AGENTS_DIR / f"{name}.md"
    if not path.is_file():
        pytest.skip(f".agents/agents/{name}.md is not in this tree (slice 5 not merged)")
    return path.read_text(encoding="utf-8")


def test_bmad_story_implementer_brief_and_persona_agree_on_the_story_file():
    """The brief once said touch only the listed files, while the persona had
    implementer set Status and fill the Dev record in the story file."""
    _, text = load("bmad-story")
    brief = flat(_step(text, "## Step 2: implementer builds"))
    assert "Touch only the files the story lists, plus the story file itself" in brief
    assert "only its Status: line and its Dev record" in brief
    persona = flat(_persona("implementer"))
    assert (
        "the story file is always in scope, but only its `Status:` line and its Dev record"
        in persona
    )


def test_bmad_story_qa_mutation_runs_in_a_throwaway_worktree():
    """The brief once said read-only, then asked for a mutation. The mutation
    now runs in a throwaway worktree that is never pushed."""
    _, text = load("bmad-story")
    brief = flat(_step(text, "## Step 3: qa reviews"))
    assert "This is read-only: do not edit or commit" not in brief
    assert (
        "cps_coord__worktree_create(slug=qa-{{slug}}, branch=qa/{{slug}}, "
        "base=origin/{{branch}}, repo={{project_dir}})"
    ) in brief
    assert "Never push qa/{{slug}}" in brief
    assert "worktree remove --force {{project_dir}}.wt/qa-{{slug}}" in brief
    assert "branch -D qa/{{slug}}" in brief
    persona = flat(_persona("qa"))
    assert "Never push the QA branch" in persona


def test_start_day_has_a_repo_local_task_source_when_every_backend_is_off():
    """With Slack and ClickUp both off, start-day once had nothing to rank and
    answered "Cannot recommend a specific task" while a `Status: Ready` story
    sat in docs/stories/."""
    skill = skill_text("start-day")
    step = flat(skill[skill.index("## 5. Recommend one task") : skill.index("## Output")])
    assert "<repo>/docs/stories/" in step
    assert "Repo-local stories (always on)" in step
    assert "Status:[*_ ]*Ready" in step
    assert step.index("docs/stories/") < step.index("Rank by")
    document, _ = load("start-day")
    assert "{{project_dir}}/docs/stories/*.md" in document["instructions"]
    assert "`Status: Ready`" in document["instructions"]


# --- validator self-tests: each guard goes red on a broken recipe -----------

GOOD = """\
version: 1.0.0
title: t
description: d
parameters:
  - key: who
    input_type: string
    requirement: required
    description: x
instructions: |
  Hello {{who}}. Use cps_coord__gen_hash and delegate(source: "implementer", max_turns: 60).
"""


def test_validator_accepts_the_good_fixture():
    assert validate_text(GOOD) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda t: t + "subrecipes: []\n", "recipe: unknown key 'subrecipes'"),
        (lambda t: t + "settings:\n  max_turn: 3\n", "settings: unknown key 'max_turn'"),
        (lambda t: t.replace("title: t\n", ""), "recipe: missing required key 'title'"),
        (lambda t: t.replace("version: 1.0.0\n", ""), "recipe: missing required key 'version'"),
        (
            lambda t: t.replace("Hello {{who}}", "Hello {{who}} {{where}}"),
            "{{where}} is used but not declared",
        ),
        (lambda t: t.replace("Hello {{who}}", "Hello"), "'who' is declared but never used"),
        (
            lambda t: t.replace("cps_coord__gen_hash", "cps_coord__gen_hashes"),
            "cps_coord__gen_hashes is not in the MCP",
        ),
        (
            lambda t: t.replace("cps_coord__gen_hash", "github__create_pr"),
            "github__create_pr is not in the MCP",
        ),
        (
            lambda t: t.replace('source: "implementer"', 'source: "developer"'),
            "source 'developer' is not one",
        ),
        (lambda t: t.replace(", max_turns: 60", ""), "source 'implementer' passes no max_turns"),
        (lambda t: t.replace("max_turns: 60", "max_turns: 0"), "max_turns must be at least 1"),
        (
            lambda t: t.replace(
                'delegate(source: "implementer", max_turns: 60)',
                'delegate(working_dir: "x", source: "implementer", max_turns: 60)',
            ),
            "call opens with 'working_dir'",
        ),
        (
            lambda t: t.replace(
                'delegate(source: "implementer", max_turns: 60)',
                'delegate(source: "implementer", max_turns: 60) and '
                'delegate(resume: "<id>", max_turns: 5, instructions: "x")',
            ),
            "resume accepts only instructions",
        ),
        (
            lambda t: t.replace("requirement: required", "requirement: optional"),
            "optional parameter needs a default",
        ),
        (lambda t: t.replace("input_type: string", "input_type: text"), "input_type 'text'"),
        (
            lambda t: t.replace("Hello", "Hello {% if who %}x{% endif %}"),
            "minijinja block/comment syntax",
        ),
        (lambda t: t.replace("Hello", "Hello ${#arr}"), "minijinja block/comment syntax"),
        (
            lambda t: t.replace("Hello {{who}}", "Hello {{who}} {{ who.name }}"),
            "unsupported expression",
        ),
        (
            lambda t: (
                t
                + "retry:\n  max_retries: 0\n  checks:\n    - type: shell\n      command: 'true'\n"
            ),
            "retry.max_retries: must be an integer greater than 0",
        ),
        (
            lambda t: (
                t
                + "retry:\n  max_retries: 1\n  checks:\n    - type: python\n      command: 'true'\n"
            ),
            "type 'python'",
        ),
        (
            lambda t: (
                t + "response:\n  json_schema:\n    type: object\n    required: [a]\n"
                "    properties: {}\n"
            ),
            "required 'a' is not a declared property",
        ),
        (
            lambda t: t + "sub_recipes:\n  - name: x\n    path: missing.yaml\n",
            "path 'missing.yaml' does not exist",
        ),
        (
            lambda t: t + "extensions:\n  - type: stdio\n    name: x\n    cmd: y\n",
            "missing required key 'args'",
        ),
    ],
)
def test_validator_rejects_mutation(mutate, expected):
    errors = validate_text(mutate(GOOD))
    assert any(expected in e for e in errors), errors


@pytest.mark.parametrize("check_type", ["shell", "Shell"])
def test_validator_accepts_the_shell_alias(check_type):
    text = (
        GOOD
        + f"retry:\n  max_retries: 1\n  checks:\n    - type: {check_type}\n      command: 'true'\n"
    )
    assert validate_text(text) == []


def test_validator_accepts_an_existing_sub_recipe_with_extensions(tmp_path):
    (tmp_path / "child.yaml").write_text("x: 1\n")
    text = GOOD + (
        "extensions:\n  - type: platform\n    name: developer\n"
        "sub_recipes:\n  - name: child\n    path: child.yaml\n"
    )
    assert validate_text(text, tmp_path) == []
    missing_ext = GOOD + "sub_recipes:\n  - name: child\n    path: child.yaml\n"
    assert any("session gets only summon" in e for e in validate_text(missing_ext, tmp_path))


def test_validator_reads_a_recipe_nested_under_a_recipe_key():
    nested = "recipe:\n" + "".join(f"  {line}\n" for line in GOOD.splitlines())
    assert validate_text(nested) == []
    assert any("unknown key 'bogus'" in e for e in validate_text(nested + "  bogus: 1\n"))
