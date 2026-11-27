"""Supply-chain checks on our own config and vendored content (docs/FINDINGS.md, Top 10 #10).

Check ids:

* ``mcp-unpinned``      error - an MCP server launched by a package runner (``npx``,
                                ``bunx``, ``pnpm dlx``, ``yarn dlx``, ``uvx``,
                                ``uv tool run``) with a floating spec
* ``mcp-json``          error - ``.agents/mcp.json`` does not parse or has the wrong shape
* ``hook-broad-scope``  warn  - a PreToolUse / PostToolUse hook with no matcher (or a
                                match-all one), or any UserPromptSubmit hook
* ``hooks-json``        error - ``.agents/hooks/hooks.json`` does not parse or has the
                                wrong shape
* ``vendored-skill``    error - a skill with a ``source.json`` marker that lacks
                                ``repo``, a 40-hex ``commit``, ``license`` or a LICENSE file
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness.lint.findings import ERROR, WARN, Finding, show

# ----------------------------------------------------------------------------- mcp.json

#: An exact npm version: 1.2.3, v1.2.3, 1.2.3-rc.1, 1.2.3+build. Anything else after
#: ``@`` (``latest``, ``next``, ``^1.2``, ``~1``, ``1.x``, ``1``, ``>=1``) floats.
NPM_EXACT = re.compile(r"^v?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
#: A Python requirement pinned with ``==`` or ``===`` to a version with no wildcard.
PY_EXACT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[^\]]*\])?\s*={2,3}\s*[^=*,;<>!~\s]+$")
#: ``uvx tool@1.2.3``: uv's own exact-version shorthand.
UV_AT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[^\]]*\])?@(?P<version>[^@\s]+)$")
SHA40 = re.compile(r"[0-9a-f]{40}")

#: npm/npx options that take a value (``-p pkg``); the rest are flags.
NPX_VALUE_FLAGS = frozenset(
    {
        "-p",
        "--package",
        "-c",
        "--call",
        "--registry",
        "--cache",
        "--userconfig",
        "--prefix",
        "-w",
        "--workspace",
    }
)
#: uvx / ``uv tool run`` options that take a value.
UVX_VALUE_FLAGS = frozenset(
    {
        "--from",
        "--with",
        "-w",
        "--with-editable",
        "--with-requirements",
        "--python",
        "-p",
        "--index",
        "--default-index",
        "--index-url",
        "-i",
        "--extra-index-url",
        "--find-links",
        "-f",
        "--constraints",
        "-c",
        "--overrides",
        "--build-constraints",
        "-b",
        "--env-file",
        "--directory",
        "--project",
        "--config-file",
        "--cache-dir",
        "--exclude-newer",
        "--index-strategy",
        "--keyring-provider",
        "--resolution",
        "--prerelease",
        "--link-mode",
        "--color",
        "--allow-insecure-host",
        "--python-platform",
        "--refresh-package",
        "--reinstall-package",
        "--upgrade-package",
        "-P",
    }
)


def _is_local(spec: str) -> bool:
    return spec.startswith(("./", "../", "/", "~/", "file:")) or spec in (".", "..")


def _git_pinned(spec: str) -> bool:
    """A git or GitHub spec is pinned only by a full 40-hex commit after ``#`` or ``@``."""
    tail = spec.split("#", 1)[1] if "#" in spec else spec.rsplit("@", 1)[-1]
    return bool(SHA40.fullmatch(tail.split("&", 1)[0].removeprefix("commit=")))


def npm_floating(spec: str) -> str | None:
    """Why an npm package spec floats, or ``None`` when it is pinned or local."""
    if _is_local(spec):
        return None
    if spec.startswith(("git+", "git:", "github:", "gitlab:", "bitbucket:")):
        return None if _git_pinned(spec) else "git source without a 40-hex commit"
    if spec.startswith(("http://", "https://")):
        return "URL source (its content can change)"
    body = spec.removeprefix("@")
    if "@" not in body:
        return "no version"
    version = body.split("@", 1)[1]
    if NPM_EXACT.match(version):
        return None
    return f"version {version!r} is a tag or range"


