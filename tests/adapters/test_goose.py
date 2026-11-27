"""adapters/goose.toml and renderers/goose.py against the shared fixture.

goose opens agent, recipe, check and skill files with O_NOFOLLOW, so the adapter must
never make a symlinked file, and must not link skills per item (see goose.toml).
"""

from __future__ import annotations

import json

from _helpers_cli import check_golden, contract_errors, entries, load, render_all

from cps_harness import frontmatter

NAME = "goose"


def test_toml_matches_contract():
    assert contract_errors(NAME, load(NAME)) == []


def test_render_matches_golden():
    check_golden(NAME)


def test_no_entry_is_link_file():
    kinds = [e["kind"] for _, e in entries(load(NAME))]
    assert "link-file" not in kinds
    assert {"copy", "render", "link-dir"} <= set(kinds)


def test_link_dir_only_for_whole_goose_only_folders():
    links = [(s, e) for s, e in entries(load(NAME)) if e["kind"] == "link-dir"]
    assert [(s, e["target"]) for s, e in links] == [("global", ".config/goose/skills")]
    assert all("mode" not in e for _, e in links)


def test_copies_mirror_install_sh_targets():
    copies = {e["source"]: e for _, e in entries(load(NAME)) if e["kind"] == "copy"}
    assert copies[".agents/recipes"]["target"] == ".agents/recipes"
    assert copies[".agents/checks"]["target"] == ".config/goose/checks"
    assert copies[".agents/recipes"]["mode"] == copies[".agents/checks"]["mode"] == "dir-per-item"


def test_rendered_agents_drop_model_tier():
    out = render_all(NAME, load(NAME))
    for key in ("project/.goose/agents/reviewer.md", "global/.agents/agents/reviewer.md"):
        meta, _ = frontmatter.split(out[key])
        assert meta == {
            "name": "reviewer",
            "description": "Reviews a diff for correctness bugs. Use after any non-trivial change.",
        }


def test_plugin_hooks_translate_matcher_and_carry_mcp():
    out = render_all(NAME, load(NAME))
    hooks = json.loads(out["global/.agents/plugins/cps/hooks/hooks.json"])["hooks"]
    assert hooks["PreToolUse"][0]["matcher"] == "^(developer__)?(shell)$"
    assert set(hooks) == {"PreToolUse", "SessionStart"}
    mcp = json.loads(out["global/.agents/plugins/cps/.mcp.json"])
    assert list(mcp["mcpServers"]) == ["coord"]
    assert json.loads(out["global/.agents/plugins/cps/plugin.json"])["name"] == "cps"
