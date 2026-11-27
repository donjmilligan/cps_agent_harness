# Import map: clients, coord, messaging, hooks, MCP config

Slice 7 (`content/clients-hooks`). Every source file under the two imports
that this slice owns, and where it went. `W` is `imports/wall3_agent/`
(wall3_agent@07e607ac0234), `G` is `imports/goose_harness/`
(goose_agent@11c90591dfed `harness/`). Slice 7 deleted nothing; slice 10
removed the seed copy, and those upstream commits are now the durable source.

## Decisions

| Area | Base kept | Ported from the other | Why |
|---|---|---|---|
| Slack client | W `clients/slack` (CLI, user token, `requests`-based `SlackClient`, extract/normalize, sha256-bound `send`, 184 tests) | G `harness-slack`: MCP server (`read_channel`, `read_thread`, `post_message`, `reply`, `find_claims`), channel allowlist, claims pairing, `HARNESS_ENV_FILE`, bot token | W is larger and has the stronger write gate. G's `slack_sdk` dependency was dropped: G's operations now run over a small `slack_sdk`-style adapter (`WebApi`) on W's `SlackClient`, so there is one HTTP client and one retry policy (W's: 429 honoured, writes never re-sent). |
| ClickUp client | W `clients/clickup` (CLI, inbox/chat reads, extract/normalize, sha256-bound `comment`/`status`, worktree-aware `.env`) | G `harness-clickup`: MCP server and its 8 tools, `tools.py` rules (comment-first `set_status`, review ceiling `HARNESS_ALLOW_DONE`), typed records, list/task methods (`get_list`, `get_list_tasks`, `get_comments`, `create_task`, `update_task`, `delete_task`, `ensure_tag`, `add_tag_to_task`, `add_task_link`), URL-encoding of every path segment, POST resend only after `ConnectTimeout`, last status/cause on exhaustion, `HARNESS_ENV_FILE` | Same transport design in both; W's has injectable sleep/clock and the CLI. G's client returned dataclasses; the unified client returns raw JSON (W's rule) and `records.py` makes the dataclasses for the tools. |
| Package names | G's `harness_slack`, `harness_clickup`, `harness_coord`; W's `wall3_messaging` renamed `harness_messaging` | | Neutral names; goose recipes already use `harness-*-mcp`. |
| Env var names | G's `HARNESS_*` (`HARNESS_ENV_FILE`, `HARNESS_SLACK_ALLOWED_CHANNELS`, `HARNESS_CLAIM_CHANNEL`, `HARNESS_ALLOW_DONE`, `HARNESS_NOTIFY`) | W's `WALL3_NOTIFY` dropped for `HARNESS_NOTIFY` | Recipes (slice 6) reference the `HARNESS_*` names. |
| Hooks | W's Python hooks (Claude Code) | G's `guard.py` (as `git_guard.py`), `claim_gate.py` (library inside `session_start.py`), `notify.py` (as the base) | Both sets now read both payload dialects; `hooklib.runtime()` picks the output protocol. |

### Safety behaviour preserved

- **Approved-text hash** (W): `slack send` and `clickup comment|status` read
  the text file once (regular files only, FIFO-safe), refuse `--confirm`
  without a matching `--expect-sha256` (exit 4, zero network), and post exactly
  the bytes hashed. Options may not repeat or be abbreviated.
- **Outbound gating, MCP side** (G): Slack `post_message`/`reply` refuse any
  channel ID not in `HARNESS_SLACK_ALLOWED_CHANNELS` before any API call
  (unset = disabled). ClickUp `set_status` refuses an empty comment, an
  unknown status, and done/closed types unless `HARNESS_ALLOW_DONE=1`; every
  check runs before the first write; the comment is posted before the status.
- **SilentStatusChange** (both): the client refuses a status change on a task
  it has not commented on, now on `update_task` as well as `update_task_status`.
- **No duplicate writes** (both): POST is never re-sent after a 5xx or a read
  timeout; Slack `chat.postMessage` is never re-sent.
- **Untrusted-content labelling** (W): `untrusted_content.py` labels every
  Slack/ClickUp read, including the harness's own `mcp__slack__*` /
  `mcp__clickup__*` reads.
- **Outbound guard** (W): every CLI or MCP write asks in Claude Code; in goose,
  which has no "ask", the same calls are denied.
- **Secrets** (both): tokens only in headers, hidden from `repr`, never in
  errors; `.env` search lists paths, never values; the SessionStart hook prints
  credential names only.

## Clients

| Source | Destination |
|---|---|
| W `clients/slack/src/wall3_slack/**` | `clients/slack/src/harness_slack/**` (renamed package; `config.py` gains the bot-token, allowlist and `HARNESS_ENV_FILE` helpers) |
| W `clients/slack/tests/**` (incl. `fixtures/`) | `clients/slack/tests/**` |
| W `clients/slack/{README.md,ARCHITECTURE.md,slack-app-manifest.yaml,.gitignore}` | same paths under `clients/slack/` (README gains an "MCP server" section) |
| W `clients/slack/.env.example` | `clients/slack/.env.example` (names only; adds the bot variables) |
| W `clients/slack/pyproject.toml` | `clients/slack/pyproject.toml` (adds `mcp`, `harness-slack-mcp`) |
| W `clients/slack/uv.lock` | dropped; regenerated as `clients/slack/uv.lock` |
| G `clients/slack/src/harness_slack/client.py` | `clients/slack/src/harness_slack/ops.py` (over `WebApi`, no `slack_sdk`) |
| G `clients/slack/src/harness_slack/claims.py` | `clients/slack/src/harness_slack/claims.py` |
| G `clients/slack/src/harness_slack/server.py` | `clients/slack/src/harness_slack/server.py` (loads `HARNESS_ENV_FILE` then the worktree `.env` candidates) |
| G `clients/slack/src/harness_slack/config.py` | merged into `clients/slack/src/harness_slack/config.py` |
| G `clients/slack/src/harness_slack/__init__.py` | dropped (empty); W's docstring updated |
| G `clients/slack/tests/conftest.py` | `clients/slack/tests/bot_fakes.py` (mock of `WebApi`); env isolation merged into `tests/conftest.py` |
| G `clients/slack/tests/test_client.py` | `clients/slack/tests/test_ops.py` (the `slack_sdk` error/handler tests rewritten for `SlackAPIError` and `WebApi`; adds POST-not-resent and 429 tests through the real client) |
| G `clients/slack/tests/test_claims.py` | `clients/slack/tests/test_claims.py` |
| G `clients/slack/tests/test_server.py` | `clients/slack/tests/test_server.py` |
| G `clients/slack/tests/test_config.py` | `clients/slack/tests/test_bot_config.py` (+2 tests) |
| G `clients/slack/tests/__init__.py` | dropped (W's test layout is not a package) |
| G `clients/slack/{README.md,pyproject.toml}` | merged into W's |
| G `clients/slack/uv.lock` | dropped (regenerated) |
| W `clients/clickup/src/wall3_clickup/**` | `clients/clickup/src/harness_clickup/**` (client gains G's methods and fixes; config gains `HARNESS_ENV_FILE`) |
| W `clients/clickup/tests/**` (incl. `fixtures/`) | `clients/clickup/tests/**` |
| W `clients/clickup/{README.md,ARCHITECTURE.md,.gitignore,.env.example,pyproject.toml}` | same paths under `clients/clickup/` (README gains an "MCP server" section; `.env.example` adds `HARNESS_ALLOW_DONE`; pyproject adds `mcp`, `harness-clickup-mcp`) |
| W `clients/clickup/uv.lock` | dropped; regenerated |
| G `clients/clickup/src/harness_clickup/client.py` | methods and retry fixes merged into `clients/clickup/src/harness_clickup/client.py`; dataclasses to `clients/clickup/src/harness_clickup/records.py` |
| G `clients/clickup/src/harness_clickup/tools.py` | `clients/clickup/src/harness_clickup/tools.py` (wraps raw JSON in records) |
| G `clients/clickup/src/harness_clickup/server.py` | `clients/clickup/src/harness_clickup/server.py` |
| G `clients/clickup/src/harness_clickup/config.py` | merged into `clients/clickup/src/harness_clickup/config.py` |
| G `clients/clickup/src/harness_clickup/__init__.py` | dropped (W's kept) |
| G `clients/clickup/tests/fake_clickup.py` | `clients/clickup/tests/fake_clickup.py` |
| G `clients/clickup/tests/test_tools.py`, `test_server.py` | same names under `clients/clickup/tests/` |
| G `clients/clickup/tests/test_client.py` | `clients/clickup/tests/test_client_ported.py` (raw-JSON returns) |
| G `clients/clickup/tests/test_client_port_fixes.py` | `clients/clickup/tests/test_client_port_fixes.py` (status 0 = no response; +1 path-encoding test) |
| G `clients/clickup/tests/test_client_reads.py` | `clients/clickup/tests/test_client_reads.py` |
| G `clients/clickup/tests/test_config.py` | `clients/clickup/tests/test_env_file_config.py` |
| G `clients/clickup/tests/conftest.py` | merged into `clients/clickup/tests/conftest.py` (env isolation; W's no-network fakes already cover the rest) |
| G `clients/clickup/{README.md,pyproject.toml,.gitignore}` | merged into W's |
| G `clients/clickup/uv.lock` | dropped (regenerated) |
| G `coord/**` (src, tests, README, pyproject, `.gitignore`) | `clients/coord/**` unchanged except README paths |
| G `coord/uv.lock` | dropped; regenerated |

## Messaging tool, scripts, evals, bin

| Source | Destination |
|---|---|
| W `tools/messaging/src/wall3_messaging/**` | `tools/messaging/src/harness_messaging/**` |
| W `tools/messaging/tests/**` | `tools/messaging/tests/**` |
| W `tools/messaging/{pyproject.toml,.gitignore}` | same; pyproject adds `jsonschema` to dev |
| W `tools/messaging/uv.lock` | dropped; regenerated |
| W `docs/contracts/message.schema.json` | `tools/messaging/message.schema.json` (the Message contract lives with its tools; `docs/` belongs to other slices) |
| W `tests/scripts/test_message_schema.py` | `tools/messaging/tests/test_message_schema.py` (needs `jsonschema`, which the root project does not carry) |
| W `tests/scripts/test_check_message_contract.py` | `tools/messaging/tests/test_check_message_contract.py` |
| W `scripts/check_message_contract.py` | `scripts/check_message_contract.py` (PEP 723 header so `uv run scripts/check_message_contract.py` supplies `jsonschema`; schema path updated) |
| W `scripts/check_harness_refs.py` | `scripts/check_harness_refs.py` (scans `README.md`, `.agents/**/*.md`, `docs/**/*.md`; skips `docs/import-map/`; knows `.mdc`) |
| W `tests/scripts/test_check_harness_refs.py` | `tests/scripts/test_check_harness_refs.py` (+2 tests) |
| W `tests/scripts/test_bin_wrappers.py` | `tests/scripts/test_bin_wrappers.py` (+`coord`) |
| W `tests/scripts/test_ci_workflow.py` | deferred to integration (slice 9), with the workflow it tests |
| W `bin/{slack,clickup,inbox-rank,check-draft}` | `bin/` unchanged; new `bin/coord` runs `harness-coord` |
| W `evals/replies/**` | `evals/replies/**` (README paths updated) |
| W `.env.example` | `.env.example` (names only; adds the bot, claim, allowlist and goose variables) |
| W `.github/workflows/ci.yml` | deferred to integration (slice 9). Its matrix becomes `clients/{slack,clickup,coord}`, `tools/messaging`; the integration job runs `uv run scripts/check_message_contract.py` |

## Hooks

| Source | Destination |
|---|---|
| W `.claude/hooks/hooklib.py` | `.agents/hooks/hooklib.py` (both payload dialects, `runtime()`, `project_dir()`; shell tool `Bash` or `shell`) |
| W `.claude/hooks/outbound_guard.py` | `.agents/hooks/outbound_guard.py` (goose: deny instead of ask) |
| W `.claude/hooks/pre_commit_guard.py` | `.agents/hooks/pre_commit_guard.py` |
| W `.claude/hooks/untrusted_content.py` | `.agents/hooks/untrusted_content.py` (silent for goose) |
| W `.claude/hooks/session_start.py` | `.agents/hooks/session_start.py` (merged with G's claim gate; banner JSON for goose) |
| W `.claude/hooks/notify.py` | merged into `.agents/hooks/notify.py` ("Finished in <project>" fallback, Claude Code title) |
| W `.claude/hooks/README.md` | merged into `.agents/hooks/README.md` |
| W `.claude/settings.json` `hooks` block | `.agents/hooks/hooks.json` |
| W `.claude/settings.json` `permissions.ask` / `permissions.deny` | not ported: the adapter contract has no permissions slot. See "Open items" |
| G `plugin/agent-harness/scripts/guard.py` | `.agents/hooks/git_guard.py` (accepts `Bash` and `cwd` too) |
| G `plugin/agent-harness/scripts/claim_gate.py` | `.agents/hooks/claim_gate.py` (library for `session_start.py`; `main` answers in either protocol) |
| G `plugin/agent-harness/scripts/notify.py` | `.agents/hooks/notify.py` (the base) |
| G `plugin/agent-harness/hooks/hooks.json` | `.agents/hooks/hooks.json` |
| G `plugin/agent-harness/.mcp.json.template` | `.agents/mcp.json` (`${HARNESS_ROOT}` replaced by repo-relative `--project` paths; `x-env-passthrough` kept) |
| G `plugin/agent-harness/README.md` | merged into `.agents/hooks/README.md` and the client READMEs |
| G `plugin/agent-harness/plugin.json` | dropped: goose plugin packaging is the goose adapter's job (slice 4) |
| G `plugin/agent-harness/{pyproject.toml,.python-version,.gitignore,uv.lock}` | dropped: the root project runs the hook tests and lint |
| W `tests/conftest.py` | `tests/hooks/hookkit.py` (helpers) and `tests/hooks/conftest.py` (fixtures) |
| G `plugin/agent-harness/tests/conftest.py` | merged into the same two files |
| W `tests/hooks/test_outbound_guard.py`, `test_pre_commit_guard.py`, `test_untrusted_content.py`, `test_session_start.py` | same names under `tests/hooks/` (session start wording follows the claim gate; +2 tests) |
| W `tests/hooks/test_notify.py` | `tests/hooks/test_notify_cli.py` (argv follows the merged notifier; +1 test) |
| W `tests/hooks/test_settings.py` | `tests/hooks/test_hooks_json.py` (wiring, onFailure, connector-write count; permission-list tests dropped with the lists) |
| G `plugin/agent-harness/tests/test_guard.py` | `tests/hooks/test_git_guard.py` |
| G `plugin/agent-harness/tests/test_claim_gate.py`, `test_notify.py` | same names under `tests/hooks/` |
| G `plugin/agent-harness/tests/test_plugin_config.py` | `tests/hooks/test_hooks_json.py` (events, matcher, stdlib-only, py312, run-as-goose) and `tests/mcp/test_mcp_json.py`; the manifest, directory-name and goose-source tests dropped with `plugin.json` |
