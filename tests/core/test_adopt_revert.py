"""cps adopt, cps revert and the ignore block (docs/adopt-revert.md).

Every test runs in tmp_path with a temporary HOME (conftest ``home``), so the
backups under ``$XDG_STATE_HOME/cps/backups`` land in tmp too. The adapters and
renderers are the test-only ones from conftest, plus two merge adapters here.
"""

from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path, PurePosixPath

import pytest

from cps_harness import engine
from cps_harness.context import RenderContext
from cps_harness.manifest import Manifest, repo_manifest_path

from .conftest import snapshot

MJ = """
name = "mj"
display = "Merge JSON"

[[project]]
kind = "merge-json"
source = ".agents/mcp.json"
target = ".mj/settings.json"
keys = ["mcpServers"]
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
"""

COORD = {"command": "uv", "args": ["run", "coord"]}
SLACK = {"command": "uv", "args": ["run", "slack"]}
MINE = {"command": "mine", "args": ["--mine"]}
USERS_COORD = {"command": "my-coord", "args": ["--fast"]}


def tables_render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Test renderer: one [mcp_servers.<name>] table per server, like codex."""
    servers = json.loads(src.read_text())["mcpServers"]
    lines = [ctx.header(".agents/mcp.json", "# {}")]
    for name, server in servers.items():
        lines += ["", f"[mcp_servers.{name}]", f"command = {json.dumps(server['command'])}"]
        lines.append(f"args = {json.dumps(server['args'])}")
    return {PurePosixPath("config.toml"): "\n".join(lines) + "\n"}


@pytest.fixture(autouse=True)
def merge_adapters(adapters_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (adapters_dir / "mj.toml").write_text(MJ)
    (adapters_dir / "mt.toml").write_text(MT)
    module = types.ModuleType("cps_harness.renderers.tables")
    module.render = tables_render  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "cps_harness.renderers.tables", module)


def servers(repo: Path, **named: dict) -> None:
    (repo / ".agents" / "mcp.json").write_text(json.dumps({"mcpServers": named}))


def backups(home: Path) -> Path:
    return home / ".local" / "state" / "cps" / "backups"


def manifest(repo: Path) -> Manifest:
    return Manifest.load(repo_manifest_path(repo))


def doctor(cps, repo: Path, only: str) -> tuple[int, list[tuple[str, str]]]:
    result = cps("doctor", repo, "--only", only, "--no-lint", "--json")
    return result.code, [(f["category"], f["target"]) for f in json.loads(result.out)["findings"]]


# --------------------------------------------------------------------------- adopt round trip


def _foreign(repo: Path, kind: str) -> tuple[str, Path]:
    """A user's own path where alpha wants one: a file, a folder or a link."""
    if kind == "file":
        path = repo / "ALPHA.md"
        path.write_bytes(b"# my own notes\r\nno trailing newline")
        path.chmod(0o640)
    elif kind == "dir":
        path = repo / ".alpha" / "skills"
        (path / "mine").mkdir(parents=True)
        (path / "mine" / "SKILL.md").write_text("---\nname: mine\n---\nmy skill\n")
        (path / ".hidden").write_text("dotfile\n")
    else:
        path = repo / "ALPHA.md"
        (repo / "notes").mkdir()
        (repo / "notes" / "alpha.md").write_text("linked notes\n")
        path.symlink_to("notes/alpha.md")
    return path.relative_to(repo).as_posix(), path


