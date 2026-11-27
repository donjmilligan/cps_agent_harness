"""Supply-chain checks: unpinned MCP launchers, broad-scope hooks, vendored skills."""

from __future__ import annotations

import json

import pytest

from cps_harness.lint.findings import ERROR, WARN

from ._helpers import of, run, skill

SHA = "0123456789abcdef0123456789abcdef01234567"


def mcp(command: str, args: list[str] | None = None) -> dict[str, str]:
    server: dict[str, object] = {"command": command}
    if args is not None:
        server["args"] = args
    return {"mcp.json": json.dumps({"mcpServers": {"srv": server}})}


@pytest.mark.parametrize(
    ("command", "args", "why"),
    [
        ("npx", ["-y", "some-mcp"], "no version"),
        ("npx", ["-y", "some-mcp@latest"], "'latest' is a tag or range"),
        ("npx", ["--yes", "@scope/some-mcp@^1.2.0"], "'^1.2.0' is a tag or range"),
        ("npx", ["-y", "-p", "some-mcp@next", "some-bin"], "'next'"),
        ("npx", ["-y", "github:owner/some-mcp"], "git source without a 40-hex commit"),
        ("npx -y some-mcp@latest", None, "'latest'"),
        ("cmd", ["/c", "npx", "-y", "some-mcp"], "no version"),
        ("bunx", ["some-mcp@1"], "'1' is a tag or range"),
        ("pnpm", ["dlx", "some-mcp"], "no version"),
        ("uvx", ["some-mcp"], "no version"),
        ("uvx", ["some-mcp@latest"], "'latest' is a tag"),
        ("uvx", ["--from", "some-mcp>=1.0", "some-mcp"], "version range"),
        ("uvx", ["--from", "git+https://example.invalid/o/r", "srv"], "git source without"),
        ("uvx", ["--with", "extra-dep", "some-mcp==1.2.3"], "'extra-dep': no version"),
        ("uv", ["tool", "run", "some-mcp"], "no version"),
    ],
)
def test_floating_launchers_are_errors(tree, command, args, why):
    found = of(run(tree(mcp(command, args))), "mcp-unpinned")
    assert len(found) == 1, found
    assert (found[0].path, found[0].severity) == (".agents/mcp.json", ERROR)
    assert why in found[0].message
    assert "server 'srv'" in found[0].message


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("npx", ["-y", "some-mcp@1.2.3"]),
        ("npx", ["-y", "@scope/some-mcp@1.2.3-rc.1"]),
        ("npx", ["-y", "-p", "some-mcp@2.0.0", "some-bin"]),
        ("npx", ["-y", f"github:owner/some-mcp#{SHA}"]),
        ("npx", ["./local-server"]),
        ("uvx", ["some-mcp==1.2.3"]),
        ("uvx", ["some-mcp@1.2.3"]),
        ("uvx", ["--from", "some-mcp[cli]==1.2.3", "some-mcp"]),
        ("uvx", ["--from", f"git+https://example.invalid/o/r@{SHA}", "srv"]),
        ("uvx", ["--python", "3.12", "some-mcp==1.0.0"]),
        ("uv", ["run", "--project", "clients/coord", "coord-mcp"]),
        ("python3", ["-m", "server"]),
    ],
)
def test_pinned_local_and_non_runner_launchers_pass(tree, command, args):
    found = run(tree(mcp(command, args)))
    assert of(found, "mcp-unpinned") == []  # absence-ok: same shapes unpinned are red above
    assert found == [], found


def test_remote_server_is_not_a_launcher(tree):
    root = tree({"mcp.json": json.dumps({"mcpServers": {"r": {"url": "https://example.invalid"}}})})
    assert run(root) == []  # absence-ok: a url server has no command to check


def test_unparseable_mcp_json_is_an_error(tree):
    [f] = of(run(tree({"mcp.json": "{not json"})), "mcp-json")
    assert f.severity == ERROR and "does not parse" in f.message


def hooks(*entries: dict) -> dict[str, str]:
    return {"hooks/hooks.json": json.dumps({"hooks": list(entries)})}


