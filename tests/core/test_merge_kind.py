"""merge-json / merge-toml: cps owns named sub-entries inside a file the user also owns.

Every test runs in tmp_path with a temporary HOME (conftest ``home``). The
adapters and the two TOML renderers here are test-only.
"""

from __future__ import annotations

import json
import os
import sys
import tomllib
import types
from pathlib import Path, PurePosixPath

import pytest

from cps_harness import adapters as adapters_mod
from cps_harness.context import RenderContext
from cps_harness.manifest import Manifest, global_manifest_path, repo_manifest_path

from .conftest import snapshot

MJ = """
name = "mj"
display = "Merge JSON"

[[project]]
kind = "merge-json"
source = ".agents/mcp.json"
target = ".mj/settings.json"
keys = ["mcpServers"]
when = "exists"

[[global]]
kind = "merge-json"
source = ".agents/mcp.json"
target = ".mj/settings.json"
keys = ["mcpServers"]
when = "exists"
"""

MT = """
name = "mt"
display = "Merge TOML"

[[project]]
kind = "merge-toml"
source = ".agents/mcp.json"
target = ".mt/config.toml"
renderer = "tables"
keys = ["mcp_servers"]
when = "exists"
"""

ML = """
name = "ml"
display = "Merge TOML list"

[[project]]
kind = "merge-toml"
source = ".agents/mcp.json"
target = ".ml/config.toml"
renderer = "listed"
keys = ["mcp_servers[name]"]
when = "exists"
"""

# Written as the user's own file, with things a re-emitting writer would lose.
USER_TOML = """\
# my settings: keep this comment
model = "o9"   # trailing comment
notes = \"\"\"
[not.a.header]
\"\"\"
arr = [
  [1, 2],
  "x # not a comment",
]

[mcp_servers.mine]
command = "mine"

# a comment about profiles
[profiles.fast]
model = "fast"
"""


def _toml_args(server: dict) -> list[str]:
    lines = [f"command = {json.dumps(server['command'])}"]
    if server.get("args"):
        lines.append(f"args = {json.dumps(server['args'])}")  # a JSON string list is TOML
    return lines


def tables_render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Test renderer: one [mcp_servers.<name>] table per server, like codex and grok."""
    servers = json.loads(src.read_text())["mcpServers"]
    if not servers:
        return {}
    lines = [ctx.header(".agents/mcp.json", "# {}")]
    for name, server in servers.items():
        lines += ["", f"[mcp_servers.{name}]", *_toml_args(server)]
    return {PurePosixPath("config.toml"): "\n".join(lines) + "\n"}


def listed_render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Test renderer: [[mcp_servers]] tables identified by name, like vibe."""
    servers = json.loads(src.read_text())["mcpServers"]
    lines = []
    for name, server in servers.items():
        lines += ["", "[[mcp_servers]]", f"name = {json.dumps(name)}", *_toml_args(server)]
    return {PurePosixPath("config.toml"): "\n".join(lines) + "\n"} if lines else {}


@pytest.fixture(autouse=True)
def merge_setup(adapters_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, text in (("mj", MJ), ("mt", MT), ("ml", ML)):
        (adapters_dir / f"{name}.toml").write_text(text)
    for name, fn in (("tables", tables_render), ("listed", listed_render)):
        module = types.ModuleType(f"cps_harness.renderers.{name}")
        module.render = fn  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, f"cps_harness.renderers.{name}", module)


def servers(repo: Path, **named: dict) -> None:
    (repo / ".agents" / "mcp.json").write_text(json.dumps({"mcpServers": named}))


COORD = {"command": "uv", "args": ["run", "coord"]}
SLACK = {"command": "uv", "args": ["run", "slack"]}
MINE = {"command": "mine", "args": ["--mine"]}


def owned(repo: Path, target: str) -> dict | None:
    entry = Manifest.load(repo_manifest_path(repo)).entries.get(target)
    return None if entry is None else entry.owned


def doctor(cps, *args) -> tuple[int, list[dict]]:
    result = cps("doctor", *args, "--json")
    return result.code, json.loads(result.out)["findings"]


# --------------------------------------------------------------------------- JSON