@pytest.mark.parametrize("kind", ["file", "dir", "link"])
def test_adopt_sync_revert_brings_back_the_original_bytes(repo: Path, home: Path, cps, kind):
    target, path = _foreign(repo, kind)
    before = snapshot(repo)

    first = cps("sync", repo, "--only", "alpha")
    assert f"foreign: {target} exists and is not managed by cps" in first.err

    result = cps("adopt", target, "--repo", repo, "--runtime", "alpha")
    assert result.code == 0, result.err
    word = {"file": "file", "dir": "folder", "link": "link"}[kind]
    assert f"adopt {target} (your {word}" in result.out
    assert "the next cps sync replaces it with link -> " in result.out
    assert not os.path.lexists(path), "adopt moves the user's version into the backup"
    (record,) = manifest(repo).adopted
    assert (record.target, record.kind) == (target, kind)
    payload = backups(home) / record.backup / path.name
    assert os.path.lexists(payload)
    assert (backups(home) / record.backup).stat().st_mode & 0o777 == 0o700
    assert ("stale", target) in doctor(cps, repo, "alpha")[1]

    synced = cps("sync", repo, "--only", "alpha")
    assert f"create {target} -> " in synced.out
    assert path.is_symlink() and path.resolve().is_relative_to((repo / ".agents").resolve())

    reverted = cps("revert", repo)
    assert reverted.code == 0, reverted.err
    assert f"restore {target} (your {word}, from backup {record.backup})" in reverted.out
    assert snapshot(repo) == before, "the repo is exactly as it was, mtimes and modes included"
    assert not repo_manifest_path(repo).exists()
    assert not backups(home).exists(), "a restored backup leaves nothing behind"


def test_adopt_dry_run_prints_what_it_replaces_and_touches_nothing(repo: Path, home: Path, cps):
    target, _ = _foreign(repo, "file")
    cps("sync", repo, "--only", "alpha")
    before = snapshot(repo, home)

    result = cps("adopt", target, "--repo", repo, "--only", "alpha", "--dry-run")

    assert result.code == 0, result.err
    assert "[dry-run] would adopt ALPHA.md (your file (35 bytes, sha256 " in result.out
    assert "replaces it with link -> .agents/AGENTS.md)" in result.out
    assert "[dry-run] would backup ALPHA.md to " in result.out
    assert snapshot(repo, home) == before


def test_adopt_keeps_backups_out_of_the_repo_and_the_manifest_path_free(
    repo: Path, home: Path, tmp_path: Path, cps
):
    _foreign(repo, "file")
    agents_sha = engine.tree_sha(repo / ".agents")
    cps("adopt", "ALPHA.md", "--repo", repo, "--runtime", "alpha")

    text = repo_manifest_path(repo).read_text()
    assert '"adopted"' in text
    assert str(tmp_path) not in text and str(tmp_path.resolve()) not in text
    hidden = sorted(p.name for p in (repo / ".agents").iterdir() if p.name.startswith("."))
    assert hidden == [".cps-manifest.json"], "no backup under .agents/"
    assert engine.tree_sha(repo / ".agents") == agents_sha


def test_adopt_with_runtime_makes_the_next_plain_sync_write_it(repo: Path, cps):
    (repo / "ALPHA.md").write_text("mine\n")
    assert not (repo / ".alpha").exists(), "alpha is not detected"
    cps("adopt", "ALPHA.md", "--repo", repo, "--runtime", "alpha")
    result = cps("sync", repo)
    assert "create ALPHA.md -> .agents/AGENTS.md" in result.out


def test_adopt_refuses_what_is_not_foreign(repo: Path, cps):
    cps("sync", repo, "--only", "alpha")
    owned = cps("adopt", "ALPHA.md", "--repo", repo, "--only", "alpha")
    assert owned.code == 1
    assert "error: ALPHA.md is already cps's; nothing to adopt" in owned.err

    unwanted = cps("adopt", "README.md", "--repo", repo, "--only", "alpha")
    assert unwanted.code == 1
    assert "no selected adapter wants this path" in unwanted.err

    inside = cps("adopt", ".alpha/skills/demo-skill", "--repo", repo, "--only", "alpha")
    assert "cps wants .alpha/skills itself" in inside.err


def test_pruning_an_adopted_path_gives_the_original_back(repo: Path, adapters_dir: Path, cps):
    (repo / "ALPHA.md").write_text("mine\n")
    cps("adopt", "ALPHA.md", "--repo", repo, "--runtime", "alpha")
    cps("sync", repo, "--only", "alpha")
    assert (repo / "ALPHA.md").is_symlink()

    (adapters_dir / "alpha.toml").unlink()  # no adapter wants ALPHA.md any more
    result = cps("sync", repo)

    assert "restore ALPHA.md (your file" in result.out
    assert (repo / "ALPHA.md").read_text() == "mine\n"
    assert manifest(repo).adopted == []