@pytest.mark.parametrize(
    ("entry", "needle"),
    [
        ({"event": "PreToolUse", "command": "g.py"}, "no tool matcher"),
        ({"event": "PostToolUse", "matcher": ".*", "command": "g.py"}, "no tool matcher"),
        ({"event": "PreToolUse", "matcher": "", "command": "g.py"}, "no tool matcher"),
        ({"event": "UserPromptSubmit", "command": "p.py"}, "every prompt"),
        ({"event": "UserPromptSubmit", "matcher": "Bash", "command": "p.py"}, "every prompt"),
    ],
)
def test_broad_scope_hooks_are_warnings(tree, entry, needle):
    found = of(run(tree(hooks(entry))), "hook-broad-scope")
    assert [(f.path, f.severity) for f in found] == [(".agents/hooks/hooks.json", WARN)]
    assert needle in found[0].message and "hooks[0]" in found[0].message


def test_gated_tool_hooks_and_other_events_pass(tree):
    root = tree(
        hooks(
            {"event": "PreToolUse", "matcher": "^(Bash|shell)$", "command": "g.py"},
            {"event": "PostToolUse", "matcher": "Read", "command": "u.py"},
            {"event": "SessionStart", "command": "s.py"},
            {"event": "Stop", "command": "n.py"},
        )
    )
    found = run(root)
    assert of(found, "hook-broad-scope") == []  # absence-ok: ungated twins are red above
    assert found == [], found


def test_unparseable_hooks_json_is_an_error(tree):
    [f] = of(run(tree({"hooks/hooks.json": '{"hooks": {}}'})), "hooks-json")
    assert f.severity == ERROR and 'expected {"hooks": [...]}' in f.message


CUE = "Use when testing vendored skills."
GOOD_SOURCE = {"repo": "owner/skills", "commit": SHA, "license": "MIT", "path": "skills/v"}


def vendored(source: object, license_file: str | None = "LICENSE") -> dict[str, str]:
    files = {
        "skills/v/SKILL.md": skill("v", CUE),
        "skills/v/source.json": source if isinstance(source, str) else json.dumps(source),
    }
    if license_file:
        files[f"skills/v/{license_file}"] = "MIT License\n"
    return files


def test_complete_vendored_skill_passes(tree):
    found = run(tree(vendored(GOOD_SOURCE)))
    assert of(found, "vendored-skill") == []  # absence-ok: each removal below is red
    assert found == [], found


def test_license_file_name_is_case_insensitive(tree):
    assert of(run(tree(vendored(GOOD_SOURCE, "License.txt"))), "vendored-skill") == []


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        ({"repo": None}, '"repo" must be'),
        ({"repo": "not a repo"}, '"repo" must be'),
        ({"commit": None}, '"commit" must be a full 40-hex'),
        ({"commit": "main"}, '"commit" must be a full 40-hex'),
        ({"commit": SHA[:12]}, '"commit" must be a full 40-hex'),
        ({"commit": SHA.upper()}, '"commit" must be a full 40-hex'),
        ({"license": ""}, '"license" (an SPDX id) is required'),
        ({"license": None}, '"license" (an SPDX id) is required'),
    ],
)
def test_incomplete_source_json_is_an_error(tree, change, needle):
    source = {k: v for k, v in {**GOOD_SOURCE, **change}.items() if v is not None}
    found = of(run(tree(vendored(source))), "vendored-skill")
    assert [(f.path, f.severity) for f in found] == [(".agents/skills/v/source.json", ERROR)]
    assert needle in found[0].message


def test_vendored_skill_without_a_license_file_is_an_error(tree):
    found = of(run(tree(vendored(GOOD_SOURCE, license_file=None))), "vendored-skill")
    assert ["has no LICENSE file" in f.message for f in found] == [True]


def test_unparseable_source_json_is_an_error(tree):
    found = of(run(tree(vendored("{oops"))), "vendored-skill")
    assert ["does not parse" in f.message for f in found] == [True]


def test_skill_without_the_marker_is_not_vendored(tree):
    found = run(tree({"skills/own/SKILL.md": skill("own", CUE)}))
    assert of(found, "vendored-skill") == []  # absence-ok: no source.json, no claim to check
    assert found == [], found
