"""Adapter loading, validation, detection, dedupe and conflicts."""

from __future__ import annotations

from pathlib import Path

import pytest

from cps_harness.adapters import AdapterError, is_detected, load_adapters, parse_adapter
from cps_harness.engine import ConflictError, build_plan, make_scope
from cps_harness.manifest import repo_manifest_path


def write(directory: Path, name: str, body: str) -> Path:
    path = directory / f"{name}.toml"
    path.write_text(body)
    return path


def scope_for(repo: Path):
    return make_scope("project", repo, repo, repo_manifest_path(repo))


def test_loads_the_test_adapters(adapters_dir: Path):
    adapters = {a.name: a for a in load_adapters(adapters_dir)}
    assert set(adapters) == {"alpha", "beta"}
    alpha = adapters["alpha"]
    assert alpha.display == "Alpha"
    assert [s.kind for s in alpha.specs("project")][:4] == [
        "link-file",
        "link-file",
        "link-dir",
        "render",
    ]
    assert alpha.specs("project")[3].renderer == "upper"
    assert len(alpha.specs("global")) == 2
    assert adapters["beta"].detect == ()


HEAD = 'name = "x"\ndisplay = "X"\n'
COPY = HEAD + '[[project]]\nkind = "copy"\nsource = "a"\n'


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            HEAD + '[[project]]\nkind = "hardlink"\nsource = "a"\ntarget = "b"\n',
            "unknown kind 'hardlink'",
        ),
        (COPY, "missing required key(s) target"),
        ('display = "X"\n', "missing required key(s) name"),
        ('name = "other"\ndisplay = "X"\n', "must equal the file stem 'x'"),
        (HEAD + 'colour = "red"\n', "unknown key(s) colour"),
        (HEAD + '[[project]]\nkind = "render"\nsource = "a"\ntarget = "b"\n', "needs 'renderer'"),
        (
            HEAD
            + '[[project]]\nkind = "link-file"\nsource = "a"\ntarget = "b"\nmode = "dir-per-item"\n',
            "only valid for copy and link-dir",
        ),
        (COPY + 'target = "../b"\n', "must not contain '..'"),
        (COPY + 'target = ".agents/x"\n', "inside .agents/"),
        (COPY + 'target = "b"\nwhen = "always"\n', "'when' must be \"exists\""),
        (COPY + 'target = "b"\nsrc = 1\n', "unknown key(s) src"),
        (HEAD + "[[project\n", "invalid TOML"),
    ],
)
def test_invalid_adapters_give_clear_errors(tmp_path: Path, body: str, message: str):
    path = write(tmp_path, "x", body)
    with pytest.raises(AdapterError) as info:
        parse_adapter(path)
    assert message in str(info.value)
    assert "x.toml" in str(info.value)


def test_cli_reports_a_bad_adapter_without_a_traceback(tmp_path: Path, repo: Path, cps):
    write(
        tmp_path / "adapters",
        "gamma",
        'name = "gamma"\ndisplay = "G"\n[[project]]\nkind = "move"\n',
    )
    result = cps("sync", repo)
    assert result.code == 2
    assert "cps: error:" in result.err
    assert "gamma.toml [[project]] #1: missing required key(s) source, target" in result.err


def test_detect_by_repo_path_home_path_and_bin(tmp_path: Path, repo: Path, home: Path, monkeypatch):
    path = write(
        tmp_path,
        "d",
        'name = "d"\ndisplay = "D"\ndetect = [".dee", "~/.dee-home", "bin:dee-cli"]\n',
    )
    adapter = parse_adapter(path)
    assert not is_detected(adapter, repo, home)
    (repo / ".dee").mkdir()
    assert is_detected(adapter, repo, home)
    (repo / ".dee").rmdir()
    (home / ".dee-home").mkdir()
    assert is_detected(adapter, repo, home)
    (home / ".dee-home").rmdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "dee-cli"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir))
    assert is_detected(adapter, repo, home)