def py_floating(spec: str) -> str | None:
    """Why a Python requirement for uvx floats, or ``None`` when it is pinned or local."""
    spec = spec.strip()
    if _is_local(spec):
        return None
    if spec.startswith("git+") or " @ git+" in spec:
        return None if _git_pinned(spec) else "git source without a 40-hex commit"
    if spec.startswith(("http://", "https://")) or " @ http" in spec:
        return "URL source (its content can change)"
    if PY_EXACT.match(spec):
        return None
    at = UV_AT.match(spec)
    if at:
        version = at.group("version")
        if re.fullmatch(r"v?\d+(?:\.\d+)*(?:[a-z]+\d*)?(?:\.post\d+)?(?:\.dev\d+)?", version):
            return None
        return f"version {version!r} is a tag"
    if re.search(r"[<>~!=]", spec):
        return "version range"
    return "no version"


def _launch(command: str, args: list[str]) -> tuple[str, list[str]] | None:
    """(runner, runner args) when this command line runs a package runner, else None."""
    try:
        head = shlex.split(command) if any(c.isspace() for c in command) else [command]
    except ValueError:
        head = [command]
    words = [*head, *args]
    while words:
        exe = PurePosixPath(words[0].replace("\\", "/")).name.lower().removesuffix(".exe")
        exe = exe.removesuffix(".cmd")
        rest = words[1:]
        if exe == "cmd" and rest[:1] and rest[0].lower() == "/c":
            words = rest[1:]
            continue
        if exe in ("npx", "bunx", "pnpx"):
            return exe, rest
        if exe in ("pnpm", "yarn", "bun") and rest[:1] in (["dlx"], ["x"]):
            return f"{exe} {rest[0]}", rest[1:]
        if exe == "uvx":
            return exe, rest
        if exe == "uv" and rest[:2] == ["tool", "run"]:
            return "uv tool run", rest[2:]
        return None
    return None


def _specs(runner: str, args: list[str]) -> list[tuple[str, str]]:
    """(spec, kind) pairs to check, kind ``npm`` or ``py``."""
    is_uv = runner in ("uvx", "uv tool run")
    value_flags = UVX_VALUE_FLAGS if is_uv else NPX_VALUE_FLAGS
    package_flags = ("--from",) if is_uv else ("-p", "--package")
    kind = "py" if is_uv else "npm"
    explicit: list[str] = []
    extra: list[str] = []
    positional: str | None = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            if positional is None and i + 1 < len(args):
                positional = args[i + 1]
            break
        flag, eq, inline = arg.partition("=")
        if arg.startswith("-") and flag in value_flags:
            value = inline if eq else (args[i + 1] if i + 1 < len(args) else "")
            i += 1 if eq else 2
            if flag in package_flags:
                explicit.append(value)
            elif is_uv and flag in ("--with", "-w"):
                extra.extend(v for v in value.split(",") if v.strip())
            continue
        if arg.startswith("-"):
            i += 1
            continue
        positional = arg
        break
    packages = explicit or ([positional] if positional else [])
    return [(spec, kind) for spec in [*packages, *extra] if spec]


def check_mcp_launchers(agents_dir: Path) -> list[Finding]:
    path = agents_dir / "mcp.json"
    if not path.is_file():
        return []
    where = show(agents_dir, path)
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return [Finding("mcp-json", where, f"does not parse: {exc}", ERROR)]
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return [Finding("mcp-json", where, 'expected {"mcpServers": {...}}', ERROR)]
    out: list[Finding] = []
    for name, server in sorted(servers.items()):
        if not isinstance(server, dict) or not isinstance(server.get("command"), str):
            continue  # a remote (url) server launches nothing
        args = server.get("args") or []
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            out.append(
                Finding("mcp-json", where, f"server {name!r}: `args` must be strings", ERROR)
            )
            continue
        launch = _launch(server["command"], args)
        if launch is None:
            continue
        runner, rest = launch
        for spec, kind in _specs(runner, rest):
            why = npm_floating(spec) if kind == "npm" else py_floating(spec)
            if why:
                pin = "pkg@1.2.3" if kind == "npm" else "pkg==1.2.3"
                out.append(
                    Finding(
                        "mcp-unpinned",
                        where,
                        f"server {name!r} runs {runner} {spec!r}: {why}. A floating spec "
                        f"runs whatever the registry serves at session start; pin {pin} "
                        "or a 40-hex commit",
                        ERROR,
                    )
                )
    return out


