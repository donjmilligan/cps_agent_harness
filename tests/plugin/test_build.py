"""cps plugin build: golden output, hook quoting, matcher mapping, rules, MCP and userConfig."""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path, PurePosixPath

import pytest
from _helpers import (
    REPO,
    ROOT_VAR,
    assert_golden,
    fixture_repo,
    load,
    read_tree,
    run,
    write,
)

from cps_harness import frontmatter
from cps_harness.plugin import build, names
from cps_harness.plugin.build import map_matcher


def _build(capsys, repo: Path, out: Path, *extra: str) -> tuple[int, str, str]:
    return run(capsys, "plugin", "build", str(repo), "--out", str(out), *extra)


@pytest.fixture
def built(tmp_path, capsys) -> Path:
    repo = fixture_repo(tmp_path)
    out = tmp_path / "out" / "fixture-plugin"
    code, stdout, err = _build(capsys, repo, out, "--name", "fixture-plugin")
    assert code == 0, err
    assert "plugin fixture-plugin: wrote" in stdout
    return out


# --------------------------------------------------------------------------- golden


def test_build_matches_golden(built):
    assert_golden("plugin", read_tree(built))


def test_layout_has_every_component(built):
    files = set(read_tree(built))
    for rel in (
        ".claude-plugin/plugin.json",
        "agents/reviewer.md",
        "skills/demo-skill/SKILL.md",
        "skills/demo-skill/notes.md",
        "skills/rule-testing/SKILL.md",
        "skills/rule-secrets/SKILL.md",
        "commands/qa-check.md",
        "hooks/hooks.json",
        "hooks/guard.py",
        "hooks/session_start.py",
        ".mcp.json",
    ):
        assert PurePosixPath(rel) in files, rel
    # The source hooks.json is replaced by the rendered one, and AGENTS.md has
    # no plugin component: neither ships as-is.
    assert load(built, "hooks/hooks.json").keys() == {"hooks"}
    assert PurePosixPath("AGENTS.md") not in files


def test_eval_cases_are_left_out(tmp_path, capsys):
    """Contract v1.2: `.agents/evals/` is test data for `cps eval`, not a component."""
    repo = fixture_repo(tmp_path)
    case = repo / ".agents" / "evals" / "demo-case"
    write(case / "prompt.md", "EVAL-CASE-MARKER: say hello.\n")
    write(case / "graders" / "hello.md", "---\ntype: regex\npattern: hello\n---\n")
    out = tmp_path / "out" / "fixture-plugin"
    code, _, err = _build(capsys, repo, out, "--name", "fixture-plugin")
    assert code == 0, err
    tree = read_tree(out)
    assert PurePosixPath("skills/demo-skill/SKILL.md") in tree  # the build ran
    assert [rel for rel in tree if "evals" in rel.parts or "demo-case" in rel.parts] == []
    assert [rel for rel, text in tree.items() if "EVAL-CASE-MARKER" in text] == []


def test_unknown_plugin_part_is_refused(tmp_path):
    with pytest.raises(build.PluginError, match="unknown plugin part"):
        build.render_plugin(
            fixture_repo(tmp_path), build.Options(name="x", parts=frozenset({"evals"}))
        )


def test_hook_scripts_keep_their_executable_bit(built):
    assert os.access(built / "hooks" / "guard.py", os.X_OK)
    assert not os.access(built / "hooks" / "hooks.json", os.X_OK)


def test_skills_and_commands_are_byte_copies(built, tmp_path):
    repo = tmp_path / "src-repo" / ".agents"
    assert (built / "skills/demo-skill/notes.md").read_bytes() == (
        repo / "skills/demo-skill/notes.md"
    ).read_bytes()
    assert (built / "commands/qa-check.md").read_bytes() == (
        repo / "commands/qa-check.md"
    ).read_bytes()


# --------------------------------------------------------------------------- hooks


def test_hook_commands_quote_plugin_root(built):
    hooks = load(built, "hooks/hooks.json")["hooks"]
    commands = [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]]
    assert commands == [
        f'python3 "{ROOT_VAR}/hooks/guard.py"',
        f'python3 "{ROOT_VAR}/hooks/session_start.py"',
    ]
    # Behaviour, not just shape: once the root expands to a path with a space,
    # the shell still sees the script as one word.
    for command in commands:
        expanded = command.replace(ROOT_VAR, "/opt/My Plugins/x")
        words = shlex.split(expanded)
        assert len(words) == 2
        assert words[1].startswith("/opt/My Plugins/x/hooks/")


