#!/usr/bin/env python3
"""PreToolUse hook: no Slack/ClickUp write runs without the owner's approval.

The safety goal: every write reaches the owner as a permission prompt showing the
exact target and exact text, and what is sent is exactly what was shown. The
model types ``--confirm``, so ``--confirm`` is not a second key; the CLIs also
require ``--expect-sha256`` (the hash of the approved text file), and this hook
shows the owner the text together with whether the file hashes to that value.

Decisions (``hookSpecificOutput.permissionDecision``):

* **deny** -- a recognised CLI write verb whose preview could be wrong: a
  repeated or unknown option, a value computed at run time, process
  substitution, the text file also named elsewhere in the command, a text file
  that is missing / not a regular file / too large, ``--confirm`` without
  ``--expect-sha256``, or a file whose sha256 differs from ``--expect-sha256``.
* **ask** -- a recognised write verb that passed those checks (the reason shows
  target, full text, sha256 and whether it matches); a CLI call whose verb is
  computed at run time or unknown; every non-read Slack/ClickUp MCP tool; and
  the fallback heuristics below, each with a reason saying why.
* allow -- an ask that a live standing grant covers (below).
* silent -- everything else (exit 0, no output), so normal permission rules apply.

Standing approvals (the owner's ruling, docs/decisions/2026-11-27-bb76-approval-scope.md:
"Per-write default but we should allow us to set this either for the session or
always"): before asking, the hook looks for a grant of the write's class --
session grants (``$XDG_STATE_HOME/cps/approvals/<session>.json``) first, then
always grants (``.agents/config/approvals.toml``, counted only while present in
both HEAD and the working tree). A grant turns only an *ask* whose preview is
complete into an allow, and only when it covers every write in the command and
nothing else in the command asks; the exact text is logged first (no log, no
allow). Denies, and the dry-run/sha256 flow, are unchanged. The SessionEnd
event (same script) deletes the session's grants. ``cps approve`` run through
the shell asks, showing the grant; a commit that changes approvals.toml asks.

Only Claude Code can ask from a PreToolUse hook. goose has no "ask"; Codex
parses it but "continues the tool call"; Cursor accepts it but does not
enforce it; Gemini's BeforeTool decides only allow or deny
(``hooklib.NO_ASK``, with sources). In those runtimes a hook allows (exit 0,
empty stdout) or denies (exit 2, reason on stderr), and both deny and ask
become a deny, so the owner-token CLIs never write from a run nobody is
watching. goose's own Slack/ClickUp MCP tools are not ``mcp__``-named and are
gated by the servers.

Fallback heuristics (ask) catch writes that do not go through the CLI's verb
parser: raw API hosts, token variable names, ``.env``, the CLIs' Python
packages, a renamed or copied CLI, and interpreters/shells running code the
hook cannot read. Exactly what is and is not caught: .agents/hooks/README.md.

The hook never blocks on I/O: the text file is ``stat``-ed first and only a
regular file is opened (non-blocking), so a FIFO cannot stall it past its
timeout. Fail mode, the owner's ruling "Block on crash only", with this guard
as the stated exception: an unguarded send is the worst outcome, so it blocks
(exit 2) both when it crashes (traceback on stderr) and when stdin is not a
payload it can judge (empty, not JSON, not an object, no tool name, a shell
call with no command string). ``onFailure: "block"`` on its hooks.json entries
covers a timeout where the runtime supports it (Claude Code >= 2.1.295).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
import tomllib
import unicodedata
from dataclasses import dataclass, field
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hooklib

TEXT_LIMIT = 4000
FILE_READ_LIMIT = 64 * 1024
GIT_TIMEOUT = 3

# ------------------------------------------------------------------ output


GOOSE_ASK_PREFIX = (
    "outbound_guard: this Slack/ClickUp write needs the owner's approval of the exact "
    "text, and this runtime cannot ask from a hook, so it is refused. Run it from an "
    "interactive Claude Code session, or post through the harness MCP server "
    "(allowlisted channels only).\n"
)
MALFORMED = (
    "outbound_guard: {what}, so this call is blocked. An unguarded Slack/ClickUp write is "
    "the worst outcome, so this guard never passes input it cannot judge.\n"
)
SESSION_END = ("SessionEnd", "sessionEnd")  # Claude Code, Codex, Gemini, goose; Cursor


def respond(decision: str, reason: str, runtime: str = hooklib.CLAUDE) -> int:
    """Write the decision in the runtime's protocol; return the exit code."""
    if runtime in hooklib.NO_ASK:
        if decision == "allow":
            return 0  # exit 0 with empty stdout lets the call run
        prefix = GOOSE_ASK_PREFIX if decision == "ask" else "outbound_guard: "
        sys.stderr.write(prefix + reason + "\n")
        return 2
    hooklib.emit(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        }
    )
    return 0


@dataclass
class Verdict:
    denies: list[str] = field(default_factory=list)
    asks: list[str] = field(default_factory=list)

    def result(self) -> tuple[str, str] | None:
        if self.denies:
            return "deny", "\n\n".join(self.denies + self.asks)
        if self.asks:
            return "ask", "\n\n".join(self.asks)
        return None


def render_text(text: str) -> tuple[str, int]:
    """Text as it will be shown in the prompt, with invisible characters escaped.

    Control and format characters (ANSI escapes, bidi overrides, zero-width
    characters) could make the prompt show something other than what is sent.
    """
    out: list[str] = []
    hidden = 0
    for ch in text:
        if ch in "\n\t":
            out.append(ch)
        elif unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"):
            out.append(f"\\u{ord(ch):04x}")
            hidden += 1
        else:
            out.append(ch)
    return "".join(out), hidden


# ------------------------------------------------------------ CLI write verbs


@dataclass(frozen=True)
class VerbSpec:
    value_opts: frozenset[str]
    flags: frozenset[str]
    positionals: int  # after the verb
    text_opt: str
    required: frozenset[str]
    labels: tuple[str, ...] = ()  # names for the positionals, in order


_SPECS: dict[tuple[str, str], VerbSpec] = {
    ("slack", "send"): VerbSpec(
        value_opts=frozenset({"--channel", "--thread-ts", "--text-file", "--expect-sha256"}),
        flags=frozenset({"--confirm", "--help", "-h"}),
        positionals=0,
        text_opt="--text-file",
        required=frozenset({"--channel", "--text-file"}),
    ),
    ("clickup", "comment"): VerbSpec(
        value_opts=frozenset({"--text-file", "--expect-sha256"}),
        flags=frozenset({"--confirm", "--json", "--help", "-h"}),
        positionals=1,
        text_opt="--text-file",
        required=frozenset({"--text-file"}),
        labels=("task",),
    ),
    ("clickup", "status"): VerbSpec(
        value_opts=frozenset({"--comment-file", "--expect-sha256"}),
        flags=frozenset({"--confirm", "--json", "--help", "-h"}),
        positionals=2,
        text_opt="--comment-file",
        required=frozenset({"--comment-file"}),
        labels=("task", "new status"),
    ),
}
_GUARDED_OPTS = {
    "--channel",
    "--thread-ts",
    "--text-file",
    "--comment-file",
    "--expect-sha256",
    "--confirm",
}
_SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")
_GLOB = re.compile(r"[*?\[]")


