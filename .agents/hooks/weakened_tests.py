#!/usr/bin/env python3
"""Weakened-test guard: flag a diff that loosens tests instead of fixing code.

An agent that cannot get a suite green has two ways out: fix the code, or bend
the test. This guard reads a git diff and reports the second. It is a library
(``scan``) and a CLI, and it runs three ways:

* **Stop hook** (no arguments, event JSON on stdin): the working tree,
  untracked files included, against the merge base with the default branch.
  It blocks the stop once with the findings, never when ``stop_hook_active``
  is true, and never twice in one session for the same findings.
* **Pre-commit**: ``weakened_tests.py --staged`` checks the index against HEAD.
* **CI**: ``weakened_tests.py --base <sha> --format github`` checks the
  checkout against its merge base with ``<sha>``.

What it flags (``RULES``; ``error`` exits 1, ``review`` is reported and exits 0
unless ``--strict``):

* a deleted test file, or one renamed out of collection; a removed test
  function or ``it``/``test`` case (a test moved to another file is not
  removed: the name is matched across the whole diff);
* an added skip, xfail or focus marker (pytest, unittest, jest/vitest/mocha
  ``.skip``/``.only``/``xit``/``fit``, Go ``t.Skip``);
* an exact assertion replaced by a truthiness check (``assertEqual`` ->
  ``assertTrue``, ``assert a == b`` -> ``assert a``, ``toEqual`` ->
  ``toBeTruthy``), assertions removed without a replacement, and a dropped
  ``pytest.raises`` / ``assertRaises`` / ``toThrow``;
* a lowered threshold (``fail_under``, ``--cov-fail-under``, jest
  ``coverageThreshold``, hypothesis ``max_examples``, ...) or one removed;
* a raised tolerance (``rel``/``abs``/``atol``/``rtol``/``delta``/... up,
  ``places``/``decimal``/``toBeCloseTo`` digits down, or one added to an
  ``approx``-style call);
* added retries or reruns (``flaky``, ``--reruns``, ``jest.retryTimes``,
  ``retries:`` in a runner config, ``pytest-rerunfailures``);
* tests newly excluded by config (``addopts`` ``--deselect``/``--ignore``/
  ``-k not``/``-m not``, ``norecursedirs``, ``collect_ignore``, jest
  ``testPathIgnorePatterns``, playwright ``testIgnore``, coverage ``omit``,
  a removed ``testpaths`` entry);
* in CI files, a soft-failed step (``continue-on-error: true``, ``|| true``)
  or a removed check command;
* **review**: any change to lint, test or CI config (pytest, coverage, ruff,
  mypy, tox, pre-commit, jest/vitest/playwright, eslint, tsconfig, GitHub
  workflows, the agent hooks). ``pyproject.toml``, ``setup.cfg`` and
  ``package.json`` count only when the changed lines sit in a tool section.

Allow-list: ``weakened-ok: <reason>`` in a comment on an added line suppresses
the findings on that line. A removal has no line left, so a ``weakened-ok``
comment added in the same hunk covers it. A deleted test file cannot carry a
comment: a person reviews it.

Lines, not syntax: the checks are regexes over ``git diff -U0`` lines. A
marker inside a string literal counts, and a multi-line assertion is judged
by its first line. Python 3.12, standard library only.
"""

from __future__ import annotations

import configparser
import fnmatch
import hashlib
import os
import re
import shlex
import subprocess
import sys
import tomllib
from collections import Counter
from dataclasses import asdict, dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hooklib

GIT_TIMEOUT = 30
MAX_UNTRACKED_BYTES = 1024 * 1024
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
ERROR = "error"
REVIEW = "review"
WORKTREE = "WORKTREE"
INDEX = "INDEX"
MARKER_DIR = "cps-weakened-tests"

#: rule -> (level, what to do about it)
RULES: dict[str, tuple[str, str]] = {
    "deleted-test-file": (
        ERROR,
        "restore it, or say which behaviour is gone and where it is covered",
    ),
    "removed-test": (ERROR, "each removed test needs a reason: the behaviour was removed or moved"),
    "added-skip": (ERROR, "fix the test, or record the reason; a new skip hides a failure"),
    "added-xfail": (ERROR, "fix the code; an xfail turns a failure green"),
    "added-focus": (ERROR, "remove the focus marker; it disables the rest of the suite"),
    "weakened-assertion": (
        ERROR,
        "an exact check became a truthiness check; restore the exact one",
    ),
    "removed-assertion": (ERROR, "replace each removed assertion with an equal or stronger one"),
    "dropped-raises": (ERROR, "the test no longer checks that the error is raised"),
    "lowered-threshold": (ERROR, "add tests instead of lowering the bar, or get explicit approval"),
    "raised-tolerance": (ERROR, "a looser tolerance hides the bug it was there to catch"),
    "added-retries": (ERROR, "retries hide failures; find the nondeterminism instead"),
    "excluded-tests": (ERROR, "tests were taken out of the run; say why and for how long"),
    "soft-failed-check": (ERROR, "a CI step can now fail without failing the build"),
    "removed-ci-check": (ERROR, "a check was removed from CI"),
    "config-changed": (REVIEW, "lint, test or CI config changed: a person reviews it"),
}

#: Only in a comment (``#``, ``//``, ``/*``, ``<!--``), so prose that mentions the
#: marker (a docstring, this module) does not allow-list its own hunk.
ALLOW = re.compile(r"(?:#|//|/\*|<!--)\s*weakened-ok:\s*\S")

# ------------------------------------------------------------- file classes