# --------------------------------------------------------------------------- revert keeps edits


def test_revert_keeps_and_reports_edited_files(repo: Path, cps):
    cps("sync", repo, "--only", "alpha")
    edited = repo / ".alpha" / "agents" / "reviewer.txt"
    edited.write_text("tuned by hand\n")
    relinked = repo / "ALPHA.md"
    relinked.unlink()
    relinked.symlink_to("elsewhere.md")

    result = cps("revert", repo)

    assert result.code == 1, "a revert that kept something is not finished"
    assert edited.read_text() == "tuned by hand\n"
    assert os.readlink(relinked) == "elsewhere.md"
    assert "edited: .alpha/agents/reviewer.txt changed since cps wrote it; kept" in result.err
    assert "edited: ALPHA.md changed since cps wrote it; kept" in result.err
    assert "remove AGENTS.md (link-file)" in result.out
    assert not os.path.lexists(repo / "AGENTS.md")
    assert not os.path.lexists(repo / ".alpha" / "skills")
    assert sorted(manifest(repo).entries) == [".alpha/agents/reviewer.txt", "ALPHA.md"]

    edited.unlink()
    relinked.unlink()
    again = cps("revert", repo)
    assert again.code == 0, again.err
    assert not (repo / ".alpha").exists()
    assert not repo_manifest_path(repo).exists()


def test_revert_keeps_an_edited_adopted_path_and_its_backup(repo: Path, home: Path, cps):
    (repo / "ALPHA.md").write_text("original\n")
    cps("adopt", "ALPHA.md", "--repo", repo, "--runtime", "alpha")
    cps("sync", repo, "--only", "alpha")
    (repo / "ALPHA.md").unlink()
    (repo / "ALPHA.md").write_text("rewritten since\n")

    result = cps("revert", repo)

    assert result.code == 1
    (record,) = manifest(repo).adopted
    payload = backups(home) / record.backup / "ALPHA.md"
    assert f"your original stays at {payload}" in result.err
    assert (repo / "ALPHA.md").read_text() == "rewritten since\n"
    assert payload.read_text() == "original\n"

    (repo / "ALPHA.md").unlink()
    assert cps("revert", repo).code == 0
    assert (repo / "ALPHA.md").read_text() == "original\n"


# --------------------------------------------------------------------------- merge targets


def _user_settings(repo: Path) -> tuple[Path, bytes]:
    target = repo / ".mj" / "settings.json"
    target.parent.mkdir()
    user = {
        "theme": "dark",
        "mcpServers": {"mine": MINE, "coord": USERS_COORD},
        "nested": {"a": [1, 2]},
    }
    data = (json.dumps(user, indent=4) + "\n").encode()
    target.write_bytes(data)
    return target, data


def test_revert_on_a_merge_target_keeps_user_keys(repo: Path, cps):
    servers(repo, slack=SLACK)
    target, original = _user_settings(repo)
    cps("sync", repo, "--only", "mj")
    assert json.loads(target.read_text())["mcpServers"]["slack"] == SLACK

    result = cps("revert", repo)

    assert result.code == 0, result.err
    assert "remove .mj/settings.json#mcpServers.slack" in result.out
    assert target.read_bytes() == original, "only cps's sub-entry went; every user key stayed"


