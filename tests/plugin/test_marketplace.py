"""cps plugin marketplace: relative sources, the golden manifest, names."""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest
from _helpers import assert_golden, fixture_repo, load, read_tree, run

from cps_harness.plugin.marketplace import relative_source


def _market(capsys, repo: Path, out: Path, *extra: str) -> tuple[int, str, str]:
    return run(capsys, "plugin", "marketplace", str(repo), "--out", str(out), *extra)


@pytest.fixture
def market(tmp_path, capsys) -> Path:
    repo = fixture_repo(tmp_path)
    out = tmp_path / "mkt"
    code, stdout, err = _market(
        capsys,
        repo,
        out,
        "--name",
        "fixture-plugin",
        "--marketplace-name",
        "fixture-market",
        "--owner",
        "Example Team",
    )
    assert code == 0, err
    assert "claude plugin install fixture-plugin@fixture-market" in stdout
    return out


def test_marketplace_manifest_matches_golden(market):
    tree = read_tree(market)
    assert_golden(
        "marketplace",
        {PurePosixPath("marketplace.json"): tree[PurePosixPath(".claude-plugin/marketplace.json")]},
    )


def test_marketplace_plugin_is_the_same_build(market):
    plugin = read_tree(market / "plugins" / "fixture-plugin")
    golden = read_tree(Path(__file__).parent / "golden" / "plugin")
    golden.pop(PurePosixPath(".cps-build.json"))  # the marketplace root holds the marker
    assert plugin == golden


def test_sources_are_relative_to_the_marketplace_root(market):
    data = load(market, ".claude-plugin/marketplace.json")
    assert [p["name"] for p in data["plugins"]] == ["fixture-plugin"]
    for entry in data["plugins"]:
        source = entry["source"]
        assert source == "./plugins/fixture-plugin"
        assert source.startswith("./")
        assert ".." not in PurePosixPath(source).parts
        # Resolved from the root (the folder holding .claude-plugin/), not from
        # .claude-plugin/ itself, it reaches the plugin's manifest.
        assert (market / source / ".claude-plugin" / "plugin.json").is_file()
        assert not (market / ".claude-plugin" / source / ".claude-plugin").exists()


def test_entry_name_equals_manifest_name_and_has_no_version(market):
    entry = load(market, ".claude-plugin/marketplace.json")["plugins"][0]
    plugin = load(market, "plugins/fixture-plugin/.claude-plugin/plugin.json")
    assert entry["name"] == plugin["name"]
    assert "version" not in entry


def test_owner_and_description_are_present(market):
    data = load(market, ".claude-plugin/marketplace.json")
    assert data["owner"] == {"name": "Example Team"}
    assert data["description"]


@pytest.mark.parametrize("bad", ["../x", "/abs/x", ""])
def test_relative_source_refuses_paths_outside_the_root(bad):
    with pytest.raises(ValueError, match="inside the marketplace root"):
        relative_source(PurePosixPath(bad))


@pytest.mark.parametrize(
    "bad", ["claude-plugins-official", "agent-skills", "has space", ".x", "claudeai-x"]
)
def test_reserved_or_invalid_marketplace_names_are_refused(tmp_path, capsys, bad):
    repo = fixture_repo(tmp_path)
    out = tmp_path / "mkt"
    code, _, err = _market(capsys, repo, out, "--name", "demo", f"--marketplace-name={bad}")
    assert code == 2
    assert "marketplace name" in err
    assert not out.exists()