def test_json_merge_keeps_user_keys_order_and_indent(repo: Path, cps):
    servers(repo, coord=COORD)
    target = repo / ".mj" / "settings.json"
    target.parent.mkdir()
    user = {"theme": "dark", "mcpServers": {"mine": MINE}, "nested": {"a": [1, 2]}, "z": "é"}
    target.write_text(json.dumps(user, indent=4, ensure_ascii=False) + "\n")

    result = cps("sync", repo, "--only", "mj")

    assert result.code == 0, result.err
    assert "create .mj/settings.json#mcpServers.coord" in result.out
    text = target.read_text()
    assert json.loads(text) == {
        "theme": "dark",
        "mcpServers": {"mine": MINE, "coord": COORD},
        "nested": {"a": [1, 2]},
        "z": "é",
    }
    assert list(json.loads(text)) == ["theme", "mcpServers", "nested", "z"]
    assert text.startswith('{\n    "theme"')  # the file's 4-space indent is kept
    assert set(owned(repo, ".mj/settings.json")["mcpServers"]) == {"coord"}


def test_json_merge_creates_a_missing_file(repo: Path, cps):
    servers(repo, coord=COORD)
    assert cps("sync", repo, "--only", "mj").code == 0
    path = repo / ".mj" / "settings.json"
    assert json.loads(path.read_text()) == {"mcpServers": {"coord": COORD}}
    entry = Manifest.load(repo_manifest_path(repo)).entries[".mj/settings.json"]
    assert entry.kind == "merge-json"
    assert entry.source == ".agents/mcp.json"
    assert len(entry.sha256) == 64


def test_deleting_a_source_server_removes_only_cps_entry(repo: Path, cps):
    servers(repo, coord=COORD, slack=SLACK)
    target = repo / ".mj" / "settings.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"mcpServers": {"mine": MINE}}))
    cps("sync", repo, "--only", "mj")
    assert set(json.loads(target.read_text())["mcpServers"]) == {"mine", "coord", "slack"}

    servers(repo, coord=COORD)
    result = cps("sync", repo, "--only", "mj")

    assert "remove .mj/settings.json#mcpServers.slack" in result.out
    assert json.loads(target.read_text())["mcpServers"] == {"mine": MINE, "coord": COORD}
    assert set(owned(repo, ".mj/settings.json")["mcpServers"]) == {"coord"}


def test_deleting_the_source_file_removes_every_owned_entry_but_keeps_the_file(repo: Path, cps):
    servers(repo, coord=COORD)
    target = repo / ".mj" / "settings.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"theme": "dark", "mcpServers": {"mine": MINE}}))
    cps("sync", repo, "--only", "mj")
    (repo / ".agents" / "mcp.json").unlink()

    result = cps("sync", repo, "--only", "mj")

    assert result.code == 0, result.err
    assert "remove .mj/settings.json#mcpServers.coord" in result.out
    assert json.loads(target.read_text()) == {"theme": "dark", "mcpServers": {"mine": MINE}}
    assert owned(repo, ".mj/settings.json") is None


def test_collision_is_reported_and_never_overwritten(repo: Path, cps):
    servers(repo, coord=COORD, slack=SLACK)
    target = repo / ".mj" / "settings.json"
    target.parent.mkdir()
    users_coord = {"command": "my-own-coord"}
    before = json.dumps({"mcpServers": {"coord": users_coord}}, indent=2) + "\n"
    target.write_text(before)

    result = cps("sync", repo, "--only", "mj")

    assert "collision: .mj/settings.json#mcpServers.coord" in result.err
    after = json.loads(target.read_text())
    assert after["mcpServers"]["coord"] == users_coord  # the user's server, untouched
    assert after["mcpServers"]["slack"] == SLACK  # the rest of cps's entry still applied
    assert set(owned(repo, ".mj/settings.json")["mcpServers"]) == {"slack"}
    code, findings = doctor(cps, repo, "--only", "mj")
    assert code == 1
    assert [(f["category"], f["target"]) for f in findings] == [
        ("collision", ".mj/settings.json#mcpServers.coord")
    ]

    servers(repo, slack=SLACK)  # cps no longer wants coord: the user's stays
    cps("sync", repo, "--only", "mj")
    assert json.loads(target.read_text())["mcpServers"]["coord"] == users_coord


def test_identical_user_entry_is_not_adopted(repo: Path, cps):
    servers(repo, coord=COORD)
    target = repo / ".mj" / "settings.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"mcpServers": {"coord": COORD}}))

    result = cps("sync", repo, "--only", "mj", "-v")

    assert "same .mj/settings.json#mcpServers.coord" in result.out
    assert owned(repo, ".mj/settings.json") is None
    (repo / ".agents" / "mcp.json").unlink()
    cps("sync", repo, "--only", "mj")
    assert json.loads(target.read_text()) == {"mcpServers": {"coord": COORD}}


