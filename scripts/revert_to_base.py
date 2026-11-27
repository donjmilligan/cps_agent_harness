#!/usr/bin/env python3
"""Revert-to-base proof: does a bug fix's test fail without the fix?

Deterministic, no model involved. Given a base and a head commit and a test
command template, it:

1. creates a fresh ``mktemp -d`` directory holding two detached worktrees, one
   at the base and one at the head (so both runs start from committed content
   and an equally fresh environment; uncommitted work is never tested);
2. copies into the base tree ONLY the test files the head added or modified
   (``git diff --no-renames --diff-filter=AM base head``, filtered by the test
   globs). A changed source file is never copied, so the base tree keeps the
   pre-fix code;
3. runs the new or changed tests in both trees with the same command;
4. records both exit codes and a verdict:

   ========================  ==========  ==========  ==================
   verdict                   base        head        meaning
   ========================  ==========  ==========  ==================
   ``proves``                fails       passes      the test catches the bug
   ``does not prove``        passes      passes      it would not have caught it
   ``no verdict``            can't load  passes      e.g. it imports code the fix adds
   ``broken``                any         fails       fix the test (or the fix) first
   ========================  ==========  ==========  ==================

   "Can't load" means the base exit code is one of ``--no-verdict-codes``
   (default: pytest's 2 interrupted/collection error, 3 internal error,
   4 usage error, 5 no tests collected, plus the shell's 126/127), or the base
   run timed out;
5. always removes both worktrees and the temp directory, even on error.

The template's ``{tests}`` is replaced by the shell-quoted test paths. Each run
gets ``REVERT_TO_BASE_TREE=base`` or ``head`` in its environment, and
``VIRTUAL_ENV`` is removed from it: an inherited virtualenv would run the base
tree's tests against the head checkout's installed code.

Exit codes: 0 proves, 1 does not prove or broken, 3 no verdict, 2 error
(bad ref, no changed test files, git failure).

Usage::

    python scripts/revert_to_base.py                      # merge-base(HEAD, main)..HEAD
    python scripts/revert_to_base.py --base 976b55e^ --head 976b55e
    python scripts/revert_to_base.py --cmd 'npm ci && npx jest {tests}' --json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_CMD = "uv run pytest {tests}"
#: Files copied into the base tree when changed: tests, fixtures and test helpers.
DEFAULT_GLOBS = (
    "tests/**",
    "__tests__/**",
    "test_*.py",
    "*_test.py",
    "*.test.*",
    "*.spec.*",
    "conftest.py",
)
#: Of the copied files, the ones handed to the test command as ``{tests}``.
DEFAULT_RUN_GLOBS = ("test_*.py", "*_test.py", "*.test.*", "*.spec.*")
DEFAULT_NO_VERDICT_CODES = (2, 3, 4, 5, 126, 127)
DEFAULT_TIMEOUT = 900
TIMEOUT_EXIT = 124
TAIL_LINES = 40

PROVES = "proves"
DOES_NOT_PROVE = "does not prove"
NO_VERDICT = "no verdict"
BROKEN = "broken"

MEANING = {
    PROVES: "fails on base, passes on head: the test catches the bug the change fixes",
    DOES_NOT_PROVE: "passes on both: the test would not have caught the bug; "
    "rewrite it so it fails against the base",
    NO_VERDICT: "could not collect or run on base (the tests likely call code the change "
    "adds); this run says nothing about the bug, so prove a test of the existing "
    "behaviour instead",
    BROKEN: "fails on head: fix the test, or the fix, before anything else",
}
EXIT = {PROVES: 0, DOES_NOT_PROVE: 1, BROKEN: 1, NO_VERDICT: 3}


class RevertError(Exception):
    """A setup problem: bad ref, nothing to prove, git failed."""


@dataclass
class Run:
    tree: str
    command: str
    exit_code: int
    timed_out: bool
    output_tail: str


@dataclass
class Result:
    base: str
    head: str
    base_source: str
    command_template: str
    copied: list[str]
    tests: list[str]
    base_run: Run
    head_run: Run
    verdict: str
    meaning: str
    warnings: list[str] = field(default_factory=list)


def glob_regex(pattern: str) -> re.Pattern[str]:
    """Compile a test glob. It matches at any directory depth.

    ``**`` crosses ``/``; ``*`` and ``?`` do not. ``tests/**`` therefore matches
    ``tests/a.py`` and ``clients/x/tests/fixtures/b.json``; ``test_*.py``
    matches a basename anywhere.
    """
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile(r"(?:^|.*/)" + "".join(out) + r"$")


