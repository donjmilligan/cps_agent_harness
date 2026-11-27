---
description: No tokens, .env, exports, caches, real IDs, emails or message content in git; fixtures are synthetic; on a public repo, nothing private at all.
always: true
---

# Secrets and public repos

Everything committed to a public repo is published, forever: deleting it later
does not unpublish it. Check visibility before your first commit
(`gh repo view --json visibility`, or ask). Treat an unknown visibility as
public.

## Never commit

- **Tokens and keys** of any kind: Slack (`xox?-`, `xapp-`), ClickUp
  (`pk_<n>_...`), Anthropic (`sk-ant-`), OpenAI (`sk-`), GitHub (`ghp_`,
  `github_pat_`), AWS (`AKIA...`), and anything else credential-shaped.
- **`.env` and `.env.*`**. Only `.env.example`, with empty values, is tracked.
- **Message data:** caches, exports, raw API responses, pasted threads,
  screenshots of real conversations.
- **Real identifiers:** chat channel, user and team IDs; tracker workspace,
  list, task and user IDs; permalinks to real messages.
- **Personal data:** people's names, email addresses, phone numbers,
  hostnames, IP addresses, personal absolute paths.
- **Client or company specifics** on a public repo. They belong in that
  project's private `.agents/`.
- Per-developer settings files (`*.local.json` and the like).

## Fixtures are synthetic

Test data is invented, not redacted: made-up names ("Alex Example"),
placeholder IDs (`C0TEST`, `U0TEST`), `example.com` / `example.invalid`
domains. Redacting a real export leaks structure and misses things. In test
code, assemble token-shaped strings at runtime (`"xo" + "xb-" + ...`) so the
source never contains one.

## Enforcement

- `.gitignore` excludes `.env*`, caches, exports and local settings.
- A pre-commit hook may block staged secrets and token-shaped content. It is a
  backstop for the mechanical cases; it cannot recognise a real name, ID or
  message. You can.
- Before every commit, read `git diff --cached` for anything private.
- Secrets are read from the environment or a credential store, never defaulted
  in code, and never logged, echoed or put in an error message.

## If something leaks

Stop. Tell the user immediately, with the commit and the file. **Rotate the
credential first**: a pushed token is compromised whatever happens to the
history. Don't force-push or rewrite history yourself; that is the owner's
call.
