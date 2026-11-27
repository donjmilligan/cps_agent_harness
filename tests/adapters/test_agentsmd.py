"""adapters/agentsmd.toml: one root AGENTS.md link and nothing else."""

from __future__ import annotations

from pathlib import PurePosixPath

from _helpers_anthropic_openai import (
    AGENTS,
    assert_golden,
    entries_snapshot,
    load_adapter,
    validate_adapter,
)

RUNTIME = "agentsmd"


def test_toml_matches_contract():
    validate_adapter(RUNTIME, load_adapter(RUNTIME))


def test_entries_golden():
    snap = entries_snapshot(load_adapter(RUNTIME))
    assert_golden(RUNTIME, "entries", {PurePosixPath("entries.json"): snap})


def test_only_the_root_agents_md_link():
    data = load_adapter(RUNTIME)
    assert data["project"] == [
        {
            "kind": "link-file",
            "source": ".agents/AGENTS.md",
            "target": "AGENTS.md",
            "when": "exists",
        }
    ]
    assert "global" not in data


def test_source_exists_in_fixture_and_has_no_frontmatter():
    text = (AGENTS / "AGENTS.md").read_text(encoding="utf-8")
    assert not text.startswith("---")
