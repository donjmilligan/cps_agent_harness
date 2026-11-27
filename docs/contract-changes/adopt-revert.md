# PROPOSAL: adopt, revert and the ignore block, for docs/adapter-contract.md

Status: **proposal**, for the orchestrator to fold into the contract (as v1.3).
Source: FINDINGS #9.

Implemented on `feature/adopt-revert`:

- `src/cps_harness/engine.py`, `src/cps_harness/manifest.py` and
  `src/cps_harness/doctor.py`;
- the commands, in `src/cps_harness/commands/adopt.py` and
  `src/cps_harness/commands/revert.py`;
- the tests, in `tests/core/test_adopt_revert.py`;
- the user docs, in `docs/adopt-revert.md`.

## Why

Under v1.2, a path that cps wants but didn't write is **foreign** for ever.
cps reports it and never touches it, so the only way in is for the user to
delete their own file by hand. There is also no way out: `cps uninstall`
covers global installs only, and nothing removes a repo's generated files.

Ruler has both, through .bak backups and `revert`, and it also keeps a
`.gitignore` block (FINDINGS §3.1, items 3 and 4). cps can do all three more
precisely, because it stores a sha256 for everything it writes.

Nothing here changes what an existing manifest, adapter or renderer means. Both
new manifest keys are optional and are written only when set.

## Exact contract wording

### §2, "Foreign paths": append

> A foreign path becomes cps's only through **`cps adopt <path>`** (v1.3),
> never silently.
>
> - A path is moved into a backup, and the next sync writes cps's version.
> - For a merge target, adopt turns each **collision** (or the one named as
>   `<path>#<key>.<name>`) into an owned sub-entry recorded with the user's
>   value hash, so the next sync replaces it. The whole file is copied to the
>   backup first. Adopt refuses an entry that the next sync couldn't replace,
>   such as a TOML inline table.
> - Adopt prints what it will replace and honours `--dry-run`.

### §4, after the `owned` paragraph: add

> **Backups and `adopted`** (v1.3). `cps adopt` keeps the user's version under
> `$XDG_STATE_HOME/cps/backups/<id>/` (default `~/.local/state/cps/backups/`),
> for both scopes, never under `.agents/`. The manifest records each adoption
> in a top-level list:
>
> `"adopted": [{"target", "backup": "<16 hex digits>", "kind": "file|link|dir|merge", "sha256", "names"?}]`
>
> - `names` (merge only) maps a key spec to the adopted sub-entry names.
> - `backup` is an opaque id, validated on load. A committed manifest never
>   holds an absolute path.
>
> **`ignore`** (v1.3). When cps keeps an ignore block (§4, "Committed output"),
> the manifest records `"ignore": {"mode": "gitignore" | "exclude", "created": <bool>}`.
>
> Both keys are omitted when empty.

### §4: add after "Committed output (v1.1)"

> #### Ignored output (v1.3, opt-in)
>
> `<repo>/.cps.toml`, a repo-root file beside `<repo>/.cps-lint.toml`, may set
> `ignore = "none" | "gitignore" | "exclude"`. The default is `none`: output is
> committed, as above.
>
> - With `gitignore`, every project sync keeps a block between
>   `# >>> cps managed` and `# <<< cps managed` in `<repo>/.gitignore`.
> - With `exclude`, it keeps the same block in the git common dir's
>   `info/exclude`.
>
> The block lists, as anchored and escaped patterns:
>
> - every non-merge path in the manifest;
> - the manifest itself.
>
> Lines outside the markers are never changed, and a marker without its
> partner is an error. Switching to `none` removes the block. `cps doctor`
> reports a block that doesn't match the manifest as **stale**. The engine
> reads `<repo>/.cps.toml` and nothing else outside `.agents/`. Unknown keys in it
> are errors.

### §4: add a subsection

> #### Revert (v1.3)
>
> `cps revert [REPO]` and `cps revert --global` remove every manifest path, and
> every owned merge sub-entry, that is unchanged.
>
> - Each one that is **edited** is kept and stays in the manifest.
> - Adopted backups are restored: a path is moved back; a merge sub-entry gets
>   the user's value, and for TOML their text, back in place.
> - The empty folders cps created are removed.
> - In a repo, the ignore block is removed, and so is the ignore file if cps
>   created it and it is now empty.
> - `.agents/` and the user's keys in merge targets are never touched.
>
> A sync that prunes an adopted path, and `cps uninstall`, restore its backup
> the same way. If a backup is missing, cps's version stays in place and stops
> being managed. The path is never left empty. Revert exits 1 when anything was
> kept.

## Decisions taken, for the orchestrator to confirm

1. **Backups in the state dir, not `<repo>/.agents/.cps-backups/`.**
   - `.agents/` is committed, often publicly, and an adopted file can hold
     secrets.
   - The content lint and leak scan read every file under `.agents/`
     (`src/cps_harness/lint/content.py` `_text_files`), so a backup would be
     linted.
   - The `.agents` folder hash skips hidden names (`engine.ignored`), so that
     path would not cause staleness today, but only because of that one rule.
   - Cost: backups are per machine. A clone without the backup keeps cps's
     version on revert, and says so.
2. **The setting lives in `<repo>/.cps.toml`**, rather than in
   `.agents/` or a flag:
   - a setting under `.agents/` would mark every whole-`.agents` render stale;
   - `.agents/config/` is never read by cps (v1.1 i);
   - a flag on `sync` would have to be repeated on every run, or the block
     would drift.
3. **The manifest is listed in the block.** When output is local, the record
   of it is local too. CI on such a repo runs `cps sync` before `cps doctor`.
4. **Merge targets are never ignored**, because they are the user's files.
5. **Exit 1 from revert when anything is kept**, unlike `cps uninstall`'s 0:
   a script needs to know the undo is incomplete.

## Not in scope

- An `ignore` block for global installs: `$HOME` has no repo.
- Running `git rm --cached` for already-tracked files: that is the user's
  commit to make. The doc says how.
- `cps adopt` of a path that cps owns but that was edited. That isn't foreign.
  Deleting it is the way back.