@dataclass
class ParsedWrite:
    values: dict[str, list[str]] = field(default_factory=dict)
    flags: dict[str, int] = field(default_factory=dict)
    positionals: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def parse_write(spec: VerbSpec, args: list[str]) -> ParsedWrite:
    """Parse the arguments after the verb exactly as strictly as the CLI does, or stricter."""
    parsed = ParsedWrite()
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            parsed.problems.append("`--` (end of options) is not allowed in a write")
            i += 1
            continue
        if tok.startswith("-") and len(tok) > 1:
            name, eq, value = tok.partition("=")
            if name in spec.value_opts:
                if not eq:
                    if i + 1 >= len(args):
                        parsed.problems.append(f"{name} has no value")
                        i += 1
                        continue
                    value = args[i + 1]
                    i += 1
                parsed.values.setdefault(name, []).append(value)
            elif name in spec.flags and not eq:
                parsed.flags[name] = parsed.flags.get(name, 0) + 1
            else:
                parsed.problems.append(
                    f"unknown option {tok!r} (the CLI accepts no abbreviations or extra options)"
                )
            i += 1
            continue
        parsed.positionals.append(tok)
        i += 1
    for name, values in parsed.values.items():
        if len(values) > 1 and name in _GUARDED_OPTS:
            parsed.problems.append(
                f"{name} is given {len(values)} times ({', '.join(values)}); the preview "
                "and the CLI could disagree on which one is used"
            )
    if parsed.flags.get("--confirm", 0) > 1:
        parsed.problems.append("--confirm is given more than once")
    for name in sorted(spec.required - parsed.values.keys()):
        parsed.problems.append(f"{name} is missing, so there is nothing to preview")
    if len(parsed.positionals) != spec.positionals:
        parsed.problems.append(
            f"expected {spec.positionals} positional argument(s) "
            f"({', '.join(spec.labels) or 'none'}), got {parsed.positionals}"
        )
    return parsed


@dataclass
class TextFile:
    path: str
    data: bytes
    sha256: str


def load_text_file(path: str) -> tuple[TextFile | None, str | None]:
    """Read a text file for the preview without ever blocking.

    ``os.stat`` first: anything but a regular file (FIFO, device, directory,
    socket) is refused without being opened. Then a non-blocking open, an
    ``fstat`` on the descriptor (in case it was swapped), and a capped read.
    """
    try:
        info = os.stat(path)
    except OSError as exc:
        return None, f"cannot stat the text file {path}: {exc.strerror or exc}"
    if not stat.S_ISREG(info.st_mode):
        return None, f"the text file {path} is not a regular file (FIFO, device or directory)"
    if info.st_size > FILE_READ_LIMIT:
        return None, f"the text file {path} is {info.st_size} bytes (limit {FILE_READ_LIMIT})"
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        return None, f"cannot open the text file {path}: {exc.strerror or exc}"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None, f"the text file {path} is not a regular file"
        data = os.read(fd, FILE_READ_LIMIT + 1)
    except OSError as exc:
        return None, f"cannot read the text file {path}: {exc.strerror or exc}"
    finally:
        os.close(fd)
    if len(data) > FILE_READ_LIMIT:
        return None, f"the text file {path} is larger than {FILE_READ_LIMIT} bytes"
    return TextFile(path, data, hashlib.sha256(data).hexdigest()), None


def _occurrences(needle: str, haystack: str) -> int:
    if not needle:
        return 0
    return len(re.findall(r"(?<![\w.-])" + re.escape(needle) + r"(?![\w.-])", haystack))