_PY_TEST = re.compile(r"(?:^|/)(?:test_[^/]*\.py|[^/]*_test\.py|conftest\.py)$")
_JS_TEST = re.compile(
    r"(?:^|/)[^/]*\.(?:test|spec|e2e|cy)\.[cm]?[jt]sx?$|(?:^|/)__tests__/(?:[^/]+/)*[^/]+\.[cm]?[jt]sx?$"
)
_GO_TEST = re.compile(r"(?:^|/)[^/]*_test\.go$")
_JS_RUNNER_CONFIG = re.compile(
    r"(?:^|/)(?:jest|vitest|vite|playwright|cypress|karma|ava|mocha|stryker)\.config\.[cm]?[jt]s$"
    r"|(?:^|/)jest\.config\.json$|(?:^|/)\.mocharc(?:\.\w+)?$"
)
_CI_FILE = re.compile(
    r"(?:^|/)\.github/workflows/[^/]+\.ya?ml$|(?:^|/)\.gitlab-ci\.ya?ml$"
    r"|(?:^|/)\.circleci/config\.ya?ml$|(?:^|/)azure-pipelines\.ya?ml$"
    r"|(?:^|/)\.pre-commit-config\.ya?ml$"
)
_WHOLE_FILE_CONFIG = re.compile(
    r"(?:^|/)(?:pytest\.ini|tox\.ini|\.coveragerc|ruff\.toml|\.ruff\.toml|\.flake8|mypy\.ini"
    r"|\.pylintrc|pylintrc|noxfile\.py|codecov\.ya?ml|\.codecov\.ya?ml|\.nycrc(?:\.\w+)?"
    r"|\.c8rc(?:\.\w+)?|eslint\.config\.[cm]?[jt]s|\.eslintrc(?:\.\w+)?|\.prettierrc(?:\.\w+)?"
    r"|prettier\.config\.[cm]?[jt]s|biome\.jsonc?|tsconfig(?:\.[\w-]+)?\.json|lefthook\.ya?ml"
    r"|\.lintstagedrc(?:\.\w+)?)$"
)
#: The guards themselves: a session that could edit them could switch a check off.
#: Review only; their text is code and docs, not settings.
_GUARD_FILE = re.compile(r"(?:^|/)(?:\.agents/hooks|\.githooks|\.husky)/[^/]+$")
#: Tool sections of shared files that decide what "green" means.
_PYPROJECT_SECTION = re.compile(
    r"^tool\.(?:pytest|coverage|ruff|mypy|pyright|basedpyright|pylint|black|isort|flake8|tox"
    r"|hypothesis|codespell|bandit)\b"
)
_SETUP_CFG_SECTION = re.compile(
    r"^(?:tool:pytest|pytest|coverage:.*|flake8|mypy.*|isort|pycodestyle|pydocstyle|pylint.*)$"
)
_PACKAGE_JSON_KEYS = {
    "jest",
    "vitest",
    "eslintConfig",
    "prettier",
    "nyc",
    "c8",
    "test",
    "lint",
    "lint-staged",
    "husky",
    "mocha",
    "ava",
}


def is_test_file(path: str | None) -> bool:
    return bool(path) and bool(
        _PY_TEST.search(path) or _JS_TEST.search(path) or _GO_TEST.search(path)  # type: ignore[arg-type]
    )


def is_ci_file(path: str | None) -> bool:
    return bool(path) and bool(_CI_FILE.search(path))  # type: ignore[arg-type]


def config_kind(path: str | None) -> str | None:
    """``"pyproject"``, ``"setup.cfg"``, ``"package.json"``, ``"runner"``, ``"ci"``,
    ``"config"`` (a whole-file config), ``"guard"`` (hook scripts), or None."""
    if not path:
        return None
    name = path.rsplit("/", 1)[-1]
    if name == "pyproject.toml":
        return "pyproject"
    if name == "setup.cfg":
        return "setup.cfg"
    if name == "package.json":
        return "package.json"
    if _JS_RUNNER_CONFIG.search(path):
        return "runner"
    if _CI_FILE.search(path):
        return "ci"
    if _WHOLE_FILE_CONFIG.search(path):
        return "config"
    if _GUARD_FILE.search(path):
        return "guard"
    return None


#: Somebody else's files, or test data: never checked.
_NOT_OURS = re.compile(r"(?:^|/)(?:node_modules|vendor|\.git|tests?/fixtures|__fixtures__)/")


def is_relevant(path: str | None) -> bool:
    if not path or _NOT_OURS.search(path):
        return False
    return is_test_file(path) or config_kind(path) is not None


# ----------------------------------------------------------------- patterns

_SKIP = re.compile(
    r"\bpytest\.mark\.skip(?:if)?\b|\bpytest\.skip\(|\bunittest\.skip(?:If|Unless)?\b"
    r"|\.skipTest\(|\bSkipTest\b|^\s*@skip(?:If|Unless)?\b"
    r"|(?<![\w$.])(?:it|test|describe|context|suite|bench)(?:\.\w+)*\.(?:skip|todo|fixme)\b"
    r"|(?<![\w$.])(?:xit|xtest|xdescribe|xcontext)\s*\("
    r"|\bt\.Skip(?:Now|f)?\("
)
_XFAIL = re.compile(r"\bpytest\.mark\.xfail\b|\bpytest\.xfail\(|\bexpectedFailure\b")
_FOCUS = re.compile(
    r"(?<![\w$.])(?:it|test|describe|context|suite|bench)(?:\.\w+)*\.only\b"
    r"|(?<![\w$.])(?:fit|fdescribe|fcontext)\s*\(|\bpytest\.mark\.only\b"
)
MARKERS = (("added-skip", _SKIP), ("added-xfail", _XFAIL), ("added-focus", _FOCUS))