def matches(path: str, patterns: list[re.Pattern[str]]) -> bool:
    return any(p.match(path) for p in patterns)


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise RevertError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def resolve(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()


def changed(repo: Path, base: str, head: str, status: str) -> list[str]:
    out = git(
        repo, "diff", "--name-only", "--no-renames", f"--diff-filter={status}", base, head, "--"
    )
    return sorted(line for line in out.splitlines() if line)


def run_command(command: str, cwd: Path, tree: str, timeout: int) -> Run:
    env = dict(os.environ, REVERT_TO_BASE_TREE=tree)
    env.pop("VIRTUAL_ENV", None)
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode()
        return Run(tree, command, TIMEOUT_EXIT, True, tail(out))
    return Run(tree, command, proc.returncode, False, tail(proc.stdout))


def tail(text: str) -> str:
    return "\n".join(text.splitlines()[-TAIL_LINES:])


def classify(base: Run, head: Run, no_verdict_codes: set[int]) -> str:
    if head.exit_code != 0:
        return BROKEN
    if base.exit_code == 0:
        return DOES_NOT_PROVE
    if base.timed_out or base.exit_code in no_verdict_codes:
        return NO_VERDICT
    return PROVES


def add_worktree(repo: Path, path: Path, sha: str) -> None:
    git(repo, "worktree", "add", "--detach", "--quiet", str(path), sha)


def remove_worktrees(repo: Path, tmp: Path, paths: list[Path]) -> None:
    """Remove every worktree and the temp dir; never raises."""
    for path in paths:
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "remove", "--force", str(path)],
            capture_output=True,
            check=False,
        )
    shutil.rmtree(tmp, ignore_errors=True)
    subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True, check=False)


def prove(
    repo: Path,
    base_ref: str | None,
    head_ref: str,
    main_ref: str,
    command: str,
    globs: list[str],
    run_globs: list[str],
    explicit_tests: list[str],
    no_verdict_codes: set[int],
    timeout: int,
) -> Result:
    head = resolve(repo, head_ref)
    if not head:
        raise RevertError(f"head ref {head_ref!r} does not resolve to a commit")
    if base_ref is None:
        if not resolve(repo, main_ref):
            raise RevertError(f"main ref {main_ref!r} does not resolve; pass --base")
        base = git(repo, "merge-base", head, main_ref).strip()
        base_source = f"merge-base of {head_ref} and {main_ref}"
    else:
        base = resolve(repo, base_ref)
        if not base:
            raise RevertError(f"base ref {base_ref!r} does not resolve to a commit")
        base_source = base_ref
    if base == head:
        raise RevertError(f"base and head are the same commit ({base[:12]}): nothing to prove")

    copy_patterns = [glob_regex(g) for g in globs]
    run_patterns = [glob_regex(g) for g in run_globs]
    added_or_modified = changed(repo, base, head, "AM")
    copied = [p for p in added_or_modified if matches(p, copy_patterns)]
    if not copied:
        raise RevertError(
            f"no test files added or modified between {base[:12]} and {head[:12]} "
            f"(globs: {', '.join(globs)}): nothing to prove. A bug fix ships with its "
            "regression test."
        )
    tests = explicit_tests or [p for p in copied if matches(p, run_patterns)]
    if not tests:
        raise RevertError(
            f"changed test files {copied} include none matching the run globs "
            f"({', '.join(run_globs)}); pass --test or --run-glob"
        )

    warnings = []
    new_sources = [p for p in changed(repo, base, head, "A") if not matches(p, copy_patterns)]
    if new_sources:
        warnings.append(
            f"head adds {len(new_sources)} non-test file(s) ({', '.join(new_sources[:5])}"
            f"{', ...' if len(new_sources) > 5 else ''}): if the tests call them, a base "
            "failure may mean 'missing', not 'bug'; read the base output before trusting proves"
        )

    shell_cmd = command.replace("{tests}", shlex.join(tests))
    tmp = Path(tempfile.mkdtemp(prefix="revert-to-base-"))
    base_tree, head_tree = tmp / "base", tmp / "head"
    created: list[Path] = []
    try:
        for path, sha in ((base_tree, base), (head_tree, head)):
            add_worktree(repo, path, sha)
            created.append(path)
        git(base_tree, "checkout", head, "--", *copied)
        base_run = run_command(shell_cmd, base_tree, "base", timeout)
        head_run = run_command(shell_cmd, head_tree, "head", timeout)
    finally:
        remove_worktrees(repo, tmp, created)

    verdict = classify(base_run, head_run, no_verdict_codes)
    return Result(
        base=base,
        head=head,
        base_source=base_source,
        command_template=command,
        copied=copied,
        tests=tests,
        base_run=base_run,
        head_run=head_run,
        verdict=verdict,
        meaning=MEANING[verdict],
        warnings=warnings,
    )


