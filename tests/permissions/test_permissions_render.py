"""Golden renders of the fixture permissions.json per runtime, the adapter wiring,
and `cps sync` / `cps install` end to end in a temp repo and a temp HOME."""

from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path

import pytest
from _perm_support import BY_RUNTIME, FIXTURE, REPO, TARGETS, assert_golden, render

from cps_harness import adapters, cli
from cps_harness import permissions as perms

RENDERING = {t.runtime for t in TARGETS}
#: Runtimes with a file-based mechanism that cps does not render yet (docs/permissions.md);
#: their TOML headers say "mechanism exists, not yet rendered".
NOT_YET_RENDERED = {"roo", "vibe", "windsurf"}
#: Runtimes with no file-based mechanism a repo can ship (docs/permissions.md).
NO_MECHANISM = {"copilot", "kiro", "goose", "amp", "cline", "agentsmd"}
NOT_RENDERING = NO_MECHANISM | NOT_YET_RENDERED


def test_every_adapter_is_classified_for_permissions():
    on_disk = {p.stem for p in (REPO / "adapters").glob("*.toml")}
    assert len(on_disk) == 16
    assert on_disk == RENDERING | NOT_RENDERING
    assert not RENDERING & NOT_RENDERING


@pytest.mark.parametrize("runtime", sorted(NOT_RENDERING))
def test_unrendered_adapter_header_says_why_with_a_doc_url(runtime):
    text = (REPO / "adapters" / f"{runtime}.toml").read_text(encoding="utf-8")
    header = [line for line in text.splitlines() if line.startswith("#")]
    at = next(i for i, line in enumerate(header) if "permissions" in line)
    note = " ".join(header[at : at + 8])
    assert "https://" in note, f"{runtime}: the permissions note names no doc URL"
    exists = "mechanism exists, not yet rendered" in note
    assert exists == (runtime in NOT_YET_RENDERED), runtime


@pytest.mark.parametrize("runtime", sorted(RENDERING))
def test_render_matches_golden(runtime):
    assert_golden(runtime, render(BY_RUNTIME[runtime]))


def test_claude_fragment_keeps_hooks_and_adds_permissions():
    doc = json.loads(render(BY_RUNTIME["claude"]))
    assert list(doc) == ["hooks", "permissions"]
    assert doc["permissions"]["ask"][:2] == ["Bash(git push *)", "Edit(**/*.lock)"]
    assert "mcp__tracker__delete_task" in doc["permissions"]["deny"]
    assert "Read(!.env.example)" in doc["permissions"]["deny"]


def test_codex_keeps_prefix_rules_and_names_what_it_drops():
    text = render(BY_RUNTIME["codex"])
    assert '    pattern = ["git", "push"],\n    decision = "prompt",' in text
    assert '    pattern = ["rm", "-rf"],\n    decision = "forbidden",' in text
    assert "# not expressible: deny Bash(git push * --force*)" in text
    assert "# not expressible: allow Bash(npm run build)" in text  # exact allow would widen


def test_codex_global_render_is_the_same_rules():
    target = BY_RUNTIME["codex"]
    assert render(target, scope="global") == render(target, scope="project")


def test_gemini_regex_matches_like_claude_code():
    import re

    from cps_harness.renderers.gemini import command_regex

    def hits(pattern: str, command: str) -> bool:
        encoded = '\x00"command":' + json.dumps(command)
        return re.match(rf'\x00"command":"(?:{command_regex(pattern)})', encoded) is not None

    assert hits("git push * --force*", "git push origin main --force-with-lease")
    assert not hits("git push * --force*", "git push origin main")
    assert hits("rm -rf *", "rm -rf")  # a trailing ' *' also matches the bare command
    assert hits("rm -rf *", "rm -rf build/")
    assert not hits("rm -rf *", "rm -rfoo")
    assert hits("npm run build", "npm run build")
    assert not hits("npm run build", "npm run build --watch")  # exact stays exact
    assert hits('echo *"x"*', 'echo "x"')  # quotes are matched JSON-encoded


