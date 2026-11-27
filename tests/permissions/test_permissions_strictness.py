"""No runtime ever renders a rule more permissively than its source level.

Each rendered file is read back with the parsers in _perm_support (not the
renderer's own view), and each native entry is joined to the source rules the
renderer says it came from. The runtime's effective level for that entry must
be at least as strict as every one of those rules: an ask never becomes an
allow, a deny never becomes an ask.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _perm_support import (
    BY_RUNTIME,
    FIXTURE,
    REPO,
    TARGETS,
    effective_levels,
    gemini_priorities,
    render,
    translation,
)

from cps_harness import permissions as perms

TREES = {"fixture": FIXTURE, "repo": REPO}
CASES = [(t.runtime, tree) for t in TARGETS for tree in TREES]


@pytest.mark.parametrize(("runtime", "tree"), CASES, ids=[f"{r}-{t}" for r, t in CASES])
def test_no_rule_is_rendered_more_permissively_than_its_source(runtime, tree):
    target = BY_RUNTIME[runtime]
    root = TREES[tree]
    text = render(target, root)
    assert text is not None, f"{runtime} rendered nothing from {tree}"
    pairs = target.parse(text)
    assert pairs, f"{runtime} wrote no rules"  # presence: the path ran
    effective = effective_levels(target, pairs)
    sources: dict[str, list[perms.Rule]] = {}
    for m in translation(target, root).mapped:
        sources.setdefault(m.native, []).append(m.rule)
    for native, level in effective.items():
        rules = sources.get(native)
        assert rules, f"{runtime}: {native!r} in the output comes from no source rule"
        strictest = max(rules, key=lambda r: perms.RANK[r.level])
        assert perms.RANK[level] >= perms.RANK[strictest.level], (
            f"{runtime}: {strictest.where()} is rendered as {level} ({native})"
        )
    # every native the renderer claims to write is really in the file
    assert set(sources) == set(effective)


@pytest.mark.parametrize(("runtime", "tree"), CASES, ids=[f"{r}-{t}" for r, t in CASES])
def test_an_ask_never_appears_in_an_allow_list(runtime, tree):
    target = BY_RUNTIME[runtime]
    root = TREES[tree]
    pairs = target.parse(render(target, root) or "")
    allowed = {native for level, native in pairs if level == "allow"}
    asked = {m.native for m in translation(target, root).mapped if m.rule.level == "ask"}
    assert not allowed & asked  # absence-ok: the strictness test above is the presence side


@pytest.mark.parametrize("tree", TREES)
def test_every_rule_is_written_or_dropped_with_a_reason(tree):
    policy = perms.load(TREES[tree] / ".agents" / perms.FILE_NAME)
    for target in TARGETS:
        t = translation(target, TREES[tree])
        accounted = {m.rule.where() for m in t.mapped} | {r.where() for r, _ in t.dropped}
        assert accounted == {r.where() for r in policy.rules}, target.runtime
        assert all(why for _, why in t.dropped), target.runtime


def test_cursor_drops_allows_that_share_a_tool_or_server_with_an_ask():
    """Cursor has no ask list, so an allow of the same family could approve the ask."""
    text = render(BY_RUNTIME["cursor"])
    allowed = {n for level, n in BY_RUNTIME["cursor"].parse(text) if level == "allow"}
    assert "Mcp(coord:*)" in allowed  # coord has no ask: kept (presence)
    assert "Read(docs/**)" in allowed
    # fixture: ask Bash(git push *) and ask slack__reply shadow these allows
    assert not {n for n in allowed if n.startswith("Shell(")}
    assert "Mcp(slack:read_thread)" not in allowed


def test_opencode_writes_allow_then_ask_then_deny_because_the_last_match_wins():
    pairs = BY_RUNTIME["opencode"].parse(render(BY_RUNTIME["opencode"]))
    ranks = [perms.RANK[level] for level, _ in pairs]
    assert ranks == sorted(ranks)
    assert {level for level, _ in pairs} == set(perms.LEVELS)


def test_gemini_priorities_rank_deny_over_ask_over_allow():
    seen = gemini_priorities(render(BY_RUNTIME["gemini"]))
    assert set(seen) == set(perms.LEVELS)
    assert max(seen["allow"]) < min(seen["ask"]) <= max(seen["ask"]) < min(seen["deny"])
    assert all(0 <= p <= 999 for ps in seen.values() for p in ps)


def test_check_translation_refuses_a_more_permissive_mapping():
    rule = perms.Rule("ask", "slack__reply", "Posts a reply.")
    policy = perms.Policy((rule,))
    bad = perms.Translation()
    bad.add("allow", rule, "mcp__slack__reply")
    with pytest.raises(ValueError, match="may only become stricter"):
        perms.check_translation(policy, bad, "test")
    stricter = perms.Translation()
    stricter.add("deny", rule, "mcp__slack__reply")
    assert perms.check_translation(policy, stricter, "test") is stricter


def test_check_translation_refuses_a_rule_that_vanishes():
    rule = perms.Rule("deny", "Bash", "No deletes.", "rm -rf *")
    with pytest.raises(ValueError, match="neither written nor dropped"):
        perms.check_translation(perms.Policy((rule,)), perms.Translation(), "test")


def test_a_renderer_with_no_ask_level_never_turns_a_lone_ask_into_an_allow(tmp_path: Path):
    """An ask with no other rules: Cursor writes nothing for it, never an allow."""
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    (root / ".agents" / perms.FILE_NAME).write_text(
        '{"ask": [{"tool": "Bash", "match": "git push *", "reason": "Visible to others."}],'
        ' "deny": [{"tool": "Bash", "match": "rm -rf *", "reason": "No deletes."}]}',
        encoding="utf-8",
    )
    pairs = BY_RUNTIME["cursor"].parse(render(BY_RUNTIME["cursor"], root))
    assert pairs == [("deny", "Shell(rm:-rf)"), ("deny", "Shell(rm:-rf *)")]