def check_write(
    call: hooklib.CliCall, analysis: hooklib.Analysis, event_cwd: str
) -> tuple[str, str, WriteFacts | None]:
    """('deny' | 'ask', reason, facts) for a recognised write verb.

    ``facts`` (what is written, where) is set only on an ask whose preview is
    complete: the one shape a standing grant may let through.
    """
    verb = call.verb or ""
    head = f"OUTBOUND {call.source.upper()} WRITE: `{call.program} {verb}`"
    spec = _SPECS.get((call.source, verb))
    if spec is None:
        return (
            "ask",
            "\n".join(
                [
                    head,
                    (
                        f"  `{verb}` is not a write verb of the {call.source} CLI contract; the "
                        "CLI should reject it. Approve only if you know what this does."
                    ),
                    f"  command: {analysis.command[:TEXT_LIMIT]}",
                ]
            ),
            None,
        )
    args = call.args[call.args.index(verb) + 1 :] if verb in call.args else call.args
    parsed = parse_write(spec, args)
    problems = list(parsed.problems)

    if "<(" in analysis.command or ">(" in analysis.command:
        problems.append("process substitution `<(...)` / `>(...)` in a write command")
    literal_values = [v for vs in parsed.values.values() for v in vs] + parsed.positionals
    for value in literal_values:
        if hooklib.is_dynamic(value) and not (
            value in parsed.values.get(spec.text_opt, [])
            and hooklib.expand_vars(value, analysis.assigns)
        ):
            problems.append(f"{value!r} is computed at run time, so the preview cannot show it")
        elif _GLOB.search(value):
            problems.append(f"{value!r} contains a glob character")

    confirm = parsed.flags.get("--confirm", 0) > 0
    expect_values = parsed.values.get("--expect-sha256", [])
    expect = expect_values[0] if expect_values else None
    if confirm and expect is None:
        problems.append(
            "--confirm without --expect-sha256: run the dry run first, show the owner the "
            "preview, then confirm with the sha256 it printed"
        )
    if expect is not None and not _SHA256_HEX.match(expect):
        problems.append(f"--expect-sha256 {expect!r} is not 64 hex characters")

    text: TextFile | None = None
    text_values = parsed.values.get(spec.text_opt, [])
    raw_path = text_values[0] if len(text_values) == 1 else None
    if raw_path is not None:
        path = hooklib.expand_vars(raw_path, analysis.assigns)
        cwd = call.simple.cwd if call.simple is not None else event_cwd
        if path in (None, "", "-") or (path or "").startswith(("/dev/", "/proc/")):
            problems.append(f"{spec.text_opt} {raw_path!r} is not a literal file the hook can read")
        elif not os.path.isabs(path or "") and cwd is None:
            problems.append(
                f"{spec.text_opt} {raw_path!r} is relative, and a `cd` earlier in the command "
                "is not literal, so the hook cannot tell which file it is"
            )
        else:
            full = os.path.join(cwd or event_cwd, path or "")
            base = os.path.basename(raw_path.rstrip("/"))
            if _occurrences(base, analysis.command) > 1:
                problems.append(
                    f"the text file name {base!r} appears elsewhere in this command; a write "
                    "must not run alongside anything that could change its text file"
                )
            text, problem = load_text_file(full)
            if problem:
                problems.append(problem)
            elif _DOTENV.search(os.path.basename(os.path.realpath(full))):
                problems.append(f"the text file {raw_path!r} is (or links to) a .env file")

    lines = [head]
    if call.source == "slack":
        lines.append(f"  channel:   {(parsed.values.get('--channel') or ['(not given)'])[0]}")
        thread = (parsed.values.get("--thread-ts") or ["(none: new message)"])[0]
        lines.append(f"  thread-ts: {thread}")
    else:
        for label, value in zip(spec.labels, parsed.positionals, strict=False):
            lines.append(f"  {label + ':':<12} {value}")
            if label == "task":
                lines.append(f"  {'':<12} https://app.clickup.com/t/{value}")
    if text is not None:
        lines.append(f"  text file: {text.path} ({len(text.data)} bytes)")
        lines.append(f"  sha256:    {text.sha256}")
        if expect is not None and _SHA256_HEX.match(expect):
            if expect.lower() == text.sha256:
                lines.append("  --expect-sha256: MATCHES the file (the CLI will send these bytes)")
            else:
                problems.append(
                    f"sha256 mismatch: the file hashes to {text.sha256} but --expect-sha256 "
                    f"is {expect.lower()}; the text changed after it was previewed"
                )
    if confirm:
        lines.append("  mode:      SEND (--confirm): this posts as the owner")
    else:
        lines.append(
            "  mode:      DRY RUN (no --confirm): the CLI prints the preview and sha256, "
            "exits 3, and sends nothing"
        )

    if problems:
        return (
            "deny",
            "\n".join(
                [
                    f"BLOCKED {head}",
                    *(f"  - {p}" for p in problems),
                    (
                        "Fix the command: one literal value per option, the text in its own "
                        "file, the write run on its own, and --confirm only with the "
                        "--expect-sha256 printed by the dry run."
                    ),
                ]
            ),
            None,
        )

    assert text is not None
    shown, hidden = render_text(text.data.decode("utf-8", errors="replace"))
    lines.append("  ----- text -----")
    lines.append(hooklib.truncate(shown, TEXT_LIMIT))
    lines.append("  ----- end -----")
    if len(shown) > TEXT_LIMIT:
        lines.append(
            f"  WARNING: the text is {len(shown)} chars and only the first {TEXT_LIMIT} are "
            "shown; read the whole file before approving."
        )
    if hidden:
        lines.append(f"  WARNING: {hidden} invisible/control character(s) shown as \\uXXXX.")
    lines.append("Approve only if the owner has approved this exact text and target.")
    body = text.data.decode("utf-8", errors="replace")
    if call.source == "slack":
        facts = WriteFacts(
            kind="slack-post",
            channel=parsed.values["--channel"][0],
            thread=(parsed.values.get("--thread-ts") or [""])[0],
        )
    else:
        facts = WriteFacts(
            kind="tracker-comment" if verb == "comment" else "tracker-status",
            task=parsed.positionals[0],
            status=parsed.positionals[1] if verb == "status" else "",
        )
    facts.text, facts.sha256 = body, text.sha256
    facts.mode = "send" if confirm else "dry-run"
    facts.tool = f"{call.source} {verb}"
    return "ask", "\n".join(lines), facts


# --------------------------------------------------------- fallback heuristics

#: Raw API hosts (not permalinks: `<team>.slack.com/archives/...` and
#: `app.clickup.com/t/...` are how reads are addressed).
_API_HOST = re.compile(
    r"(?i)(?:slack\.com/api\b|hooks\.slack\.com|slack\.com/services\b|files\.slack\.com"
    r"|wss-[a-z0-9-]*\.slack\.com|api\.clickup\.com|app\.clickup\.com/api\b)"
)
_TOKEN_NAMES = re.compile(r"SLACK_[A-Z_]*TOKEN|CLICKUP_[A-Z_]*TOKEN")
_TOKEN_SHAPES = re.compile(r"xox[abeprs]-[0-9A-Za-z-]{6,}|xapp-\d|pk_\d+_[0-9A-Za-z]{6,}")
_DOTENV = re.compile(r"(?<![\w.-])\.env(?:\.(?!example\b)[\w.-]+)?(?![\w.-])")
_PACKAGES = re.compile(r"harness_(?:slack|clickup)")
_CLIENT_DIRS = re.compile(r"clients/(?:slack|clickup)(?![\w-])")
_CLI_NAME = re.compile(r"(?:^|[\s/=,{:'\"])(?:slack|clickup)(?=$|[\s,}'\";|&)])")
_CLI_SHAPED = {"--expect-sha256", "--text-file", "--comment-file"}

#: Programs that only read or print their arguments: a marker that appears only
#: in these (on a clean parse, with no executor in the command) is not a write.
_INSPECTORS = {
    "ls",
    "cat",
    "head",
    "tail",
    "less",
    "more",
    "wc",
    "grep",
    "egrep",
    "fgrep",
    "rg",
    "ag",
    "ack",
    "git",
    "echo",
    "printf",
    "sed",
    "jq",
    "diff",
    "file",
    "stat",
    "du",
    "find",
    "tree",
    "realpath",
    "readlink",
    "basename",
    "dirname",
    "which",
    "type",
    "test",
    "[",
    "true",
    "false",
    ":",
    "cd",
    "pwd",
    "mkdir",
    "touch",
    "mktemp",
    "sort",
    "uniq",
    "cut",
    "tr",
    "column",
    "date",
    "sleep",
    "pytest",
    "ruff",
    "pyright",
    "mypy",
    "check-draft",
    "inbox-rank",
    "gh",
}
_DEV_TOOLS = {"pytest", "ruff", "pyright", "mypy"}
_COPIERS = {"cp", "ln", "install", "rsync", "ditto", "mv", "scp", "alias", "link"}
_MAKES = {"make", "gmake", "just"}
_ALWAYS_INTERPRETERS = {"osascript"}
_INLINE_INTERPRETERS = {
    "perl": {"-e", "-E"},
    "ruby": {"-e"},
    "node": {"-e", "-p", "--eval", "--print"},
    "deno": {"eval"},
    "bun": {"-e", "--eval"},
    "php": {"-r"},
    "lua": {"-e"},
    "Rscript": {"-e"},
    "tclsh": set(),
    "expect": {"-c"},
    "swift": set(),
}


def _program(argv: list[str]) -> str:
    return os.path.basename(argv[0]) if argv else ""


def _is_inspector(argv: list[str]) -> bool:
    if _program(argv) == "git" and ("-c" in argv[1:] or "config" in argv[1:]):
        return False  # `git -c alias.x='!cmd'` / `git config alias...` can run commands
    return _program(argv) in _INSPECTORS or _dev_tool(argv) is not None