# ----------------------------------------------------------------------------- hooks.json

#: Events whose hooks see every tool call or prompt unless a matcher gates them.
#: Source: claude-plugins-official ``.github/policy/prompt.md:91-96`` (a
#: UserPromptSubmit, PreToolUse or PostToolUse hook "without a project-relevance
#: gate"); cited in docs/FINDINGS.md section 4.2 and Top 10 #10.
TOOL_EVENTS = ("PreToolUse", "PostToolUse")
#: Claude Code has no matcher for UserPromptSubmit, so every such hook sees every prompt.
PROMPT_EVENTS = ("UserPromptSubmit",)
MATCH_ALL = frozenset({"", "*", ".*", ".+", "^.*$", "^.*", ".*$", "^.+$"})


def check_broad_hooks(agents_dir: Path) -> list[Finding]:
    path = agents_dir / "hooks" / "hooks.json"
    if not path.is_file():
        return []
    where = show(agents_dir, path)
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return [Finding("hooks-json", where, f"does not parse: {exc}", ERROR)]
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, list):
        return [Finding("hooks-json", where, 'expected {"hooks": [...]}', ERROR)]
    out: list[Finding] = []
    for index, hook in enumerate(hooks):
        if not isinstance(hook, dict):
            out.append(Finding("hooks-json", where, f"hooks[{index}] is not an object", ERROR))
            continue
        event, matcher = hook.get("event"), hook.get("matcher")
        label = f"hooks[{index}] {event} {hook.get('command')!r}"
        if event in PROMPT_EVENTS:
            message = f"{label} runs on every prompt (UserPromptSubmit takes no matcher)"
        elif event in TOOL_EVENTS and (
            matcher is None or (isinstance(matcher, str) and matcher.strip() in MATCH_ALL)
        ):
            message = f"{label} has no tool matcher, so it sees every tool call"
        else:
            continue
        out.append(
            Finding(
                "hook-broad-scope",
                where,
                f"{message}; gate it with a matcher or confirm it is meant to see everything",
                WARN,
            )
        )
    return out


# ----------------------------------------------------------------------------- vendored skills

#: The vendored-skill marker: a ``source.json`` in the skill folder. Shape from
#: claude-code-templates ``cli-tool/src/external-skill.js:1-60`` (cited in
#: docs/FINDINGS.md section 6); see docs/lint.md.
SOURCE_MARKER = "source.json"
REPO_SLUG = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
REPO_URL = re.compile(r"^https://[^\s/]+/[^\s]+$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
#: Accepted license file names, matched case-insensitively (external-skill.js:39-42).
LICENSE_NAMES = frozenset(
    {"license", "license.md", "license.txt", "licence", "licence.md", "licence.txt", "copying"}
)


def check_vendored_skills(agents_dir: Path) -> list[Finding]:
    skills = agents_dir / "skills"
    if not skills.is_dir():
        return []
    out: list[Finding] = []
    for skill in sorted(p for p in skills.iterdir() if p.is_dir()):
        marker = skill / SOURCE_MARKER
        if not marker.is_file():
            continue
        where = show(agents_dir, marker)

        def bad(message: str, where: str = where) -> None:
            out.append(Finding("vendored-skill", where, message, ERROR))

        try:
            data: Any = json.loads(marker.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            bad(f"does not parse: {exc}")
            continue
        if not isinstance(data, dict):
            bad("must be a JSON object")
            continue
        repo, commit, license_id = data.get("repo"), data.get("commit"), data.get("license")
        if not isinstance(repo, str) or not (REPO_SLUG.match(repo) or REPO_URL.match(repo)):
            bad(f'"repo" must be "owner/name" or an https URL, not {repo!r}')
        if not isinstance(commit, str) or not COMMIT.match(commit):
            bad(f'"commit" must be a full 40-hex commit sha (no branch or tag), not {commit!r}')
        if not isinstance(license_id, str) or not license_id.strip():
            bad('"license" (an SPDX id) is required')
        if not any(p.is_file() and p.name.lower() in LICENSE_NAMES for p in skill.iterdir()):
            bad(f"vendored skill {skill.name!r} has no LICENSE file beside {SOURCE_MARKER}")
    return out
