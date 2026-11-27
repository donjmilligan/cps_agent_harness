# Approval scope for outbound writes: per-write by default, or for the session, or always

**Date:** 2026-11-27
**Status:** ACCEPTED: the ruling (per-write default, session and always scopes). PROPOSED until the owner reviews it: the storage and class design below, implemented on `feature/approval-scope`
**Scope:** `.agents/hooks/outbound_guard.py`, `.agents/hooks/hooks.json` (SessionEnd), `src/cps_harness/approvals/`, `src/cps_harness/commands/approve.py`, `.agents/rules/messaging-safety.md`, `.agents/skills/fan-out/`, `.agents/config/approvals.example.toml`
**Author:** Claude (wave-3 builder, approval scope)

## Context

Every Slack/ClickUp write asked, with its exact text, every time
(`outbound_guard.py`). The rule allowed a project "standing approval" for
named write classes in its own `.agents/rules/`, but nothing enforced it, and
an unattended run (a fan-out) stopped on every claim post and comment.

The owner ruled, verbatim:

> "Per-write default but we should allow us to set this either for the session or always."

## Options Considered

### Where always-grants live

#### Option A: tracked `.agents/config/approvals.toml`
- Pro: it is project policy, so it gets reviewed in a diff, shared by the team, and
  audited in history. That matches the earlier rule, which put standing approval in
  tracked `.agents/rules/`.
- Pro: the guard can require a grant to be **committed** before it counts
  (`git show HEAD:...`). An agent that edits the file can't quietly widen what
  passes. It would also have to commit, and a commit that changes the file asks.
- Con: in a public project, any target ids in the file are public.
- Con: it applies to everyone on the project, not to one developer.

#### Option B: untracked `.agents/config/approvals.local.toml`
- Pro: per developer, and ids stay private.
- Con: nobody reviews it, and an agent with file-edit permission can add a grant
  that takes effect at once with no trace. The hook has no integrity check it
  could apply.

### Where session grants live

#### Option C: a state file outside the repo, keyed by the runtime's session id
- Pro: it can't be committed by accident, it is per session, and the SessionEnd
  hook can delete it.
- Con: an agent that can write files outside the repo without a prompt could forge
  one. See Consequences.

## Decision

- **Always: Option A.** A grant counts only while it is in both `HEAD` and the
  working tree. Adding one takes effect at commit; removing one takes effect at
  once. `*.local.toml` is never read. A public project keeps task and thread ids
  out of the file and grants those for the session.
- **Session: Option C.** The file is `$XDG_STATE_HOME/cps/approvals/<session>.json`.
  It ends at SessionEnd (a new `hooks.json` entry runs `outbound_guard.py`, which
  deletes it), or at a backstop: 24 h for a keyed session, and 4 h for
  `_no-session.json`, which covers runtimes whose hook payload has no session id.
  These numbers were chosen, not sourced. A grant is bound to its project and its
  session id.
- **Classes.** The closed list is `claim-post`, `chat-reply` (named threads),
  `tracker-comment` (named tasks) and `tracker-status` (named tasks and statuses).
  A project may add narrower aliases as `[classes.<name>]`, with fixed targets.
  Never grantable: `tracker-close`, `delete`, `direct-message` and
  `unlisted-channel-post`. These are refused by `cps approve` and again by the
  hook at check time, which also refuses terminal status names, non-channel ids,
  and channels outside `HARNESS_SLACK_ALLOWED_CHANNELS` / `HARNESS_CLAIM_CHANNEL`.
- **Enforcement.** A grant turns an *ask* into an *allow* only when every write in
  the command is covered and nothing else in the command asks. The exact text is
  logged first; if the log can't be written, the guard asks. Denies and the
  dry-run/`--expect-sha256` flow are unchanged.
- **Fan-out.** `approval = "plan"` means a session grant of `claim-post`, plus
  `tracker-comment` on the run's tasks. The plan shows these at approval, and each
  `cps approve` asks once.

## Consequences

- Fewer prompts for unattended runs, with an audit log of what went out.
- `cps approve` run by an agent asks, and a session grant must name the current
  session id; the guard's refusal names it. A commit that changes `approvals.toml`
  asks. A Bash write to the approval store asks.
- **Remaining limits.**
  - A `Write`/`Edit` tool call to the session file outside the repo is not
    hooked; `hooks.json` has no `Write|Edit` matcher for the guard. Only the
    runtime's own file-permission prompt stands in the way.
  - A branch can carry a committed grant.
  - Hosted connector tools (`mcp__claude_ai_*`) are not mapped to classes, so
    they always ask.
  - Whether an in-process subagent's hook payload carries the parent's
    `session_id` is UNVERIFIED.
- Generated runtime copies of `hooks.json` need a `cps sync` before
  `cps doctor` is clean again.

## Implementation Notes

- The hook can't import `cps_harness`, so it carries a stdlib copy of the
  class tables. `tests/hooks/test_outbound_guard_approvals.py::test_hook_tables_match_the_package`
  pins the two copies equal, and the same file round-trips grants made by
  `cps approve` through the real hook.
- Absence check for the old enforcement: `git show main:.agents/hooks/outbound_guard.py | grep -ci standing`
  gives 0. The control, `git show main:.agents/rules/messaging-safety.md | grep -c "Standing approval"`,
  gives 2.