def test_hook_matchers_and_timeouts_carry_over(built):
    hooks = load(built, "hooks/hooks.json")["hooks"]
    pre = hooks["PreToolUse"][0]
    assert pre["matcher"] == "Bash"
    assert pre["hooks"][0]["timeout"] == 10
    assert "matcher" not in hooks["SessionStart"][0]


def test_hook_command_without_python_is_quoted_alone():
    assert build.plugin_hook_command({"command": "fmt.sh"}) == f'"{ROOT_VAR}/hooks/fmt.sh"'


@pytest.mark.parametrize(
    ("matcher", "expected"),
    [
        ("mcp__slack__send_message", "mcp__plugin_demo_slack__send_message"),
        ("^mcp__slack__.*", "^mcp__plugin_demo_slack__.*"),
        ("mcp__slack__a|mcp__clickup__b", "mcp__plugin_demo_slack__a|mcp__plugin_demo_clickup__b"),
        ("Bash", "Bash"),
        ("^mcp__.*([Ss]lack|[Cc]lick[Uu]p).*__", "^mcp__.*([Ss]lack|[Cc]lick[Uu]p).*__"),
        ("mcp__github__x", "mcp__github__x"),  # not this plugin's server: untouched
    ],
)
def test_map_matcher(matcher, expected):
    assert map_matcher(matcher, "demo", ["slack", "clickup"]) == expected


def test_matchers_for_own_mcp_servers_are_renamed_in_output(tmp_path, capsys):
    repo = tmp_path / "r"
    write(repo / ".agents/mcp.json", json.dumps({"mcpServers": {"slack": {"command": "x"}}}))
    write(repo / ".agents/hooks/g.py", "print(1)\n")
    hooks = {
        "hooks": [
            {"event": "PreToolUse", "matcher": "mcp__slack__send", "command": "g.py"},
            {"event": "PreToolUse", "matcher": "Bash", "command": "g.py"},
        ]
    }
    write(repo / ".agents/hooks/hooks.json", json.dumps(hooks))
    out = tmp_path / "out"
    code, _, err = _build(capsys, repo, out, "--name", "demo")
    assert code == 0, err
    groups = load(out, "hooks/hooks.json")["hooks"]["PreToolUse"]
    assert [g["matcher"] for g in groups] == ["mcp__plugin_demo_slack__send", "Bash"]


def test_hook_naming_a_missing_script_is_an_error(tmp_path, capsys):
    repo = tmp_path / "r"
    write(repo / ".agents/hooks/hooks.json", '{"hooks": [{"event": "Stop", "command": "no.py"}]}')
    code, _, err = _build(capsys, repo, tmp_path / "out", "--name", "demo")
    assert code == 2
    assert "no script 'no.py'" in err


# --------------------------------------------------------------------------- agents and rules


def test_agent_tier_maps_through_the_claude_renderer(built):
    meta, body = frontmatter.split((built / "agents/reviewer.md").read_text())
    assert meta["model"] == "opus"
    assert meta["tools"] == ["Read", "Grep", "Bash"]
    assert body.splitlines()[0] == (
        "<!-- generated by cps from .agents/agents/reviewer.md. "
        "Edit the source, then run cps plugin build. -->"
    )


def test_rule_with_globs_becomes_a_skill_with_paths(built):
    meta, _ = frontmatter.split((built / "skills/rule-testing/SKILL.md").read_text())
    assert meta == {
        "name": "rule-testing",
        "description": "Tests ship in the same commit as the code they cover.",
        "paths": ["src/**/*.py", "tests/**/*.py"],
    }


def test_always_rule_becomes_a_skill_without_paths(built):
    meta, body = frontmatter.split((built / "skills/rule-secrets/SKILL.md").read_text())
    assert meta == {"name": "rule-secrets", "description": "Never commit secrets."}
    assert "No keys, tokens or `.env` files in commits." in body


def test_rule_skill_name_clash_is_an_error(tmp_path, capsys):
    repo = tmp_path / "r"
    write(repo / ".agents/rules/x.md", "---\ndescription: d\n---\nbody\n")
    write(repo / ".agents/skills/rule-x/SKILL.md", "---\nname: rule-x\ndescription: d\n---\n")
    code, _, err = _build(capsys, repo, tmp_path / "out", "--name", "demo")
    assert code == 2
    assert "skill 'rule-x' already exists" in err


# --------------------------------------------------------------------------- manifest


