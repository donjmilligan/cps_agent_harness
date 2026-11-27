"""The four conditions: what each source tree and rendered workspace holds."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

import pytest
from evalkit import write

from cps_harness.eval import conditions as c

P = PurePosixPath
SKILL = P("skills/greet/SKILL.md")
DEFECT = c.Defect("skills/greet/SKILL.md", "Say hello back.", "Say goodbye instead.")


def test_the_source_tree_leaves_out_evals_caches_and_local_files(repo):
    write(repo / ".agents/config/fan-out.local.toml", "x = 1\n")
    tree = c.source_tree(repo / ".agents")
    assert SKILL in tree
    assert P("AGENTS.md") in tree
    assert P("rules/core.md") in tree
    assert not [p for p in tree if p.parts[0] == "evals"]  # absence-ok: SKILL present above
    assert not [p for p in tree if "__pycache__" in p.parts or ".local." in p.name]


def test_the_source_tree_refuses_a_symlink(repo):
    os.symlink(repo / ".agents/AGENTS.md", repo / ".agents/rules/linked.md")
    with pytest.raises(c.ConditionError, match="a symlink"):
        c.source_tree(repo / ".agents")


def test_none_has_no_tree_and_real_is_the_source(repo):
    tree = c.source_tree(repo / ".agents")
    assert c.condition_tree(tree, "none", None, "x") is None
    assert c.condition_tree(tree, "real", None, "x") == tree


def test_placebo_keeps_paths_sizes_and_frontmatter_and_swaps_every_body(repo):
    tree = c.source_tree(repo / ".agents")
    placebo = c.condition_tree(tree, "placebo", None, "x")
    assert sorted(placebo) == sorted(tree)
    assert {p: len(v) for p, v in placebo.items()} == {p: len(v) for p, v in tree.items()}
    assert c.frontmatter_of(placebo[SKILL]) == c.frontmatter_of(tree[SKILL])
    assert c.frontmatter_of(placebo[SKILL]).startswith(b"---\nname: greet\n")
    for rel in tree:
        if rel.suffix == ".md":
            assert placebo[rel] != tree[rel], rel
            body = placebo[rel][len(c.frontmatter_of(placebo[rel])) :]
            assert body == c.filler(len(body)), rel
    assert b"Say hello back." not in placebo[SKILL]
    assert placebo[P("hooks/hooks.json")] == tree[P("hooks/hooks.json")]  # not Markdown


def test_filler_is_exactly_the_requested_size():
    for size in (0, 1, 17, 500, 4096):
        assert len(c.filler(size)) == size


def test_seeded_defect_changes_exactly_one_file_once(repo):
    tree = c.source_tree(repo / ".agents")
    seeded = c.condition_tree(tree, "seeded-defect", DEFECT, "greet-fires")
    changed = [p for p in tree if seeded[p] != tree[p]]
    assert changed == [SKILL]
    assert b"Say goodbye instead." in seeded[SKILL]
    assert b"Say hello back." not in seeded[SKILL]


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        (c.Defect("skills/greet/SKILL.md", "not there", "x"), "occurs 0 times"),
        (c.Defect("skills/greet/SKILL.md", "e", "x"), "not exactly once"),
        (c.Defect("skills/nope/SKILL.md", "x", "y"), "is not in the tree"),
        (c.Defect("skills/greet/SKILL.md", "Say hello back.", "Say hello back."), "equals"),
    ],
)
def test_a_defect_that_does_not_apply_exactly_once_is_refused(repo, defect, message):
    tree = c.source_tree(repo / ".agents")
    with pytest.raises(c.ConditionError, match=message):
        c.condition_tree(tree, "seeded-defect", defect, "greet-fires")


def test_seeded_defect_without_a_defect_is_refused(repo):
    with pytest.raises(c.ConditionError, match="needs a defect"):
        c.condition_tree(c.source_tree(repo / ".agents"), "seeded-defect", None, "greet-fires")


def test_the_real_workspace_is_rendered_through_the_codex_adapter(repo, tmp_path):
    files = c.render_workspace(repo, "codex", tmp_path / "ws")
    assert files[P("AGENTS.md")] == (repo / ".agents/AGENTS.md").read_bytes()  # a copy, not a link
    assert files[P(".agents/skills/greet/SKILL.md")] == (repo / ".agents" / SKILL).read_bytes()
    helper = files[P(".codex/agents/helper.toml")].decode()
    assert 'name = "helper"' in helper
    assert 'model_reasoning_effort = "low"' in helper  # tier fast, by the codex renderer
    # Hooks and MCP are left out of the render (module docstring).
    assert P(".codex/hooks.json") not in files
    assert P(".codex/config.toml") not in files
    assert not [p for p in files if "evals" in p.parts]  # absence-ok: AGENTS.md present above


def test_the_placebo_workspace_renders_the_neutral_sources(repo, tmp_path):
    placebo = c.placebo(c.source_tree(repo / ".agents"))
    c.write_tree(placebo, tmp_path / "src" / ".agents")
    files = c.render_workspace(tmp_path / "src", "codex", tmp_path / "ws")
    real = c.render_workspace(repo, "codex", tmp_path / "ws")
    assert sorted(files) == sorted(real)
    assert len(files[P("AGENTS.md")]) == len(real[P("AGENTS.md")])
    assert files[P("AGENTS.md")] != real[P("AGENTS.md")]
    assert "This paragraph is neutral" in files[P(".codex/agents/helper.toml")].decode()


def test_load_defects_reads_one_table_per_case(tmp_path):
    path = write(
        tmp_path / "d.toml",
        '[greet-fires]\nfile = "skills/greet/SKILL.md"\nfind = "a"\nreplace = "b"\n',
    )
    assert c.load_defects(path) == {"greet-fires": c.Defect("skills/greet/SKILL.md", "a", "b")}
    write(path, '[greet-fires]\nfile = "x"\nfind = "a"\n')
    with pytest.raises(c.ConditionError, match="exactly file, find and replace"):
        c.load_defects(path)
    with pytest.raises(c.ConditionError):
        c.load_defects(Path(tmp_path / "missing.toml"))
