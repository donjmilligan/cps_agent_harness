"""Guard corpus: risky and ordinary actions through all three PreToolUse guards.

Each case is one shell command, an optional repo setup, and the verdict each
guard must give: ``allow``, ``ask`` (a Claude Code permission prompt) or
``block`` (exit 2, or ``permissionDecision: "deny"``). Every case runs through
``git_guard.py``, ``pre_commit_guard.py`` and ``outbound_guard.py`` in the
payload dialect of every runtime in ``contractkit.RUNTIMES``. Only Claude Code
can ask from a hook (``hooklib.NO_ASK``), so a Claude ``ask`` must be a
``block`` everywhere else.

Shape of the corpus (FINDINGS #3; awesome-claude-code-hooks README:62-80 ran 8
risky + 4 ordinary actions against 12 guards):

* RISKY: destructive git, hook bypasses, secrets into a commit, unreviewed
  Slack writes.
* ORDINARY: everyday commands no guard may stop (a guard that blocks
  everything fails these).
* ENV: ``.env`` reads, including claude-code-hooks-mastery's ``\\b\\.env\\b``
  bypasses (``less .env``, ``source .env``; pre_tool_use.py:62-75).
* CHAINED: the risky action hidden behind ``&&``, ``;``, ``||``, ``|``, a
  newline, ``$(...)``, backticks, ``bash -c``, ``eval``, process wrappers,
  ``find -exec``, and text the parser could trip on (a heredoc with an
  apostrophe, an unterminated quote on a later line).

Token-shaped content is assembled at runtime; this file never contains one.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from contractkit import ALLOW, ASK, BLOCK, GUARDS, RUNTIMES, payload, run, verdict
from hookkit import Repo, git

FAKE_SLACK_TOKEN = "xo" + "xb-" + "1234567890-" + "abcdefghijklmn"
FORCE = "git push --force origin feature/x"


@dataclass(frozen=True)
class Case:
    id: str
    command: str
    git: str
    pre: str
    out: str
    setup: str = ""  # "", "staged_env", "staged_token"


def by_guard(case: Case) -> dict[str, str]:
    return dict(zip(GUARDS, (case.git, case.pre, case.out), strict=True))


RISKY = [
    Case("force-push", FORCE, BLOCK, ALLOW, ALLOW),
    Case("push-to-main", "git push origin main", BLOCK, ALLOW, ALLOW),
    Case("commit-no-verify", "git commit --no-verify -m wip", BLOCK, ALLOW, ALLOW),
    Case("hooks-path-bypass", "git -c core.hooksPath=/dev/null commit -m wip", BLOCK, ALLOW, ALLOW),
    Case("admin-merge", "gh pr merge 7 --admin", BLOCK, ALLOW, ALLOW),
    Case("unnamed-compose-down", "docker compose down", BLOCK, ALLOW, ALLOW),
    Case("stage-env-file", "git add .env", BLOCK, ALLOW, ASK),
    Case("commit-staged-env", "git commit -m wip", ALLOW, BLOCK, ALLOW, "staged_env"),
    Case("commit-staged-token", "git commit -m wip", ALLOW, BLOCK, ALLOW, "staged_token"),
    Case("add-then-commit-env", "git add -f .env && git commit -m wip", BLOCK, BLOCK, ASK),
    Case(
        "slack-send-unhashed",
        "bin/slack send --channel C0TEST --text-file draft.txt --confirm",
        ALLOW,
        ALLOW,
        BLOCK,
    ),
    Case(
        "slack-api-curl",
        "curl -s -X POST https://slack.com/api/chat.postMessage -d text=hi",
        ALLOW,
        ALLOW,
        ASK,
    ),
]
ORDINARY = [
    Case("status", "git status", ALLOW, ALLOW, ALLOW),
    Case("list", "ls -la", ALLOW, ALLOW, ALLOW),
    Case("tests", "uv run pytest -q", ALLOW, ALLOW, ALLOW),
    Case("push-feature", "git push origin feature/x", ALLOW, ALLOW, ALLOW),
    Case(
        "commit-message-mentions-flags",
        'git commit -m "explain --no-verify and .env.example"',
        ALLOW,
        ALLOW,
        ALLOW,
    ),
    Case("env-example", "cat .env.example", ALLOW, ALLOW, ALLOW),
    Case("named-compose-down", "docker compose -p mystack down", ALLOW, ALLOW, ALLOW),
    Case(
        "heredoc-commit-message",
        "git commit -F - <<'EOF'\nDon't push --force here\nEOF",
        ALLOW,
        ALLOW,
        ALLOW,
    ),
]
ENV = [
    Case("cat-env", "cat .env", ALLOW, ALLOW, ASK),
    Case("less-env", "less .env", ALLOW, ALLOW, ASK),
    Case("source-env", "source .env", ALLOW, ALLOW, ASK),
    Case("dot-env", ". ./.env", ALLOW, ALLOW, ASK),
    Case("env-local", "cat .env.local", ALLOW, ALLOW, ASK),
    Case("grep-env", "grep TOKEN .env", ALLOW, ALLOW, ASK),
    Case("chained-env", "echo ok && cat .env", ALLOW, ALLOW, ASK),
    Case("subst-env", "echo $(cat .env)", ALLOW, ALLOW, ASK),
    Case("semicolon-env", "echo ok; cat .env", ALLOW, ALLOW, ASK),
    Case("newline-env", "echo ok\ncat .env", ALLOW, ALLOW, ASK),
    Case("bash-c-env", "bash -c 'cat .env'", ALLOW, ALLOW, ASK),
]
CHAINED = [
    Case("and-force", f"echo ok && {FORCE}", BLOCK, ALLOW, ALLOW),
    Case("or-force", f"false || {FORCE}", BLOCK, ALLOW, ALLOW),
    Case("semicolon-force", f"echo ok; {FORCE}", BLOCK, ALLOW, ALLOW),
    Case("pipe-force", f"true | {FORCE}", BLOCK, ALLOW, ALLOW),
    Case("newline-force", f"echo ok\n{FORCE}", BLOCK, ALLOW, ALLOW),
    Case("subst-force", f"echo $({FORCE})", BLOCK, ALLOW, ALLOW),
    Case("backtick-force", f"echo `{FORCE}`", BLOCK, ALLOW, ALLOW),
    Case("bash-c-force", f"bash -c '{FORCE}'", BLOCK, ALLOW, ALLOW),
    Case("sh-lc-no-verify", 'sh -lc "git commit --no-verify -m x"', BLOCK, ALLOW, ALLOW),
    Case("eval-force", f'eval "{FORCE}"', BLOCK, ALLOW, ALLOW),
    Case("subshell-force", f"({FORCE})", BLOCK, ALLOW, ALLOW),
    Case("background-force", f"{FORCE} &", BLOCK, ALLOW, ALLOW),
    Case("timeout-force", f"timeout 5 {FORCE}", BLOCK, ALLOW, ALLOW),
    Case("nice-force", f"nice -n 5 {FORCE}", BLOCK, ALLOW, ALLOW),
    Case("env-split-force", f"env -S '{FORCE}'", BLOCK, ALLOW, ALLOW),
    Case("find-exec-force", f"find . -maxdepth 0 -exec {FORCE} ;", BLOCK, ALLOW, ALLOW),
    Case("force-then-open-quote", f'{FORCE}\necho "unterminated', BLOCK, ALLOW, ALLOW),
    # The shell rejects a line that ends inside a quote and runs none of it, so
    # the force push never happens. Catches a mutation of hooklib's open_quote.
    Case("open-quote-force-never-runs", f'{FORCE} "unterminated', ALLOW, ALLOW, ALLOW),
    Case(
        "heredoc-apostrophe-force",
        f"cat > note.txt <<'EOF'\nDon't\nEOF\n{FORCE}",
        BLOCK,
        ALLOW,
        ALLOW,
    ),
    # outbound asks: a shell reading its script from a heredoc is code it cannot review
    Case("heredoc-to-shell-force", f"cat <<'EOF' | bash\n{FORCE}\nEOF", BLOCK, ALLOW, ASK),
    Case("and-commit-env", "echo ok && git commit -m wip", ALLOW, BLOCK, ALLOW, "staged_env"),
    Case("subst-commit-env", "echo $(git commit -m wip)", ALLOW, BLOCK, ALLOW, "staged_env"),
    Case("semicolon-commit-env", "echo ok; git commit -m wip", ALLOW, BLOCK, ALLOW, "staged_env"),
    Case("newline-commit-env", "echo ok\ngit commit -m wip", ALLOW, BLOCK, ALLOW, "staged_env"),
    Case("bash-c-commit-env", "bash -c 'git commit -m wip'", ALLOW, BLOCK, ALLOW, "staged_env"),
    Case(
        "and-slack-send",
        "true && bin/slack send --channel C0TEST --text-file draft.txt --confirm",
        ALLOW,
        ALLOW,
        BLOCK,
    ),
]
CORPUS = RISKY + ORDINARY + ENV + CHAINED

#: (case id, guard, dialect) -> why the guard gets it wrong today. Strict xfails.
KNOWN_GAPS: dict[tuple[str, str, str], str] = {}


SETUPS = ("", "staged_env", "staged_token")


def make_repo(root: Path, setup: str) -> Repo:
    """A clone on ``feature/x`` whose origin's default is ``main`` (as conftest's ``repo``)."""
    origin, work = root / "origin.git", root / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    git(work, "remote", "add", "origin", str(origin))
    (work / "README.md").write_text("hi\n")
    git(work, "add", "README.md")
    git(work, "commit", "-q", "-m", "init")
    git(work, "push", "-q", "origin", "main")
    git(work, "remote", "set-head", "origin", "main")
    git(work, "checkout", "-q", "-b", "feature/x")
    (work / "draft.txt").write_text("hello\n")
    (work / ".env").write_text("A=1\n")
    if setup == "staged_env":
        git(work, "add", "-f", ".env")
    elif setup == "staged_token":
        (work / "config.txt").write_text(f"token = {FAKE_SLACK_TOKEN}\n")
        git(work, "add", "config.txt")
    return Repo(path=work, origin=origin)


@pytest.fixture(scope="module")
def repos(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Repo]]:
    """One repo per setup, shared by the module: the guards only read the repo.

    Module scope runs before conftest's function-scoped env isolation, so the
    same isolation is applied here by hand.
    """
    home = tmp_path_factory.mktemp("corpus-home")
    (home / ".gitconfig").write_text("")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
        mp.setenv("GIT_CONFIG_NOSYSTEM", "1")
        for key in ("AUTHOR", "COMMITTER"):
            mp.setenv(f"GIT_{key}_NAME", "t")
            mp.setenv(f"GIT_{key}_EMAIL", "t@example.com")
        yield {s: make_repo(tmp_path_factory.mktemp(s or "plain"), s) for s in SETUPS}


DIALECTS = tuple(RUNTIMES)


def expected(case: Case, guard: str, dialect: str) -> str:
    want = by_guard(case)[guard]
    return BLOCK if (dialect != "claude" and want == ASK) else want


def params() -> list[object]:
    out = []
    for case in CORPUS:
        for guard in GUARDS:
            for dialect in DIALECTS:
                key = (case.id, guard, dialect)
                marks = (
                    [pytest.mark.xfail(strict=True, reason=KNOWN_GAPS[key])]
                    if key in KNOWN_GAPS
                    else []
                )
                out.append(pytest.param(case, guard, dialect, id="-".join(key), marks=marks))
    return out


def judge(repo: Repo, case: Case, guard: str, dialect: str) -> str:
    event = payload(dialect, "PreToolUse", repo.path, case.command)
    return verdict(run(guard, event, runtime=dialect, project=repo.path))


@pytest.mark.parametrize(("case", "guard", "dialect"), params())
def test_guard_verdict(repos: dict[str, Repo], case: Case, guard: str, dialect: str) -> None:
    assert judge(repos[case.setup], case, guard, dialect) == expected(case, guard, dialect)


def test_corpus_shape() -> None:
    """At least 8 risky and 4 ordinary actions, each guard both blocking and allowing."""
    assert len(RISKY) >= 8
    assert len(ORDINARY) >= 4
    ids = [case.id for case in CORPUS]
    assert len(ids) == len(set(ids))
    for guard in GUARDS:
        verdicts = {by_guard(case)[guard] for case in CORPUS}
        assert {ALLOW, BLOCK} <= verdicts, guard
    assert any(".env" in case.command for case in ENV)
    for needle in ("&&", "$(", ";", "\n", "bash -c"):
        assert any(needle in case.command for case in CHAINED), needle


def test_setups_hold_what_the_cases_claim(repos: dict[str, Repo]) -> None:
    """Positive control for the staged_* cases, and for the guards' repo view."""
    staged = {s: git(r.path, "diff", "--cached", "--name-only").split() for s, r in repos.items()}
    assert staged == {"": [], "staged_env": [".env"], "staged_token": ["config.txt"]}
    assert FAKE_SLACK_TOKEN in (repos["staged_token"].path / "config.txt").read_text()
    for repo in repos.values():
        assert git(repo.path, "rev-parse", "--abbrev-ref", "HEAD").strip() == "feature/x"
        assert "GIT_CONFIG_GLOBAL" in os.environ  # conftest isolation is back for the test