@pytest.mark.parametrize(
    ("adapter", "rel", "garbage"),
    [
        ("mj", ".mj/settings.json", '{"mcpServers": {}, // a comment\n}'),
        ("mj", ".mj/settings.json", '["not", "an", "object"]'),
        ("mt", ".mt/config.toml", 'model = "unterminated\n'),
    ],
)
def test_unparseable_target_is_refused_and_never_reset(repo: Path, cps, adapter, rel, garbage):
    servers(repo, coord=COORD)
    target = repo / rel
    target.parent.mkdir()
    target.write_text(garbage)

    result = cps("sync", repo, "--only", adapter)

    assert result.code == 1
    assert f"error: {rel}" in result.err
    assert "not written" in result.err
    assert target.read_text() == garbage
    assert owned(repo, rel) is None
    code, findings = doctor(cps, repo, "--only", adapter)
    assert code == 1
    assert [f["category"] for f in findings] == ["error"]


def test_a_symlinked_target_is_refused(repo: Path, cps, tmp_path: Path):
    servers(repo, coord=COORD)
    real = tmp_path / "dotfiles-settings.json"
    real.write_text("{}")
    (repo / ".mj").mkdir()
    (repo / ".mj" / "settings.json").symlink_to(real)

    result = cps("sync", repo, "--only", "mj")

    assert result.code == 1
    assert "is a symlink" in result.err
    assert real.read_text() == "{}"


# --------------------------------------------------------------------------- doctor


def test_doctor_is_clean_after_sync(repo: Path, cps):
    servers(repo, coord=COORD)
    cps("sync", repo, "--only", "mj")
    code, findings = doctor(cps, repo, "--only", "mj")
    assert (code, findings) == (0, [])
    assert (repo / ".mj" / "settings.json").is_file()  # positive control: it was merged


def test_doctor_reports_a_stale_owned_sub_entry(repo: Path, cps):
    servers(repo, coord=COORD, slack=SLACK)
    cps("sync", repo, "--only", "mj")
    servers(repo, coord={"command": "uv", "args": ["run", "coord", "--v2"]})

    code, findings = doctor(cps, repo, "--only", "mj")

    assert code == 1
    assert sorted((f["category"], f["target"], f["detail"]) for f in findings) == [
        (
            "stale",
            ".mj/settings.json#mcpServers.coord",
            "source changed since the last write; cps sync updates it",
        ),
        (
            "stale",
            ".mj/settings.json#mcpServers.slack",
            "no source wants it now; cps sync removes it",
        ),
    ]


def test_doctor_reports_an_edited_owned_sub_entry_and_sync_keeps_it(repo: Path, cps):
    servers(repo, coord=COORD)
    cps("sync", repo, "--only", "mj")
    target = repo / ".mj" / "settings.json"
    edited = {"mcpServers": {"coord": {"command": "hand-edited"}}}
    target.write_text(json.dumps(edited))

    code, findings = doctor(cps, repo, "--only", "mj")
    assert code == 1
    assert [(f["category"], f["target"]) for f in findings] == [
        ("edited", ".mj/settings.json#mcpServers.coord")
    ]

    result = cps("sync", repo, "--only", "mj")
    assert "edited: .mj/settings.json#mcpServers.coord" in result.err
    assert json.loads(target.read_text()) == edited
    assert "coord" in owned(repo, ".mj/settings.json")["mcpServers"]  # still reported later


def test_doctor_reports_a_user_deleted_owned_entry_and_sync_restores_it(repo: Path, cps):
    servers(repo, coord=COORD)
    cps("sync", repo, "--only", "mj")
    target = repo / ".mj" / "settings.json"
    target.write_text(json.dumps({"mcpServers": {}}))

    _, findings = doctor(cps, repo, "--only", "mj")
    assert [(f["category"], f["detail"]) for f in findings] == [
        ("stale", "deleted since cps wrote it; cps sync adds it again")
    ]
    cps("sync", repo, "--only", "mj")
    assert json.loads(target.read_text()) == {"mcpServers": {"coord": COORD}}


# --------------------------------------------------------------------------- idempotence, dry-run


def test_second_sync_changes_nothing(repo: Path, cps):
    servers(repo, coord=COORD)
    (repo / ".mt").mkdir()
    (repo / ".mt" / "config.toml").write_text(USER_TOML)
    first = cps("sync", repo, "--only", "mj,mt")
    assert "create .mt/config.toml#mcp_servers.coord" in first.out
    before = snapshot(repo)

    second = cps("sync", repo, "--only", "mj,mt")

    assert second.code == 0
    assert "nothing to do" in second.out
    assert snapshot(repo) == before  # bytes and mtimes, manifest included