def _dev_tool(argv: list[str]) -> list[str] | None:
    """The dev-tool argv (pytest/ruff/...) if argv runs one via uv/python/directly."""
    base = _program(argv)
    if base in _DEV_TOOLS:
        return argv
    if base in ("uv", "uvx"):
        target = hooklib._uv_target(argv)
        return _dev_tool(target) if target else None
    if base.startswith("python") and len(argv) > 2 and argv[1] == "-m" and argv[2] in _DEV_TOOLS:
        return argv[2:]
    return None


_PROJECT: dict[str, str] = {}


def _project_root() -> str:
    return os.path.realpath(_PROJECT.get("root") or hooklib.project_dir(None))


def _reviewed_file(path: str, cwd: str | None) -> bool:
    """True for a file whose code is in the repo as reviewed: tracked and unmodified,
    or (for tests) any file under a `tests/` directory inside the project."""
    if cwd is None:
        return False
    full = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
    root = _project_root()
    if full.startswith(root + os.sep) and "tests" in full[len(root) :].split(os.sep):
        return True
    try:
        tracked = subprocess.run(
            ["git", "-C", cwd, "ls-files", "--error-unmatch", "--", full],
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
        if tracked.returncode != 0:
            return False
        clean = subprocess.run(
            ["git", "-C", cwd, "diff", "--quiet", "HEAD", "--", full],
            capture_output=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
        return clean.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _script_args(argv: list[str]) -> list[str]:
    """Positional arguments that look like script files (.py/.sh/... or any path)."""
    return [a for a in argv[1:] if not a.startswith("-") and re.search(r"\.(py|pyw)$", a)]


def executors(simple: hooklib.Simple) -> list[str]:
    """Why this simple command runs code the hook cannot read (empty if it doesn't)."""
    argv = simple.argv
    base = _program(argv)
    if not argv:
        return []
    if simple.shell_stdin:
        return [f"`{base}` reads its script from stdin, a heredoc or a herestring"]
    if base in hooklib._SHELLS and len(argv) > 1:
        return [f"`{base} {argv[1]}` runs a script file"]
    if base in ("source", "."):
        return [f"`{base} {' '.join(argv[1:2])}` runs a script file in the shell"]
    if base in _MAKES:
        return [f"`{base}` runs recipes the hook cannot see"]
    if base in _ALWAYS_INTERPRETERS:
        return [f"`{base}` runs a script (it can drive other apps)"]
    if base in _INLINE_INTERPRETERS:
        inline = _INLINE_INTERPRETERS[base]
        if any(a in inline or any(a.startswith(f + "=") for f in inline) for a in argv[1:]):
            return [f"`{base}` runs inline code"]
        files = [a for a in argv[1:] if not a.startswith("-")]
        if not files:
            return [f"`{base}` reads code from stdin"]
        if not _reviewed_file(files[0], simple.cwd):
            return [f"`{base} {files[0]}` runs a file that is not reviewed repo code"]
        return []
    if base == "awk" and any("system(" in a or "| getline" in a for a in argv[1:]):
        return ["`awk` program calls system()"]
    dev = _dev_tool(argv)
    if dev is not None:
        unreviewed = [p for p in _script_args(dev) if not _reviewed_file(p, simple.cwd)]
        if unreviewed:
            return [f"`{_program(dev)}` would run {unreviewed[0]}, which is not reviewed repo code"]
        return []
    if base in ("uv", "uvx"):
        target = hooklib._uv_target(argv)
        if target:
            return executors(hooklib.Simple(target, target, [], [], {}, simple.cwd, simple.depth))
        return []
    if base.startswith("python"):
        return _python_exec(argv, simple.cwd)
    if "/" in argv[0] and base not in hooklib.SOURCES and _local_unreviewed(argv[0], simple.cwd):
        return [f"`{argv[0]}` is a local program that is not reviewed repo code"]
    return []


def _local_unreviewed(program: str, cwd: str | None) -> bool:
    """A program run by path from the project (outside .venv) or a temp dir, not reviewed."""
    if cwd is None:
        return True
    full = os.path.realpath(os.path.join(cwd, os.path.expanduser(program)))
    root = _project_root()
    temps = {os.path.realpath(p) for p in ("/tmp", "/private/tmp", "/var/tmp")}
    if os.environ.get("TMPDIR"):
        temps.add(os.path.realpath(os.environ["TMPDIR"]))
    in_project = full.startswith(root + os.sep) and ".venv" not in full[len(root) :].split(os.sep)
    in_temp = any(full.startswith(t + os.sep) for t in temps)
    return (in_project or in_temp) and not _reviewed_file(program, cwd)


def _python_exec(argv: list[str], cwd: str | None) -> list[str]:
    rest = argv[1:]
    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg == "-":
            return ["`python -` reads code from stdin"]
        if arg.startswith("-") and len(arg) > 1 and not arg.startswith("--"):
            for pos, ch in enumerate(arg[1:], start=1):
                if ch in "cmWXQ":
                    value = arg[pos + 1 :] or (rest[i + 1] if i + 1 < len(rest) else "")
                    if ch == "c":
                        return ["`python -c` runs inline code"]
                    if ch == "m":
                        return [] if value in _DEV_TOOLS else [f"`python -m {value}` runs a module"]
                    i += 1 if arg[pos + 1 :] else 2
                    break
            else:
                i += 1
            continue
        if arg.startswith("--"):
            i += 1
            continue
        if _reviewed_file(arg, cwd):
            return []
        return [f"`python {arg}` runs a file that is not reviewed repo code"]
    return ["`python` reads code from stdin"]


def heuristics(analysis: hooklib.Analysis, cli_simples: set[int]) -> list[str]:
    """Reasons to ask about a command that has no recognised write verb in it."""
    command = analysis.command
    reasons: list[str] = []
    execs: list[str] = []
    for simple in analysis.simples:
        execs.extend(executors(simple))

    def only_in_inspectors(pattern: re.Pattern[str]) -> bool:
        """The pattern appears, on a clean parse, only in arguments of inspector programs."""
        if not analysis.clean or execs:
            return False
        for simple in analysis.simples:
            words = simple.tokens + [r for _, r in simple.redirects] + simple.herestrings
            if any(pattern.search(w) for w in words) and not _is_inspector(simple.argv):
                return False
        return True

    if _API_HOST.search(command):
        reasons.append("the command names a Slack/ClickUp API host directly")
    if _TOKEN_NAMES.search(command) or _TOKEN_SHAPES.search(command):
        reasons.append("the command names a Slack/ClickUp token (variable or token-shaped text)")
    if _DOTENV.search(command):
        reasons.append("the command touches a .env file, where the tokens live")
    if _PACKAGES.search(command) and not only_in_inspectors(_PACKAGES):
        reasons.append("the command uses the harness_slack / harness_clickup package directly")
    if _CLIENT_DIRS.search(command) and execs:
        reasons.append("the command runs code inside clients/slack or clients/clickup")

    write_word = any(
        re.search(rf"(?<![\w-]){v}(?![\w-])", command) for v in hooklib.ALL_WRITE_VERBS
    )
    for index, simple in enumerate(analysis.simples):
        if index in cli_simples:
            continue
        argv = simple.argv
        base = _program(argv)
        words = simple.tokens + [r for _, r in simple.redirects] + simple.herestrings
        names_cli = any(_CLI_NAME.search(w) for w in words) or any(
            _CLI_NAME.search(v) for v in simple.assigns.values()
        )
        if names_cli and base in _COPIERS:
            reasons.append(f"`{base}` copies, links or aliases the slack/clickup CLI")
        elif names_cli and any(">" in op for op, _ in simple.redirects):
            reasons.append("the slack/clickup CLI is redirected into another file")
        elif names_cli and write_word and (not analysis.clean or execs or not _is_inspector(argv)):
            reasons.append(
                "the slack/clickup CLI is named together with a write verb, in a form the "
                "hook cannot parse as a CLI call"
            )
        if not _is_inspector(argv) and any(a.split("=", 1)[0] in _CLI_SHAPED for a in argv[1:]):
            reasons.append(f"`{base}` takes write-verb options (--text-file/--expect-sha256)")
        if (
            argv
            and (hooklib.is_dynamic(argv[0]) or _GLOB.search(argv[0]))
            and (
                any(a in hooklib.ALL_WRITE_VERBS for a in argv[1:])
                or any(a.split("=", 1)[0] in _CLI_SHAPED | {"--channel"} for a in argv[1:])
            )
        ):
            reasons.append(f"a program computed at run time ({argv[0]}) is given a write verb")

    if execs and (
        reasons
        or _PACKAGES.search(command)
        or _CLIENT_DIRS.search(command)
        or _CLI_NAME.search(command)
    ):
        reasons.extend(execs)
    elif any(e for e in execs if not e.startswith(("`python", "`uv"))):
        # Shells reading scripts, make, perl -e, osascript ...: always ask.
        reasons.extend(e for e in execs if not e.startswith(("`python", "`uv")))
    elif any("not reviewed repo code" in e for e in execs):
        reasons.extend(e for e in execs if "not reviewed repo code" in e)

    seen: list[str] = []
    for r in reasons:
        if r not in seen:
            seen.append(r)
    return seen


# ------------------------------------------------------- standing approvals
#
# Per-write approval is the default. A grant (`cps approve <class>`) lets one
# named write class through without asking, for the session or always. These
# tables mirror cps_harness.approvals.classes (a hook cannot import the
# package); tests/hooks/test_outbound_guard_approvals.py pins them equal.
# Rule: .agents/rules/messaging-safety.md, "Standing approval".

#: name -> (target kind: "thread" | "task" | None, needs statuses)
GRANT_CLASSES: dict[str, tuple[str | None, bool]] = {
    "claim-post": (None, False),
    "chat-reply": ("thread", False),
    "tracker-comment": ("task", False),
    "tracker-status": ("task", True),
}
CLASS_SUMMARY = {
    "claim-post": "any post to the configured claim channel (claims and completions)",
    "chat-reply": "replies in the named thread(s) only, in a configured channel",
    "tracker-comment": "comments on the named task(s) only",
    "tracker-status": "status moves of the named task(s) to the named status(es) only",
}
NEVER_CLASSES = frozenset({"tracker-close", "delete", "direct-message", "unlisted-channel-post"})
TERMINAL_WORDS = frozenset(
    {"done", "closed", "complete", "completed", "resolved", "cancelled", "canceled", "archived"}
)
CHANNEL_ID = re.compile(r"^[CG][A-Z0-9]{2,}$")
THREAD_TARGET = re.compile(r"^([CG][A-Z0-9]{2,}):(\d+\.\d+)$")
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
CLASS_NAME = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
SESSION_TTL = 24 * 3600
NO_SESSION_TTL = 4 * 3600
NO_SESSION_KEY = "_no-session"
ALWAYS_FILE = ".agents/config/approvals.toml"
_SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
#: Own MCP servers whose write tools map onto a class: tool -> (kind, argument names).
MCP_WRITES = {
    ("slack", "post_message"): ("slack-post", ("channel", "text")),
    ("slack", "reply"): ("slack-post", ("channel", "thread_ts", "text")),
    ("clickup", "add_comment"): ("tracker-comment", ("task_id", "text")),
    ("clickup", "set_status"): ("tracker-status", ("task_id", "status", "comment")),
}
_STORE_MARKER = re.compile(r"approvals(?:\.local)?\.toml|cps/approvals\b|cps_harness[./]approvals")


class Malformed(ValueError):
    """An approvals file is malformed: none of its grants count."""


Grant = tuple[str, tuple[str, ...], tuple[str, ...]]  # (class, targets, statuses)
Classes = dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]]  # name -> (base, t, s)


