"""cps approve / approvals / revoke: what a grant prints, where it goes, how it is undone.

The hook side (what a grant lets through) is tested in
tests/hooks/test_outbound_guard_approvals.py; this file covers the CLI and store.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cps_harness import cli
from cps_harness.approvals import store


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("CPS_SESSION_ID", raising=False)
    return tmp_path / "state"


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / ".agents" / "config").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    return root.resolve()


def run(proj: Path, *argv: str) -> int:
    return cli.main([*argv, "--project", str(proj)])


def test_approve_session_prints_exactly_what_it_covers(proj, capsys):
    assert run(proj, "approve", "tracker-comment", "--session", "s1", "--target", "86aaa") == 0
    out = capsys.readouterr().out
    assert "GRANTED: for session s1, until the session ends" in out
    assert "class:    tracker-comment" in out
    assert "targets:  86aaa" in out
    assert "never:    Done/Closed, deletes, DMs" in out
    (grant,) = store.read_session(store.session_file("s1"))
    assert (grant.cls, grant.targets, grant.project) == ("tracker-comment", ("86aaa",), str(proj))
    assert grant.expires_at - grant.granted_at == store.SESSION_TTL


def test_session_file_is_private(proj):
    run(proj, "approve", "claim-post", "--session", "s1")
    assert store.session_file("s1").stat().st_mode & 0o077 == 0


def test_session_id_falls_back_to_the_environment(proj, monkeypatch, capsys):
    assert run(proj, "approve", "claim-post") == 2
    assert "no session id" in capsys.readouterr().err
    monkeypatch.setenv("CPS_SESSION_ID", "from-env")
    assert run(proj, "approve", "claim-post") == 0
    assert store.session_file("from-env").exists()


def test_regranting_replaces_rather_than_duplicates(proj):
    run(proj, "approve", "claim-post", "--session", "s1")
    run(proj, "approve", "claim-post", "--session", "s1")
    assert len(store.read_session(store.session_file("s1"))) == 1


def test_approve_always_appends_and_keeps_comments(proj, capsys):
    path = proj / store.ALWAYS_PATH
    path.write_text("# team policy, see the wiki\nversion = 1\n")
    assert run(proj, "approve", "claim-post", "--always") == 0
    assert run(proj, "approve", "claim-post", "--always") == 0
    out = capsys.readouterr().out
    assert "ADDED" in out and "ALREADY PRESENT" in out
    text = path.read_text()
    assert text.startswith("# team policy, see the wiki\n")
    assert text.count("[[grant]]") == 1


def test_approve_always_refuses_to_extend_a_malformed_file(proj, capsys):
    path = proj / store.ALWAYS_PATH
    path.write_text("version = 1\n[[grant]]\nclass = 'delete'\n")
    assert run(proj, "approve", "claim-post", "--always") == 2
    assert "never grantable" in capsys.readouterr().err
    assert path.read_text() == "version = 1\n[[grant]]\nclass = 'delete'\n"


def test_project_class_takes_no_targets_at_grant_time(proj, capsys):
    (proj / store.ALWAYS_PATH).write_text(
        "version = 1\n[classes.ops-log]\nbase = 'tracker-comment'\ntargets = ['86ops']\n"
    )
    assert run(proj, "approve", "ops-log", "--session", "s1", "--target", "86x") == 2
    assert "fixed in approvals.toml" in capsys.readouterr().err
    assert run(proj, "approve", "ops-log", "--session", "s1") == 0
    out = capsys.readouterr().out
    assert "project class, base tracker-comment" in out and "targets:  86ops" in out


@pytest.mark.parametrize(
    "body",
    [
        "[classes.delete]\nbase = 'tracker-comment'\ntargets = ['1']\n",
        "[classes.x-y]\nbase = 'tracker-close'\n",
        "[classes.x-y]\nbase = 'tracker-status'\ntargets = ['1']\nstatuses = ['Done']\n",
    ],
)
def test_project_class_cannot_widen_into_never_grantable(body):
    with pytest.raises(store.StoreError):
        store.parse_always("version = 1\n" + body)


def test_approvals_lists_session_and_always_with_commit_state(proj, capsys):
    run(proj, "approve", "claim-post", "--session", "s1")
    run(proj, "approve", "tracker-comment", "--always", "--target", "86aaa")
    capsys.readouterr()
    assert cli.main(["approvals", "--project", str(proj)]) == 0
    out = capsys.readouterr().out
    assert "claim-post       session s1, until" in out
    assert "tracker-comment  NOT IN FORCE until committed (86aaa)" in out
    subprocess.run(["git", "-C", str(proj), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(proj),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "commit",
            "-qm",
            "x",
        ],
        check=True,
    )
    cli.main(["approvals", "--project", str(proj)])
    assert "tracker-comment  in force (86aaa)" in capsys.readouterr().out


def test_approvals_reports_a_malformed_file(proj, capsys):
    (proj / store.ALWAYS_PATH).write_text("version = ")
    cli.main(["approvals", "--project", str(proj)])
    assert "MALFORMED (no always grant is honoured, writes ask)" in capsys.readouterr().out


def test_revoke_all_clears_every_scope_and_keeps_other_projects(proj, tmp_path, capsys):
    other = tmp_path / "other"
    (other / ".agents").mkdir(parents=True)
    run(proj, "approve", "claim-post", "--session", "s1")
    run(other.resolve(), "approve", "claim-post", "--session", "s1")
    run(proj, "approve", "claim-post", "--always")
    capsys.readouterr()
    assert run(proj, "revoke", "all") == 0
    out = capsys.readouterr().out
    assert "session s1: claim-post" in out and "always: claim-post" in out
    (left,) = store.read_session(store.session_file("s1"))
    assert left.project == str(other.resolve())
    assert "[[grant]]" not in (proj / store.ALWAYS_PATH).read_text()


def test_revoke_always_drops_only_the_matching_block(proj):
    path = proj / store.ALWAYS_PATH
    path.write_text(
        "version = 1\n\n# claims\n[[grant]]\nclass = 'claim-post'\n\n"
        "# ops\n[[grant]]\nclass = 'tracker-comment'\ntargets = ['86a', '86b']\n"
    )
    assert run(proj, "revoke", "tracker-comment", "--always", "--target", "86a") == 0
    parsed = store.parse_always(path.read_text())
    assert [(g.cls, g.targets) for g in parsed.grants] == [
        ("claim-post", ()),
        ("tracker-comment", ("86b",)),
    ]
    assert "# claims" in path.read_text()


def test_revoke_with_nothing_to_revoke_says_so(proj, capsys):
    assert run(proj, "revoke", "claim-post") == 0
    assert "nothing to revoke" in capsys.readouterr().out