def test_dry_run_writes_nothing(repo: Path, cps):
    servers(repo, coord=COORD)
    (repo / ".mj").mkdir()
    (repo / ".mj" / "settings.json").write_text('{"theme": "dark"}')
    before = snapshot(repo)

    result = cps("sync", repo, "--only", "mj", "--dry-run")

    assert "[dry-run] would create .mj/settings.json#mcpServers.coord" in result.out
    assert snapshot(repo) == before
    assert not repo_manifest_path(repo).exists()


def test_dry_run_of_a_removal_writes_nothing(repo: Path, cps):
    servers(repo, coord=COORD)
    cps("sync", repo, "--only", "mj")
    servers(repo)
    before = snapshot(repo)

    result = cps("sync", repo, "--only", "mj", "--dry-run")

    assert "[dry-run] would remove .mj/settings.json#mcpServers.coord" in result.out
    assert snapshot(repo) == before


# --------------------------------------------------------------------------- TOML


def test_toml_merge_keeps_every_user_byte_and_removal_restores_the_file(repo: Path, cps):
    servers(repo, coord=COORD)
    target = repo / ".mt" / "config.toml"
    target.parent.mkdir()
    target.write_text(USER_TOML)

    assert cps("sync", repo, "--only", "mt").code == 0
    text = target.read_text()
    assert text == USER_TOML.replace(
        '[mcp_servers.mine]\ncommand = "mine"\n',
        '[mcp_servers.mine]\ncommand = "mine"\n\n'
        "[mcp_servers.coord]\n"
        "# generated by cps from .agents/mcp.json. Edit the source, then run cps sync.\n"
        'command = "uv"\n'
        'args = ["run", "coord"]\n',
    )

    servers(repo)
    assert cps("sync", repo, "--only", "mt").code == 0
    assert target.read_text() == USER_TOML


def test_toml_update_replaces_the_table_in_place(repo: Path, cps):
    servers(repo, coord=COORD, slack=SLACK)
    target = repo / ".mt" / "config.toml"
    target.parent.mkdir()
    target.write_text(USER_TOML)
    cps("sync", repo, "--only", "mt")

    servers(repo, coord={"command": "uvx"}, slack=SLACK)
    result = cps("sync", repo, "--only", "mt")

    assert "update .mt/config.toml#mcp_servers.coord" in result.out
    data = tomllib.loads(target.read_text())
    assert list(data["mcp_servers"]) == ["mine", "coord", "slack"]
    assert data["mcp_servers"]["coord"] == {"command": "uvx"}
    assert data["profiles"] == {"fast": {"model": "fast"}}


def test_toml_entry_cps_cannot_edit_by_text_is_refused(repo: Path, cps):
    """The user rewrote cps's table as an inline table (same data, so still owned and
    clean). A text edit would duplicate it; the re-parse check refuses instead."""
    servers(repo, coord=COORD)
    target = repo / ".mt" / "config.toml"
    cps("sync", repo, "--only", "mt")
    inline = '[mcp_servers]\ncoord = { command = "uv", args = ["run", "coord"] }\n'
    target.write_text(inline)
    servers(repo, coord={"command": "uvx"})

    result = cps("sync", repo, "--only", "mt")

    assert result.code == 1
    assert "could not edit it safely" in result.err
    assert target.read_text() == inline


def test_toml_removal_cps_cannot_do_by_text_is_refused(repo: Path, cps):
    """The user rewrote cps's table as dotted keys (same data). Removing it by text
    would leave it in place: the result parses, but to the wrong data, so cps refuses."""
    servers(repo, coord=COORD)
    target = repo / ".mt" / "config.toml"
    cps("sync", repo, "--only", "mt")
    dotted = 'mcp_servers.coord.command = "uv"\nmcp_servers.coord.args = ["run", "coord"]\n'
    target.write_text(dotted)
    servers(repo)

    result = cps("sync", repo, "--only", "mt")

    assert result.code == 1
    assert "is not written as its own [table]" in result.err
    assert target.read_text() == dotted
    assert "coord" in owned(repo, ".mt/config.toml")["mcp_servers"]


def test_toml_collision_with_a_user_table(repo: Path, cps):
    servers(repo, mine=COORD)
    target = repo / ".mt" / "config.toml"
    target.parent.mkdir()
    target.write_text(USER_TOML)

    result = cps("sync", repo, "--only", "mt")

    assert "collision: .mt/config.toml#mcp_servers.mine" in result.err
    assert target.read_text() == USER_TOML