@dataclass
class WriteFacts:
    """What a write does, in the terms a grant is written in."""

    kind: str  # slack-post | tracker-comment | tracker-status
    channel: str = ""
    thread: str = ""
    task: str = ""
    status: str = ""
    text: str = ""
    sha256: str = ""
    mode: str = "send"
    tool: str = ""


def is_terminal_status(status: str) -> bool:
    return any(word in TERMINAL_WORDS for word in re.findall(r"\w+", status.casefold()))


def target_problem(base: str, targets: tuple[str, ...], statuses: tuple[str, ...]) -> str | None:
    """Why these targets/statuses can't be granted for ``base`` (None if they can)."""
    target_kind, needs_status = GRANT_CLASSES[base]
    if target_kind is None and targets:
        return f"{base} takes no target"
    if target_kind is not None and not targets:
        return f"{base} needs a target"
    for target in targets:
        if target_kind == "thread" and not THREAD_TARGET.match(target):
            return f"{target!r} is not CHANNEL:THREAD_TS in a channel (DMs are never grantable)"
        if target_kind == "task" and not TASK_ID.match(target):
            return f"{target!r} is not a task id"
    if needs_status != bool(statuses):
        return f"{base} {'needs' if needs_status else 'takes no'} statuses"
    if any(is_terminal_status(s) or not s.strip() for s in statuses):
        return "a Done/Closed-type status is never grantable"
    return None


def state_dir() -> str:
    xdg = os.environ.get("XDG_STATE_HOME", "")
    if not (xdg and os.path.isabs(xdg)):
        xdg = os.path.join(os.environ.get("HOME") or os.path.expanduser("~"), ".local", "state")
    return os.path.join(xdg, "cps", "approvals")


def session_key(session_id: str | None) -> str:
    if not session_id:
        return NO_SESSION_KEY
    if _SESSION_ID.match(session_id):
        return session_id
    return "sha-" + hashlib.sha256(session_id.encode()).hexdigest()[:32]


def _event_session(event: dict[str, Any]) -> str | None:
    value = event.get("session_id")
    return value if isinstance(value, str) and value else None


