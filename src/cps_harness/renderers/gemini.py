"""Gemini CLI renderer (docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/gemini.toml and
dispatches on the source name:

- ``.agents/agents``: subagents for ``.gemini/agents/*.md``. Claude tool names
  become Gemini tool names. ``model`` is dropped, so the agent inherits.
- ``.agents/commands``: ``.gemini/commands/*.toml``. ``$ARGUMENTS`` becomes
  ``{{args}}``.
- ``.agents`` (the folder itself): ``.gemini/settings.json`` with ``mcpServers``
  from ``mcp.json`` and ``hooks`` from ``hooks/hooks.json``. Both live in the one
  settings file, so this entry reads two sources.
- ``.agents/permissions.json``: ``~/.gemini/policies/cps.toml``, policy-engine
  ``[[rule]]`` tables (docs/permissions.md). Global only: the workspace policy
  tier is documented as disabled.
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

# docs/tools/file-system.md, shell.md, web-fetch.md, web-search.md (gemini-cli main).
TOOLS: dict[str, str] = {
    "Bash": "run_shell_command",
    "Read": "read_file",
    "Write": "write_file",
    "Edit": "replace",
    "MultiEdit": "replace",
    "Glob": "glob",
    "Grep": "grep_search",
    "LS": "list_directory",
    "WebFetch": "web_fetch",
    "WebSearch": "google_web_search",
}

# docs/hooks/index.md. SubagentStop has no Gemini equivalent.
EVENTS: dict[str, str] = {
    "PreToolUse": "BeforeTool",
    "PostToolUse": "AfterTool",
    "UserPromptSubmit": "BeforeAgent",
    "Stop": "AfterAgent",
    "SessionStart": "SessionStart",
    "SessionEnd": "SessionEnd",
    "Notification": "Notification",
    "PreCompact": "PreCompress",
}
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Gemini adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "commands":
        return _commands(src, ctx)
    if src.name == ".agents":
        return _settings(src, ctx)
    if src.name == perms.FILE_NAME:
        return _policy_file(src, ctx)
    raise ValueError(f"gemini renderer has no mapping for {src.name!r}")


def _rel(path: Path, ctx: RenderContext) -> str:
    try:
        return path.relative_to(ctx.repo_root).as_posix()
    except ValueError:
        return PurePosixPath(".agents", path.relative_to(ctx.agents_dir).as_posix()).as_posix()


def _markdown_items(src: Path) -> list[tuple[Path, dict[str, Any], str]]:
    items = []
    for path in sorted(src.glob("*.md")):
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
        if meta:
            items.append((path, meta, body))
    return items


def _tools(names: list[str]) -> list[str]:
    """Translate, keeping order. A name with no mapping is dropped (narrower, never wider)."""
    out: list[str] = []
    for name in names:
        mapped = TOOLS.get(name)
        if mapped and mapped not in out:
            out.append(mapped)
    return out


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new: dict[str, Any] = {"name": meta["name"], "description": meta["description"]}
        if "tools" in meta:
            new["tools"] = _tools(meta["tools"])
        header = ctx.header(_rel(path, ctx))
        out[PurePosixPath(path.name)] = frontmatter.join(new, f"{header}\n{body}")
    return out


def _toml_multiline(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return f'"""\n{escaped}"""'


def _commands(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        prompt = body.replace("$ARGUMENTS", "{{args}}")
        lines = [
            ctx.header(_rel(path, ctx), "# {}"),
            f"description = {json.dumps(meta['description'], ensure_ascii=False)}",
            f"prompt = {_toml_multiline(prompt)}",
            "",
        ]
        out[PurePosixPath(f"{path.stem}.toml")] = "\n".join(lines)
    return out


def _matcher(matcher: str) -> str:
    """Translate a plain ``A|B`` list of Claude tool names. Anything else passes through."""
    parts = matcher.split("|")
    if all(p in TOOLS for p in parts):
        return "|".join(dict.fromkeys(TOOLS[p] for p in parts))
    return _closed_matcher(matcher)


def _closed_matcher(matcher: str) -> str:
    """A regex over a closed set of names (the shell guards' matcher) becomes the
    same set in Gemini tool names, anchored; anything else passes through unchanged."""
    names = hookmap.tool_names(matcher, TOOLS)
    return matcher if names is None else hookmap.anchored(names)


def _hook_command(command: str, ctx: RenderContext) -> str:
    """Contract v1.1 (a): a project hook names its script under $GEMINI_PROJECT_DIR,
    which Gemini CLI sets for every hook; a global one uses the absolute path."""
    path = ctx.source_path(ctx.agents_dir / "hooks" / command)
    if ctx.scope == "global":
        return shlex.quote(path)
    return f'"$GEMINI_PROJECT_DIR"/{shlex.quote(path)}'


def _hooks(hooks_json: Path, ctx: RenderContext) -> dict[str, list[dict[str, Any]]]:
    spec = json.loads(hooks_json.read_text(encoding="utf-8"))
    out: dict[str, list[dict[str, Any]]] = {}
    for hook in spec.get("hooks", []):
        event = EVENTS.get(hook["event"])
        if event is None:
            continue
        command = _hook_command(hook["command"], ctx)
        action: dict[str, Any] = {"type": "command", "command": command}
        if "timeout" in hook:
            action["timeout"] = int(hook["timeout"] * 1000)  # Gemini wants milliseconds
        group: dict[str, Any] = {}
        if "matcher" in hook and hook["event"] in TOOL_EVENTS:
            group["matcher"] = _matcher(hook["matcher"])
        group["hooks"] = [action]
        out.setdefault(event, []).append(group)
    return out


def _server(server: dict[str, Any]) -> dict[str, Any]:
    """Gemini infers the transport from command, url (SSE) or httpUrl, and rejects "type"."""
    out = {k: v for k, v in server.items() if k != "type"}
    if server.get("type") in {"http", "streamable-http"} and "url" in out:
        out["httpUrl"] = out.pop("url")
    return out


def _settings(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    settings: dict[str, Any] = {}
    mcp = src / "mcp.json"
    if mcp.is_file():
        servers = mcp_servers(mcp, ctx)
        # Gemini infers the transport from command/url/httpUrl and rejects "type".
        settings["mcpServers"] = {name: _server(server) for name, server in servers.items()}
    hooks_json = src / "hooks" / "hooks.json"
    if hooks_json.is_file():
        hooks = _hooks(hooks_json, ctx)
        if hooks:
            settings["hooks"] = hooks
    if not settings:
        return {}
    return {PurePosixPath("settings.json"): json.dumps(settings, indent=2) + "\n"}


# --------------------------------------------------------------------------- permissions
# docs/reference/policy-engine.md (gemini-cli main, checked 2026-11-27): [[rule]]
# with toolName, mcpName, commandPrefix, commandRegex or argsPattern, decision
# allow / deny / ask_user and priority 0-999; the highest priority that matches
# wins. Patterns are RE2 over the arguments as stable JSON, where each top-level
# argument starts with \x00; commandRegex becomes \x00"command":"(?:<regex>)
# (packages/core/src/policy/utils.ts buildArgsPatterns).
DECISIONS: dict[str, str] = {"allow": "allow", "ask": "ask_user", "deny": "deny"}
#: Higher wins, so deny > ask > allow inside cps.toml as in Claude Code.
PRIORITIES: dict[str, int] = {"allow": 100, "ask": 500, "deny": 900}
POLICY_FILE = "cps.toml"
FILE_TOOL_NAMES: dict[str, list[str]] = {
    "Read": ["read_file"],
    "Edit": ["write_file", "replace"],
    "Write": ["write_file", "replace"],
}
#: The body of a JSON string: any char but a quote or backslash, or an escape.
_JSON_CHARS = r'(?:[^"\\]|\\.)*'
_RE2_SPECIAL = re.compile(r"([\\.^$|?*+()\[\]{}])")


def _re2_literal(text: str) -> str:
    """``text`` as it appears inside a JSON string, escaped for RE2."""
    encoded = json.dumps(text, ensure_ascii=False)[1:-1]
    return _RE2_SPECIAL.sub(r"\\\1", encoded)


def command_regex(match: str) -> str:
    """A Claude Code Bash pattern as a Gemini ``commandRegex``, anchored at both ends.

    ``*`` is any run of JSON-string characters; a trailing `` *`` that is the only
    wildcard also matches the bare command, as in Claude Code. The closing quote
    of the ``command`` value anchors the end."""
    if match.endswith(" *") and match.count("*") == 1:
        return _re2_literal(match[:-2]) + rf'(?: {_JSON_CHARS})?"'
    return _JSON_CHARS.join(_re2_literal(part) for part in match.split("*")) + '"'


def _path_regex(glob: str) -> str:
    """A gitignore glob as RE2 over a JSON-encoded path: ``**`` crosses folders,
    ``*`` and ``?`` stay inside one."""
    out = []
    i = 0
    while i < len(glob):
        if glob.startswith("**", i):
            out.append(r'[^"]*')
            i += 2
        elif glob[i] == "*":
            out.append(r'[^"/]*')
            i += 1
        elif glob[i] == "?":
            out.append(r'[^"/]')
            i += 1
        else:
            out.append(_re2_literal(glob[i]))
            i += 1
    return "".join(out)


def _file_rule(rule: perms.Rule) -> tuple[dict[str, Any] | None, str]:
    if rule.negated:
        return None, "the policy engine has no '!' carve-out; the broader rule stays (stricter)"
    glob = rule.match or "**"
    any_depth = glob.startswith("**/") or "/" not in glob
    if not any_depth and rule.level == "allow":
        return None, "file_path may be absolute, so a rooted allow can't be anchored"
    body = _path_regex(glob.removeprefix("**/"))
    pattern = rf'\x00"file_path":"(?:[^"]*/)?{body}"'
    return {"toolName": FILE_TOOL_NAMES[rule.tool], "argsPattern": pattern}, ""


def _policy_fields(rule: perms.Rule) -> tuple[dict[str, Any] | None, str]:
    if rule.is_mcp:
        fields: dict[str, Any] = {"mcpName": rule.server}
        if rule.mcp_tool != "*":
            fields["toolName"] = rule.mcp_tool
        return fields, ""
    if rule.tool == perms.BASH:
        shape = perms.bash_shape(rule.match)
        fields = {"toolName": "run_shell_command"}
        if shape.kind == "prefix":
            fields["commandPrefix"] = " ".join(shape.words)
        elif shape.kind != "any":
            assert rule.match is not None
            fields["commandRegex"] = command_regex(rule.match)
        return fields, ""
    if rule.tool == perms.WEBFETCH:
        return None, "web_fetch takes a prompt with URLs, not a domain argument"
    return _file_rule(rule)


def permission_translation(policy: perms.Policy) -> perms.Translation:
    out = perms.Translation()
    for rule in policy.rules:
        fields, why = _policy_fields(rule)
        if fields is None:
            out.drop(rule, why)
        else:
            out.add(rule.level, rule, json.dumps(fields, sort_keys=True))
    return perms.check_translation(policy, out, "gemini")


def _toml(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def _policy_file(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    translation = permission_translation(perms.load(src))
    if not translation.mapped:
        return {}
    lines = [ctx.header(_rel(src, ctx), "# {}")]
    for m in translation.mapped:
        fields = json.loads(m.native)
        lines += ["", f"# {m.rule.level}: {m.rule.claude()}", "[[rule]]"]
        for key in ("mcpName", "toolName", "commandPrefix", "commandRegex", "argsPattern"):
            if key in fields:
                lines.append(f"{key} = {_toml(fields[key])}")
        lines.append(f"decision = {_toml(DECISIONS[m.level])}")
        lines.append(f"priority = {PRIORITIES[m.level]}")
        if m.level == "deny":
            lines.append(f"denyMessage = {_toml(m.rule.reason)}")
    for rule, why in translation.dropped:
        lines.append(f"# not expressible: {rule.level} {rule.claude()} ({why})")
    return {PurePosixPath(POLICY_FILE): "\n".join(lines) + "\n"}