def test_manifest_defaults_and_flags(tmp_path, capsys):
    repo = fixture_repo(tmp_path)
    out = tmp_path / "out"
    args = ["--name", "demo", "--version", "1.2.3", "--author", "Alex Example"]
    code, _, err = _build(capsys, repo, out, *args, "--description", "Demo tools")
    assert code == 0, err
    assert load(out, ".claude-plugin/plugin.json") == {
        "name": "demo",
        "version": "1.2.3",
        "description": "Demo tools",
        "author": {"name": "Alex Example"},
    }


@pytest.mark.parametrize(
    "bad", ["Demo", "demo_tools", "claude-tools", "anthropic-x", "claude", "official-claude-x"]
)
def test_refuses_names_claude_code_rejects(tmp_path, capsys, bad):
    repo = fixture_repo(tmp_path)
    out = tmp_path / "out"
    code, _, err = _build(capsys, repo, out, "--name", bad)
    assert code == 2
    assert "plugin name" in err
    assert not out.exists()


def test_default_name_is_the_folder_slug_outside_git(tmp_path):
    folder = tmp_path / "My_Project"
    folder.mkdir()
    assert names.default_name(folder) == "my-project"


def test_default_name_in_a_worktree_is_the_primary_checkout(tmp_path):
    import subprocess

    main = tmp_path / "Main_Repo"
    main.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "-C", str(main), "init", "-q"], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    wt = tmp_path / "task-slug"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", str(wt)], check=True)
    assert names.default_name(wt) == "main-repo"
    assert names.default_name(main) == "main-repo"


# --------------------------------------------------------------------------- MCP and userConfig


def _token(*parts: str) -> str:
    return "".join(parts)  # assembled at runtime so no token shape sits in the source


@pytest.fixture
def mcp_repo(tmp_path) -> Path:
    repo = tmp_path / "r"
    mcp = {
        "mcpServers": {
            "slack": {"command": "uv", "args": ["run", "--project", "clients/slack", "srv"]},
            "clickup": {
                "command": "uv",
                "args": ["run", "--project=clients/clickup", "srv"],
                "env": {"KEEP": "1"},
            },
        },
        "x-env-passthrough": ["SLACK_BOT_TOKEN", "CLICKUP_TEAM_ID", "HARNESS_ENV_FILE"],
    }
    write(repo / ".agents/mcp.json", json.dumps(mcp))
    write(
        repo / ".env.example",
        "# preamble that is not help text\n\n"
        "# --- Slack MCP server: a bot.\n"
        "# Bot token, starts with xoxb-.\n"
        f"SLACK_BOT_TOKEN={_token('xo', 'xb-', '000-fake')}\n\n"
        "# --- ClickUp\n"
        "# Workspace id.\n"
        "CLICKUP_TEAM_ID=C0TEST\n\n"
        "# --- Optional.\n"
        "HARNESS_ENV_FILE=\n",
    )
    write(repo / "clients/slack/pyproject.toml", "[project]\nname = 'srv'\n")
    write(repo / "clients/slack/.env", f"SLACK_BOT_TOKEN={_token('xo', 'xb-', 'secret')}\n")
    write(repo / "clients/slack/.cache/raw/msg.json", "{}\n")
    write(repo / "clients/slack/.env.example", "SLACK_BOT_TOKEN=\n")
    write(repo / "clients/clickup/pyproject.toml", "[project]\nname = 'srv'\n")
    return repo


def test_user_config_holds_env_var_names_only(mcp_repo, tmp_path, capsys):
    out = tmp_path / "out"
    code, _, err = _build(capsys, mcp_repo, out, "--name", "demo")
    assert code == 0, err
    config = load(out, ".claude-plugin/plugin.json")["userConfig"]
    assert config == {
        "SLACK_BOT_TOKEN": {
            "type": "string",
            "title": "SLACK_BOT_TOKEN",
            "description": "Bot token, starts with xoxb-.",
            "sensitive": True,
        },
        "CLICKUP_TEAM_ID": {
            "type": "string",
            "title": "CLICKUP_TEAM_ID",
            "description": "Workspace id.",
        },
        "HARNESS_ENV_FILE": {
            "type": "string",
            "title": "HARNESS_ENV_FILE",
            "description": "Value for the HARNESS_ENV_FILE environment variable of the "
            "plugin's MCP servers.",
        },
    }


def test_no_env_value_reaches_the_output(mcp_repo, tmp_path, capsys):
    out = tmp_path / "out"
    code, _, err = _build(capsys, mcp_repo, out, "--name", "demo")
    assert code == 0, err
    text = "\n".join(read_tree(out).values())
    assert "SLACK_BOT_TOKEN" in text  # presence: the name is there...
    assert _token("xo", "xb-", "000-fake") not in text  # ...the .env.example value is not
    assert _token("xo", "xb-", "secret") not in text  # nor a bundled folder's .env
    assert "C0TEST" not in text


