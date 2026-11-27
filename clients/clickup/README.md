# harness_clickup

ClickUp REST client and `clickup` CLI for the cps agent harness. Claude uses it
to read ClickUp (task comments, assigned tasks, Chat) and to *draft* replies.
Nothing is posted unless the owner approves it and the command carries `--confirm` plus
the `--expect-sha256` digest of the exact text he approved.

It calls the REST API directly with a personal token rather than going through
the ClickUp MCP connector, which is rate-limited much harder.

## Setup

```bash
cd clients/clickup
uv sync
```

1. **Token.** ClickUp → avatar → **Settings → Apps → API Token** → generate
   (it starts with `pk_`). Add `CLICKUP_API_TOKEN=pk_...` to the repo-root
   `.env` (gitignored). See `.env.example`.
2. **Workspace id.** Run `bin/clickup whoami`. If `CLICKUP_TEAM_ID` is unset it
   lists every workspace the token can see, with the exact line to add to `.env`.

`.env` lookup works from a git worktree. First hit wins:

1. a variable already exported in the shell
2. `clients/clickup/.env` (per-tool override)
3. `<working repo root>/.env` (the worktree's own, if you made one)
4. `<primary checkout>/.env` (the shared file, and the normal case; found with
   `git rev-parse --path-format=absolute --git-common-dir`)

If the token is missing, the error lists every path it searched and marks each
one found or not found. Read that list before you mint a new token.

## Commands

From the repo root, use `bin/clickup ...` (the same as
`uv run --project clients/clickup clickup ...`). Every read verb accepts
`--json`, which prints JSON Lines.

| Verb | What it does |
|---|---|
| `whoami` | The token's user. `--json` → `{"source":"clickup","id":...,"name":...}` |
| `inbox [--since 24h]` | Recent task comments and chat messages that mention me, DM me, or sit on tasks I'm assigned to, watch, or created |
| `task <id> [--comments]` | One task. With `--comments`, its whole comment history too |
| `search <query>` | Matches tasks client-side (see Known limits) |
| `mine [--status S]` | Tasks assigned to me |
| `chat channels` | Chat channels, DMs and group DMs |
| `chat messages <channel_id>` | The latest ~100 messages in a channel, with thread replies |
| `normalize <raw_dir>` | Offline: turns a raw snapshot into Messages (no token needed) |
| `comment <id> --text-file F [--confirm --expect-sha256 H]` | Posts a task comment |
| `status <id> <status> --comment-file F [--confirm --expect-sha256 H]` | Posts the comment, then changes the status |

```bash
bin/clickup whoami --json
bin/clickup inbox --since 4h --json          # 30m, 4h, 24h, 7d
bin/clickup task abc123 --comments --json    # {"task": {...}, "comments": [Message, ...]}
bin/clickup search "login redirect"
bin/clickup mine --status "in progress" --json
bin/clickup chat channels
bin/clickup chat messages <channel_id> --json
bin/clickup normalize clients/clickup/tests/fixtures/raw/inbox --json

bin/clickup comment abc123 --text-file drafts/reply.txt     # preview + "sha256: <H>", exit 3
bin/clickup comment abc123 --text-file drafts/reply.txt --confirm --expect-sha256 <H>  # posts
bin/clickup status abc123 "in review" --comment-file drafts/why.txt --confirm --expect-sha256 <H>
```

`inbox`, `task`, `chat messages` and `normalize` print **Messages** in the format
shared with the Slack client:

```json
{"source": "clickup", "id": "5201", "thread_id": "ghi789",
 "container": {"kind": "task", "id": "ghi789", "name": "Update onboarding docs"},
 "author": {"id": "1002", "name": "Alice Example"}, "ts": "2026-11-04T12:15:00Z",
 "text": "@the owner Example the onboarding checklist needs your sign-off.",
 "permalink": "https://app.clickup.com/t/ghi789?comment=5201",
 "is_mention": true, "is_dm": false, "awaiting_reply": true}
```

`mine`, `search` and `task` (without `--comments`) print task summaries:
`{"id", "name", "status", "url", "list", "assignees", "date_updated"}`.

Exit codes: `0` ok, `1` config/API error, `2` usage error, `3` write refused
because `--confirm` was not given, `4` `--confirm` refused because
`--expect-sha256` is missing, malformed or not the hash of the text file.

Network verbs save the raw API responses to `.cache/raw/clickup/<UTC timestamp>/`
(gitignored) and print that path to stderr. Re-run `normalize` on the path to
reproduce the output without calling ClickUp again.

## Safety

- **Writes need `--confirm`.** Without it, `comment` and `status` print exactly
  what would be sent (target task, full text, new status) and `sha256: <H>`, the
  hash of the text file's bytes, and exit 3. They make **no network call at
  all**, so the preview works even without a token.
- **Writes are bound to the approved text.** `--confirm` also needs
  `--expect-sha256 <H>`. The file is read once (a regular file, or a symlink to
  one; FIFOs, devices and directories are refused without blocking), hashed,
  and compared before any request; a missing or different hash exits 4 having
  sent nothing. The comment posted is derived from exactly the bytes hashed.
- **Each option once, never abbreviated.** A repeated option is a usage error
  (argparse would keep the last one), and `--tex`/`--conf` are not accepted as
  `--text-file`/`--confirm`.
- **Text comes only from a file** (`--text-file`, `--comment-file`). It is never
  interpolated from a shell string, so `$(...)`, backticks and quotes reach
  ClickUp literally. Trailing whitespace is trimmed. An empty file is refused.
- **No silent status flips.** `status` always posts its comment first. The client
  refuses a status change on any task it has not commented on
  (`SilentStatusChange`).
- **Writes are never retried after a server error.** A POST that got a 5xx may
  have succeeded anyway, so retrying could double-post to a real person. 429s
  are retried, because a rate-limited request was rejected.
- **The token is never printed or written.** It is hidden from `repr()` and
  appears in no error message. Raw snapshots contain API responses only.
- In the harness, an outbound-guard hook also asks the owner before any
  `bin/clickup comment|status` runs.

## MCP server (`harness-clickup-mcp`)

Ported from the goose harness's `harness-clickup`. A stdio MCP server named
`clickup` for agents, registered in `.agents/mcp.json`. It shares this
package's `ClickUpClient`; `src/harness_clickup/records.py` turns the raw JSON
into the small records the tools return, and `tools.py` holds the rules.
In Claude Code its write tools also go through the outbound guard's prompt.

### Environment

| Variable | Purpose |
|---|---|
| `CLICKUP_API_TOKEN` | Personal API token (ClickUp → Settings → Apps → API Token). It is required at the first tool call, not at startup. It is never logged. |
| `HARNESS_ENV_FILE` | Optional path to a dotenv file, searched before the worktree-aware `.env` candidates. Loaded with `override=False`, so an exported variable wins. |
| `HARNESS_ALLOW_DONE` | Set to `1` to let `set_status` move tasks to `done`/`closed`-type statuses. Agents stop at review by default. |

### Tools

| Tool | Notes |
|---|---|
| `get_task(task_id)` | Returns name, description, status, tags, parent, `list_id` and url. |
| `list_tasks(list_id, include_closed=False)` | Includes subtasks. It is paged until ClickUp reports `last_page`. |
| `get_comments(task_id)` | Returns every comment, newest first. |
| `list_statuses(list_id)` | Returns each status with its ClickUp type (`open`, `custom`, `done`, `closed`). |
| `create_task(list_id, name, description="", parent=None, tags=None)` | Never retried on 5xx, so it cannot create duplicates. Read the list first. |
| `add_comment(task_id, text)` | |
| `update_task(task_id, name=None, description=None, priority=None)` | Has no status field. Priority runs from 1 (urgent) to 4 (low). |
| `set_status(task_id, status, comment)` | Reads the task and its list's statuses, then posts the comment, then changes the status. |

`set_status` refuses an empty comment, an unknown status, and any `done`/`closed`-type status
unless `HARNESS_ALLOW_DONE=1`. Every check runs before the first write, so a refused call leaves
no stray comment.

### Client behaviour (merged)

- Writes do not depend on a local state file. Callers read live state before they write.
- Rate limits (429) are retried for every method. The wait honours `X-RateLimit-Reset` or
  `Retry-After`.
- 5xx responses, `ConnectionError` and `Timeout` are retried with exponential backoff, but only
  for GET, PUT and DELETE. A POST is resent only after a `ConnectTimeout`, because then the request
  never left the machine.
- When retries run out, the error reports the real last status, or `no response` with the
  transport cause.
- Path segments, including tag names, are URL-encoded.
- `ensure_tag` ignores only the "already exists" refusal.

## Development

```bash
uv sync
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run pyright
```

See `ARCHITECTURE.md` for design decisions, the verified endpoint list and the
known limits.
