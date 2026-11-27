"""Every command, skill, check and recipe in .agents/ meets docs/adapter-contract.md.

Also checks the links between them (a command or skill that names a skill
names one that exists), and that nothing published carries a Slack or ClickUp
id or an email address.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from cps_harness import frontmatter

REPO = Path(__file__).resolve().parents[2]
AGENTS = REPO / ".agents"
COMMANDS = sorted((AGENTS / "commands").glob("*.md"))
SKILL_DIRS = sorted(p for p in (AGENTS / "skills").iterdir() if p.is_dir())
CHECKS = sorted((AGENTS / "checks").glob("*.md"))
RECIPES = sorted((AGENTS / "recipes").glob("*.yaml"))

KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
# "the `fan-out` skill", "`qa-check` skill", or a path into a skill folder.
SKILL_NAME_REF = re.compile(r"`([a-z0-9-]+)` skill\b")
SKILL_PATH_REF = re.compile(r"\bskills/([a-z0-9-]+)/SKILL\.md\b")
AGENT_NAME_REF = re.compile(r"`([a-z0-9-]+)` agent\b")


def _ids(paths):
    return [p.stem if p.is_file() else p.name for p in paths]


def parse(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.name}: no YAML frontmatter"
    return frontmatter.split(text)


def skill_refs(text: str) -> set[str]:
    return set(SKILL_NAME_REF.findall(text)) | set(SKILL_PATH_REF.findall(text))


def existing_skills() -> set[str]:
    return {p.name for p in SKILL_DIRS if (p / "SKILL.md").is_file()}


def test_the_tree_is_populated():
    # Positive control for every parametrized test below: an empty glob
    # would make them all pass by collecting nothing.
    assert len(COMMANDS) >= 10
    assert len(SKILL_DIRS) >= 14
    assert len(CHECKS) >= 4
    assert len(RECIPES) >= 7


# --- commands ----------------------------------------------------------------


@pytest.mark.parametrize("path", COMMANDS, ids=_ids(COMMANDS))
def test_command_frontmatter(path):
    meta, body = parse(path)
    assert isinstance(meta.get("description"), str) and meta["description"].strip()
    if "argument-hint" in meta:
        assert isinstance(meta["argument-hint"], str) and meta["argument-hint"].strip()
        assert "$ARGUMENTS" in body, "takes arguments but never passes them on"
    assert KEBAB.match(path.stem)
    assert body.strip()


@pytest.mark.parametrize("path", COMMANDS, ids=_ids(COMMANDS))
def test_command_names_a_skill_that_exists(path):
    _, body = parse(path)
    refs = skill_refs(body)
    assert refs, f"{path.name} names no skill; the procedure belongs in one"
    missing = refs - existing_skills()
    assert not missing, f"{path.name} names missing skill(s): {sorted(missing)}"


@pytest.mark.parametrize("path", COMMANDS, ids=_ids(COMMANDS))
def test_command_stays_thin(path):
    # The procedure lives in the skill; a command that grows past this is a
    # second copy waiting to drift.
    _, body = parse(path)
    assert len(body.strip().splitlines()) <= 30


# --- skills ------------------------------------------------------------------


@pytest.mark.parametrize("folder", SKILL_DIRS, ids=_ids(SKILL_DIRS))
def test_skill_frontmatter(folder):
    path = folder / "SKILL.md"
    assert path.is_file(), f"{folder.name}/ has no SKILL.md"
    meta, body = parse(path)
    # Agent Skills standard: name is lowercase kebab, at most 64 characters,
    # and equals the folder; description is at most 1024 characters.
    assert meta.get("name") == folder.name
    assert KEBAB.match(meta["name"]) and len(meta["name"]) <= 64
    description = meta.get("description")
    assert isinstance(description, str) and description.strip()
    assert len(description) <= 1024
    assert body.strip()


@pytest.mark.parametrize("folder", SKILL_DIRS, ids=_ids(SKILL_DIRS))
def test_skill_cross_references_resolve(folder):
    text = "".join(p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md")))
    missing = skill_refs(text) - existing_skills()
    assert not missing, f"{folder.name} names missing skill(s): {sorted(missing)}"


@pytest.mark.parametrize("folder", SKILL_DIRS, ids=_ids(SKILL_DIRS))
def test_skill_supporting_files_are_referenced_from_the_skill(folder):
    # A skill is linked or copied as a whole folder; a supporting file the
    # SKILL.md never names is dead weight a runtime will never load.
    text = (folder / "SKILL.md").read_text(encoding="utf-8")
    for extra in sorted(folder.iterdir()):
        if extra.name != "SKILL.md":
            assert f"`{extra.name}`" in text, f"{folder.name}/SKILL.md never names {extra.name}"


def test_skills_and_commands_are_runtime_neutral():
    # Runtime-specific paths make a skill work in one runtime only.
    pattern = re.compile(r"\.(claude|codex|cursor|gemini|goose)/(skills|agents|rules|commands)/")
    for path in [*COMMANDS, *AGENTS.glob("skills/*/*.md")]:
        hits = pattern.findall(path.read_text(encoding="utf-8"))
        assert not hits, f"{path.relative_to(REPO)}: {hits}"


def test_named_agents_exist_when_agents_are_present():
    agents_dir = AGENTS / "agents"
    present = {p.stem for p in agents_dir.glob("*.md")} if agents_dir.is_dir() else set()
    if not present:
        pytest.skip(".agents/agents/ has no agents yet (slice 5 not merged)")
    named = set()
    for path in [*COMMANDS, *AGENTS.glob("skills/*/*.md")]:
        named |= set(AGENT_NAME_REF.findall(path.read_text(encoding="utf-8")))
    assert named
    assert named <= present, f"named but missing: {sorted(named - present)}"


# --- checks ------------------------------------------------------------------


@pytest.mark.parametrize("path", CHECKS, ids=_ids(CHECKS))
def test_check_frontmatter(path):
    meta, body = parse(path)
    assert meta.get("name") == path.stem
    assert isinstance(meta.get("description"), str) and meta["description"].strip()
    if "severity-default" in meta:
        assert meta["severity-default"] in {"low", "medium", "high"}
    assert body.strip()


# --- recipes -----------------------------------------------------------------


@pytest.mark.parametrize("path", RECIPES, ids=_ids(RECIPES))
def test_recipe_parses_and_has_title_description_and_instructions(path):
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    assert isinstance(document.get("title"), str) and document["title"].strip()
    assert isinstance(document.get("description"), str) and document["description"].strip()
    assert any(
        isinstance(document.get(key), str) and document[key].strip()
        for key in ("instructions", "prompt")
    )
    assert path.stem == path.stem.lower() and KEBAB.match(path.stem)


# --- nothing private in published files --------------------------------------

LEAK_PATTERNS = {
    # Slack ids: channel (C), group (G), DM (D), user (U, W), team (T). 9-12
    # uppercase alphanumerics, at least two of them digits.
    "slack id": re.compile(r"\b[CDGTUW](?=(?:[A-Z]*\d){2})[A-Z0-9]{8,11}\b"),
    "slack link": re.compile(r"https://[a-z0-9-]+\.slack\.com/"),
    # ClickUp: numeric list, folder, space and team ids, task links, and the
    # task id shape (9-10 lowercase alphanumerics, at least four digits and
    # two letters).
    "clickup numeric id": re.compile(r"\b9\d{8,11}\b"),
    "clickup task id": re.compile(
        r"\b(?=[a-z0-9]{9,10}\b)(?=(?:[a-z]*\d){4})(?=(?:\d*[a-z]){2})[a-z0-9]{9,10}\b"
    ),
    "clickup link": re.compile(r"app\.clickup\.com/"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
}
SCANNED = sorted(
    p
    for root in (AGENTS, REPO / "templates", REPO / "docs" / "import-map")
    if root.is_dir()
    for p in root.rglob("*")
    if p.is_file() and p.suffix in {".md", ".yaml", ".yml", ".toml", ".json", ".txt"}
)


def leaks(text: str) -> list[tuple[str, str]]:
    return [(kind, m.group(0)) for kind, rx in LEAK_PATTERNS.items() for m in rx.finditer(text)]


def test_scan_covers_the_published_tree():
    names = {p.name for p in SCANNED}
    assert {"SKILL.md", "fan-out.md", "fan-out.yaml", "config.example.toml"} <= names


@pytest.mark.parametrize("path", SCANNED, ids=[str(p.relative_to(REPO)) for p in SCANNED])
def test_no_slack_or_clickup_ids_or_emails(path):
    assert leaks(path.read_text(encoding="utf-8")) == []


# The detector's own fixtures are assembled from parts, so this file holds no
# id-shaped string a scanner of its own would flag.
_SLACK = "C0" + "AB12CD3E"
_CLICKUP_TASK = "z8" + "q1234ab"
_CLICKUP_LIST = "90" + "1234567"
_EMAIL = "someone" + "@" + "example.org"


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (f"post to {_SLACK} now", "slack id"),
        ("see https://acme" + ".slack.com/archives/x", "slack link"),
        (f"list {_CLICKUP_LIST}", "clickup numeric id"),
        (f"task {_CLICKUP_TASK}", "clickup task id"),
        ("task " + "k7m24" + "68xyz", "clickup task id"),
        ("https://app" + ".clickup.com/t/x", "clickup link"),
        (f"mail {_EMAIL}", "email"),
    ],
)
def test_leak_detector_flags_each_shape(text, kind):
    assert kind in {k for k, _ in leaks(text)}


@pytest.mark.parametrize(
    "text",
    [
        "DONE_WITH_CONCERNS and NEEDS_CONTEXT",
        "CONTRIBUTING and CHANGELOG and SHA256",
        "sha256sum and d9bd400 and fo-1a2b",
        'claim_channel = "<channel-id>" and list = "<list-id>"',
        "gh pr list --author @me",
        "uv run pytest -q && uv run ruff check",
    ],
)
def test_leak_detector_passes_ordinary_text(text):
    assert leaks(text) == []