def test_adopting_a_merge_collision_round_trips(repo: Path, home: Path, cps):
    servers(repo, coord=COORD, slack=SLACK)
    target, original = _user_settings(repo)
    first = cps("sync", repo, "--only", "mj")
    assert "collision: .mj/settings.json#mcpServers.coord" in first.err

    adopted = cps("adopt", ".mj/settings.json", "--repo", repo, "--only", "mj")
    assert adopted.code == 0, adopted.err
    assert (
        "adopt .mj/settings.json#mcpServers.coord (your entry, sha256 " in adopted.out
        and "differs from cps's in args, command;" in adopted.out
    )
    assert json.loads(target.read_text())["mcpServers"]["coord"] == USERS_COORD, (
        "adopt only records"
    )
    (record,) = manifest(repo).adopted
    assert record.names == {"mcpServers": ["coord"]}
    assert (backups(home) / record.backup / "settings.json").read_bytes() == target.read_bytes()

    synced = cps("sync", repo, "--only", "mj")
    assert "update .mj/settings.json#mcpServers.coord" in synced.out
    data = json.loads(target.read_text())
    assert data["mcpServers"] == {"mine": MINE, "coord": COORD, "slack": SLACK}
    assert data["theme"] == "dark" and data["nested"] == {"a": [1, 2]}

    reverted = cps("revert", repo)
    assert reverted.code == 0, reverted.err
    assert "restore .mj/settings.json#mcpServers.coord (your entry, from backup" in reverted.out
    assert target.read_bytes() == original
    assert not repo_manifest_path(repo).exists()
    assert not backups(home).exists()


def test_adopting_one_named_toml_collision_restores_the_users_text(repo: Path, cps):
    servers(repo, coord=COORD, slack=SLACK)
    target = repo / ".mt" / "config.toml"
    target.parent.mkdir()
    original = (
        "# my config: keep this comment\n"
        'model = "o9"\n'
        "\n"
        "[mcp_servers.coord]\n"
        'command = "my-coord"   # my own\n'
        'args = ["--fast"]\n'
        "\n"
        "[mcp_servers.slack]\n"
        'command = "my-slack"\n'
        "args = []\n"
    )
    target.write_text(original)

    only = cps("adopt", ".mt/config.toml#mcp_servers.coord", "--repo", repo, "--only", "mt")
    assert only.code == 0, only.err
    assert "adopt .mt/config.toml#mcp_servers.coord" in only.out
    assert "#mcp_servers.slack" not in only.out, "only the named collision is adopted"

    synced = cps("sync", repo, "--only", "mt")
    assert "update .mt/config.toml#mcp_servers.coord" in synced.out
    assert "collision: .mt/config.toml#mcp_servers.slack" in synced.err
    assert 'command = "uv"' in target.read_text()

    reverted = cps("revert", repo)
    assert reverted.code == 0, reverted.err
    assert target.read_text() == original


def test_adopt_refuses_a_merge_target_without_a_collision(repo: Path, cps):
    servers(repo, coord=COORD)
    cps("sync", repo, "--only", "mj")
    result = cps("adopt", ".mj/settings.json", "--repo", repo, "--only", "mj")
    assert result.code == 1
    assert "no collision to adopt" in result.err
    named = cps("adopt", ".mj/settings.json#mcpServers.coord", "--repo", repo, "--only", "mj")
    assert "is not a collision (ok)" in named.err


# --------------------------------------------------------------------------- global scope


def test_revert_global_leaves_a_temp_home_as_found(repo: Path, home: Path, cps):
    (home / ".alpha" / "skills" / "mine").mkdir(parents=True)
    (home / ".alpha" / "skills" / "mine" / "SKILL.md").write_text("my global skill\n")
    (home / ".alpha" / "keep.md").write_text("mine\n")
    before = snapshot(home)

    installed = cps("install", "--all", "--from", repo)
    assert "foreign: ~/.alpha/skills" in installed.err
    adopted = cps("adopt", "~/.alpha/skills", "--global", "--all", "--from", repo)
    assert adopted.code == 0, adopted.err
    assert "adopt ~/.alpha/skills (your folder (1 file(s))" in adopted.out
    cps("install", "--all", "--from", repo)
    assert (home / ".alpha" / "skills").is_symlink()

    reverted = cps("revert", "--global")

    assert reverted.code == 0, reverted.err
    assert "restore ~/.alpha/skills (your folder, from backup" in reverted.out
    assert "remove ~/.alpha/agents/reviewer.md" in reverted.out
    assert snapshot(home) == before, "no manifest, no backups, no state dirs left"


