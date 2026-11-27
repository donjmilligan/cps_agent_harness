---
description: Git workflow - one worktree per session outside the repo, branch naming, push early, rebase never merge, PRs only on request, no destructive git.
always: true
---

# Git workflow

## One worktree per session, outside the repo

A shared checkout has one index and one HEAD; two sessions in it corrupt each
other's staging. Every session that will commit works in its own worktree, as
a sibling of the repo, never nested inside it (nested worktrees break tooling
and get committed by accident):

```bash
git fetch origin
git worktree add ../<repo>.wt/<slug> -b feature/<slug> origin/main
```

`coord__worktree_create(slug, branch)` does the same and refuses a path inside
the repo; use it where the `coord` server is configured.

- The primary checkout belongs to the human. Never edit it, and never run git
  in another session's worktree.
- Run git as `git -C <worktree> ...` so every command lands in your worktree.
- A fresh worktree carries neither installed dependencies nor git hooks.
  Bootstrap it before you trust a gate that runs there.
- After the branch merges: `git worktree remove ../<repo>.wt/<slug>` and
  `git branch -d <branch>`.

## Branches

- Names: `feature/<slug>`, `fix/<slug>`, `chore/<slug>`, or the prefix the
  project's brief gives (for example `story/<epic>.<n>-<slug>`). The slug is
  short, lowercase and hyphenated.
- **Push early** (`git push -u origin <branch>`) right after the first commit,
  where the project has a remote you are allowed to push to. A pushed branch is
  the strongest claim signal (`task-lifecycle.md`).
- **`main` is integration-only.** Never commit to it, push to it or merge into
  it. Integration is a separate, serialised step a human runs.

## Staying current: rebase, never merge

`git fetch origin && git rebase origin/main` on your branch. Never merge main
into a feature branch, and never run a bare `git pull`. Set
`git config pull.rebase true`.

## Commits

- Imperative subject under 72 characters; the body says why.
- Tests in the same commit as the change they cover.
- Read `git diff --cached` before committing (`secrets-and-public-repo.md`).
- End the message with the attribution trailer the project or brief specifies.

## Pull requests

**Open a PR only when the user asks for one in the current message.**
Finishing a task is a request to report the branch, not to open a PR. When
asked, check the open PRs for a related branch first and ask whether to
combine. Never merge one.

## Banned for agents

No `--no-verify`, no force push (`--force`, `-f`, `--force-with-lease`), no
`git reset --hard`, no `git stash` (the stash is shared across worktrees), no
`git clean -f`, no `git checkout -- .` or `git restore .` over changes you
didn't make, no `rm -rf`, no admin merge. If `git status` shows a change you
didn't make, read it and leave it: it is probably someone else's work. If a
hook blocks you, fix the cause. Never run `docker compose down` on a project
you didn't start.