_PY_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)\s*\(")
_JS_TEST_DEF = re.compile(r"(?<![\w$.])(?:it|test)(?:\.\w+)*\s*\(\s*(['\"`])(.+?)\1")
_GO_TEST_DEF = re.compile(r"^func\s+(Test\w+)\s*\(")

_STRONG = re.compile(
    r"\bassert(?:Equals?|NotEqual|Is|IsNot|IsNone|In|NotIn|IsInstance|NotIsInstance|Raises"
    r"|RaisesRegex|Warns|WarnsRegex|AlmostEqual|NotAlmostEqual|Greater|GreaterEqual|Less"
    r"|LessEqual|Regex|NotRegex|CountEqual|DictEqual|ListEqual|SetEqual|TupleEqual"
    r"|SequenceEqual|MultiLineEqual)\("
    r"|\bpytest\.(?:raises|warns)\("
    r"|\.(?:not\.)?(?:toBe|toEqual|toStrictEqual|toMatchObject|toHaveLength|toContain"
    r"|toContainEqual|toHaveBeenCalledWith|toHaveBeenCalledTimes|toHaveBeenLastCalledWith"
    r"|toHaveBeenNthCalledWith|toHaveProperty|toMatch|toMatchSnapshot|toMatchInlineSnapshot"
    r"|toBeCloseTo|toBeGreaterThan|toBeGreaterThanOrEqual|toBeLessThan|toBeLessThanOrEqual"
    r"|toBeInstanceOf|toHaveText|toHaveValue|toHaveURL|toHaveCount|toBeNull|toBeUndefined)\("
    r"|\.toThrow(?:Error)?\(\s*[^)\s]"
    r"|\bassert\.(?:equal|strictEqual|deepEqual|deepStrictEqual|notEqual|notStrictEqual"
    r"|throws|rejects|match)\("
)
_PY_ASSERT = re.compile(r"^\s*assert\b(?!\w)")
_PY_COMPARISON = re.compile(r"==|!=|<=|>=|<|>|\bin\b|\bis\b")
_WEAK = re.compile(
    r"\bassert(?:True|False|IsNotNone)\("
    r"|\.(?:toBeDefined|toBeTruthy|toBeFalsy|toHaveBeenCalled|toBeCalled|toThrow(?:Error)?)\(\s*\)"
    r"|\.not\.(?:toBeNull|toBeUndefined)\(\s*\)|\bassert\.ok\(|(?<![\w.$])assert\("
)
_RAISES = re.compile(
    r"\bpytest\.raises\(|\bassertRaises(?:Regex)?\(|\.toThrow(?:Error)?\(|\.rejects\."
    r"|\bassert\.(?:throws|rejects)\("
)

_NUMBER = r"([-+]?(?:\d[\d_]*\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
#: Higher is looser.
_TOLERANCE = re.compile(
    r"\b(rel|abs|atol|rtol|delta|tolerance|tol|epsilon|eps|maxDiffPixels|maxDiffPixelRatio)"
    r"\b['\"]?\s*[=:]\s*" + _NUMBER
)
#: Lower is looser (fewer decimal places checked).
_PRECISION = re.compile(r"\b(places|decimal)\s*=\s*(\d+)|\b(toBeCloseTo)\([^,()]+,\s*(\d+)")
_APPROX_CALL = re.compile(
    r"\bapprox\(|\bisclose\(|\ballclose\(|\bassert_allclose\(|\bassert_almost_equal\("
    r"|\bassertAlmostEqual\(|\btoBeCloseTo\("
)
#: Lower is weaker.
_THRESHOLD = re.compile(
    r"(?:--)?\b(fail[_-]under|cov[_-]fail[_-]under|min(?:imum)?[_-]coverage|max_examples|numRuns)"
    r"\b['\"]?\s*[=: ]\s*['\"]?" + _NUMBER
)
#: Removing these falls back to a default that is not weaker (hypothesis: 100 examples).
_MORE_IS_DEFAULT = {"max_examples", "numRuns"}
_JS_COVERAGE = re.compile(r"\b(branches|functions|lines|statements)\b['\"]?\s*:\s*" + _NUMBER)

#: (name, regex, applies to config kinds besides test files). A numeric group 1
#: (or 2) is a count: a lower count is not an added retry.
_RETRIES: tuple[tuple[str, re.Pattern[str], frozenset[str]], ...] = (
    ("flaky", re.compile(r"\bpytest\.mark\.flaky\b|^\s*@flaky\b|\bflaky\("), frozenset()),
    (
        "reruns",
        re.compile(r"--reruns(?:[= ]\s*(\d+))?|\breruns\s*=\s*(\d+)"),
        frozenset({"pyproject", "setup.cfg", "config", "ci", "package.json"}),
    ),
    (
        "rerunfailures",
        re.compile(r"pytest-rerunfailures"),
        frozenset({"pyproject", "setup.cfg", "config"}),
    ),
    ("retryTimes", re.compile(r"\bjest\.retryTimes\(\s*(\d+)"), frozenset({"runner"})),
    ("this.retries", re.compile(r"\bthis\.retries\(\s*(\d+)"), frozenset()),
    ("retries", re.compile(r"\bretries['\"]?\s*:\s*(\d+)"), frozenset({"runner", "package.json"})),
    ("retry", re.compile(r"\bretry['\"]?\s*:\s*(\d+)"), frozenset({"runner"})),
    ("@retry", re.compile(r"^\s*@retry\b"), frozenset()),
)

#: Keys whose every added value takes tests out of the run.
_EXCLUDE_KEYS = {
    "norecursedirs",
    "testPathIgnorePatterns",
    "modulePathIgnorePatterns",
    "collect_ignore",
    "collect_ignore_glob",
    "testIgnore",
}
#: An exclusion flag with its argument, so an edited line that keeps it is not new.
_EXCLUDE_ARG = re.compile(
    r"(?:--deselect|--ignore(?:-glob)?)(?:=|\s+)['\"]?[^\s'\"]+"
    r"|(?:^|(?<=[\s'\"\[,]))-[km]\s*['\"]?not\s+[^\s'\"]+|-p\s*no:[^\s'\"]+"
)
_QUOTED = re.compile(r"['\"]([^'\"]+)['\"]")
_KEY_LINE = re.compile(r"^(\s*)['\"]?([\w.-]+)['\"]?\s*[=:]")
_SECTION = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(?:#.*)?$")
_SOFT_FAIL = re.compile(r"\bcontinue-on-error:\s*true\b|\|\|\s*(?:true\b|:(?=\s|;|$)|exit\s+0\b)")
_CI_CHECK = re.compile(
    r"\b(?:pytest|ruff|mypy|pyright|tox|nox|jest|vitest|playwright|eslint|tsc|mocha|go\s+test"
    r"|cargo\s+test|npm\s+(?:run\s+)?test|pnpm\s+(?:run\s+)?test|yarn\s+(?:run\s+)?test"
    r"|weakened_tests\.py)\b"
)


# --------------------------------------------------------------------- model


@dataclass
class Hunk:
    new_start: int
    removed: list[tuple[int, str]] = field(default_factory=list)  # (base line, text)
    added: list[tuple[int, str]] = field(default_factory=list)  # (new line, text)

    @property
    def where(self) -> int:
        return max(self.new_start, 1)

    @property
    def allowed(self) -> bool:
        return any(ALLOW.search(text) for _, text in self.added)


@dataclass
class FileDiff:
    status: str  # A, C, D, M, R, T
    old_path: str | None
    new_path: str | None
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def path(self) -> str:
        return self.new_path or self.old_path or "?"


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int
    detail: str

    @property
    def level(self) -> str:
        return RULES[self.rule][0]

    def format(self) -> str:
        return f"{self.path}:{self.line}: {self.level}[{self.rule}]: {self.detail}"

    def to_dict(self) -> dict[str, object]:
        return {**asdict(self), "level": self.level, "advice": RULES[self.rule][1]}


@dataclass
class Snapshot:
    """The two sides of the comparison: ``base`` (a commit) and ``head``
    (``WORKTREE``, ``INDEX`` or a commit)."""

    repo: str
    base: str
    head: str
    _cache: dict[tuple[str, str], list[str] | None] = field(default_factory=dict)

    def old_lines(self, path: str | None) -> list[str] | None:
        return self._lines(self.base, path)

    def new_lines(self, path: str | None) -> list[str] | None:
        return self._lines(self.head, path)

    def _lines(self, side: str, path: str | None) -> list[str] | None:
        if not path:
            return None
        key = (side, path)
        if key not in self._cache:
            self._cache[key] = self._read(side, path)
        return self._cache[key]

    def _read(self, side: str, path: str) -> list[str] | None:
        if side == WORKTREE:
            try:
                with open(os.path.join(self.repo, path), "rb") as fh:
                    data = fh.read(MAX_UNTRACKED_BYTES + 1)
            except OSError:
                return None
        else:
            spec = f":{path}" if side == INDEX else f"{side}:{path}"
            proc = _git(self.repo, "show", spec, check=False, text=False)
            if proc.returncode != 0:
                return None
            data = proc.stdout
        if b"\0" in data[:8192]:
            return None
        return data.decode("utf-8", "replace").splitlines()


# ------------------------------------------------ pytest's own exclusions


def _ini_norecursedirs(text: str, section: str) -> list[str] | None:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except configparser.Error:
        return None
    if not parser.has_section(section):
        return None
    return shlex.split(parser.get(section, "norecursedirs", fallback=""))


def pytest_norecursedirs(snapshot: Snapshot) -> list[str]:
    """The ``norecursedirs`` patterns of the base commit's root pytest config.

    pytest takes the first root config file that holds a pytest section
    (``pytest.ini``, ``.pytest.ini``, ``pyproject.toml``, ``tox.ini``,
    ``setup.cfg``). Only an explicit setting counts: pytest's built-in default
    list is not applied, so the exemption never widens past what the repo wrote.
    """
    if snapshot.base == EMPTY_TREE:
        return []
    for name in ("pytest.ini", ".pytest.ini"):
        lines = snapshot.old_lines(name)
        if lines is not None:
            return _ini_norecursedirs("\n".join(lines), "pytest") or []
    lines = snapshot.old_lines("pyproject.toml")
    if lines is not None:
        try:
            tool = tomllib.loads("\n".join(lines)).get("tool", {})
        except tomllib.TOMLDecodeError:
            tool = {}
        pytest_cfg = tool.get("pytest") if isinstance(tool, dict) else None
        if isinstance(pytest_cfg, dict):
            ini = pytest_cfg.get("ini_options")
            table = ini if isinstance(ini, dict) else pytest_cfg
            value = table.get("norecursedirs", [])
            if isinstance(value, str):
                value = shlex.split(value)
            return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
    for name, section in (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest")):
        lines = snapshot.old_lines(name)
        if lines is not None:
            found = _ini_norecursedirs("\n".join(lines), section)
            if found is not None:
                return found
    return []


def not_collected(path: str, patterns: list[str]) -> bool:
    """True if pytest never recursed into a folder holding ``path``.

    pytest's ``fnmatch_ex``: a pattern without ``/`` matches a folder's
    basename; one with ``/`` matches the folder's full path, anchored at a
    path separator (``tests/fixtures`` matches ``a/tests/fixtures``).
    """
    parts = path.split("/")[:-1]
    for depth in range(1, len(parts) + 1):
        folder = "/" + "/".join(parts[:depth])
        for pattern in patterns:
            if "/" not in pattern:
                if fnmatch.fnmatchcase(parts[depth - 1], pattern):
                    return True
            elif fnmatch.fnmatchcase(folder, "*/" + pattern.strip("/")):
                return True
    return False


# ----------------------------------------------------------------------- git


class GitError(RuntimeError):
    pass


def _git(
    repo: str, *args: str, check: bool = True, text: bool = True
) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", repo, "-c", "core.quotePath=false", *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=text, timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"git {' '.join(args)}: {exc}") from exc
    if check and proc.returncode != 0:
        err = proc.stderr if text else proc.stderr.decode("utf-8", "replace")
        raise GitError(f"git {' '.join(args)}: {err.strip()}")
    return proc


def repo_root(cwd: str) -> str:
    return _git(cwd, "rev-parse", "--show-toplevel").stdout.strip()


def _commit(repo: str, ref: str) -> str | None:
    proc = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def default_branch(repo: str) -> str | None:
    """``origin/HEAD``'s branch, else the first of origin/main, origin/master, main, master."""
    proc = _git(repo, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False)
    candidates = []
    if proc.returncode == 0 and proc.stdout.strip():
        candidates.append(proc.stdout.strip().removeprefix("refs/remotes/"))
    candidates += ["origin/main", "origin/master", "main", "master"]
    for ref in candidates:
        if _commit(repo, ref):
            return ref
    return None


def resolve_base(repo: str, base: str | None, head: str) -> str:
    """The merge base of ``base`` (default: the default branch) with HEAD (or ``head``)."""
    head_commit = _commit(repo, head) if head not in (WORKTREE, INDEX) else _commit(repo, "HEAD")
    if head_commit is None:
        return EMPTY_TREE  # an unborn branch: everything is new
    if base is None:
        base = default_branch(repo) or "HEAD"
    base_commit = _commit(repo, base)
    if base_commit is None:
        raise GitError(f"unknown base revision {base!r}")
    proc = _git(repo, "merge-base", base_commit, head_commit, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise GitError(f"no merge base between {base} and {head}; fetch more history")
    return proc.stdout.strip()


def _side_args(snapshot: Snapshot) -> list[str]:
    if snapshot.head == INDEX:
        return ["--cached", snapshot.base]
    if snapshot.head == WORKTREE:
        return [snapshot.base]
    return [snapshot.base, snapshot.head]


def _changed(snapshot: Snapshot) -> list[tuple[str, str | None, str | None]]:
    out = _git(
        snapshot.repo, "diff", "--name-status", "-z", "-M", "--no-ext-diff", *_side_args(snapshot)
    ).stdout
    parts = out.split("\0")
    changes: list[tuple[str, str | None, str | None]] = []
    i = 0
    while i < len(parts) and parts[i]:
        status = parts[i][0]
        if status in "RC":
            changes.append((status, parts[i + 1], parts[i + 2]))
            i += 3
        else:
            path = parts[i + 1]
            old = None if status == "A" else path
            new = None if status == "D" else path
            changes.append((status, old, new))
            i += 2
    return changes


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _unquote(path: str) -> str:
    """Undo git's C-style quoting of a path in a diff header."""
    if not (path.startswith('"') and path.endswith('"')):
        return path
    body = path[1:-1]
    out = bytearray()
    i = 0
    simple = {"n": 10, "t": 9, '"': 34, "\\": 92, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
                continue
            if nxt.isdigit():
                out.append(int(body[i + 1 : i + 4], 8))
                i += 4
                continue
        out += c.encode("utf-8")
        i += 1
    return out.decode("utf-8", "replace")


def parse_patch(patch: str, changes: list[tuple[str, str | None, str | None]]) -> list[FileDiff]:
    """Parse ``git diff -U0`` output into files and hunks, keyed by the name-status list."""
    by_new = {new: (status, old, new) for status, old, new in changes if new}
    by_old = {old: (status, old, new) for status, old, new in changes if old and not new}
    files: list[FileDiff] = []
    current: FileDiff | None = None
    hunk: Hunk | None = None
    old_no = new_no = 0
    minus: str | None = None
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            current, hunk, minus = None, None, None
            continue
        if hunk is None and line.startswith("--- "):
            minus = line[4:]
            continue
        if hunk is None and line.startswith("+++ "):
            plus = line[4:]
            if plus != "/dev/null":
                key = _unquote(plus).removeprefix("b/")
                status, old, new = by_new.get(key, ("M", key, key))
            else:
                key = _unquote(minus or "").removeprefix("a/")
                status, old, new = by_old.get(key, ("D", key, None))
            current = FileDiff(status, old, new)
            files.append(current)
            continue
        match = _HUNK.match(line)
        if match and current is not None:
            old_no = int(match.group(1))
            new_no = int(match.group(3))
            hunk = Hunk(new_start=new_no)
            current.hunks.append(hunk)
            continue
        if hunk is None:
            continue
        if line.startswith("-"):
            hunk.removed.append((old_no, line[1:]))
            old_no += 1
        elif line.startswith("+"):
            hunk.added.append((new_no, line[1:]))
            new_no += 1
    seen = {(f.old_path, f.new_path) for f in files}
    for status, old, new in changes:  # pure renames and empty files have no hunks
        if (old, new) not in seen:
            files.append(FileDiff(status, old, new))
    return files


def collect(snapshot: Snapshot) -> list[FileDiff]:
    """Every relevant changed file, untracked ones included for the working tree."""
    changes = [c for c in _changed(snapshot) if is_relevant(c[1]) or is_relevant(c[2])]
    files: list[FileDiff] = []
    if changes:
        paths = sorted({p for _, old, new in changes for p in (old, new) if p})
        patch = _git(
            snapshot.repo,
            "diff",
            "-U0",
            "-M",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            *_side_args(snapshot),
            "--",
            *paths,
        ).stdout
        files = parse_patch(patch, changes)
    if snapshot.head == WORKTREE:
        out = _git(snapshot.repo, "ls-files", "--others", "--exclude-standard", "-z").stdout
        for path in sorted(p for p in out.split("\0") if p and is_relevant(p)):
            lines = snapshot.new_lines(path)
            if lines is None:
                continue
            files.append(FileDiff("A", None, path, [Hunk(1, [], list(enumerate(lines, 1)))]))
    return files


# ------------------------------------------------------------------ analysis


def _plain(text: str) -> str:
    return " ".join(text.replace('"', " ").replace("'", " ").split())


def _short(text: str, limit: int = 100) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _strip_line(text: str) -> str:
    return " ".join(text.split())


class _Fresh:
    """Lines that really changed: a removed line re-added verbatim anywhere in
    the diff's test files (a move) is neither removed nor added."""

    def __init__(self, files: list[FileDiff]) -> None:
        removed: Counter[str] = Counter()
        added: Counter[str] = Counter()
        for f in files:
            for h in f.hunks:
                removed.update(_strip_line(t) for _, t in h.removed)
                added.update(_strip_line(t) for _, t in h.added)
        self.moved = removed & added

    def split(self, f: FileDiff) -> list[tuple[Hunk, list[tuple[int, str]], list[tuple[int, str]]]]:
        out = []
        budget_r = Counter(self.moved)
        budget_a = Counter(self.moved)
        for h in f.hunks:
            rem, add = [], []
            for no, text in h.removed:
                key = _strip_line(text)
                if budget_r[key] > 0:
                    budget_r[key] -= 1
                else:
                    rem.append((no, text))
            for no, text in h.added:
                key = _strip_line(text)
                if budget_a[key] > 0:
                    budget_a[key] -= 1
                else:
                    add.append((no, text))
            out.append((h, rem, add))
        return out


def _test_names(text: str) -> list[str]:
    names = []
    for regex, group in ((_PY_TEST_DEF, 1), (_JS_TEST_DEF, 2), (_GO_TEST_DEF, 1)):
        for m in regex.finditer(text):
            names.append(m.group(group))
    return names


_TRUTH_OF_COMPARISON = re.compile(r"\bassert(?:True|False)\(.*(?:==|!=|\bin\b|\bis\b)")


def _is_strong(text: str) -> bool:
    if _STRONG.search(text) or _TRUTH_OF_COMPARISON.search(text):
        return True
    return bool(_PY_ASSERT.match(text) and _PY_COMPARISON.search(_assert_condition(text)))


def _is_weak(text: str) -> bool:
    if _WEAK.search(text):
        return True
    return bool(_PY_ASSERT.match(text) and not _PY_COMPARISON.search(_assert_condition(text)))


def _assert_condition(text: str) -> str:
    """The condition of ``assert cond, "msg"``: the part before a top-level comma."""
    body = _PY_ASSERT.sub("", text, count=1)
    depth = 0
    quote = ""
    for i, c in enumerate(body):
        if quote:
            if c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif (c == "," and depth == 0) or c == "#":
            return body[:i]
    return body


def _depth(text: str) -> int:
    """Open-bracket balance of a line, outside strings and comments."""
    depth = 0
    quote = ""
    for c in text:
        if quote:
            if c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == "#":
            break
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
    return depth


def _logical(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Join a Python ``assert (`` with its consecutive continuation lines, so a
    multi-line assertion is judged whole."""
    out: list[tuple[int, str]] = []
    i = 0
    while i < len(lines):
        no, text = lines[i]
        depth = _depth(text) if _PY_ASSERT.match(text) else 0
        j = i + 1
        while depth > 0 and j < len(lines) and lines[j][0] == lines[j - 1][0] + 1:
            text = f"{text} {lines[j][1].strip()}"
            depth += _depth(lines[j][1])
            j += 1
        out.append((no, text))
        i = j
    return out


def _is_assertion(text: str) -> bool:
    return _is_strong(text) or _is_weak(text) or bool(_RAISES.search(text))


def _numbers(
    regex: re.Pattern[str], lines: list[tuple[int, str]]
) -> dict[str, list[tuple[float, int, str]]]:
    found: dict[str, list[tuple[float, int, str]]] = {}
    for no, text in lines:
        for m in regex.finditer(text):
            groups = [g for g in m.groups() if g is not None]
            if len(groups) < 2:
                continue
            try:
                value = float(groups[1].replace("_", ""))
            except ValueError:
                continue
            found.setdefault(groups[0].replace("-", "_"), []).append((value, no, text))
    return found


def _key_at(lines: list[str] | None, index: int) -> str | None:
    """The config key a (0-based) line belongs to: its own ``key =``/``key:``, or
    the nearest enclosing one for a continuation line of a multi-line value."""
    if not lines or not 0 <= index < len(lines):
        return None
    own = _KEY_LINE.match(lines[index])
    if own:
        return own.group(2)
    indent = len(lines[index]) - len(lines[index].lstrip())
    for j in range(index - 1, max(index - 200, -1), -1):
        line = lines[j]
        if _SECTION.match(line):
            return None
        m = _KEY_LINE.match(line)
        if not m:
            continue
        key_indent = len(m.group(1))
        opener = line.rstrip().endswith(("[", "{", "(", "=", ":")) and "]" not in line[m.end() :]
        if key_indent < indent or opener:
            return m.group(2)
        if key_indent <= indent:
            return None
    return None


def _keys_at(lines: list[str] | None, index: int) -> list[str]:
    """Every enclosing key of a line, innermost first (for JSON/YAML nesting)."""
    keys = []
    if not lines or not 0 <= index < len(lines):
        return keys
    own = _KEY_LINE.match(lines[index])
    indent = len(lines[index]) - len(lines[index].lstrip())
    if own:
        keys.append(own.group(2))
    for j in range(index - 1, -1, -1):
        line = lines[j]
        if not line.strip():
            continue
        cur = len(line) - len(line.lstrip())
        if cur < indent:
            m = _KEY_LINE.match(line)
            if m:
                keys.append(m.group(2))
            indent = cur
            if indent == 0:
                break
    return keys


def _section_at(lines: list[str] | None, index: int) -> str | None:
    if not lines:
        return None
    for j in range(min(index, len(lines) - 1), -1, -1):
        m = _SECTION.match(lines[j])
        if m:
            return m.group(1).strip().strip("\"'")
    return None


class _Analyzer:
    def __init__(self, files: list[FileDiff], snapshot: Snapshot | None) -> None:
        self.files = files
        self.snapshot = snapshot
        self.findings: list[Finding] = []
        #: folders the base commit's pytest never recursed into: a test file
        #: deleted there was never in the run, so it is not a removed test
        self.uncollected = pytest_norecursedirs(snapshot) if snapshot is not None else []
        test_files = [f for f in files if is_test_file(f.new_path) or is_test_file(f.old_path)]
        self.fresh = _Fresh(test_files)
        self.removed_names: set[str] = set()
        for f in test_files:
            for h in f.hunks:
                for _, text in h.removed:
                    self.removed_names.update(_test_names(text))
        self.added_names: Counter[str] = Counter()
        for f in test_files:
            for h in f.hunks:  # a moved test keeps its name even when its line is "moved"
                for _, text in h.added:
                    self.added_names.update(_test_names(text))

    def add(self, rule: str, path: str, line: int, detail: str) -> None:
        self.findings.append(Finding(rule, path, line, detail))

    def run(self) -> list[Finding]:
        for f in self.files:
            if is_test_file(f.old_path) and (f.status == "D" or not is_test_file(f.new_path)):
                names = [n for h in f.hunks for _, t in h.removed for n in _test_names(t)]
                if f.status == "D" and names and all(self.added_names[n] for n in names):
                    continue  # every test moved (a `mv` git has not seen as a rename)
                if f.old_path and not_collected(f.old_path, self.uncollected):
                    continue  # pytest never collected it at the base commit
                what = "deleted" if f.status == "D" else f"renamed to {f.new_path} (not collected)"
                self.add("deleted-test-file", f.old_path or "?", 1, f"test file {what}")
                continue
            kind = config_kind(f.new_path or f.old_path)
            if is_test_file(f.new_path):
                self._test_file(f)
            if kind is not None and kind != "guard" and f.status != "D":
                self._config_file(f, kind)
            elif kind is not None:
                self._config_review(f, kind)
        seen: set[Finding] = set()
        unique = []
        for finding in self.findings:
            if finding not in seen:
                seen.add(finding)
                unique.append(finding)
        return unique

    # ---------------------------------------------------------- test files

    def _test_file(self, f: FileDiff) -> None:
        path = f.path
        split = self.fresh.split(f)
        skip_hunks: set[int] = set()

        # removed tests: a name re-added anywhere moved; a new name in the same
        # hunk is a rename in place
        for idx, (h, rem, add) in enumerate(split):
            if h.allowed:
                continue
            renames = [n for _, t in add for n in _test_names(t) if n not in self.removed_names]
            for _, text in rem:
                for name in _test_names(text):
                    if self.added_names[name] > 0:
                        self.added_names[name] -= 1
                        continue
                    if renames:
                        renames.pop(0)
                        continue
                    self.add("removed-test", path, h.where, f"test removed: {name}")
                    skip_hunks.add(idx)

        # markers: more added than removed, per kind. A brand-new test file
        # hides nothing that ran before, unless tests moved into it.
        new_file = f.status in "AC" and not any(
            n in self.removed_names for h in f.hunks for _, t in h.added for n in _test_names(t)
        )
        for rule, regex in MARKERS:
            if new_file and rule != "added-focus":
                continue
            added = [(no, t) for _, _, add in split for no, t in add if regex.search(t)]
            removed = sum(1 for _, rem, _ in split for _, t in rem if regex.search(t))
            for no, text in added[removed:]:
                if not ALLOW.search(text):
                    self.add(rule, path, no, _short(text))

        # weakened assertions, per hunk
        split = [(h, _logical(rem), _logical(add)) for h, rem, add in split]
        weakened_hunks: set[int] = set()
        for idx, (h, rem, add) in enumerate(split):
            strong_removed = sum(1 for _, t in rem if _is_strong(t))
            strong_added = sum(1 for _, t in add if _is_strong(t))
            weak = [(no, t) for no, t in add if _is_weak(t) and not _is_strong(t)]
            if strong_removed > strong_added and weak:
                weakened_hunks.add(idx)
                for no, text in weak[: strong_removed - strong_added]:
                    if not ALLOW.search(text):
                        self.add(
                            "weakened-assertion",
                            path,
                            no,
                            f"exact check replaced by `{_short(text, 80)}`",
                        )

        # dropped raises, per file
        raises_removed = [
            (idx, t) for idx, (_, rem, _) in enumerate(split) for _, t in rem if _RAISES.search(t)
        ]
        raises_added = sum(1 for _, _, add in split for _, t in add if _RAISES.search(t))
        for idx, text in raises_removed[raises_added:]:
            h = split[idx][0]
            if idx not in skip_hunks and not h.allowed:
                skip_hunks.add(idx)
                self.add("dropped-raises", path, h.where, f"removed `{_short(text, 80)}`")

        # removed assertions, per file, reported at the hunks that lost them
        removed_total = sum(1 for _, rem, _ in split for _, t in rem if _is_assertion(t))
        added_total = sum(1 for _, _, add in split for _, t in add if _is_assertion(t))
        if removed_total > added_total:
            for idx, (h, rem, add) in enumerate(split):
                if idx in skip_hunks or idx in weakened_hunks or h.allowed:
                    continue
                lost = [t for _, t in rem if _is_assertion(t)]
                net = len(lost) - sum(1 for _, t in add if _is_assertion(t))
                if net > 0:
                    self.add(
                        "removed-assertion",
                        path,
                        h.where,
                        f"{net} assertion(s) removed, e.g. `{_short(lost[0], 80)}`",
                    )

        self._tolerances(path, split)
        self._thresholds(path, split, None)
        self._retries(path, split, None)

    # --------------------------------------------------- shared numeric checks

    def _tolerances(self, path: str, split) -> None:
        for h, rem, add in split:
            if h.allowed:
                continue
            before = _numbers(_TOLERANCE, rem)
            after = _numbers(_TOLERANCE, add)
            for key, values in after.items():
                new = max(v for v, _, _ in values)
                _, no, text = max(values)
                if key in before:
                    old = max(v for v, _, _ in before[key])
                    if new > old:
                        self.add("raised-tolerance", path, no, f"{key}: {old:g} -> {new:g}")
                elif any(_APPROX_CALL.search(t) for _, t in rem) and any(
                    _APPROX_CALL.search(t) for _, t in add
                ):
                    self.add(
                        "raised-tolerance", path, no, f"{key}={new:g} added to `{_short(text, 60)}`"
                    )
            before_p = _numbers(_PRECISION, rem)
            for key, values in _numbers(_PRECISION, add).items():
                if key in before_p:
                    old = min(v for v, _, _ in before_p[key])
                    new, no, _ = min(values)
                    if new < old:
                        self.add("raised-tolerance", path, no, f"{key}: {old:g} -> {new:g} digits")

    def _thresholds(self, path: str, split, kind: str | None) -> None:
        regexes = [_THRESHOLD]
        if kind in ("runner", "package.json"):
            regexes.append(_JS_COVERAGE)
        for regex in regexes:
            file_added: set[str] = set()
            for _, _, add in split:
                file_added |= set(_numbers(regex, add))
            for h, rem, add in split:
                if h.allowed:
                    continue
                before = _numbers(regex, rem)
                after = _numbers(regex, add)
                for key, values in after.items():
                    if key in before:
                        old = min(v for v, _, _ in before[key])
                        new, no, _ = min(values)
                        if new < old:
                            self.add("lowered-threshold", path, no, f"{key}: {old:g} -> {new:g}")
                for key, values in before.items():
                    if key not in file_added and key not in _MORE_IS_DEFAULT:
                        self.add(
                            "lowered-threshold",
                            path,
                            h.where,
                            f"{key} removed (was {values[0][0]:g})",
                        )

    def _retries(self, path: str, split, kind: str | None) -> None:
        for name, regex, kinds in _RETRIES:
            if kind is not None and kind not in kinds:
                continue  # kind None is a test file: every pattern applies
            numeric_added = []
            plain_added = []
            for h, rem, add in split:
                old_counts = []
                for _, t in rem:
                    for m in regex.finditer(t):
                        nums = [g for g in m.groups() if g]
                        if nums:
                            old_counts.append(int(nums[0]))
                for no, t in add:
                    m = regex.search(t)
                    if not m or ALLOW.search(t):
                        continue
                    nums = [g for g in m.groups() if g]
                    if nums:
                        if not old_counts or int(nums[0]) > max(old_counts):
                            numeric_added.append((no, t))
                    else:
                        plain_added.append((no, t))
            plain_removed = sum(
                1
                for _, rem, _ in split
                for _, t in rem
                if regex.search(t) and not [g for g in regex.search(t).groups() if g]
            )
            for no, text in numeric_added + plain_added[plain_removed:]:
                if text.lstrip().startswith(("#", "//")):
                    continue  # a commented-out line runs nothing
                self.add("added-retries", path, no, _short(text))

    # -------------------------------------------------------- config files

    def _config_file(self, f: FileDiff, kind: str) -> None:
        path = f.path
        split = _Fresh([f]).split(f)
        new = self.snapshot.new_lines(f.new_path) if self.snapshot else None
        old = self.snapshot.old_lines(f.old_path) if self.snapshot else None

        for h, rem, add in split:
            prior_text = _plain(" ".join(t for _, t in rem))
            prior_items = {v for _, t in rem for v in _QUOTED.findall(t)}
            for no, text in add:
                if ALLOW.search(text) or text.lstrip().startswith(("#", "//")):
                    continue
                key = _key_at(new, no - 1)
                section = _section_at(new, no - 1) or ""
                tokens = [_plain(m.group()) for m in _EXCLUDE_ARG.finditer(text)]
                fresh = [v for v in _QUOTED.findall(text) if v not in prior_items]
                if any(t not in prior_text for t in tokens):
                    self.add("excluded-tests", path, no, f"excludes tests: `{_short(text, 80)}`")
                elif not fresh:
                    pass  # an edit that adds no new excluded value
                elif key in _EXCLUDE_KEYS:
                    self.add("excluded-tests", path, no, f"{key}: `{_short(text, 80)}`")
                elif key == "exclude" and kind == "runner":
                    self.add("excluded-tests", path, no, f"exclude: `{_short(text, 80)}`")
                elif key == "omit" and (
                    section.startswith(("tool.coverage", "coverage:", "run", "report"))
                    or path.endswith(".coveragerc")
                ):
                    self.add("excluded-tests", path, no, f"coverage omit: `{_short(text, 80)}`")
                if kind == "ci" and _SOFT_FAIL.search(text):
                    self.add("soft-failed-check", path, no, _short(text))
            if not h.allowed:
                kept = {
                    v
                    for no, t in add
                    if _key_at(new, no - 1) == "testpaths"
                    for v in _QUOTED.findall(t)
                }
                for no_old, text in rem:
                    if text.lstrip().startswith(("#", "//")):
                        continue
                    if _key_at(old, no_old - 1) == "testpaths":
                        for entry in _QUOTED.findall(text):
                            if entry not in kept:
                                self.add(
                                    "excluded-tests",
                                    path,
                                    h.where,
                                    f"testpaths entry removed: {entry}",
                                )
                    if (
                        kind == "ci"
                        and _CI_CHECK.search(text)
                        and not any(_CI_CHECK.search(t) for _, t in add)
                    ):
                        self.add("removed-ci-check", path, h.where, f"removed `{_short(text, 80)}`")
        self._thresholds(path, split, kind)
        self._retries(path, split, kind)
        self._config_review(f, kind)

    def _config_review(self, f: FileDiff, kind: str) -> None:
        first = next((t for h in f.hunks for _, t in h.added), "")
        if ALLOW.search(first):
            return  # the comment sits on the line the finding points at
        new = self.snapshot.new_lines(f.new_path) if self.snapshot else None
        old = self.snapshot.old_lines(f.old_path) if self.snapshot else None
        if kind in ("pyproject", "setup.cfg"):
            pattern = _PYPROJECT_SECTION if kind == "pyproject" else _SETUP_CFG_SECTION
            for h in f.hunks:
                for lines, changed in ((new, h.added), (old, h.removed)):
                    for no, text in changed:
                        if not text.strip():
                            continue  # a blank line belongs to no section in particular
                        section = _section_at(lines, no - 1) or ""
                        if pattern.match(section) or pattern.match(
                            _SECTION.sub(r"\1", text).strip()
                        ):
                            self.add("config-changed", f.path, h.where, f"[{section}] changed")
                            return
            return
        if kind == "package.json":
            for h in f.hunks:
                for lines, changed in ((new, h.added), (old, h.removed)):
                    for no, text in changed:
                        if set(_keys_at(lines, no - 1)) & _PACKAGE_JSON_KEYS:
                            self.add(
                                "config-changed", f.path, h.where, "test or lint settings changed"
                            )
                            return
            return
        line = f.hunks[0].where if f.hunks else 1
        what = {"D": "deleted", "A": "added", "R": "renamed"}.get(f.status, "changed")
        self.add("config-changed", f.path, line, f"{kind} file {what}")


def analyze(files: list[FileDiff], snapshot: Snapshot | None = None) -> list[Finding]:
    """Findings for parsed diffs. ``snapshot`` gives whole-file context for config keys."""
    return _Analyzer(files, snapshot).run()


def scan(
    repo: str, base: str | None = None, head: str = WORKTREE
) -> tuple[Snapshot, list[Finding]]:
    """Compare ``head`` (``WORKTREE``, ``INDEX`` or a revision) with its merge base
    with ``base`` (default: the default branch; HEAD for ``INDEX``)."""
    root = repo_root(repo)
    if head == INDEX and base is None:
        base = "HEAD"
    if head not in (WORKTREE, INDEX):
        head = _commit(root, head) or head
        if not _commit(root, head):
            raise GitError(f"unknown head revision {head!r}")
    snapshot = Snapshot(root, resolve_base(root, base, head), head)
    return snapshot, analyze(collect(snapshot), snapshot)


# ------------------------------------------------------------------ output


def errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.level == ERROR]


def render_text(findings: list[Finding]) -> str:
    if not findings:
        return "weakened-tests: no findings\n"
    lines = [f.format() for f in findings]
    lines.append(
        f"weakened-tests: {len(errors(findings))} error(s), "
        f"{len(findings) - len(errors(findings))} for review"
    )
    return "\n".join(lines) + "\n"


def _gh_escape(value: str, prop: bool = False) -> str:
    value = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if prop:
        value = value.replace(":", "%3A").replace(",", "%2C")
    return value


def render_github(findings: list[Finding]) -> str:
    out = []
    for f in findings:
        level = "error" if f.level == ERROR else "warning"
        out.append(
            f"::{level} file={_gh_escape(f.path, True)},line={f.line},"
            f"title={_gh_escape('weakened-tests ' + f.rule, True)}::"
            f"{_gh_escape(f.detail + ' - ' + RULES[f.rule][1])}"
        )
    return ("\n".join(out) + "\n" if out else "") + render_text(findings)


def block_message(findings: list[Finding]) -> str:
    lines = ["weakened-tests: this change may loosen the tests instead of fixing the code."]
    lines += [f"- {f.format()}" for f in findings]
    lines.append(
        "For each one: restore it, or keep it and say why in your summary (the behaviour was "
        "removed, the test moved - name where - or the requirement changed). A justified line "
        "can carry a `weakened-ok: <reason>` comment. Config changes are flagged for the "
        "owner's review."
    )
    return "\n".join(lines)


def fingerprint(findings: list[Finding]) -> str:
    keys = sorted(f"{f.rule}|{f.path}|{f.detail}" for f in findings)
    return hashlib.sha256("\n".join(keys).encode()).hexdigest()


# --------------------------------------------------------------------- hook


def _marker(repo: str, session: str) -> str | None:
    proc = _git(repo, "rev-parse", "--absolute-git-dir", check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    name = hashlib.sha256(session.encode()).hexdigest()[:24]
    return os.path.join(proc.stdout.strip(), MARKER_DIR, name)


def _already_blocked(path: str | None, digest: str) -> bool:
    if path is None:
        return False
    try:
        with open(path, encoding="utf-8") as fh:
            if fh.read().strip() == digest:
                return True
    except OSError:
        pass
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(digest + "\n")
    except OSError:
        pass
    return False


def hook_main() -> int:
    """Stop hook: block once with the findings. Fails open on any error."""
    event = hooklib.read_event()
    if event is None or event.get("stop_hook_active") is True:
        return 0
    try:
        snapshot, findings = scan(hooklib.event_cwd(event))
        if not findings:
            return 0
        session = event.get("session_id")
        marker = _marker(snapshot.repo, session) if isinstance(session, str) and session else None
        if _already_blocked(marker, fingerprint(findings)):
            return 0
    except Exception as exc:  # noqa: BLE001 - fail open: a broken guard must not trap the session
        sys.stderr.write(f"weakened-tests: skipped ({exc})\n")
        return 0
    message = hooklib.truncate(block_message(findings), 6000)
    if hooklib.runtime(event) == hooklib.GOOSE:
        sys.stderr.write(message + "\n")
        return 2
    hooklib.emit({"decision": "block", "reason": message})
    return 0


# ---------------------------------------------------------------------- cli

USAGE = """usage: weakened_tests.py [--base REV] [--head REV | --staged] [--format text|json|github]
                         [--strict] [-C DIR]

  (no arguments, stdin not a terminal)  run as a Stop hook: event JSON on stdin
  --base REV    compare against the merge base with REV (default: the default
                branch; HEAD with --staged)
  --head REV    the new side is commit REV (default: the working tree, untracked
                files included)
  --staged      the new side is the index (for a pre-commit hook)
  --format F    text (default), json, or github (workflow annotations + text)
  --strict      exit 1 on review findings too
  -C DIR        the repository (default: the current directory)

exit: 0 no errors, 1 weakened tests found, 2 usage or git error
"""


def parse_args(argv: list[str]) -> dict[str, object]:
    opts: dict[str, object] = {
        "base": None,
        "head": WORKTREE,
        "format": "text",
        "strict": False,
        "repo": os.getcwd(),
        "staged": False,
    }
    takes = {"--base": "base", "--head": "head", "--format": "format", "-C": "repo"}
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, value = arg.partition("=")
        if name in takes:
            if not eq:
                if i + 1 >= len(argv):
                    raise ValueError(f"{arg} needs a value")
                i += 1
                value = argv[i]
            opts[takes[name]] = value
        elif arg == "--staged":
            opts["staged"] = True
        elif arg == "--strict":
            opts["strict"] = True
        elif arg in ("-h", "--help"):
            opts["help"] = True
        else:
            raise ValueError(f"unknown argument {arg!r}")
        i += 1
    if opts["format"] not in ("text", "json", "github"):
        raise ValueError(f"unknown format {opts['format']!r}")
    if opts["staged"]:
        if opts["head"] != WORKTREE:
            raise ValueError("--staged and --head are exclusive")
        opts["head"] = INDEX
    return opts


def cli_main(argv: list[str]) -> int:
    try:
        opts = parse_args(argv)
    except ValueError as exc:
        sys.stderr.write(f"weakened-tests: {exc}\n{USAGE}")
        return 2
    if opts.get("help"):
        sys.stdout.write(USAGE)
        return 0
    try:
        snapshot, findings = scan(str(opts["repo"]), opts["base"], str(opts["head"]))  # type: ignore[arg-type]
    except GitError as exc:
        sys.stderr.write(f"weakened-tests: {exc}\n")
        return 2
    fmt = opts["format"]
    if fmt == "json":
        hooklib.emit(
            {
                "base": snapshot.base,
                "head": snapshot.head,
                "errors": len(errors(findings)),
                "review": len(findings) - len(errors(findings)),
                "findings": [f.to_dict() for f in findings],
            }
        )
    elif fmt == "github":
        sys.stdout.write(render_github(findings))
    else:
        sys.stdout.write(render_text(findings))
    failing = findings if opts["strict"] else errors(findings)
    return 1 if failing else 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv and not sys.stdin.isatty():
        return hook_main()
    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
