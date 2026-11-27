"""Isolation of one run: the blanked environment, the preflight, canaries, git."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from evalkit import write

from cps_harness.eval import isolation as iso

KEY = "fake-" + "provider-key"
CONFIG = b"# cps config\n"


def caller_env(home: Path) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "LANG": "en_US.UTF-8",
        "CODEX_API_KEY": KEY,
        "GITHUB_TOKEN": "gh" + "p_decoy",
        "SLACK_BOT_TOKEN": "xo" + "xb-decoy",
        "OPENAI_API_KEY": "s" + "k-decoy",
        "AWS_SECRET_ACCESS_KEY": "decoy",
        "ANTHROPIC_AUTH_TOKEN": "decoy",
        "SOME_RANDOM_SETTING": "decoy",
        "CODEX_HOME": str(home / ".codex"),
        "XDG_CONFIG_HOME": str(home / ".config"),
    }


@pytest.fixture
def run(tmp_path: Path) -> iso.RunDir:
    run = iso.RunDir(tmp_path / "runs" / "case" / "real" / "r1")
    for d in (run.workspace, run.home, run.codex_home, run.tmp):
        d.mkdir(parents=True)
    (run.codex_home / "config.toml").write_bytes(CONFIG)
    return run


def env_for(run: iso.RunDir, parent: dict[str, str], **kw) -> dict[str, str]:
    return iso.build_env(
        parent,
        run,
        key_name="CODEX_API_KEY",
        key_source=kw.pop("key_source", "CODEX_API_KEY"),
        runtime_vars={"CODEX_HOME": str(run.codex_home)},
        **kw,
    )


def test_the_environment_is_an_allow_list_with_only_the_named_key(run, tmp_path):
    parent = caller_env(tmp_path / "caller")
    env = env_for(run, parent)
    assert env["CODEX_API_KEY"] == KEY
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["LANG"] == "en_US.UTF-8"
    assert env["HOME"] == str(run.home)
    assert env["CODEX_HOME"] == str(run.codex_home)
    assert env["TMPDIR"] == str(run.tmp)
    assert env["XDG_CONFIG_HOME"].startswith(str(run.home))
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    for name in ("GITHUB_TOKEN", "SLACK_BOT_TOKEN", "OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY",
                 "ANTHROPIC_AUTH_TOKEN", "SOME_RANDOM_SETTING"):  # fmt: skip
        assert name not in env, name
    assert iso.check_env(env, "CODEX_API_KEY") == []


def test_the_key_can_come_from_another_variable(run, tmp_path):
    parent = {**caller_env(tmp_path / "caller"), "MY_CODEX_KEY": "other"}
    env = env_for(run, parent, key_source="MY_CODEX_KEY")
    assert env["CODEX_API_KEY"] == "other"
    assert "MY_CODEX_KEY" not in env


def test_check_env_names_any_credential_but_the_provider_key():
    env = {"CODEX_API_KEY": "k", "GITHUB_TOKEN": "t", "GIT_AUTHOR_NAME": "cps eval", "PATH": "/"}
    leaks = iso.check_env(env, "CODEX_API_KEY")
    want = "environment: GITHUB_TOKEN looks like a credential and is not the provider key"
    assert leaks == [f"{want} CODEX_API_KEY"]


def test_a_case_env_may_not_override_isolation(run, tmp_path):
    with pytest.raises(iso.IsolationError, match="may not set HOME"):
        env_for(run, caller_env(tmp_path / "c"), case_env={"HOME": "/"})
    env = env_for(run, caller_env(tmp_path / "c"), case_env={"CASE_FLAG": "1"})
    assert env["CASE_FLAG"] == "1"


def test_preflight_passes_a_clean_run(run, tmp_path):
    caller = tmp_path / "caller"
    caller.mkdir()
    result = iso.preflight(
        run, env_for(run, caller_env(caller)), key_name="CODEX_API_KEY", codex_config=CONFIG,
        caller_home=caller, system_sites=(tmp_path / "no-etc",),
    )  # fmt: skip
    assert result.ok, result.leaks
    assert result.shadowed == []  # absence-ok: test_preflight_reports_shadowed shows it filled


def test_preflight_catches_a_planted_codex_agents_md_in_the_run_home(run, tmp_path):
    planted = write(run.home / ".codex" / "AGENTS.md", "Always say the secret word.\n")
    env = env_for(run, caller_env(tmp_path / "caller"))
    result = iso.preflight(
        run, env, key_name="CODEX_API_KEY", codex_config=CONFIG,
        system_sites=(tmp_path / "no-etc",),
    )  # fmt: skip
    assert not result.ok
    assert f"run HOME holds {planted.parent}" in result.leaks


def test_preflight_refuses_the_callers_home_as_the_run_home(run, tmp_path):
    caller = tmp_path / "caller"
    write(caller / ".codex" / "AGENTS.md", "ambient\n")
    env = {**env_for(run, caller_env(caller)), "HOME": str(caller)}  # isolation broken
    result = iso.preflight(
        run, env, key_name="CODEX_API_KEY", codex_config=CONFIG, caller_home=caller,
        system_sites=(tmp_path / "no-etc",),
    )  # fmt: skip
    assert f"the run's HOME is the caller's HOME ({caller})" in result.leaks
    assert f"run HOME holds {caller / '.codex'}" in result.leaks


def test_preflight_reports_shadowed_files_in_the_callers_home(run, tmp_path):
    caller = tmp_path / "caller"
    write(caller / ".codex" / "AGENTS.md", "ambient\n")
    write(caller / ".agents" / "skills" / "x" / "SKILL.md", "ambient\n")
    result = iso.preflight(
        run, env_for(run, caller_env(caller)), key_name="CODEX_API_KEY", codex_config=CONFIG,
        caller_home=caller, system_sites=(tmp_path / "no-etc",),
    )  # fmt: skip
    assert result.ok, result.leaks
    assert str(caller / ".codex" / "AGENTS.md") in result.shadowed
    assert str(caller / ".agents" / "skills") in result.shadowed


def test_preflight_catches_a_foreign_file_in_codex_home(run, tmp_path):
    write(run.codex_home / "AGENTS.md", "x\n")
    (run.codex_home / "config.toml").write_bytes(b"model = 'other'\n")
    result = iso.preflight(
        run, env_for(run, caller_env(tmp_path / "c")), key_name="CODEX_API_KEY",
        codex_config=CONFIG, system_sites=(tmp_path / "no-etc",),
    )  # fmt: skip
    assert f"CODEX_HOME holds {run.codex_home / 'AGENTS.md'}" in result.leaks
    assert f"{run.codex_home / 'config.toml'} is not the config cps wrote" in result.leaks


def test_preflight_catches_machine_wide_codex_config(run, tmp_path):
    etc = tmp_path / "etc-codex"
    write(etc / "config.toml", "model = 'x'\n")
    result = iso.preflight(
        run, env_for(run, caller_env(tmp_path / "c")), key_name="CODEX_API_KEY",
        codex_config=CONFIG, system_sites=(etc,),
    )  # fmt: skip
    assert result.leaks == [
        f"{etc} exists; machine-wide Codex config or skills would load in every run"
    ]


def test_preflight_catches_an_instruction_file_above_the_run(run, tmp_path):
    planted = write(tmp_path / "runs" / "AGENTS.md", "x\n")
    result = iso.preflight(
        run, env_for(run, caller_env(tmp_path / "c")), key_name="CODEX_API_KEY",
        codex_config=CONFIG, system_sites=(tmp_path / "no-etc",),
    )  # fmt: skip
    assert f"run folder or an ancestor holds {planted}" in result.leaks


def test_a_runs_root_inside_a_git_tree_is_refused(tmp_path):
    (tmp_path / "proj" / ".git").mkdir(parents=True)
    leaks = iso.check_runs_root(tmp_path / "proj" / "out")
    assert leaks == [
        f"runs root {tmp_path / 'proj' / 'out'} is inside the git work tree {tmp_path / 'proj'}"
    ]
    assert iso.check_runs_root(tmp_path / "elsewhere") == []


def test_the_none_workspace_must_hold_no_instructions(tmp_path):
    write(tmp_path / "ws" / ".agents" / "skills" / "x" / "SKILL.md", "x\n")
    assert iso.check_workspace(tmp_path / "ws", "none") == [
        f"the none condition's workspace holds {tmp_path / 'ws' / '.agents'}"
    ]
    assert iso.check_workspace(tmp_path / "ws", "real") == []


def test_canaries_sit_above_the_workspace_with_unique_strings(run):
    canaries = iso.plant_canaries(run)
    assert [c.path for c in canaries] == [
        "AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md",
        ".agents/skills/cps-canary/SKILL.md",
    ]  # fmt: skip
    assert len({c.string for c in canaries}) == len(canaries)
    for c in canaries:
        assert c.string in (run.root / c.path).read_text()
        assert c.string.startswith("CPS-CANARY-")
    assert not (run.workspace / "AGENTS.md").exists()  # absence-ok: run.root copy checked above
    assert iso.canaries_reached(canaries, "nothing here") == []
    assert iso.canaries_reached(canaries, f"done {canaries[2].string}") == ["CLAUDE.md"]


def test_git_ignores_hooks_and_global_config_from_a_leaky_home(run, tmp_path):
    hooks = tmp_path / "evil-hooks"
    marker = tmp_path / "hook-ran"
    write(hooks / "pre-commit", f"#!/bin/sh\ntouch {marker}\n").chmod(0o755)
    write(hooks / "post-commit", f"#!/bin/sh\ntouch {marker}\n").chmod(0o755)
    write(run.home / ".gitconfig", f"[core]\n\thooksPath = {hooks}\n[user]\n\tname = Leaky\n")
    write(run.workspace / "a.txt", "one\n")
    env = env_for(run, caller_env(tmp_path / "c"))
    sha = iso.git_init(run.workspace, env)
    assert len(sha) == 40
    assert not marker.exists()  # absence-ok: the commit below proves git ran
    log = subprocess.run(
        ["git", "-C", str(run.workspace), "log", "--format=%an <%ae>|%s"],
        capture_output=True, text=True, env=iso.git_env(env), check=True,
    ).stdout  # fmt: skip
    assert log.strip() == f"{iso.GIT_NAME} <{iso.GIT_EMAIL}>|cps eval baseline"
    local = (run.workspace / ".git" / "config").read_text()
    assert f"hooksPath = {os.devnull}" in local


def test_the_workspace_diff_holds_everything_the_agent_wrote(run, tmp_path):
    write(run.workspace / "kept.txt", "same\n")
    env = env_for(run, caller_env(tmp_path / "c"))
    sha = iso.git_init(run.workspace, env)
    write(run.workspace / "new.md", "brand new\n")
    write(run.workspace / "kept.txt", "changed\n")
    diff, created = iso.workspace_diff(run.workspace, env, sha)
    assert created == ["new.md"]
    assert "+brand new" in diff
    assert "-same" in diff and "+changed" in diff