def test_revert_global_refuses_a_repo_argument(repo: Path, cps):
    result = cps("revert", repo, "--global")
    assert result.code == 2
    assert "drop REPO" in result.err


# --------------------------------------------------------------------------- ignore block

USER_GITIGNORE = "# mine\n.venv/\n*.log\n"


def _config(repo: Path, mode: str) -> None:
    (repo / ".cps.toml").write_text(f'ignore = "{mode}"\n')


def _block(text: str) -> list[str]:
    lines = text.splitlines()
    start = lines.index(engine.BLOCK_START)
    return lines[start + 2 : lines.index(engine.BLOCK_END)]


def test_ignore_block_is_created_updated_idempotent_and_removed(repo: Path, cps):
    gitignore = repo / ".gitignore"
    gitignore.write_text(USER_GITIGNORE)
    _config(repo, "gitignore")

    created = cps("sync", repo, "--only", "alpha")
    assert "update .gitignore (cps managed block, 10 path(s))" in created.out
    text = gitignore.read_text()
    assert text.startswith(USER_GITIGNORE), "the user's lines are kept, the block goes last"
    assert _block(text) == [
        "/.agents/.cps-manifest.json",
        "/.alpha/agents/reviewer.txt",
        "/.alpha/commands/qa-check.md",
        "/.alpha/hooks/guard.py",
        "/.alpha/hooks/hooks.json",
        "/.alpha/hooks/session_start.py",
        "/.alpha/recipes/qa-check.yaml",
        "/.alpha/skills",
        "/AGENTS.md",
        "/ALPHA.md",
    ]
    assert manifest(repo).ignore == {"mode": "gitignore", "created": False}

    gitignore.write_text(gitignore.read_text() + "# added after the block\ndist/\n")
    (repo / ".agents" / "recipes" / "qa-check.yaml").unlink()
    updated = cps("sync", repo, "--only", "alpha")
    assert "update .gitignore (cps managed block, 9 path(s))" in updated.out
    text = gitignore.read_text()
    assert "/.alpha/recipes/qa-check.yaml" not in _block(text)
    assert text.startswith(USER_GITIGNORE) and text.endswith("# added after the block\ndist/\n")

    settled = gitignore.read_bytes()
    again = cps("sync", repo, "--only", "alpha")
    assert again.out.endswith("nothing to do\n")
    assert gitignore.read_bytes() == settled
    assert doctor(cps, repo, "alpha") == (0, [])

    reverted = cps("revert", repo)
    assert reverted.code == 0, reverted.err
    assert "update .gitignore (cps managed block)" in reverted.out
    assert gitignore.read_text() == USER_GITIGNORE + "# added after the block\ndist/\n"


def test_ignore_block_in_a_gitignore_cps_created_goes_with_revert(repo: Path, cps):
    _config(repo, "gitignore")
    cps("sync", repo, "--only", "beta")
    assert _block((repo / ".gitignore").read_text())[0] == "/.agents/.cps-manifest.json"
    result = cps("revert", repo)
    assert "remove .gitignore (cps created it for its block)" in result.out
    assert not (repo / ".gitignore").exists()
    assert (repo / ".cps.toml").exists(), "the user's setting is theirs"


def test_ignore_exclude_writes_the_git_info_exclude_of_a_worktree(repo: Path, tmp_path: Path, cps):
    common = tmp_path / "main.git"
    (common / "worktrees" / "wt").mkdir(parents=True)
    (common / "HEAD").write_text("ref: refs/heads/main\n")
    (common / "worktrees" / "wt" / "commondir").write_text("../..\n")
    (repo / ".git").write_text(f"gitdir: {common / 'worktrees' / 'wt'}\n")
    _config(repo, "exclude")

    result = cps("sync", repo, "--only", "beta")

    exclude = common / "info" / "exclude"
    assert result.code == 0, result.err
    assert _block(exclude.read_text()) == [
        "/.agents/.cps-manifest.json",
        "/.beta/rules/secrets.md",
        "/.beta/rules/testing.md",
        "/AGENTS.md",
    ]
    assert not (repo / ".gitignore").exists()

    _config(repo, "none")
    switched = cps("sync", repo, "--only", "beta")
    assert switched.code == 0, switched.err
    assert not exclude.exists(), "cps created info/exclude for its block, so it goes with it"
    assert manifest(repo).ignore is None