def test_qwen_and_grok_write_rules_into_their_project_config():
    qwen = json.loads(render(BY_RUNTIME["qwen"]))
    assert {"mcpServers", "hooks", "permissions"} <= set(qwen)
    assert "mcp__coord" in qwen["permissions"]["allow"]  # coord__* -> whole server
    grok = tomllib.loads(render(BY_RUNTIME["grok"]))
    assert set(grok) == {"mcp_servers", "permission"}
    assert "MCPTool(tracker__delete_task)" in grok["permission"]["deny"]


@pytest.mark.parametrize("runtime", sorted(RENDERING | NOT_RENDERING))
def test_adapter_renders_permissions_or_lists_them_unsupported(runtime):
    adapter = adapters.parse_adapter(REPO / "adapters" / f"{runtime}.toml")
    sources = {
        (spec.source, spec.renderer) for scope in adapters.SCOPES for spec in adapter.specs(scope)
    }
    reads = {(".agents/permissions.json", runtime), (".agents", runtime)}
    if runtime in NOT_RENDERING:
        assert "permissions" in adapter.unsupported
        assert not any(s == ".agents/permissions.json" for s, _ in sources)
    else:
        assert sources & reads, f"{runtime} has no entry that reads permissions.json"
        assert any(u.startswith("permissions:") for u in adapter.unsupported), runtime
    text = (REPO / "adapters" / f"{runtime}.toml").read_text(encoding="utf-8")
    header = "\n".join(line for line in text.splitlines() if line.startswith("#"))
    assert "permissions" in header, f"{runtime}: the TOML header doesn't document permissions"


def test_permissions_is_contract_vocabulary_for_unsupported():
    assert adapters.unsupported_error("permissions") is None
    assert adapters.unsupported_error("permissions:ask") is None
    assert "not one of" in adapters.unsupported_error("permission:ask")


# --------------------------------------------------------------------------- end to end


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE, repo)
    return repo, home


ONLY = "claude,codex,cursor,gemini,qwen,grok,opencode"


def test_sync_writes_every_project_rule_file_and_keeps_user_cursor_keys(sandbox, capsys):
    repo, _ = sandbox
    cursor_cli = repo / ".cursor" / "cli.json"
    cursor_cli.parent.mkdir()
    cursor_cli.write_text('{\n  "editor": {"vimMode": true}\n}\n', encoding="utf-8")
    assert cli.main(["sync", str(repo), "--only", ONLY]) == 0
    claude = json.loads((repo / ".claude" / "settings.cps.json").read_text(encoding="utf-8"))
    assert "Bash(rm -rf *)" in claude["permissions"]["deny"]
    assert "prefix_rule(" in (repo / ".codex" / "rules" / "cps.rules").read_text(encoding="utf-8")
    cursor = json.loads(cursor_cli.read_text(encoding="utf-8"))
    assert cursor["editor"] == {"vimMode": True}  # the user's key is kept
    assert "Shell(rm:-rf *)" in cursor["permissions"]["deny"]
    assert "permissions" in json.loads((repo / ".qwen" / "settings.json").read_text())
    assert "[permission]" in (repo / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert "permissions" in json.loads((repo / ".opencode" / "opencode.json").read_text())
    assert not (repo / ".gemini" / "policies").exists()  # absence-ok: project tier disabled
    assert cli.main(["doctor", str(repo), "--only", ONLY, "--no-lint"]) == 0
    capsys.readouterr()


def test_install_writes_global_rule_files_under_home(sandbox, capsys):
    _, home = sandbox
    assert cli.main(["install", "--only", "codex,gemini", "--from", str(FIXTURE)]) == 0
    policy = (home / ".gemini" / "policies" / "cps.toml").read_text(encoding="utf-8")
    assert 'decision = "ask_user"' in policy
    assert "prefix_rule(" in (home / ".codex" / "rules" / "cps.rules").read_text(encoding="utf-8")
    capsys.readouterr()


def test_sync_refuses_an_invalid_file_and_names_the_problem(sandbox, capsys):
    repo, _ = sandbox
    (repo / ".agents" / perms.FILE_NAME).write_text(
        '{"deny": [{"tool": "mcp__slack__reply", "reason": "r"}]}', encoding="utf-8"
    )
    code = cli.main(["sync", str(repo), "--only", "codex"])
    out = capsys.readouterr()
    assert code != 0
    assert "write MCP tools as <server>__<tool>" in out.out + out.err
    assert not (repo / ".codex" / "rules").exists()
