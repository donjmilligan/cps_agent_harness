"""OpenAI Codex CLI renderer (docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/codex.toml and
dispatches on the source name:

- ``.agents/agents``: one standalone TOML custom agent per file
  (``name``, ``description``, ``developer_instructions``). The model tier becomes
  ``model_reasoning_effort``; ``model`` is left to Codex, so no vendor ID is pinned.
  ``tools`` is dropped: Codex restricts features, not individual tools.
- ``.agents/hooks/hooks.json``: ``.codex/hooks.json``, in the Claude-like nested shape.
- ``.agents/mcp.json``: ``[mcp_servers.<name>]`` tables for ``.codex/config.toml``.
- ``.agents/permissions.json``: ``.codex/rules/cps.rules``, one Starlark
  ``prefix_rule`` per Bash rule Codex can express (docs/permissions.md).
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter, hookmap
from cps_harness import permissions as perms
from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

# https://learn.chatgpt.com/docs/agent-configuration/subagents: model_reasoning_effort
# takes low, medium, high, xhigh, max or ultra when the model supports it.
TIERS: dict[str, str] = {"fast": "low", "balanced": "medium", "deep": "high"}

# https://learn.chatgpt.com/docs/hooks: Codex has no Notification event.
HOOK_EVENTS = frozenset(
    {
        "PreToolUse",
        "PostToolUse",
        "UserPromptSubmit",
        "SessionStart",
        "Stop",
        "SubagentStop",
        "PreCompact",
        "SessionEnd",
    }
)
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
# Claude edits files with Edit/Write/MultiEdit; Codex does it with apply_patch.
TOOL_NAMES: dict[str, str] = {
    "Edit": "apply_patch",
    "Write": "apply_patch",
    "MultiEdit": "apply_patch",
}

_PLAIN_MATCHER = re.compile(r"^[A-Za-z0-9_]+(\|[A-Za-z0-9_]+)*$")
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_ENV_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_BEARER = re.compile(r"^Bearer \$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Codex adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "hooks.json":
        return _hooks(src, ctx)
    if src.name == "mcp.json":
        return _mcp(src, ctx)
    if src.name == perms.FILE_NAME:
        return _rules_file(src, ctx)
    raise ValueError(f"codex renderer has no mapping for {src.name!r}")


def _rel(path: Path, ctx: RenderContext) -> str:
    try:
        return path.relative_to(ctx.repo_root).as_posix()
    except ValueError:
        return PurePosixPath(".agents", path.relative_to(ctx.agents_dir).as_posix()).as_posix()


# --- TOML emitting (stdlib has a reader only) ---------------------------------------


def toml_str(value: str) -> str:
    """A TOML string. Multi-line text becomes a literal block when it can."""
    if "\n" in value and "'''" not in value and not value.endswith("'"):
        return f"'''\n{value}'''"
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def toml_key(key: str) -> str:
    return key if _BARE_KEY.match(key) else json.dumps(key, ensure_ascii=False)


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        return toml_str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        inner = ", ".join(f"{toml_key(str(k))} = {toml_value(v)}" for k, v in value.items())
        return "{ " + inner + " }" if inner else "{}"
    raise TypeError(f"cannot write {type(value).__name__} as TOML")


# --- agents ---------------------------------------------------------------------------


def map_model(value: Any) -> str | None:
    """Map a contract model value to model_reasoning_effort. None means: inherit."""
    if value is None or value == "inherit":
        return None
    if value in TIERS:
        return TIERS[value]
    raise ValueError(f"model must be inherit, fast, balanced or deep, not {value!r}")


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path in sorted(src.glob("*.md")):
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
        if not meta:
            continue  # a README or other doc, not an agent
        if meta.get("name") != path.stem:
            raise ValueError(f"{_rel(path, ctx)}: name must equal the file stem")
        lines = [ctx.header(_rel(path, ctx), "# {}")]
        lines.append(f"name = {toml_str(meta['name'])}")
        lines.append(f"description = {toml_str(str(meta['description']).strip())}")
        effort = map_model(meta.get("model"))
        if effort is not None:
            lines.append(f"model_reasoning_effort = {toml_str(effort)}")
        lines.append(f"developer_instructions = {toml_str(body)}")
        out[PurePosixPath(f"{path.stem}.toml")] = "\n".join(lines) + "\n"
    return out


# --- hooks ----------------------------------------------------------------------------


def map_matcher(event: str, matcher: str | None) -> str | None:
    """Claude matches plain names exactly; Codex matchers are unanchored regexes."""
    if not matcher or matcher == "*":
        return None
    if event in TOOL_EVENTS and _PLAIN_MATCHER.match(matcher):
        names = list(dict.fromkeys(TOOL_NAMES.get(n, n) for n in matcher.split("|")))
        return "^(?:" + "|".join(names) + ")$"
    if event in TOOL_EVENTS:
        return _closed_matcher(matcher)
    return matcher


def _closed_matcher(matcher: str) -> str:
    """A regex over a closed set of names (the shell guards' matcher) becomes the
    same set in Codex tool names, anchored; anything else passes through unchanged."""
    names = hookmap.tool_names(matcher, TOOL_NAMES)
    return matcher if names is None else "^(?:" + "|".join(names) + ")$"


#: Set on every rendered command: the hooks then answer in Codex's protocol (no
#: "ask"), whatever the payload carries. See ``hooklib.runtime``.
RUNTIME_ENV = "CPS_HOOK_RUNTIME=codex"


def _with_runtime(command: str) -> str:
    return f"{RUNTIME_ENV} {command}"


def _hooks(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    # https://learn.chatgpt.com/docs/hooks: hooks run in the session cwd, which may be
    # a subdirectory, so scripts resolve from the git root as the docs advise.
    spec = json.loads(src.read_text(encoding="utf-8"))
    hooks_dir = _rel(src.parent, ctx)
    events: dict[str, list[dict[str, Any]]] = {}
    for entry in spec.get("hooks", []):
        event = entry["event"]
        if event not in HOOK_EVENTS:
            continue  # listed under `unsupported` in adapters/codex.toml
        if ctx.scope == "global":  # contract v1.1 (a): ~/.codex/hooks.json, absolute paths
            command = shlex.quote(ctx.source_path(src.parent / entry["command"]))
        else:
            command = f'"$(git rev-parse --show-toplevel)"/{hooks_dir}/{entry["command"]}'
        handler: dict[str, Any] = {"type": "command", "command": _with_runtime(command)}
        if "timeout" in entry:
            handler["timeout"] = entry["timeout"]
        group: dict[str, Any] = {}
        matcher = map_matcher(event, entry.get("matcher"))
        if matcher is not None:
            group["matcher"] = matcher
        group["hooks"] = [handler]
        events.setdefault(event, []).append(group)
    return {PurePosixPath("hooks.json"): json.dumps({"hooks": events}, indent=2) + "\n"}


# --- MCP ------------------------------------------------------------------------------


def _server_table(name: str, server: dict[str, Any]) -> list[str]:
    kind = server.get("type") or ("stdio" if "command" in server else "http")
    lines = [f"[mcp_servers.{toml_key(name)}]"]
    if kind in {"stdio", "local"}:
        lines.append(f"command = {toml_str(server['command'])}")
        if server.get("args"):
            lines.append(f"args = {toml_value(list(server['args']))}")
        env: dict[str, str] = {}
        forwarded: list[str] = []
        for key, value in (server.get("env") or {}).items():
            ref = _ENV_REF.match(str(value))
            if ref and ref.group(1) == key:
                forwarded.append(key)  # "${KEY}" means: pass the caller's KEY through
            else:
                env[key] = str(value)
        if env:
            lines.append(f"env = {toml_value(env)}")
        if forwarded:
            lines.append(f"env_vars = {toml_value(forwarded)}")
        if server.get("cwd"):
            lines.append(f"cwd = {toml_str(server['cwd'])}")
        return lines
    if kind in {"http", "streamable-http"}:
        lines.append(f"url = {toml_str(server['url'])}")
        headers = dict(server.get("headers") or {})
        bearer = _BEARER.match(str(headers.get("Authorization", "")))
        if bearer:
            headers.pop("Authorization")
            lines.append(f"bearer_token_env_var = {toml_str(bearer.group(1))}")
        if headers:
            lines.append(f"http_headers = {toml_value(headers)}")
        return lines
    return [f"# skipped {name}: Codex supports stdio and streamable HTTP, not {kind!r}"]


def _mcp(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    # https://learn.chatgpt.com/docs/extend/mcp: [mcp_servers.<name>] in config.toml.
    servers = mcp_servers(src, ctx)
    lines = [ctx.header(_rel(src, ctx), "# {}")]
    for name, server in servers.items():
        lines.append("")
        lines.extend(_server_table(name, server))
    return {PurePosixPath("config.toml"): "\n".join(lines) + "\n"}


# --- permissions ----------------------------------------------------------------------

# https://learn.chatgpt.com/docs/agent-configuration/rules (checked 2026-11-27):
# prefix_rule(pattern, decision, justification); decision is allow, prompt or
# forbidden, and the most restrictive matching rule wins.
DECISIONS: dict[str, str] = {"allow": "allow", "ask": "prompt", "deny": "forbidden"}
RULES_FILE = "cps.rules"


def permission_translation(policy: perms.Policy) -> perms.Translation:
    """Bash rules whose pattern is a literal prefix become ``prefix_rule``s.

    A ``pattern`` is a list of literal words matched as a prefix of the command,
    so:

    * ``git push *`` -> ``["git", "push"]`` at any level;
    * an exact command (no ``*``) also matches longer commands in Codex: kept for
      ask and deny (stricter), dropped for allow (it would approve more);
    * any other wildcard (``git push * --force*``, ``curl *host*``) is dropped;
    * Read, Edit, Write, WebFetch and MCP rules are dropped: Codex rules cover
      shell commands only.
    """
    out = perms.Translation()
    for rule in policy.rules:
        if rule.tool != perms.BASH:
            out.drop(rule, "Codex rules cover shell commands only")
            continue
        shape = perms.bash_shape(rule.match)
        if shape.kind == "any":
            out.drop(rule, "a whole-tool Bash rule has no Codex prefix")
        elif shape.kind == "glob":
            out.drop(rule, "a wildcard inside the pattern has no Codex prefix form")
        elif shape.kind == "exact" and rule.level == "allow":
            out.drop(rule, "an exact allow would approve longer commands as a Codex prefix")
        else:
            out.add(rule.level, rule, json.dumps(list(shape.words)))
    return perms.check_translation(policy, out, "codex")


def _rules_file(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    policy = perms.load(src)
    translation = permission_translation(policy)
    lines = [ctx.header(_rel(src, ctx), "# {}")]
    for m in translation.mapped:
        lines += [
            "",
            f"# {m.rule.level}: {m.rule.claude()}",
            "prefix_rule(",
            f"    pattern = {m.native},",
            f"    decision = {json.dumps(DECISIONS[m.level])},",
            f"    justification = {json.dumps(m.rule.reason, ensure_ascii=False)},",
            ")",
        ]
    for rule, why in translation.dropped:
        lines.append(f"# not expressible: {rule.level} {rule.claude()} ({why})")
    if not translation.mapped:
        return {}
    return {PurePosixPath(RULES_FILE): "\n".join(lines) + "\n"}
