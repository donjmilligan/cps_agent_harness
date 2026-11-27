"""cps install / uninstall: [[global]] entries under a temporary $HOME."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from .conftest import snapshot


def global_manifest(home: Path) -> Path:
    return home / ".local" / "state" / "cps" / "manifest.json"


def test_install_links_and_copies_under_home(repo: Path, home: Path, cps):
    result = cps("install", "--all", "--from", repo)
    assert result.code == 0
    skills = home / ".alpha" / "skills"
    assert skills.is_symlink()
    assert not os.path.isabs(os.readlink(skills))
    assert skills.resolve() == (repo / ".agents" / "skills").resolve()
    agent = home / ".alpha" / "agents" / "reviewer.md"
    assert agent.read_bytes() == (repo / ".agents" / "agents" / "reviewer.md").read_bytes()
    assert not agent.is_symlink()

    data = json.loads(global_manifest(home).read_text())
    assert data["source_root"] == str(repo.resolve())
    targets = {e["target"] for e in data["entries"]}
    assert targets == {".alpha/skills", ".alpha/agents/reviewer.md"}
    assert not (repo / ".agents" / ".cps-manifest.json").exists(), "install never touches the repo"


def test_install_respects_xdg_state_home(repo: Path, home: Path, tmp_path: Path, cps, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    cps("install", "--all", "--from", repo)
    assert (state / "cps" / "manifest.json").is_file()
    assert not global_manifest(home).exists()


def test_install_uses_detection_by_default(repo: Path, home: Path, cps):
    cps("install", "--from", repo)
    assert not (home / ".alpha").exists(), "alpha detects ~/.alpha, which is missing"
    (home / ".alpha").mkdir()
    cps("install", "--from", repo)
    assert (home / ".alpha" / "skills").is_symlink()


def test_install_dry_run_touches_nothing(repo: Path, home: Path, cps):
    before = snapshot(home, repo)
    result = cps("install", "--all", "--from", repo, "--dry-run")
    assert result.code == 0
    assert "[dry-run] would create ~/.alpha/skills" in result.out
    assert snapshot(home, repo) == before


def test_install_uninstall_round_trip_leaves_home_as_found(repo: Path, home: Path, cps):
    (home / ".alpha").mkdir()
    (home / ".alpha" / "personal.md").write_text("mine\n")
    before = snapshot(home)

    assert cps("install", "--all", "--from", repo).code == 0
    assert (home / ".alpha" / "skills").is_symlink()
    assert cps("install", "--all", "--from", repo).out.endswith("global: nothing to do\n")

    result = cps("uninstall")
    assert result.code == 0
    assert "remove ~/.alpha/skills" in result.out
    assert snapshot(home) == before
    assert not global_manifest(home).exists()


def test_uninstall_dry_run_touches_nothing(repo: Path, home: Path, cps):
    cps("install", "--all", "--from", repo)
    before = snapshot(home)
    result = cps("uninstall", "--dry-run")
    assert "[dry-run] would remove ~/.alpha/skills" in result.out
    assert snapshot(home) == before


def test_uninstall_keeps_an_edited_copy_and_reports_it(repo: Path, home: Path, cps):
    cps("install", "--all", "--from", repo)
    edited = home / ".alpha" / "agents" / "reviewer.md"
    edited.write_text("tuned locally\n")
    result = cps("uninstall")
    assert edited.read_text() == "tuned locally\n"
    assert "edited: ~/.alpha/agents/reviewer.md" in result.err
    assert not os.path.lexists(home / ".alpha" / "skills")
    data = json.loads(global_manifest(home).read_text())
    assert [e["target"] for e in data["entries"]] == [".alpha/agents/reviewer.md"]


def test_uninstall_never_removes_a_foreign_path(repo: Path, home: Path, cps):
    (home / ".alpha").mkdir()
    (home / ".alpha" / "skills").mkdir()
    cps("install", "--all", "--from", repo)
    assert not (home / ".alpha" / "skills").is_symlink()
    cps("uninstall")
    assert (home / ".alpha" / "skills").is_dir()


def test_uninstall_only_one_runtime(repo: Path, home: Path, adapters_dir: Path, cps):
    (adapters_dir / "gamma.toml").write_text(
        'name = "gamma"\ndisplay = "G"\n'
        '[[global]]\nkind = "link-dir"\nsource = ".agents/skills"\ntarget = ".gamma/skills"\n'
    )
    cps("install", "--all", "--from", repo)
    cps("uninstall", "--only", "gamma")
    assert not os.path.lexists(home / ".gamma" / "skills")
    assert (home / ".alpha" / "skills").is_symlink()


def test_global_doctor_after_install(repo: Path, home: Path, cps):
    cps("install", "--all", "--from", repo)
    assert cps("doctor", home, "--global", "--all").code == 0
    (repo / ".agents" / "agents" / "reviewer.md").write_text("---\nname: reviewer\n---\nv2\n")
    result = cps("doctor", home, "--global", "--all", "--json")
    payload = json.loads(result.out)
    assert result.code == 1
    assert [(f["category"], f["scope"], f["target"]) for f in payload["findings"]] == [
        ("stale", "global", "~/.alpha/agents/reviewer.md")
    ]


def test_uninstall_with_nothing_installed(home: Path, cps):
    result = cps("uninstall")
    assert result.code == 0
    assert "nothing installed" in result.out


def test_module_entry_point_runs(adapters_dir: Path, home: Path):
    env = {**os.environ, "HOME": str(home)}
    result = subprocess.run(
        [sys.executable, "-m", "cps_harness.cli", "adapters", "--adapters", str(adapters_dir)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "alpha" in result.stdout