def test_toml_named_list_owns_elements_by_name(repo: Path, cps):
    servers(repo, coord=COORD)
    target = repo / ".ml" / "config.toml"
    target.parent.mkdir()
    user = 'model = "m"\n\n[[mcp_servers]]\nname = "mine"\ncommand = "mine"\n'
    target.write_text(user)

    cps("sync", repo, "--only", "ml")
    names = [s["name"] for s in tomllib.loads(target.read_text())["mcp_servers"]]
    assert names == ["mine", "coord"]
    assert set(owned(repo, ".ml/config.toml")["mcp_servers[name]"]) == {"coord"}

    servers(repo)
    cps("sync", repo, "--only", "ml")
    assert target.read_text() == user


# --------------------------------------------------------------------------- global, migration


def test_global_install_and_uninstall_leave_the_users_file(repo: Path, home: Path, cps):
    servers(repo, coord=COORD)
    target = home / ".mj" / "settings.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"auth": "keep-me", "mcpServers": {"mine": MINE}}))
    os.chmod(target, 0o600)

    assert cps("install", "--from", repo, "--only", "mj").code == 0
    assert json.loads(target.read_text())["mcpServers"] == {"mine": MINE, "coord": COORD}
    assert target.stat().st_mode & 0o777 == 0o600  # the user's mode is kept
    assert ".mj/settings.json" in Manifest.load(global_manifest_path()).entries

    result = cps("uninstall")
    assert result.code == 0, result.err
    assert "remove ~/.mj/settings.json#mcpServers.coord" in result.out
    assert json.loads(target.read_text()) == {"auth": "keep-me", "mcpServers": {"mine": MINE}}
    assert not global_manifest_path().exists()


def test_a_cps_render_of_the_file_migrates_without_collisions(repo: Path, cps, adapters_dir):
    """A file cps used to render whole (an unedited manifest entry) is adopted."""
    servers(repo, coord=COORD, slack=SLACK)
    old = MT.replace('kind = "merge-toml"', 'kind = "render"').replace(
        'target = ".mt/config.toml"', 'target = ".mt"'
    )
    (adapters_dir / "mt.toml").write_text(old.replace('keys = ["mcp_servers"]\n', ""))
    cps("sync", repo, "--only", "mt")
    assert Manifest.load(repo_manifest_path(repo)).entries[".mt/config.toml"].kind == "render"
    (adapters_dir / "mt.toml").write_text(MT)
    _, findings = doctor(cps, repo, "--only", "mt")
    assert [f["detail"] for f in findings] == [
        "recorded as a whole-file render; cps sync re-records it as a merge"
    ]

    servers(repo, coord=COORD)
    result = cps("sync", repo, "--only", "mt")

    assert result.code == 0, result.err
    assert "collision" not in result.err  # absence-ok: paired with the removal below
    assert "remove .mt/config.toml#mcp_servers.slack" in result.out
    assert set(owned(repo, ".mt/config.toml")["mcp_servers"]) == {"coord"}
    assert doctor(cps, repo, "--only", "mt") == (0, [])


# --------------------------------------------------------------------------- adapter files


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ('kind = "merge-json"\nsource = ".agents/mcp.json"\ntarget = "x.json"', "needs 'keys'"),
        (
            (
                'kind = "merge-json"\nsource = ".agents/mcp.json"\ntarget = "x.json"\n'
                'keys = ["mcp servers"]'
            ),
            "key spec 'mcp servers'",
        ),
        (
            (
                'kind = "render"\nsource = ".agents/agents"\ntarget = "x"\nrenderer = "upper"\n'
                'keys = ["a"]'
            ),
            "'keys' is only valid",
        ),
        (
            'kind = "merge-json"\nsource = ".agents/mcp.json"\ntarget = "."\nkeys = ["a"]',
            "must name a path below the root",
        ),
    ],
)
def test_adapter_merge_entries_are_validated(tmp_path: Path, entry: str, message: str):
    path = tmp_path / "bad.toml"
    path.write_text(f'name = "bad"\ndisplay = "Bad"\n\n[[project]]\n{entry}\n')
    with pytest.raises(adapters_mod.AdapterError, match=message):
        adapters_mod.parse_adapter(path)


def test_keyspec_forms():
    from cps_harness.merge import parse_keyspec

    assert parse_keyspec("mcp.servers").path == ("mcp", "servers")
    spec = parse_keyspec("mcp_servers[name]")
    assert (spec.path, spec.id_field) == (("mcp_servers",), "name")
    with pytest.raises(ValueError, match="key spec"):
        parse_keyspec("a..b")
