"""Grok Build renderer (xAI's official CLI; docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/grok.toml and
dispatches on the source name:

- ``.agents/agents``: ``.grok/agents/*.md``. Grok's frontmatter is camelCase and
  has no ``model``; its tool names are not documented, so ``tools`` is dropped.
- ``.agents/rules``: ``.grok/rules/*.md``. Grok loads every rule file always,
  so a glob rule says in its body which files it is for.
- ``.agents/hooks``: ``.grok/hooks/cps.json``. Grok uses Claude's event names and
  maps Claude tool names in matchers itself, so only the command path changes.
- ``.agents/mcp.json``: ``.grok/config.toml`` holding only ``[mcp_servers.*]``
  (the global merge entry reads this one).
- ``.agents`` (the project entry for ``.grok/config.toml``): the same
  ``[mcp_servers.*]`` plus a ``[permission]`` table from ``permissions.json``.
  A project config.toml contributes only ``[mcp_servers]``, ``[plugins]`` and
  ``[permission]`` (docs.x.ai/build/settings/reference), so both live in one file.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness import permissions as perms
from cps_harness.context import RenderContext
from cps_harness.mcp import servers as mcp_servers

# docs.x.ai/build/features/hooks lists all nine contract events.
EVENTS = frozenset(
    {
        "PreToolUse",
        "PostToolUse",
        "UserPromptSubmit",
        "SessionStart",
        "SessionEnd",
        "Stop",
        "SubagentStop",
        "Notification",
        "PreCompact",
    }
)


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Grok adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "rules":
        return _rules(src, ctx)
    if src.name == "hooks":
        return _hooks(src, ctx)
    if src.name == "mcp.json":
        return _config(src, ctx)
    if src.name == ".agents":
        return _project_config(src, ctx)
    raise ValueError(f"grok renderer has no mapping for {src.name!r}")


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


def _md(meta: dict[str, Any], body: str, path: Path, ctx: RenderContext) -> str:
    return frontmatter.join(meta, f"{ctx.header(_rel(path, ctx))}\n{body}")


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new = {"name": meta["name"], "description": meta["description"]}
        out[PurePosixPath(path.name)] = _md(new, body, path, ctx)
    return out


def _rules(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        text = body
        if meta.get("globs") and not meta.get("always"):
            globs = ", ".join(f"`{g}`" for g in meta["globs"])
            text = f"Applies only when working on files matching {globs}.\n\n{body}"
        out[PurePosixPath(path.name)] = _md({"description": meta["description"]}, text, path, ctx)
    return out


def _hooks(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    hooks_json = src / "hooks.json"
    if not hooks_json.is_file():
        return {}
    spec = json.loads(hooks_json.read_text(encoding="utf-8"))
    out: dict[str, list[dict[str, Any]]] = {}
    for hook in spec.get("hooks", []):
        if hook["event"] not in EVENTS:
            continue
        # Contract v1.1 (a): repo-relative in a project, absolute in a global render.
        command = shlex.quote(ctx.source_path(ctx.agents_dir / "hooks" / hook["command"]))
        action: dict[str, Any] = {"type": "command", "command": command}
        if "timeout" in hook:
            action["timeout"] = hook["timeout"]
        group: dict[str, Any] = {}
        if "matcher" in hook:
            group["matcher"] = hook["matcher"]
        group["hooks"] = [action]
        out.setdefault(hook["event"], []).append(group)
    if not out:
        return {}
    return {PurePosixPath("cps.json"): json.dumps({"hooks": out}, indent=2) + "\n"}


def _str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _key(name: str) -> str:
    bare = name.replace("-", "").replace("_", "").isalnum() and name.isascii()
    return name if bare else _str(name)


def _inline(values: dict[str, str]) -> str:
    return "{ " + ", ".join(f"{_key(k)} = {_str(v)}" for k, v in values.items()) + " }"


def _config(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    servers = mcp_servers(src, ctx)
    if not servers:
        return {}
    lines = [ctx.header(_rel(src, ctx), "# {}")]
    for name, server in servers.items():
        lines += ["", f"[mcp_servers.{_key(name)}]"]
        if "url" in server:
            lines.append(f"url = {_str(server['url'])}")
            if server.get("headers"):
                lines.append(f"headers = {_inline(server['headers'])}")
            continue
        lines.append(f"command = {_str(server['command'])}")
        if server.get("args"):
            lines.append("args = [" + ", ".join(_str(a) for a in server["args"]) + "]")
        if server.get("env"):
            lines.append(f"env = {_inline(server['env'])}")
    return {PurePosixPath("config.toml"): "\n".join(lines) + "\n"}


# --------------------------------------------------------------------------- permissions
# docs.x.ai/build/settings/reference (checked 2026-11-27): [permission] with allow,
# ask and deny arrays of rule strings such as Bash(git *), Read(src/**),
# Edit(**/*.rs) and MCPTool(server__*); evaluation order deny > ask > allow.


def _grok_rule(rule: perms.Rule) -> tuple[str | None, str]:
    if rule.is_mcp:
        return f"MCPTool({rule.tool})", ""
    if rule.negated:
        return None, "Grok documents no '!' carve-out; the broader rule stays (stricter)"
    if rule.tool == perms.WEBFETCH:
        return None, "Grok's WebFetch rule syntax is not documented"
    tool = "Edit" if rule.tool == "Write" else rule.tool
    return (tool if rule.match is None else f"{tool}({rule.match})"), ""


def permission_translation(policy: perms.Policy) -> perms.Translation:
    out = perms.Translation()
    for rule in policy.rules:
        native, why = _grok_rule(rule)
        if native is None:
            out.drop(rule, why)
        else:
            out.add(rule.level, rule, native)
    return perms.check_translation(policy, out, "grok")


def _permission_lines(policy: perms.Policy) -> list[str]:
    translation = permission_translation(policy)
    lines = []
    for level in perms.LEVELS:
        natives = list(dict.fromkeys(m.native for m in translation.at(level)))
        if natives:
            lines.append(f"{level} = [")
            lines.extend(f"  {_str(n)}," for n in natives)
            lines.append("]")
    for rule, why in translation.dropped:
        lines.append(f"# not expressible: {rule.level} {rule.claude()} ({why})")
    return lines


def _project_config(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    lines = [ctx.header(_rel(src, ctx), "# {}")]
    mcp = src / "mcp.json"
    if mcp.is_file():
        servers = _config(mcp, ctx).get(PurePosixPath("config.toml"))
        if servers:
            lines += servers.rstrip("\n").split("\n")[1:]  # without its own header
    rules = perms.find(src)
    if rules.is_file():
        body = _permission_lines(perms.load(rules))
        if any(not line.startswith("#") for line in body):
            lines += ["", "[permission]", *body]
    if len(lines) == 1:
        return {}
    return {PurePosixPath("config.toml"): "\n".join(lines) + "\n"}
