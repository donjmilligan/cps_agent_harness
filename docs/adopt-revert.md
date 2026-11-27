# `cps adopt`, `cps revert` and the ignore block

These three give cps a clean way in and a clean way out. `cps adopt` takes over a
path that cps would otherwise report as **foreign**. `cps revert` undoes
everything the manifest records. The opt-in ignore block keeps generated files
out of git, for repos that choose not to commit them.

All three use the manifest, which holds a sha256 for every path cps writes, so
they act only on what cps wrote and only while it is unchanged. Ruler, which
inspired them (`docs/FINDINGS.md` #9), infers ownership from a marker instead.

## `cps adopt PATH`

```bash
cps adopt CLAUDE.md                        # in the repo root
cps adopt .codex/config.toml --repo ~/src/app --runtime codex
cps adopt .gemini/settings.json#mcpServers.coord   # one merge sub-entry
cps adopt ~/.cursor/skills --global        # under $HOME
cps adopt CLAUDE.md --dry-run              # print what it would replace; touch nothing
```

`PATH` is relative to the repo (`--repo`, default `.`), or to `$HOME` with
`--global`. It must be a path that a selected adapter entry wants. Adapters are
selected the same way as for `cps sync`; `--runtime R` (the same as `--only R`)
names the adapter outright, for example one that isn't detected yet.

**A file, link or folder** (a `link-file`, `link-dir`, `render` or `copy`
target):

1. cps prints what it will replace: your file (its size and sha256), your link
   (its text), or your folder (how many files it holds), and what cps will put
   there instead.
2. It **moves** your version into a new backup (see "Where backups live").
3. It records the backup in the manifest, plus an entry for the path, so the
   adapter counts as managed and a plain `cps sync` includes it.
4. The next `cps sync` (or `cps install` with `--global`) writes cps's version
   into the empty place.

**A merge target** (`merge-json` / `merge-toml`). cps doesn't take over the
file. It turns each **collision** (a sub-entry of yours with a name cps wants)
into a sub-entry that cps owns. Use `PATH#<key>.<name>` to adopt just one of
them.

1. For each one, cps prints its name, the sha256 of your value, and which
   fields differ. It prints field names, not values, because your value may
   hold a token.
2. Before recording anything, cps checks that the next sync really can replace
   the entry. A TOML entry written as an inline table can't be replaced, so cps
   refuses to adopt it rather than leave you with a sync that always fails.
3. It **copies** the whole file to a new backup and records your value's hash
   as cps-owned. The file itself is not changed.
4. The next sync sees an owned sub-entry that is "as cps wrote it" with
   different wanted content, and replaces it. Every other key, table and
   comment stays yours.

cps refuses to adopt, and exits 1, when the path:

- isn't there;
- is already cps's;
- is cps's but was edited since (delete it, or edit the source);
- was adopted and not synced yet;
- isn't wanted by any selected adapter;
- is inside a link cps wants (adopt the link's path instead);
- is a merge target with no collision.

## `cps revert [REPO]` and `cps revert --global`

`cps revert` reads the manifest and:

- removes every cps-owned file and link that is unchanged since cps wrote it;
- removes every owned merge sub-entry that is unchanged. Your own keys, and the
  file itself, stay;
- **keeps and reports** anything edited since cps wrote it (`edited:` on
  stderr). It stays in the manifest;
- **restores adopted backups**. A file, link or folder is moved back into the
  place cps's version just left. An adopted merge sub-entry gets your value
  back, in place; for TOML, your table's text comes back as you wrote it;
- removes the empty folders cps created;
- in a repo, removes the cps managed block from `.gitignore` and from git's
  `info/exclude`, and deletes either file if cps created it and the block was
  all it held;
- deletes the manifest once it is empty.

`.agents/` itself is never touched. After a clean revert the repo looks as it
did before `cps init`, apart from `.agents/`. The round-trip tests compare
bytes, modes and mtimes (`tests/core/test_adopt_revert.py`).

`--global` reverts the install under `$HOME`, using the global manifest. It
does what `cps uninstall` does, plus restoring backups, and leaves no state
dirs behind.

Exit codes: 0 if everything was undone; 1 if something was kept or failed. What
was kept stays in the manifest, so once you have dealt with it, running
`cps revert` again finishes the job. `--dry-run` prints the plan and touches
nothing.

**A backup that isn't there.** The manifest is committed but backups are not,
so a teammate's clone has none. If the backup isn't on this machine, revert
leaves cps's version where it is, hands it to you (stops managing it) and says
so. It never leaves the path empty.

**Pruning gives your file back too.** If a sync prunes an adopted path because
no adapter wants it any more, your backup is restored just as revert would.
`cps uninstall` restores backups the same way.

## Where backups live

Backups live in `$XDG_STATE_HOME/cps/backups/<id>/`, or
`~/.local/state/cps/backups/<id>/` when that variable isn't set. This is the
state dir that already holds the global manifest. It is used for both scopes,
never `<repo>/.agents/.cps-backups/`, for these reasons:

- **Public repo.** `.agents/` is committed, often to a public repo, and an
  adopted file can hold the user's secrets (an `.mcp.json` or
  `~/.codex/config.toml` with a token). A backup inside the repo is one
  `git add -A` away from being published.
- **The lint and leak scan.** `cps doctor` lints every file under `.agents/`
  (`_text_files` in `src/cps_harness/lint/content.py`). A backed-up
  `CLAUDE.md` that pins a model would then fail `doctor`.
- **The `.agents` hash.** The folder hash behind whole-`.agents` renders skips
  hidden names (`ignored` in `src/cps_harness/engine.py`). So
  `<repo>/.agents/.cps-backups/` wouldn't make those renders stale today, but only
  because of that one rule. Keeping backups out of the tree means nothing
  depends on it. A test checks that adopting leaves the `.agents` hash
  unchanged.
- **Runtimes.** Codex, goose and Amp read `.agents/skills` natively, and the
  plugin emitter reads `.agents/`. None of them should ever see a backup.

Each backup folder is mode 0700 and holds the payload (named after the path)
plus `<id>/.cps-backup.json`, which records where the backup came from, for a human
browsing the state dir. The repo manifest records only the backup's opaque
16-digit hex id, never an absolute path, because the manifest is committed.
The cost is that backups are per machine (above).

## The ignore block

The contract commits generated files by default (v1.1 j), so that a fresh
clone works with no cps installed and `cps doctor` in CI catches drift. Some
repos would rather not commit them. They can opt in with
`<repo>/.cps.toml`, a repo-root settings file beside `<repo>/.cps-lint.toml`:

```toml
ignore = "gitignore"   # or "exclude", or "none" (the default)
```

- `gitignore`: cps keeps a marked block in the repo's `.gitignore`.
- `exclude`: cps keeps the same block in git's `info/exclude`. That file is
  never committed, which suits a public repo whose maintainers commit the
  generated files while you don't. In a worktree it is the main repository's
  shared `info/exclude`, found through the worktree's `.git` file and
  `commondir`, the same file git reads. cps never runs `git` to find it, and
  refuses to write if the folder it names isn't a git dir (it has no `HEAD`).
- `none`: no block. If an earlier mode left one, the next sync removes it.

```gitignore
# your own lines, kept byte for byte
.venv/
# >>> cps managed
# Written by cps sync (ignore = "gitignore" in .cps.toml). Edit outside this block.
/.agents/.cps-manifest.json
/.claude/skills
/CLAUDE.md
# <<< cps managed
```

- **It lists** every file and link the manifest owns, and the manifest itself
  (it describes files that are now local, so it is local too). Merge targets
  are never listed: those files are yours.
- **Patterns are anchored** (`/CLAUDE.md`), so they never ignore a
  `<subdir>/CLAUDE.md`. Glob characters and trailing spaces are escaped.
- **Every sync rewrites it** from the manifest. An existing block is replaced
  where it stands, and a new one goes at the end. A sync that changes nothing
  writes nothing.
- **Lines outside the markers are never changed.** A marker without its partner
  is an error: cps won't guess where the block ends, and leaves the file alone.
- **`cps doctor` reports** a block that doesn't match the manifest (a hand edit
  inside it, or an outdated one) as **stale**, and a bad `<repo>/.cps.toml` or broken
  markers as an **error**.
