"""--validate: skipped loudly without claude; a fake claude on PATH for the run path."""

from __future__ import annotations

import json
import shutil

import pytest
from _helpers import fake_claude, fixture_repo, path_without_claude, run

PASS = json.dumps(
    {
        "success": True,
        "strict": False,
        "target": "x",
        "manifest": {
            "file": "plugin.json",
            "errors": [],
            "warnings": [{"path": "author", "message": "No author information provided."}],
        },
        "contents": [],
    }
)
FAIL = json.dumps(
    {
        "success": False,
        "manifest": {
            "file": "plugin.json",
            "errors": [{"path": "name", "message": "Plugin name is reserved"}],
            "warnings": [],
        },
        "contents": [],
    }
)


@pytest.fixture
def repo(tmp_path):
    return fixture_repo(tmp_path)


def test_validate_is_skipped_and_says_so_without_claude(tmp_path, repo, capsys, monkeypatch):
    path = path_without_claude(tmp_path / "empty-bin")
    assert shutil.which("claude", path=path) is None  # control: really no claude
    monkeypatch.setenv("PATH", path)
    out = tmp_path / "out"
    code, stdout, err = run(
        capsys, "plugin", "build", str(repo), "--out", str(out), "--name", "demo", "--validate"
    )
    assert code == 0, err
    assert "validate: skipped: `claude` is not on PATH" in stdout
    assert (out / ".claude-plugin" / "plugin.json").is_file()  # the build itself still ran


def test_without_flag_validate_never_runs(tmp_path, repo, capsys, monkeypatch):
    log = tmp_path / "argv.log"
    bindir = tmp_path / "bin"
    fake_claude(bindir, stdout=PASS, exit_code=0, argv_log=log)
    monkeypatch.setenv("PATH", path_without_claude(bindir))
    code, stdout, _ = run(
        capsys, "plugin", "build", str(repo), "--out", str(tmp_path / "o"), "--name", "demo"
    )
    assert code == 0
    assert "plugin demo: wrote" in stdout  # presence: the command ran
    assert not log.exists()  # absence-ok: the fake records every call it gets
    assert "validate:" not in stdout


def test_validate_runs_claude_plugin_validate_json(tmp_path, repo, capsys, monkeypatch):
    log = tmp_path / "argv.log"
    bindir = tmp_path / "bin"
    fake_claude(bindir, stdout=PASS, exit_code=0, argv_log=log)
    monkeypatch.setenv("PATH", path_without_claude(bindir))
    out = tmp_path / "out"
    code, stdout, err = run(
        capsys,
        "plugin",
        "build",
        str(repo),
        "--out",
        str(out),
        "--name",
        "demo",
        "--validate",
        "--strict",
    )
    assert code == 0, err
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert calls == [["plugin", "validate", "--json", "--strict", str(out)]]
    assert "warning: plugin.json: author: No author information provided." in stdout
    assert "validate: passed with 1 warning(s) (claude plugin validate, exit 0)" in stdout


def test_validate_failure_exits_1_and_prints_errors(tmp_path, repo, capsys, monkeypatch):
    bindir = tmp_path / "bin"
    fake_claude(bindir, stdout=FAIL, exit_code=1, argv_log=tmp_path / "log")
    monkeypatch.setenv("PATH", path_without_claude(bindir))
    code, _, err = run(
        capsys,
        "plugin",
        "build",
        str(repo),
        "--out",
        str(tmp_path / "o"),
        "--name",
        "demo",
        "--validate",
    )
    assert code == 1
    assert "error: plugin.json: name: Plugin name is reserved" in err
    assert "validate: failed (claude plugin validate, exit 1)" in err


def test_validator_crash_is_an_error_not_a_pass(tmp_path, repo, capsys, monkeypatch):
    bindir = tmp_path / "bin"
    fake_claude(bindir, stdout="", exit_code=2, argv_log=tmp_path / "log")
    monkeypatch.setenv("PATH", path_without_claude(bindir))
    code, _, err = run(
        capsys,
        "plugin",
        "build",
        str(repo),
        "--out",
        str(tmp_path / "o"),
        "--name",
        "demo",
        "--validate",
    )
    assert code == 1
    assert "validate: error: exit 2, no JSON report" in err


def test_marketplace_validates_root_and_plugin(tmp_path, repo, capsys, monkeypatch):
    log = tmp_path / "argv.log"
    bindir = tmp_path / "bin"
    fake_claude(bindir, stdout=PASS, exit_code=0, argv_log=log)
    monkeypatch.setenv("PATH", path_without_claude(bindir))
    out = tmp_path / "mkt"
    code, _, err = run(
        capsys,
        "plugin",
        "marketplace",
        str(repo),
        "--out",
        str(out),
        "--name",
        "demo",
        "--validate",
    )
    assert code == 0, err
    targets = [json.loads(line)[-1] for line in log.read_text().splitlines()]
    assert targets == [str(out), str(out / "plugins" / "demo")]
