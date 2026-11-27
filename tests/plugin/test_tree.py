"""Writing the output: never into a foreign folder, prune only what cps wrote."""

from __future__ import annotations

from pathlib import PurePosixPath

import pytest
from _helpers import fixture_repo, run, write

from cps_harness.plugin.tree import Tree, TreeError, write_tree


def test_refuses_a_non_empty_folder_without_a_marker(tmp_path, capsys):
    repo = fixture_repo(tmp_path)
    out = tmp_path / "out"
    keep = write(out / "mine.txt", "hand-written\n")
    code, _, err = run(capsys, "plugin", "build", str(repo), "--out", str(out), "--name", "demo")
    assert code == 2
    assert "refusing to write into a folder cps did not create" in err
    assert keep.read_text() == "hand-written\n"
    assert not (out / ".claude-plugin").exists()


def test_rebuild_prunes_files_the_source_no_longer_has(tmp_path, capsys):
    repo = fixture_repo(tmp_path)
    out = tmp_path / "out"
    args = ("plugin", "build", str(repo), "--out", str(out), "--name", "demo")
    assert run(capsys, *args)[0] == 0
    assert (out / "commands" / "qa-check.md").is_file()
    (repo / ".agents" / "commands" / "qa-check.md").unlink()
    code, stdout, _ = run(capsys, *args)
    assert code == 0
    assert "removed commands/qa-check.md (no longer built)" in stdout
    assert not (out / "commands").exists()
    assert (out / "agents" / "reviewer.md").is_file()


def test_rebuild_keeps_files_it_did_not_write(tmp_path):
    out = tmp_path / "out"
    first = Tree()
    first.add("a.txt", "a")
    write_tree(out, first)
    write(out / "extra.txt", "user file\n")
    second = Tree()
    second.add("b.txt", "b")
    assert write_tree(out, second) == [PurePosixPath("a.txt")]
    assert (out / "extra.txt").read_text() == "user file\n"
    assert (out / "b.txt").read_text() == "b"


def test_out_inside_agents_is_refused(tmp_path, capsys):
    repo = fixture_repo(tmp_path)
    out = repo / ".agents" / "built"
    code, _, err = run(capsys, "plugin", "build", str(repo), "--out", str(out), "--name", "demo")
    assert code == 2
    assert "inside .agents/" in err
    assert not out.exists()


@pytest.mark.parametrize("bad", ["../x", "/abs", ""])
def test_tree_paths_stay_inside_the_root(bad):
    with pytest.raises(TreeError):
        Tree().add(bad, "x")


def test_missing_agents_folder_exits_2(tmp_path, capsys):
    code, _, err = run(capsys, "plugin", "build", str(tmp_path), "--name", "demo")
    assert code == 2
    assert "no .agents/ folder" in err