def test_mcp_env_references_user_config_per_server(mcp_repo, tmp_path, capsys):
    out = tmp_path / "out"
    code, _, err = _build(capsys, mcp_repo, out, "--name", "demo")
    assert code == 0, err
    servers = load(out, ".mcp.json")["mcpServers"]
    assert servers["slack"]["env"] == {
        "UV_PROJECT_ENVIRONMENT": "${CLAUDE_PLUGIN_DATA}/venvs/slack",
        "SLACK_BOT_TOKEN": "${user_config.SLACK_BOT_TOKEN}",
        "HARNESS_ENV_FILE": "${user_config.HARNESS_ENV_FILE}",
    }
    assert servers["clickup"]["env"] == {
        "KEEP": "1",
        "UV_PROJECT_ENVIRONMENT": "${CLAUDE_PLUGIN_DATA}/venvs/clickup",
        "CLICKUP_TEAM_ID": "${user_config.CLICKUP_TEAM_ID}",
        "HARNESS_ENV_FILE": "${user_config.HARNESS_ENV_FILE}",
    }
    assert "x-env-passthrough" not in load(out, ".mcp.json")


def test_mcp_repo_paths_are_bundled_and_rewritten(mcp_repo, tmp_path, capsys):
    out = tmp_path / "out"
    code, stdout, err = _build(capsys, mcp_repo, out, "--name", "demo")
    assert code == 0, err
    servers = load(out, ".mcp.json")["mcpServers"]
    assert servers["slack"]["args"] == ["run", "--project", f"{ROOT_VAR}/clients/slack", "srv"]
    assert servers["clickup"]["args"] == ["run", f"--project={ROOT_VAR}/clients/clickup", "srv"]
    assert (out / "clients/slack/pyproject.toml").is_file()
    assert (out / "clients/slack/.env.example").is_file()
    assert not (out / "clients/slack/.env").exists()  # secrets never bundled
    assert not (out / "clients/slack/.cache").exists()  # nor message caches
    assert "note: bundled clients/slack for the MCP servers" in stdout


def test_mcp_without_passthrough_has_no_user_config(built):
    assert "userConfig" not in load(built, ".claude-plugin/plugin.json")
    assert load(built, ".mcp.json") == {
        "mcpServers": {"coord": {"command": "uv", "args": ["run", "harness-coord-mcp"]}}
    }


def test_absolute_path_in_mcp_json_is_refused(tmp_path, capsys):
    repo = tmp_path / "r"
    srv = {"mcpServers": {"x": {"command": "node", "args": [str(tmp_path / "srv.js")]}}}
    write(repo / ".agents/mcp.json", json.dumps(srv))
    code, _, err = _build(capsys, repo, tmp_path / "out", "--name", "demo")
    assert code == 2
    assert "absolute path" in err


# --------------------------------------------------------------------------- no absolute paths


def test_output_holds_no_absolute_path(mcp_repo, tmp_path, capsys):
    write(mcp_repo / ".agents/hooks/g.py", "print(1)\n")
    write(
        mcp_repo / ".agents/hooks/hooks.json",
        '{"hooks": [{"event": "Stop", "command": "g.py"}]}',
    )
    out = tmp_path / "out"
    code, _, err = _build(capsys, mcp_repo, out, "--name", "demo")
    assert code == 0, err
    tree = read_tree(out)
    assert len(tree) > 5  # positive control: there is output to scan
    joined = "\n".join(tree.values())
    assert ROOT_VAR in joined  # paths go through the plugin root variable
    for needle in (str(tmp_path), str(mcp_repo), str(REPO), str(Path.home())):
        for rel, text in tree.items():
            assert needle not in text, f"{rel} names {needle}"


def test_real_repo_builds_with_slack_and_clickup_settings(tmp_path, capsys):
    out = tmp_path / "out"
    code, _, err = _build(capsys, REPO, out, "--name", "cps-agent-harness")
    assert code == 0, err
    config = load(out, ".claude-plugin/plugin.json")["userConfig"]
    for key in ("SLACK_BOT_TOKEN", "CLICKUP_API_TOKEN"):
        assert config[key]["sensitive"] is True
        assert "default" not in config[key]
    assert {"HARNESS_SLACK_ALLOWED_CHANNELS", "CLICKUP_TEAM_ID"} <= set(config)
    tree = read_tree(out)
    for rel, text in tree.items():
        assert str(REPO) not in text, rel
        assert str(Path.home()) not in text, rel
    assert not any(rel.name == ".env" for rel in tree)
