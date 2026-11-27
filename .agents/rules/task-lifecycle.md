---
description: Claim before work, then plan, comment, status - every status change carries a comment, agents never set Done, observations go on a task.
always: true
---

# Task lifecycle

The task tracker is the durable record of who is doing what and why. A board
nobody can trust is worse than none, so every status it shows carries a reason
a human can read. Every write below is an outbound write and follows
`messaging-safety.md`.

Where the project names its tracker, chat channels and status names is
project configuration (see "Project configuration" in `messaging-safety.md`).
Read the real status names from the tracker (`clickup__list_statuses`, or the
tracker CLI); never assume them.

## 1. Plan before anything

Read the code, the contract and the task. Ask questions while they are cheap.
Write the plan: what changes, in which files, tested how, verified by what
observable outcome. If you can't name the outcome, you aren't ready to start.

## 2. Claim before work

A plan is not a claim. Before you touch the board or open an editor, check
**all three** claim signals, even if the first looks decisive. Each covers a
window the others cannot see.

1. **Remote branches.** A branch exists from the moment work starts, while
   the board and the channel are still empty. This is the strongest signal:
   `git ls-remote --heads origin | grep -i <topic>`.
2. **Worktrees.** Another session may be working locally: `git worktree list`.
3. **The tracker and the claim channel.** The task's status, assignee and
   recent comments; and, if the project configures a claim channel, open
   claims there (`slack__find_claims(channel, topic)`). If no claim channel is
   configured, say you skipped that check. Don't pretend it passed.

`coord__claim_signals(topic, repo)` runs signals 1 and 2, and its output
includes the total remote branch count as a positive control.

If any signal matches your topic, the work is taken: say so, and pick
something else or ask. Otherwise post your claim (what you are taking, and the
branch it will land on) where the project says claims go. A claim on a parent
task does not cover a follow-up you find inside it; claim that separately.

## 3. Comment the plan, then move the status

Post the plan as a comment on the task (what, why, which branch, how it will
be verified), then move it to the in-progress status.

**Every status change carries a comment first** (intent, reason or result).
No silent flips. `clickup__set_status(task_id, status, comment)` posts the
comment and then the status. If the plan changes materially mid-task, comment
the change and why before continuing.

## 4. Do the work

In your own worktree on your own branch (`git-workflow.md`).

## 5. Report the result

Comment the result on the task: what was done against the plan, the branch and
SHA, the gate evidence, anything still open. A result without evidence is a
claim. If you stop partway, comment a handoff instead.

## 6. Review is the ceiling; never Done

**Agents never set a task to Done or Closed.** Ready: move it to the review
status with the result comment. Not ready or unsure: keep it in progress and
comment the concerns. A human moves it to Done after QA.

## Observations go on a task, not in chat

Anything you are not fixing now (a deferred bug, a follow-up, a trap that cost
an hour, a number that means something other than it looks) goes on the task
it belongs to. Chat scrolls away; the task is where the next session will
look. Test: would a session tomorrow have to rediscover this? Then it goes on
a task. The chat channel is for claims and completions only.

## Dedup before creating

Search before creating a task, by symptom, in words a stranger would use, not
only your own phrasing. Found a match: comment on it. No match: propose the
new task to the user, and create it only once they agree it is real scope.
Never silently delete or close a duplicate; mark it, link both, and leave the
close to a human.

## Before and after every task

- **Before:** plan; check the claim signals; post the claim; open the task
  with a plan comment; create the worktree.
- **After:** commit and push the branch; say what needs restarting to take
  effect; comment the result and move to review only if ready; post the
  completion where claims go; report the status (`completion-protocol.md`).
