"""outbound_guard.py with standing approvals: per-write by default, grantable per class.

The owner's ruling: "Per-write default but we should allow us to set this either
for the session or always." Under test: with no grant every write asks exactly
as before; a session grant lets through only its class and target, for its own
session, until it expires; an always grant persists once committed; the
never-grantable writes are refused at grant time and at check time; revoke
works; a malformed approvals file asks.

Grants are made with the real `cps approve` (cps_harness.cli.main) and checked
by running the real hook, so this is also the round-trip contract between the
package's writer and the hook's reader. XDG_STATE_HOME is a temp dir (conftest).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

import outbound_guard
import pytest
from hookkit import HOOKS, git, run_hook

from cps_harness import cli
from cps_harness.approvals import classes as pkg_classes
from cps_harness.approvals import store

HOOK = "outbound_guard.py"
SESSION = "test-session"
CLAIM = "C0CLAIM"
TEAM = "C0TEAM"
TEXT = "CLAIM fan-out fo-test agent 1/1: example item.\n"
SHA = hashlib.sha256(TEXT.encode()).hexdigest()
CONFIRM = f"--confirm --expect-sha256 {SHA}"


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    """A git project with .agents/ and an approved draft file."""
    root = tmp_path / "proj"
    (root / ".agents" / "config").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    (root / "README.md").write_text("x\n")
    git(root, "add", "README.md")
    git(root, "commit", "-q", "-m", "init")
    (root / "draft.txt").write_text(TEXT)
    return root.resolve()


def env_for(proj: Path, **extra: str) -> dict[str, str]:
    return {
        "CLAUDE_PROJECT_DIR": str(proj),
        "HARNESS_CLAIM_CHANNEL": CLAIM,
        "HARNESS_SLACK_ALLOWED_CHANNELS": f"{CLAIM},{TEAM}",
        **extra,
    }


def bash(command: str, proj: Path, session: str | None = SESSION) -> dict:
    event = {
        "transcript_path": "/dev/null",
        "cwd": str(proj),
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    if session is not None:
        event["session_id"] = session
    return event


def decide(proj: Path, command: str, session: str | None = SESSION, **env: str):
    result = run_hook(HOOK, bash(command, proj, session), env=env_for(proj, **env))
    assert result.returncode == 0, result.stderr
    if not result.stdout:
        return "silent", ""
    out = result.json["hookSpecificOutput"]
    return out["permissionDecision"], out["permissionDecisionReason"]


def approve(proj: Path, *args: str) -> int:
    return cli.main(["approve", *args, "--project", str(proj)])


def revoke(proj: Path, *args: str) -> int:
    return cli.main(["revoke", *args, "--project", str(proj)])


def log_entries() -> list[dict]:
    path = store.state_dir() / "log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def claim_send(extra: str = CONFIRM, channel: str = CLAIM) -> str:
    return f"bin/slack send --channel {channel} --text-file draft.txt {extra}"


def commit_approvals(proj: Path) -> None:
    git(proj, "add", ".agents/config/approvals.toml")
    git(proj, "commit", "-q", "-m", "approvals")


# ------------------------------------------------------------- per-write stays


def test_no_grant_still_asks_and_names_the_grant_command(proj):
    decision, reason = decide(proj, claim_send())
    assert decision == "ask"
    assert "--expect-sha256: MATCHES" in reason
    assert f"cps approve claim-post --session {SESSION}" in reason
    assert log_entries() == []  # absence-ok: paired with the ask above


def test_session_grant_allows_its_class_and_logs_the_exact_text(proj, capsys):
    assert approve(proj, "claim-post", "--session", SESSION) == 0
    printed = capsys.readouterr().out
    assert "GRANTED: for session test-session" in printed
    assert "covers:" in printed and "claim channel" in printed
    decision, reason = decide(proj, claim_send())
    assert decision == "allow"
    assert reason.startswith("STANDING APPROVAL: claim-post (session)")
    (entry,) = log_entries()
    assert (entry["class"], entry["scope"], entry["mode"]) == ("claim-post", "session", "send")
    assert (entry["text"], entry["sha256"], entry["channel"]) == (TEXT, SHA, CLAIM)
    assert entry["session"] == SESSION


def test_session_grant_dry_run_passes_and_is_logged_as_a_dry_run(proj):
    approve(proj, "claim-post", "--session", SESSION)
    assert decide(proj, claim_send(extra=""))[0] == "allow"
    assert log_entries()[-1]["mode"] == "dry-run"


def test_grant_never_overrides_a_deny(proj):
    approve(proj, "claim-post", "--session", SESSION)
    decision, reason = decide(proj, claim_send(extra="--confirm --expect-sha256 " + "0" * 64))
    assert decision == "deny"
    assert "sha256 mismatch" in reason
    decision, _ = decide(proj, claim_send(extra="--confirm"))
    assert decision == "deny"


def test_session_grant_covers_only_its_class(proj):
    approve(proj, "claim-post", "--session", SESSION)
    assert decide(proj, claim_send())[0] == "allow"
    # Same session, other classes: a team-channel reply, a comment, a status move.
    reply = f"bin/slack send --channel {TEAM} --thread-ts 1.2 --text-file draft.txt {CONFIRM}"
    assert decide(proj, reply)[0] == "ask"
    comment = f"bin/clickup comment 86aaa --text-file draft.txt {CONFIRM}"
    assert decide(proj, comment)[0] == "ask"


def test_claim_post_needs_the_configured_claim_channel(proj):
    approve(proj, "claim-post", "--session", SESSION)
    assert decide(proj, claim_send(channel=TEAM))[0] == "ask"
    assert decide(proj, claim_send(), HARNESS_CLAIM_CHANNEL="")[0] == "ask"
    assert decide(proj, claim_send())[0] == "allow"  # control


def test_tracker_comment_grant_covers_only_its_targets(proj):
    approve(proj, "tracker-comment", "--session", SESSION, "--target", "86aaa")
    ok = f"bin/clickup comment 86aaa --text-file draft.txt {CONFIRM}"
    other = f"bin/clickup comment 86bbb --text-file draft.txt {CONFIRM}"
    assert decide(proj, ok)[0] == "allow"
    decision, reason = decide(proj, other)
    assert decision == "ask"
    assert "cps approve tracker-comment --target 86bbb --session test-session" in reason


def test_chat_reply_grant_covers_only_the_named_thread_in_a_configured_channel(proj):
    approve(proj, "chat-reply", "--session", SESSION, "--target", f"{TEAM}:1.2")
    approve(proj, "chat-reply", "--session", SESSION, "--target", "C0ELSEWHERE:1.2")

    def reply(channel: str, thread: str) -> str:
        return f"bin/slack send --channel {channel} --thread-ts {thread} --text-file draft.txt"

    assert decide(proj, reply(TEAM, "1.2") + " " + CONFIRM)[0] == "allow"
    assert decide(proj, reply(TEAM, "1.3") + " " + CONFIRM)[0] == "ask"
    # Granted thread, but the channel is not configured: never grantable.
    assert decide(proj, reply("C0ELSEWHERE", "1.2") + " " + CONFIRM)[0] == "ask"
    top_level = f"bin/slack send --channel {TEAM} --text-file draft.txt {CONFIRM}"
    assert decide(proj, top_level)[0] == "ask"


def test_tracker_status_grant_covers_only_its_task_and_statuses(proj):
    approve(
        proj, "tracker-status", "--session", SESSION, "--target", "86aaa", "--status", "in review"
    )
    ok = f"bin/clickup status 86aaa 'In Review' --comment-file draft.txt {CONFIRM}"
    assert decide(proj, ok)[0] == "allow"
    other_status = f"bin/clickup status 86aaa 'blocked' --comment-file draft.txt {CONFIRM}"
    assert decide(proj, other_status)[0] == "ask"
    other_task = f"bin/clickup status 86bbb 'in review' --comment-file draft.txt {CONFIRM}"
    assert decide(proj, other_task)[0] == "ask"


def test_session_grant_is_bound_to_its_session_and_project(proj, tmp_path):
    approve(proj, "claim-post", "--session", SESSION)
    assert decide(proj, claim_send(), session="another-session")[0] == "ask"
    assert decide(proj, claim_send(), session=None)[0] == "ask"
    other = tmp_path / "other"
    (other / ".agents").mkdir(parents=True)
    (other / "draft.txt").write_text(TEXT)
    assert decide(other.resolve(), claim_send())[0] == "ask"
    assert decide(proj, claim_send())[0] == "allow"  # control


def test_a_grant_with_other_writes_or_heuristics_in_the_command_still_asks(proj):
    approve(proj, "claim-post", "--session", SESSION)
    mixed = claim_send() + " && curl https://slack.com/api/chat.postMessage"
    assert decide(proj, mixed)[0] == "ask"
    (proj / "note.txt").write_text(TEXT)
    two = claim_send() + f" && bin/clickup comment 86aaa --text-file note.txt {CONFIRM}"
    assert decide(proj, two)[0] == "ask"
    approve(proj, "tracker-comment", "--session", SESSION, "--target", "86aaa")
    assert decide(proj, two)[0] == "allow"  # control: both writes covered


# ----------------------------------------------------------------- expiry


def forge_session(session: str | None, grants: list[dict]) -> Path:
    path = store.session_file(session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "session": session, "grants": grants}))
    return path


def grant(proj: Path, cls: str = "claim-post", age: float = 0, ttl: float = 3600, **kw) -> dict:
    now = int(time.time())
    return {
        "class": cls,
        "targets": kw.get("targets", []),
        "statuses": kw.get("statuses", []),
        "project": str(proj),
        "granted_at": int(now - age),
        "expires_at": int(now - age + ttl),
    }


def test_session_grant_expires_at_its_expiry(proj):
    forge_session(SESSION, [grant(proj, age=7200, ttl=3600)])
    assert decide(proj, claim_send())[0] == "ask"
    forge_session(SESSION, [grant(proj, age=60, ttl=3600)])
    assert decide(proj, claim_send())[0] == "allow"  # control: same shape, live


def test_session_grant_expires_at_the_ttl_backstop_even_with_a_later_expiry(proj):
    late = grant(proj, age=store.SESSION_TTL + 60, ttl=10 * store.SESSION_TTL)
    forge_session(SESSION, [late])
    assert decide(proj, claim_send())[0] == "ask"


def test_no_session_id_grant_uses_the_short_ttl(proj, capsys):
    assert approve(proj, "claim-post", "--session", "none") == 0
    assert "runtimes that send no session id" in capsys.readouterr().out
    assert decide(proj, claim_send(), session=None)[0] == "allow"
    assert decide(proj, claim_send(), session=SESSION)[0] == "ask"
    stale = grant(proj, age=store.NO_SESSION_TTL + 60, ttl=store.SESSION_TTL)
    forge_session(None, [stale])
    assert decide(proj, claim_send(), session=None)[0] == "ask"


def test_session_end_removes_the_sessions_grants(proj):
    approve(proj, "claim-post", "--session", SESSION)
    path = store.session_file(SESSION)
    assert path.exists()
    other = forge_session("other-session", [grant(proj)])
    expired = forge_session("old-session", [grant(proj, age=7200, ttl=3600)])
    end = {"session_id": SESSION, "hook_event_name": "SessionEnd", "reason": "exit"}
    result = run_hook(HOOK, end, env=env_for(proj))
    assert (result.returncode, result.stdout) == (0, "")
    assert not path.exists()
    assert not expired.exists()
    assert other.exists()  # another live session keeps its grants
    assert decide(proj, claim_send())[0] == "ask"


def test_goose_session_end_is_handled_too(proj):
    approve(proj, "claim-post", "--session", SESSION)
    end = {"event": "SessionEnd", "session_id": SESSION, "working_dir": str(proj)}
    result = run_hook(HOOK, end, env=env_for(proj))
    assert (result.returncode, result.stdout) == (0, "")
    assert not store.session_file(SESSION).exists()


def test_cursor_session_end_ends_the_sessions_grants(proj):
    """Cursor spells the event sessionEnd; its grants end with the Cursor session."""
    approve(proj, "claim-post", "--session", SESSION)
    assert store.session_file(SESSION).exists()
    end = {
        "hook_event_name": "sessionEnd",
        "session_id": SESSION,
        "cursor_version": "0.0.0",
        "reason": "completed",
    }
    result = run_hook(HOOK, end, env=env_for(proj))
    assert (result.returncode, result.stdout) == (0, "")
    assert not store.session_file(SESSION).exists()


# ------------------------------------------------------------------ always


def test_always_grant_is_in_force_once_committed_and_persists(proj, capsys):
    assert approve(proj, "claim-post", "--always") == 0
    printed = capsys.readouterr().out
    assert "ADDED: always (until revoked)" in printed
    assert "Not in force until committed" in printed
    decision, reason = decide(proj, claim_send())
    assert decision == "ask"  # written but not committed
    assert "not committed" in reason
    commit_approvals(proj)
    decision, reason = decide(proj, claim_send())
    assert (decision, reason.split(";")[0]) == ("allow", "STANDING APPROVAL: claim-post (always)")
    # Another session, later: still in force.
    assert decide(proj, claim_send(), session="next-session")[0] == "allow"
    assert log_entries()[-1]["scope"] == "always"


def test_always_revoke_counts_at_once_without_a_commit(proj, capsys):
    approve(proj, "claim-post", "--always")
    commit_approvals(proj)
    assert decide(proj, claim_send())[0] == "allow"
    assert revoke(proj, "claim-post", "--always") == 0
    assert "REVOKED" in capsys.readouterr().out
    assert decide(proj, claim_send())[0] == "ask"


def test_an_uncommitted_edit_to_the_always_file_adds_nothing(proj):
    approve(proj, "claim-post", "--always")
    commit_approvals(proj)
    path = proj / store.ALWAYS_PATH
    path.write_text(
        path.read_text() + '\n[[grant]]\nclass = "tracker-comment"\ntargets = ["86aaa"]\n'
    )
    comment = f"bin/clickup comment 86aaa --text-file draft.txt {CONFIRM}"
    assert decide(proj, comment)[0] == "ask"
    assert decide(proj, claim_send())[0] == "allow"  # control: the committed grant


def test_project_class_alias_needs_its_definition_committed(proj):
    path = proj / store.ALWAYS_PATH
    path.write_text(
        'version = 1\n\n[classes.ops-log]\nbase = "tracker-comment"\n'
        'description = "run notes"\ntargets = ["86ops"]\n'
    )
    assert approve(proj, "ops-log", "--session", SESSION) == 0
    comment = f"bin/clickup comment 86ops --text-file draft.txt {CONFIRM}"
    assert decide(proj, comment)[0] == "ask"  # alias not committed yet
    commit_approvals(proj)
    assert decide(proj, comment)[0] == "allow"
    other = f"bin/clickup comment 86aaa --text-file draft.txt {CONFIRM}"
    assert decide(proj, other)[0] == "ask"


# ---------------------------------------------------------- never grantable


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (["tracker-close"], "never grantable"),
        (["delete"], "never grantable"),
        (["direct-message"], "never grantable"),
        (["unlisted-channel-post"], "never grantable"),
        (["tracker-status", "--target", "86aaa", "--status", "Done"], "never grantable"),
        (["tracker-status", "--target", "86aaa", "--status", "Closed"], "never grantable"),
        (["tracker-status", "--target", "86aaa", "--status", "complete"], "never grantable"),
        (["chat-reply", "--target", "D0DM:1.2"], "never grantable"),
        (["chat-reply", "--target", "U0USER:1.2"], "never grantable"),
        (["claim-post", "--target", "C0OTHER"], "takes no --target"),
        (["tracker-comment"], "needs at least one --target"),
        (["no-such-class"], "unknown write class"),
    ],
)
@pytest.mark.parametrize("scope", ["--always", "--session"])
def test_never_grantable_is_refused_at_grant_time(proj, capsys, args, why, scope):
    scope_args = [scope] if scope == "--always" else [scope, SESSION]
    assert approve(proj, *args, *scope_args) == 2
    err = capsys.readouterr().err
    assert "refused" in err and why in err
    assert not (proj / store.ALWAYS_PATH).exists()
    assert not store.session_file(SESSION).exists()


def test_never_grantable_is_refused_at_check_time(proj):
    """Grants forged past `cps approve` still never cover the never-grantable writes."""
    forge_session(
        SESSION,
        [
            grant(proj, "tracker-close", targets=["86aaa"]),
            grant(proj, "tracker-status", targets=["86aaa"], statuses=["Done", "in review"]),
            grant(proj, "chat-reply", targets=["D0DM:1.2"]),
            grant(proj, "claim-post"),
        ],
    )
    done = f"bin/clickup status 86aaa Done --comment-file draft.txt {CONFIRM}"
    assert decide(proj, done)[0] == "ask"
    dm = f"bin/slack send --channel D0DM --thread-ts 1.2 --text-file draft.txt {CONFIRM}"
    assert decide(proj, dm)[0] == "ask"
    # A claim channel configured as a DM is not a channel: still asks.
    assert decide(proj, claim_send(channel="D0DM"), HARNESS_CLAIM_CHANNEL="D0DM")[0] == "ask"
    # Control: the forged claim-post grant does cover a real claim post.
    assert decide(proj, claim_send())[0] == "allow"


def test_never_grantable_class_in_the_always_file_voids_the_file(proj):
    path = proj / store.ALWAYS_PATH
    path.write_text('version = 1\n[[grant]]\nclass = "claim-post"\n[[grant]]\nclass = "delete"\n')
    commit_approvals(proj)
    decision, reason = decide(proj, claim_send())
    assert decision == "ask"
    assert "malformed" in reason


# ------------------------------------------------------------------- revoke


def test_revoke_session_grant(proj, capsys):
    approve(proj, "claim-post", "--session", SESSION)
    assert decide(proj, claim_send())[0] == "allow"
    assert revoke(proj, "claim-post") == 0
    assert "REVOKED" in capsys.readouterr().out
    assert decide(proj, claim_send())[0] == "ask"


def test_revoke_one_target_keeps_the_others(proj):
    approve(proj, "tracker-comment", "--session", SESSION, "--target", "86aaa", "--target", "86bbb")
    assert revoke(proj, "tracker-comment", "--target", "86aaa") == 0
    assert decide(proj, f"bin/clickup comment 86aaa --text-file draft.txt {CONFIRM}")[0] == "ask"
    assert decide(proj, f"bin/clickup comment 86bbb --text-file draft.txt {CONFIRM}")[0] == "allow"


# ---------------------------------------------------------------- malformed


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"version": 2, "grants": []}',
        '{"version": 1, "grants": {"class": "claim-post"}}',
        '{"version": 1, "grants": [{"class": "claim-post"}]}',
        (
            '{"version": 1, "grants": [{"class": "claim-post", "project": "/x", '
            '"granted_at": "soon", "expires_at": 1}]}'
        ),
    ],
)
def test_malformed_session_file_fails_closed(proj, content):
    path = store.session_file(SESSION)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    decision, reason = decide(proj, claim_send())
    assert decision == "ask"
    assert "ignored" in reason or content == "[]"


def test_one_bad_grant_voids_the_whole_session_file(proj):
    good = grant(proj)
    forge_session(SESSION, [good, {**good, "granted_at": "soon"}])
    decision, reason = decide(proj, claim_send())
    assert decision == "ask"
    assert "ignored" in reason
    forge_session(SESSION, [good, good])
    assert decide(proj, claim_send())[0] == "allow"  # control: the good grant alone allows


@pytest.mark.parametrize(
    "content",
    [
        "version = 1\n[[grant]\nclass = 'claim-post'\n",
        "[[grant]]\nclass = 'claim-post'\n",
        "version = 1\n[[grant]]\nclass = 'claim-post'\nextra = 1\n",
        "version = 1\n[[grant]]\nclass = 'claim-post'\ntargets = 'C0CLAIM'\n",
        "version = 1\n[[grant]]\nclass = 'tracker-comment'\n",
    ],
)
def test_malformed_always_file_fails_closed(proj, content):
    path = proj / store.ALWAYS_PATH
    path.write_text(content)
    commit_approvals(proj)
    decision, reason = decide(proj, claim_send())
    assert decision == "ask"
    assert "malformed" in reason


def test_well_formed_always_file_of_the_same_shape_allows(proj):
    """Control for the malformed cases: the valid form of the same file allows."""
    (proj / store.ALWAYS_PATH).write_text("version = 1\n[[grant]]\nclass = 'claim-post'\n")
    commit_approvals(proj)
    assert decide(proj, claim_send())[0] == "allow"


# --------------------------------------------------------------- MCP writes


def mcp(proj: Path, tool: str, payload: dict, session: str = SESSION):
    event = {
        "session_id": session,
        "cwd": str(proj),
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": payload,
    }
    result = run_hook(HOOK, event, env=env_for(proj))
    return result.json["hookSpecificOutput"]["permissionDecision"]


def test_own_server_writes_use_the_same_grants(proj):
    approve(proj, "claim-post", "--session", SESSION)
    approve(proj, "tracker-comment", "--session", SESSION, "--target", "86aaa")
    assert mcp(proj, "mcp__slack__post_message", {"channel": CLAIM, "text": TEXT}) == "allow"
    assert mcp(proj, "mcp__slack__post_message", {"channel": TEAM, "text": TEXT}) == "ask"
    extra = {"channel": CLAIM, "text": TEXT, "unfurl": "yes"}
    assert mcp(proj, "mcp__slack__post_message", extra) == "ask"
    comment = {"task_id": "86aaa", "text": TEXT}
    assert mcp(proj, "mcp__clickup__add_comment", comment) == "allow"
    assert mcp(proj, "mcp__clickup__add_comment", {**comment, "task_id": "86bbb"}) == "ask"
    assert log_entries()[-1]["tool"] == "mcp clickup/add_comment"
    # Hosted connectors are not mapped: they always ask.
    hosted = {"channel_id": CLAIM, "message": TEXT}
    assert mcp(proj, "mcp__claude_ai_Slack__slack_send_message", hosted) == "ask"


# ------------------------------------------------- guarding the grant itself


def test_cps_approve_from_the_agent_asks_and_shows_the_grant(proj):
    decision, reason = decide(proj, f"cps approve claim-post --session {SESSION}")
    assert decision == "ask"
    assert "STANDING-APPROVAL GRANT" in reason and "claim channel" in reason
    assert decide(proj, "uv run cps approve claim-post --always")[0] == "ask"
    assert decide(proj, "python3 -m cps_harness.cli approve claim-post --always")[0] == "ask"


def test_cps_approve_for_another_session_is_denied_naming_this_one(proj):
    decision, reason = decide(proj, "cps approve claim-post --session someone-else")
    assert decision == "deny"
    assert f"--session {SESSION}" in reason
    assert decide(proj, "cps approve claim-post")[0] == "deny"


def test_cps_revoke_and_list_pass_silently(proj):
    assert decide(proj, "cps revoke claim-post") == ("silent", "")
    assert decide(proj, "cps approvals") == ("silent", "")
    assert decide(proj, "cps approve claim-post --always")[0] == "ask"  # twin


def test_commit_that_changes_the_always_file_asks(proj):
    assert decide(proj, "git commit -m 'x'") == ("silent", "")  # control: file unchanged
    approve(proj, "claim-post", "--always")
    decision, reason = decide(proj, "git commit -am 'x'")
    assert decision == "ask"
    assert "approvals.toml" in reason


@pytest.mark.parametrize(
    "command",
    [
        "echo '{}' > ~/.local/state/cps/approvals/test-session.json",
        "cp /tmp/x.json $XDG_STATE_HOME/cps/approvals/test-session.json",
        "printf '[[grant]]' >> .agents/config/approvals.toml",
        "sed -i '' 's/a/b/' .agents/config/approvals.toml",
        "python3 -c 'import cps_harness.approvals.store'",
    ],
)
def test_writing_the_store_directly_asks(proj, command):
    assert decide(proj, command)[0] == "ask"


def test_reading_the_store_passes_silently(proj):
    assert decide(proj, "cat .agents/config/approvals.toml") == ("silent", "")
    assert decide(proj, "ls ~/.local/state/cps/approvals") == ("silent", "")


# ---------------------------------------------------------------- goose


def test_goose_granted_write_exits_zero_and_ungranted_exits_two(proj):
    approve(proj, "claim-post", "--session", SESSION)
    base = {"event": "PreToolUse", "session_id": SESSION, "tool_name": "shell"}
    base["working_dir"] = str(proj)
    env = env_for(proj, CLAUDE_PROJECT_DIR="", CPS_PROJECT_DIR=str(proj))
    ok = run_hook(HOOK, {**base, "tool_input": {"command": claim_send()}}, env=env)
    assert (ok.returncode, ok.stdout) == (0, "")
    assert log_entries()[-1]["class"] == "claim-post"
    other = claim_send(channel=TEAM)
    asked = run_hook(HOOK, {**base, "tool_input": {"command": other}}, env=env)
    assert asked.returncode == 2


# --------------------------------------------------------- one definition


def test_hook_tables_match_the_package():
    hook = outbound_guard
    assert {
        name: (c.target, c.statuses) for name, c in pkg_classes.BUILTIN.items()
    } == hook.GRANT_CLASSES
    assert set(pkg_classes.NEVER) == hook.NEVER_CLASSES
    assert pkg_classes.TERMINAL_WORDS == hook.TERMINAL_WORDS
    for name in ("CHANNEL_ID", "THREAD_TARGET", "TASK_ID", "CLASS_NAME"):
        assert getattr(pkg_classes, name).pattern == getattr(hook, name).pattern, name
    assert (store.SESSION_TTL, store.NO_SESSION_TTL) == (hook.SESSION_TTL, hook.NO_SESSION_TTL)
    assert store.NO_SESSION_KEY == hook.NO_SESSION_KEY
    assert store.ALWAYS_PATH.as_posix() == hook.ALWAYS_FILE
    for sid in ("abc-123", "has/slash", "", None, "x" * 200):
        assert store.session_key(sid) == hook.session_key(sid)
    assert str(store.state_dir()) == hook.state_dir()


def test_example_file_parses_in_both_readers_with_no_active_grant():
    text = (HOOKS.parent / "config" / "approvals.example.toml").read_text()
    assert store.parse_always(text).grants == []
    assert outbound_guard.parse_always(text) == ([], {})
    code_line = re.compile(r"^# (\[|[a-z_]+ = )")
    uncommented = "\n".join(
        line[2:] if code_line.match(line) else line for line in text.splitlines()
    ).replace("<task id>", "86ops")
    parsed = store.parse_always(uncommented)
    assert [g.cls for g in parsed.grants] == ["claim-post", "ops-log"]
    assert outbound_guard.parse_always(uncommented)[1]["ops-log"][0] == "tracker-comment"
    assert os.environ.get("XDG_STATE_HOME")  # the conftest isolates the state dir