- **`cps revert` removes it.**

Ignoring a file doesn't untrack one git already tracks. After switching an
existing repo to `gitignore` or `exclude`, run `git rm --cached` on the listed
paths. A fresh clone of such a repo has no generated files, so CI must run
`cps sync` before `cps doctor`.

`<repo>/.cps.toml` accepts only `ignore`; any other key is an error. It isn't under
`.agents/`: a setting changed there would mark every whole-`.agents` render
stale, and `.agents/config/` is project config that cps never reads
(contract v1.1 i).

## Manifest fields

There are two optional top-level keys, written only when set. A manifest that
uses neither is byte for byte what it was before.

```json
"adopted": [
  {"target": "CLAUDE.md", "backup": "c5d7a88e16426db2", "kind": "file", "sha256": "…"},
  {"target": ".gemini/settings.json", "backup": "…", "kind": "merge", "sha256": "…",
   "names": {"mcpServers": ["coord"]}}
],
"ignore": {"mode": "gitignore", "created": false}
```

- `kind` is one of `file`, `link`, `dir` or `merge`.
- `sha256` is the hash of what was backed up.
- `backup` must be 16 hex digits. It is checked on load, because a committed
  manifest is input, and an id like `../../x` must never become a path.
- `created` records that cps created the ignore file, so revert may delete it.

The proposal for the contract: `docs/contract-changes/adopt-revert.md`.