def _strs(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise Malformed("expected a list of strings")
    return tuple(sorted(set(value)))


def parse_always(text: str) -> tuple[list[Grant], Classes]:
    """The always file's grants and project classes. ValueError if anything is off."""
    data = tomllib.loads(text)
    if set(data) - {"version", "grant", "classes"} or data.get("version") != 1:
        raise Malformed("needs `version = 1` and only [[grant]] / [classes.*]")
    classes: Classes = {}
    raw_classes = data.get("classes", {})
    if not isinstance(raw_classes, dict):
        raise Malformed("[classes] must be a table")
    for name, raw in raw_classes.items():
        if not isinstance(raw, dict) or set(raw) - {"base", "description", "targets", "statuses"}:
            raise Malformed(f"[classes.{name}] has unknown keys")
        base = raw.get("base")
        if (
            not CLASS_NAME.match(name)
            or name in GRANT_CLASSES
            or name in NEVER_CLASSES
            or base not in GRANT_CLASSES
        ):
            raise Malformed(f"[classes.{name}]: bad name or base")
        if not isinstance(raw.get("description", ""), str):
            raise Malformed(f"[classes.{name}]: description must be a string")
        targets, statuses = _strs(raw.get("targets")), _strs(raw.get("statuses"))
        problem = target_problem(base, targets, statuses)
        if problem:
            raise Malformed(f"[classes.{name}]: {problem}")
        classes[name] = (base, targets, statuses)
    grants: list[Grant] = []
    raw_grants = data.get("grant", [])
    if not isinstance(raw_grants, list):
        raise Malformed("grants are [[grant]] tables")
    for raw in raw_grants:
        if not isinstance(raw, dict) or set(raw) - {"class", "targets", "statuses"}:
            raise Malformed("a [[grant]] has unknown keys")
        cls = raw.get("class")
        targets, statuses = _strs(raw.get("targets")), _strs(raw.get("statuses"))
        if cls in GRANT_CLASSES:
            problem = target_problem(cls, targets, statuses)
        elif cls in classes:
            problem = "a project class takes no targets" if targets or statuses else None
        else:
            problem = f"class {cls!r} is unknown or never grantable"
        if problem:
            raise Malformed(problem)
        grants.append((cls, targets, statuses))
    return grants, classes


def _git_show_head(root: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", root, "show", f"HEAD:{ALWAYS_FILE}"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def load_always(root: str) -> tuple[list[Grant], Classes, str | None]:
    """Grants in BOTH the committed and the working-tree file: adding one needs a
    commit, removing one counts at once. Malformed or uncommitted: none."""
    path = os.path.join(root, ALWAYS_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            work_text = fh.read()
    except FileNotFoundError:
        return [], {}, None
    except OSError as exc:
        return [], {}, f"{ALWAYS_FILE}: {exc}"
    head_text = _git_show_head(root)
    if head_text is None:
        return [], {}, f"{ALWAYS_FILE} is not committed, so no always grant is in force"
    try:
        work_grants, work_classes = parse_always(work_text)
        head_grants, head_classes = parse_always(head_text)
    except (Malformed, tomllib.TOMLDecodeError) as exc:
        return [], {}, f"{ALWAYS_FILE} is malformed ({exc}), so no always grant is in force"
    classes = {n: c for n, c in work_classes.items() if head_classes.get(n) == c}
    grants = [
        g for g in work_grants if g in head_grants and (g[0] in GRANT_CLASSES or g[0] in classes)
    ]
    return grants, classes, None


def load_session(session_id: str | None, root: str, now: float) -> tuple[list[Grant], str | None]:
    """Live session grants for this session and project. Malformed: none."""
    path = os.path.join(state_dir(), session_key(session_id) + ".json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return [], None
    except (OSError, ValueError) as exc:
        return [], f"session approvals file is unreadable ({exc}), so it is ignored"
    ttl = SESSION_TTL if session_id else NO_SESSION_TTL
    out: list[Grant] = []
    try:
        if not isinstance(data, dict) or data.get("version") != 1:
            raise Malformed("not a version-1 approvals file")
        for raw in data["grants"]:
            cls, project = raw["class"], raw["project"]
            granted, expires = raw["granted_at"], raw["expires_at"]
            if not (isinstance(cls, str) and isinstance(project, str)):
                raise Malformed("class and project must be strings")
            if not (isinstance(granted, int) and isinstance(expires, int)):
                raise Malformed("granted_at and expires_at must be integers")
            grant = (cls, _strs(raw.get("targets")), _strs(raw.get("statuses")))
            if project == root and session_live(granted, expires, ttl, now):
                out.append(grant)
    except (KeyError, TypeError, Malformed) as exc:
        return [], f"session approvals file is malformed ({exc}), so it is ignored"
    return out, None


def session_live(granted_at: int, expires_at: int, ttl: int, now: float) -> bool:
    """Before its own expiry and inside the TTL backstop for its kind of session."""
    return now < min(expires_at, granted_at + ttl)


def covers(grant: Grant, classes: Classes, facts: WriteFacts) -> bool:
    """Whether this grant lets this write through. Never-grantable writes never match."""
    cls, targets, statuses = grant
    if cls in NEVER_CLASSES:
        return False
    if cls in GRANT_CLASSES:
        base = cls
    elif cls in classes and not (targets or statuses):
        base, targets, statuses = classes[cls]
    else:
        return False
    if target_problem(base, targets, statuses):
        return False
    claim = os.environ.get("HARNESS_CLAIM_CHANNEL", "").strip()
    allowed = {c.strip() for c in os.environ.get("HARNESS_SLACK_ALLOWED_CHANNELS", "").split(",")}
    allowed = {c for c in allowed | {claim} if c}
    if facts.kind == "slack-post":
        if not CHANNEL_ID.match(facts.channel):
            return False  # a DM, a user id or a channel name: never grantable
        if base == "claim-post":
            return bool(claim) and facts.channel == claim
        if base == "chat-reply":
            return (
                bool(facts.thread)
                and facts.channel in allowed
                and f"{facts.channel}:{facts.thread}" in targets
            )
        return False
    if facts.kind == "tracker-comment":
        return base == "tracker-comment" and facts.task in targets
    if facts.kind == "tracker-status":
        return (
            base == "tracker-status"
            and facts.task in targets
            and not is_terminal_status(facts.status)
            and facts.status.casefold() in {s.casefold() for s in statuses}
        )
    return False


def suggestion(facts: WriteFacts, session_id: str | None) -> str | None:
    """The `cps approve` line that would cover this write (None if no class can)."""
    claim = os.environ.get("HARNESS_CLAIM_CHANNEL", "").strip()
    if facts.kind == "slack-post":
        if not CHANNEL_ID.match(facts.channel):
            return None
        if claim and facts.channel == claim:
            cls = "claim-post"
        elif facts.thread:
            cls = f"chat-reply --target {facts.channel}:{facts.thread}"
        else:
            return None
    elif facts.kind == "tracker-comment":
        cls = f"tracker-comment --target {facts.task}"
    elif is_terminal_status(facts.status):
        return None
    else:
        cls = f"tracker-status --target {facts.task} --status {json.dumps(facts.status)}"
    scope = f"--session {session_id}" if session_id else "--session none"
    return (
        f"  To stop asking for this write class: `cps approve {cls} {scope}` (this session) "
        "or `--always` (project config). Per-write approval stays the default."
    )


def log_write(facts: WriteFacts, scope: str, cls: str, event: dict[str, Any], root: str) -> None:
    """Append the exact text of a granted write to the approvals log (raises on failure)."""
    directory = state_dir()
    os.makedirs(directory, mode=0o700, exist_ok=True)
    entry = {
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "session": _event_session(event),
        "project": root,
        "scope": scope,
        "class": cls,
        "tool": facts.tool,
        "mode": facts.mode,
        "channel": facts.channel,
        "thread": facts.thread,
        "task": facts.task,
        "status": facts.status,
        "sha256": facts.sha256,
        "text": facts.text,
    }
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(os.path.join(directory, "log.jsonl"), flags, 0o600)
    try:
        os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def apply_grants(
    result: tuple[str, str], writes: list[WriteFacts], event: dict[str, Any]
) -> tuple[str, str]:
    """Turn an ask into an allow when a live grant covers every write in it."""
    root = os.path.realpath(_PROJECT.get("root") or hooklib.project_dir(event))
    session_id = _event_session(event)
    session, session_problem = load_session(session_id, root, time.time())
    always, classes, always_problem = load_always(root)
    matched: list[tuple[WriteFacts, str, str]] = []
    for facts in writes:
        hit = next((("session", g[0]) for g in session if covers(g, classes, facts)), None)
        hit = hit or next((("always", g[0]) for g in always if covers(g, classes, facts)), None)
        if hit is None:
            break
        matched.append((facts, *hit))
    notes = [p for p in (session_problem, always_problem) if p]
    if writes and len(matched) == len(writes):
        try:
            for facts, scope, cls in matched:
                log_write(facts, scope, cls, event, root)
        except OSError as exc:
            notes.append(f"a grant matched, but the approvals log could not be written ({exc})")
        else:
            granted = ", ".join(f"{cls} ({scope})" for _, scope, cls in matched)
            return "allow", f"STANDING APPROVAL: {granted}; text logged.\n\n{result[1]}"
    tips = [s for s in (suggestion(f, session_id) for f in writes) if s]
    extra = [f"  note: {n}" for n in notes] + tips[:1]
    return result[0], result[1] + ("\n" + "\n".join(extra) if extra else "")


def mcp_facts(call: hooklib.McpCall, tool_input: Any) -> WriteFacts | None:
    """Facts for a harness-server write with exactly the expected string arguments."""
    spec = MCP_WRITES.get((call.server, call.action))
    if spec is None or not isinstance(tool_input, dict):
        return None
    kind, names = spec
    if set(tool_input) != set(names) or not all(isinstance(v, str) for v in tool_input.values()):
        return None
    text = tool_input.get("text", tool_input.get("comment", ""))
    return WriteFacts(
        kind=kind,
        channel=tool_input.get("channel", ""),
        thread=tool_input.get("thread_ts", ""),
        task=tool_input.get("task_id", ""),
        status=tool_input.get("status", ""),
        text=text,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        tool=f"mcp {call.server}/{call.action}",
    )


def _cps_args(argv: list[str], depth: int = 0) -> list[str] | None:
    """The arguments of a `cps` call however invoked (cps, uv run cps, python -m cps_harness)."""
    if not argv or depth > 4:
        return None
    base = _program(argv)
    if base == "cps":
        return argv[1:]
    if base in ("uv", "uvx"):
        target = hooklib._uv_target(argv)
        return _cps_args(target, depth + 1) if target else None
    if base.startswith("python") and "-m" in argv:
        i = argv.index("-m")
        if i + 1 < len(argv) and argv[i + 1].split(".")[0] == "cps_harness":
            return argv[i + 2 :]
    return None


def check_grant_command(
    args: list[str], command: str, session_id: str | None
) -> tuple[str, str] | None:
    """`cps approve ...` asks (it widens what passes unasked); revoke and list pass."""
    positionals = [a for a in args if not a.startswith("-")]
    if not positionals or positionals[0] != "approve":
        return None
    head = f"STANDING-APPROVAL GRANT: `{command[:300]}`"
    if any(hooklib.is_dynamic(a) or _GLOB.search(a) for a in args):
        return "deny", f"BLOCKED {head}\n  - a value is computed at run time; spell it out"
    always = "--always" in args
    session = None
    for i, arg in enumerate(args):
        if arg == "--session" and i + 1 < len(args):
            session = args[i + 1]
        elif arg.startswith("--session="):
            session = arg.split("=", 1)[1]
    want = session_id or "none"
    if not always and session != want:
        return "deny", (
            f"BLOCKED {head}\n  - a session grant must name this session: "
            f"`--session {want}` (this session's id), or use --always"
        )
    rest = positionals[1:]
    cls = rest[0] if rest else "?"
    lines = [head, "  If approved, these writes stop asking (each is still logged with its text):"]
    lines.append(f"  class:  {cls}: {CLASS_SUMMARY.get(cls, 'a project class or unknown')}")
    if cls in NEVER_CLASSES:
        lines.append("  (never grantable: cps will refuse it)")
    if always:
        lines.append(f"  scope:  always: added to {ALWAYS_FILE}, in force once committed")
    else:
        lines.append(f"  scope:  session {want}, until it ends (or a {SESSION_TTL // 3600}h cap)")
    lines.append("Approve only if the owner wants this class granted.")
    return "ask", "\n".join(lines)


def commit_touches_store(analysis: hooklib.Analysis) -> str | None:
    """A `git commit` while approvals.toml differs from HEAD can put grants in force."""
    if not any(_program(s.argv) == "git" and "commit" in s.argv[1:] for s in analysis.simples):
        return None
    root = _project_root()
    try:
        proc = subprocess.run(
            ["git", "-C", root, "status", "--porcelain", "--", ALWAYS_FILE],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if not proc.stdout.strip():
        return None
    return (
        f"STANDING APPROVALS: {ALWAYS_FILE} has uncommitted changes, and an always grant is "
        "in force once committed. Approve this commit only if the owner wants those grants:\n"
        f"  {proc.stdout.strip()}\n  command: {analysis.command[:TEXT_LIMIT]}"
    )


# -------------------------------------------------------------------- decide


def describe_mcp(call: hooklib.McpCall, tool_input: Any) -> str:
    try:
        payload = json.dumps(tool_input, indent=1, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        payload = repr(tool_input)
    shown, hidden = render_text(payload)
    lines = [
        f"OUTBOUND {call.source.upper()} WRITE via MCP: {call.server} / {call.action}",
        "  payload:",
        hooklib.truncate(shown, TEXT_LIMIT),
    ]
    if hidden:
        lines.append(f"  WARNING: {hidden} invisible/control character(s) shown as \\uXXXX.")
    lines.append("Approve only if the owner has approved this exact payload.")
    return "\n".join(lines)


@dataclass
class Evaluation:
    result: tuple[str, str] | None
    writes: list[WriteFacts] = field(default_factory=list)
    grantable: bool = False


def evaluate_bash(command: str, cwd: str, session_id: str | None = None) -> Evaluation:
    analysis = hooklib.analyze(command, cwd)
    verdict = Verdict()
    cli_simples: set[int] = set()
    index_of = {id(s): i for i, s in enumerate(analysis.simples)}
    writes: list[WriteFacts] = []
    other_asks = 0
    for call in analysis.cli_calls():
        if call.simple is not None:
            cli_simples.add(index_of[id(call.simple)])
        kind = call.kind
        if kind == "write":
            decision, reason, facts = check_write(call, analysis, cwd)
            (verdict.denies if decision == "deny" else verdict.asks).append(reason)
            if facts is not None:
                writes.append(facts)
            elif decision == "ask":
                other_asks += 1
        elif kind in ("dynamic", "unknown"):
            other_asks += 1
            verdict.asks.append(
                f"OUTBOUND {call.source.upper()} CLI CALL WITH "
                f"{'A COMPUTED' if kind == 'dynamic' else 'AN UNKNOWN'} VERB: "
                f"`{call.program} {' '.join(call.args[:2])}`\n"
                "  The verb is not a literal read verb, so this may be a write the hook "
                "cannot preview. Approve only if you know what it runs.\n"
                f"  command: {command[:TEXT_LIMIT]}"
            )
    for simple in analysis.simples:
        args = _cps_args(simple.argv)
        grant = check_grant_command(args, command, session_id) if args is not None else None
        if grant:
            other_asks += 1
            (verdict.denies if grant[0] == "deny" else verdict.asks).append(grant[1])
    reasons = heuristics(analysis, cli_simples)
    if _STORE_MARKER.search(command) and not _only_inspectors(analysis, _STORE_MARKER):
        reasons.append("the command touches the standing-approval store (approvals.toml or state)")
    if reasons:
        other_asks += 1
        verdict.asks.append(
            "POSSIBLE SLACK/CLICKUP WRITE (heuristic) -- the hook cannot see what this sends:\n"
            + "\n".join(f"  - {r}" for r in reasons)
            + f"\n  command: {command[:TEXT_LIMIT]}\n"
            "Approve only if you are sure it does not post to Slack or ClickUp. Writes go "
            "through bin/slack send / bin/clickup comment|status "
            "(.agents/rules/messaging-safety.md)."
        )
    store = commit_touches_store(analysis)
    if store:
        other_asks += 1
        verdict.asks.append(store)
    grantable = bool(writes) and not verdict.denies and not other_asks and analysis.clean
    return Evaluation(verdict.result(), writes, grantable)


def _only_inspectors(analysis: hooklib.Analysis, pattern: re.Pattern[str]) -> bool:
    """The pattern appears only as an argument of programs that read (no redirect into
    it, no `sed -i`, nothing executing code), on a clean parse."""
    if not analysis.clean:
        return False
    for simple in analysis.simples:
        if executors(simple):
            return False
        words = simple.tokens + [r for _, r in simple.redirects] + simple.herestrings
        if not any(pattern.search(w) for w in words):
            continue
        in_place = _program(simple.argv) == "sed" and any(
            a.startswith(("-i", "--in-place")) for a in simple.argv[1:]
        )
        writes = any(">" in op for op, _ in simple.redirects)
        if in_place or writes or not _is_inspector(simple.argv):
            return False
    return True


def decide_bash(command: str, cwd: str) -> tuple[str, str] | None:
    return evaluate_bash(command, cwd).result


def decide(event: dict[str, Any]) -> tuple[str, str] | None:
    """(decision, reason) for this tool call, or None to pass silently."""
    tool_name = event.get("tool_name")
    if not isinstance(tool_name, str):
        return None
    _PROJECT["root"] = hooklib.project_dir(event)
    command = hooklib.bash_command(event)
    if command is not None:
        evaluation = evaluate_bash(command, hooklib.event_cwd(event), _event_session(event))
        if evaluation.result and evaluation.result[0] == "ask" and evaluation.grantable:
            return apply_grants(evaluation.result, evaluation.writes, event)
        return evaluation.result
    mcp = hooklib.classify_mcp(tool_name)
    if mcp is not None and mcp.is_write:
        result = ("ask", describe_mcp(mcp, event.get("tool_input")))
        facts = mcp_facts(mcp, event.get("tool_input"))
        return apply_grants(result, [facts], event) if facts else result
    return None


def end_session(event: dict[str, Any]) -> None:
    """SessionEnd: the session's grants end with it; expired grant files are removed."""
    directory = state_dir()
    session_id = _event_session(event)
    if session_id:
        try:
            os.unlink(os.path.join(directory, session_key(session_id) + ".json"))
        except OSError:
            pass
    now = time.time()
    try:
        names = os.listdir(directory)
    except OSError:
        return
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        ttl = NO_SESSION_TTL if name == NO_SESSION_KEY + ".json" else SESSION_TTL
        try:
            with open(path, encoding="utf-8") as fh:
                grants = json.load(fh)["grants"]
            if not any(session_live(g["granted_at"], g["expires_at"], ttl, now) for g in grants):
                os.unlink(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue  # unreadable files are ignored by the guard anyway


def unjudgeable(event: dict[str, Any]) -> str | None:
    """Why this payload cannot be judged (it is then blocked), or None."""
    tool_name = event.get("tool_name")
    if not isinstance(tool_name, str) or not tool_name:
        return "the payload names no tool"
    if hooklib.SHELL_TOOL.match(tool_name) and hooklib.bash_command(event) is None:
        return f"the {tool_name} call carries no command string"
    return None


def main() -> int:
    event = hooklib.read_event()
    if event is None:
        sys.stderr.write(
            MALFORMED.format(what="stdin is not a hook payload (empty, not JSON, or not an object)")
        )
        return 2
    if (event.get("hook_event_name") or event.get("event")) in SESSION_END:
        try:
            end_session(event)
        except Exception as exc:  # noqa: BLE001 - never break a session's end
            sys.stderr.write(f"outbound_guard: session-end cleanup failed ({exc!r})\n")
        return 0
    try:
        problem = unjudgeable(event)
        if problem:
            sys.stderr.write(MALFORMED.format(what=problem))
            return 2
        runtime = hooklib.runtime(event)
        result = decide(event)
    except Exception:  # noqa: BLE001 - owner ruling: block on crash
        return hooklib.crash("outbound_guard")
    if result:
        return respond(*result, runtime=runtime)
    return 0


if __name__ == "__main__":
    sys.exit(main())