def test_ignore_none_is_the_default_and_writes_nothing(repo: Path, cps):
    (repo / ".gitignore").write_text(USER_GITIGNORE)
    cps("sync", repo, "--only", "alpha")
    assert (repo / ".gitignore").read_text() == USER_GITIGNORE
    assert manifest(repo).ignore is None
    assert '"ignore"' not in repo_manifest_path(repo).read_text()


def test_doctor_reports_a_hand_edited_block_and_refuses_broken_markers(repo: Path, cps):
    _config(repo, "gitignore")
    (repo / ".gitignore").write_text(USER_GITIGNORE)
    cps("sync", repo, "--only", "beta")
    gitignore = repo / ".gitignore"
    gitignore.write_text(gitignore.read_text().replace("/AGENTS.md\n", ""))
    assert doctor(cps, repo, "beta") == (1, [("stale", ".gitignore")])
    cps("sync", repo, "--only", "beta")
    assert "/AGENTS.md" in _block(gitignore.read_text())

    broken = gitignore.read_text().replace(engine.BLOCK_END + "\n", "")
    gitignore.write_text(broken)
    result = cps("sync", repo, "--only", "beta")
    assert result.code == 1
    assert "has no '# <<< cps managed'" in result.err
    assert gitignore.read_text() == broken, "cps never guesses where a block ends"


def test_a_bad_cps_toml_is_an_error(repo: Path, cps):
    (repo / ".cps.toml").write_text('ignore = "sometimes"\n')
    result = cps("sync", repo, "--only", "beta")
    assert result.code == 1
    assert "ignore = 'sometimes'" in result.err


def test_ignore_patterns_are_anchored_and_escaped():
    assert engine._pattern("CLAUDE.md", "") == "/CLAUDE.md"
    assert engine._pattern("a[1]*?.md", "sub") == "/sub/a\\[1]\\*\\?.md"
    assert engine._pattern("trailing  ", "") == "/trailing\\ \\ "


# --------------------------------------------------------------------------- dry run


def test_dry_run_touches_nothing(repo: Path, home: Path, cps):
    _config(repo, "gitignore")
    (repo / ".gitignore").write_text(USER_GITIGNORE)
    (repo / "ALPHA.md").write_text("mine\n")
    servers(repo, coord=COORD)
    _user_settings(repo)
    before = snapshot(repo, home)

    synced = cps("sync", repo, "--only", "alpha,mj", "--dry-run")
    adopted = cps("adopt", "ALPHA.md", "--repo", repo, "--only", "alpha", "--dry-run")
    merged = cps("adopt", ".mj/settings.json", "--repo", repo, "--only", "mj", "--dry-run")

    assert "[dry-run] would update .gitignore (cps managed block" in synced.out
    assert "[dry-run] would adopt ALPHA.md" in adopted.out
    assert "[dry-run] would adopt .mj/settings.json#mcpServers.coord" in merged.out
    assert snapshot(repo, home) == before

    cps("adopt", "ALPHA.md", "--repo", repo, "--only", "alpha")
    cps("adopt", ".mj/settings.json", "--repo", repo, "--only", "mj")
    cps("sync", repo, "--only", "alpha,mj")
    before = snapshot(repo, home)

    reverted = cps("revert", repo, "--dry-run")

    assert reverted.code == 0, reverted.err
    assert "[dry-run] would restore ALPHA.md (your file" in reverted.out
    assert "[dry-run] would restore .mj/settings.json#mcpServers.coord" in reverted.out
    assert "[dry-run] would update .gitignore (cps managed block)" in reverted.out
    assert snapshot(repo, home) == before