def test_adapter_without_detect_rules_always_applies(adapters_dir: Path, repo: Path, home: Path):
    beta = next(a for a in load_adapters(adapters_dir) if a.name == "beta")
    assert is_detected(beta, repo, home)


def test_adapters_command_lists_detection(repo: Path, cps):
    result = cps("adapters", repo)
    assert result.code == 0
    lines = {line.split()[0]: line.split() for line in result.out.splitlines()[1:]}
    assert lines["alpha"][2] == "no"
    assert lines["beta"][2] == "yes"
    (repo / ".alpha").mkdir()
    lines = {line.split()[0]: line.split() for line in cps("adapters", repo).out.splitlines()[1:]}
    assert lines["alpha"][2] == "yes"


def test_identical_entries_are_deduped_across_adapters(adapters_dir: Path, repo: Path):
    adapters = load_adapters(adapters_dir)
    plan = build_plan(adapters, scope_for(repo), {"alpha", "beta"})
    assert plan.items["AGENTS.md"].runtimes == ("alpha", "beta")
    assert plan.items["ALPHA.md"].runtimes == ("alpha",)
    assert plan.items[".beta/rules/testing.md"].runtimes == ("beta",)


def test_two_different_entries_for_one_target_is_an_error_naming_both(
    adapters_dir: Path, repo: Path, cps
):
    write(
        adapters_dir,
        "gamma",
        'name = "gamma"\ndisplay = "G"\n[[project]]\nkind = "copy"\n'
        'source = ".agents/AGENTS.md"\ntarget = "AGENTS.md"\n',
    )
    with pytest.raises(ConflictError) as info:
        build_plan(load_adapters(adapters_dir), scope_for(repo), {"beta"})
    message = str(info.value)
    assert "'AGENTS.md'" in message
    assert "gamma" in message
    assert "alpha" in message or "beta" in message

    result = cps("sync", repo)
    assert result.code == 2
    assert "conflicting [[project]] entries" in result.err
    assert not (repo / "AGENTS.md").exists(), "a conflict stops the sync before any write"


def test_target_inside_another_items_target_is_an_error(adapters_dir: Path, repo: Path):
    write(
        adapters_dir,
        "gamma",
        'name = "gamma"\ndisplay = "G"\n[[project]]\nkind = "link-file"\n'
        'source = ".agents/AGENTS.md"\ntarget = ".alpha/skills/AGENTS.md"\n',
    )
    with pytest.raises(ConflictError, match="is inside"):
        build_plan(load_adapters(adapters_dir), scope_for(repo), {"alpha", "gamma"})


def test_missing_renderer_is_a_clear_error_and_other_entries_still_apply(
    adapters_dir: Path, repo: Path, cps
):
    write(
        adapters_dir,
        "gamma",
        'name = "gamma"\ndisplay = "G"\n[[project]]\nkind = "render"\n'
        'source = ".agents/rules"\ntarget = ".gamma/rules"\nrenderer = "no_such_renderer"\n'
        '[[project]]\nkind = "link-file"\nsource = ".agents/AGENTS.md"\ntarget = "GAMMA.md"\n',
    )
    result = cps("sync", repo, "--only", "gamma")
    assert result.code == 1
    assert "renderer 'no_such_renderer' not found" in result.err
    assert "cps_harness.renderers.no_such_renderer" in result.err
    assert "Traceback" not in result.err
    assert (repo / "GAMMA.md").is_symlink()
    assert not (repo / ".gamma" / "rules").exists()


def test_renderer_that_raises_is_reported(adapters_dir: Path, repo: Path, cps, upper_renderer):
    def boom(src, ctx):
        raise ValueError("bad frontmatter")

    upper_renderer.render = boom
    result = cps("sync", repo, "--only", "alpha")
    assert result.code == 1
    assert "renderer 'upper' failed" in result.err
    assert "bad frontmatter" in result.err
    assert (repo / "ALPHA.md").is_symlink()


def test_unknown_only_name_is_an_error(repo: Path, cps):
    result = cps("sync", repo, "--only", "nope")
    assert result.code == 2
    assert "unknown adapter(s) for --only: nope" in result.err