def render_text(r: Result) -> str:
    lines = [
        f"revert-to-base: base {r.base[:12]} ({r.base_source}) -> head {r.head[:12]}",
        f"copied into base ({len(r.copied)}): {', '.join(r.copied)}",
        f"ran: {r.base_run.command}",
    ]
    for run in (r.base_run, r.head_run):
        note = " (timed out)" if run.timed_out else ""
        lines.append(f"  {run.tree} exit={run.exit_code}{note}")
    lines.append(f"verdict: {r.verdict.upper()}: {r.meaning}")
    lines.append(
        f"report line: revert-to-base: {r.verdict} "
        f"(base exit {r.base_run.exit_code}, head exit {r.head_run.exit_code})"
    )
    for w in r.warnings:
        lines.append(f"warning: {w}")
    if r.verdict != PROVES:
        for run in (r.base_run, r.head_run):
            if run.exit_code != 0 and run.output_tail:
                lines.append(f"--- {run.tree} output (last {TAIL_LINES} lines) ---")
                lines.append(run.output_tail)
    return "\n".join(lines)


def parse_codes(text: str) -> set[int]:
    try:
        return {int(c) for c in text.split(",") if c.strip()}
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a comma-separated list of ints: {text}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="repo or worktree (cwd)")
    parser.add_argument("--base", help="base ref (default: merge-base of --head and --main)")
    parser.add_argument("--head", default="HEAD", help="head ref (default: HEAD)")
    parser.add_argument("--main", default="main", help="integration branch (default: main)")
    parser.add_argument(
        "--cmd", default=DEFAULT_CMD, help=f"test command template (default: {DEFAULT_CMD!r})"
    )
    parser.add_argument(
        "--glob",
        action="append",
        dest="globs",
        help="test glob, repeatable; replaces the defaults: " + " ".join(DEFAULT_GLOBS),
    )
    parser.add_argument(
        "--run-glob",
        action="append",
        dest="run_globs",
        help="which copied files go into {tests}, repeatable; replaces the defaults: "
        + " ".join(DEFAULT_RUN_GLOBS),
    )
    parser.add_argument(
        "--test",
        action="append",
        dest="tests",
        default=[],
        help="run exactly this test path or node id instead (repeatable)",
    )
    parser.add_argument(
        "--no-verdict-codes",
        type=parse_codes,
        default=set(DEFAULT_NO_VERDICT_CODES),
        help="base exit codes that mean 'could not collect' (default: "
        + ",".join(map(str, DEFAULT_NO_VERDICT_CODES))
        + ")",
    )
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="seconds per run")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    try:
        top = git(repo, "rev-parse", "--show-toplevel").strip()
        result = prove(
            repo=Path(top),
            base_ref=args.base,
            head_ref=args.head,
            main_ref=args.main,
            command=args.cmd,
            globs=args.globs or list(DEFAULT_GLOBS),
            run_globs=args.run_globs or list(DEFAULT_RUN_GLOBS),
            explicit_tests=args.tests,
            no_verdict_codes=args.no_verdict_codes,
            timeout=args.timeout,
        )
    except RevertError as exc:
        if args.json:
            print(json.dumps({"verdict": None, "error": str(exc)}, indent=2))
        else:
            print(f"revert-to-base: ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(asdict(result), indent=2))
    else:
        print(render_text(result))
    return EXIT[result.verdict]


if __name__ == "__main__":
    sys.exit(main())
