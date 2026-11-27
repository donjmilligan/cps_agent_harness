"""cps doctor: each category, exit codes, --json, and the edit/sync round trip."""

from __future__ import annotations

import json
import shutil
from pathlib import Path


def findings(cps, *args: str | Path) -> tuple[int, list[dict]]:
    result = cps("doctor", *args, "--json")
    payload = json.loads(result.out)
    assert payload["ok"] == (result.code == 0)
    return result.code, payload["findings"]


def by_category(items: list[dict], category: str) -> dict[str, dict]:
    return {f["target"]: f for f in items if f["category"] == category}


def test_clean_after_sync(repo: Path, cps):
    cps("sync", repo, "--all")
    result = cps("doctor", repo, "--all")
    assert result.code == 0
    assert "doctor: clean" in result.out


def test_round_trip_init_edit_doctor_sync_doctor(repo: Path, cps):
    assert cps("init", repo, "--all").code == 0
    assert cps("doctor", repo, "--all").code == 0

    (repo / ".agents" / "agents" / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: d\n---\nNew body.\n"
    )
    (repo / ".agents" / "hooks" / "guard.py").write_text("print('v2')\n")
    code, items = findings(cps, repo, "--all")
    assert code == 1
    stale = by_category(items, "stale")
    assert set(stale) == {".alpha/agents/reviewer.txt", ".alpha/hooks/guard.py"}
    assert "source .agents/hooks/guard.py changed" in stale[".alpha/hooks/guard.py"]["detail"]
    assert stale[".alpha/hooks/guard.py"]["runtimes"] == ["alpha"]

    human = cps("doctor", repo, "--all")
    assert human.code == 1
    assert "stale" in human.out
    assert "doctor: 2 stale" in human.out

    assert cps("sync", repo, "--all").code == 0
    assert findings(cps, repo, "--all") == (0, [])


def test_stale_includes_new_sources_and_orphans(repo: Path, cps):
    cps("sync", repo, "--all")
    (repo / ".agents" / "hooks" / "new.py").write_text("print('new')\n")
    (repo / ".agents" / "recipes" / "qa-check.yaml").unlink()
    _, items = findings(cps, repo, "--all")
    stale = by_category(items, "stale")
    assert "not written yet" in stale[".alpha/hooks/new.py"]["detail"]
    assert "no adapter wants it now" in stale[".alpha/recipes/qa-check.yaml"]["detail"]


def test_edited(repo: Path, cps):
    cps("sync", repo, "--all")
    (repo / ".alpha" / "hooks" / "hooks.json").write_text("{}\n")
    code, items = findings(cps, repo, "--all")
    assert code == 1
    assert list(by_category(items, "edited")) == [".alpha/hooks/hooks.json"]
    assert by_category(items, "stale") == {}


def test_dangling(repo: Path, cps):
    cps("sync", repo, "--all")
    shutil.rmtree(repo / ".agents" / "skills")
    (repo / ".agents" / "commands" / "qa-check.md").unlink()
    code, items = findings(cps, repo, "--all")
    assert code == 1
    dangling = by_category(items, "dangling")
    assert set(dangling) == {".alpha/skills", ".alpha/commands/qa-check.md"}
    assert "does not resolve" in dangling[".alpha/skills"]["detail"]


def test_foreign(repo: Path, cps):
    (repo / "ALPHA.md").write_text("mine\n")
    cps("sync", repo, "--all")
    code, items = findings(cps, repo, "--all")
    assert code == 1
    assert list(by_category(items, "foreign")) == ["ALPHA.md"]


def test_shadowed_across_one_adapters_folders(repo: Path, adapters_dir: Path, cps):
    (adapters_dir / "gamma.toml").write_text(
        'name = "gamma"\ndisplay = "G"\n'
        '[[project]]\nkind = "render"\nsource = ".agents/agents"\ntarget = ".gamma/agents"\n'
        'renderer = "upper"\n'
        '[[project]]\nkind = "link-dir"\nsource = ".agents/agents"\ntarget = ".gamma/legacy"\n'
        '[[project]]\nkind = "link-dir"\nsource = ".agents/skills"\ntarget = ".gamma/skills"\n'
    )
    (repo / ".agents" / "commands" / "reviewer.md").write_text("---\ndescription: d\n---\nx\n")
    cps("sync", repo, "--only", "gamma")
    code, items = findings(cps, repo, "--only", "gamma")
    assert code == 1
    shadowed = by_category(items, "shadowed")
    assert list(shadowed) == ["reviewer"]
    assert ".gamma/agents" in shadowed["reviewer"]["detail"]
    assert ".gamma/legacy" in shadowed["reviewer"]["detail"]
    assert shadowed["reviewer"]["runtimes"] == ["gamma"]


def test_shadowed_with_global_folder(repo: Path, home: Path, cps):
    cps("sync", repo, "--all")
    assert cps("doctor", repo, "--all").code == 0
    assert cps("install", "--all", "--from", repo).code == 0
    assert cps("doctor", repo, "--all").code == 0, "global folders only count with --global"

    code, items = findings(cps, repo, "--all", "--global")
    assert code == 1
    shadowed = by_category(items, "shadowed")
    assert set(shadowed) == {"reviewer", "demo-skill"}
    assert "~/.alpha/agents" in shadowed["reviewer"]["detail"]
    assert ".alpha/agents" in shadowed["reviewer"]["detail"]
    assert {f["category"] for f in items} == {"shadowed"}


def test_doctor_without_repo_or_global_is_an_error(tmp_path: Path, home: Path, cps):
    result = cps("doctor", tmp_path)
    assert result.code == 2
    assert "pass a repo or --global" in result.err


def test_doctor_reports_renderer_errors(repo: Path, cps, upper_renderer):
    cps("sync", repo, "--all")
    del upper_renderer.render
    code, items = findings(cps, repo, "--all")
    assert code == 1
    errors = [f for f in items if f["category"] == "error"]
    assert errors
    assert "no render(src, ctx) function" in errors[0]["detail"]
    assert by_category(items, "stale") == {}, "outputs of a failed renderer are not called orphans"
