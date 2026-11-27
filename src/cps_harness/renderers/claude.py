"""Claude Code renderer (docs/adapter-contract.md section 3).

One ``render`` serves every ``kind = "render"`` entry in adapters/claude.toml and
dispatches on the source name:

- ``.agents/agents``: subagents. The contract's model tier becomes a Claude alias.
- ``.agents/rules``: rules for ``.claude/rules``. ``globs`` becomes ``paths``.
- ``.agents/hooks/hooks.json``: a settings fragment holding only ``hooks``.
  Claude Code reads hooks only from settings files, and ``.claude/settings.json``
  is hand-edited, so cps writes ``settings.cps.json`` beside it instead.
- ``.agents`` (the project entry for ``settings.cps.json``): that fragment with
  ``hooks`` from ``hooks/hooks.json`` plus ``permissions`` from ``permissions.json``
  (docs/permissions.md). Claude Code is the source spelling, so every rule maps
  one to one.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from cps_harness import frontmatter
from cps_harness import permissions as perms
from cps_harness.context import RenderContext

# https://code.claude.com/docs/en/sub-agents: model accepts sonnet, opus, haiku,
# a full model ID, or inherit.
TIERS: dict[str, str] = {"fast": "haiku", "balanced": "sonnet", "deep": "opus"}

SETTINGS_FRAGMENT = "settings.cps.json"


def render(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Return {path under target: text} for one source of the Claude adapter."""
    if src.name == "agents":
        return _agents(src, ctx)
    if src.name == "rules":
        return _rules(src, ctx)
    if src.name == "hooks.json":
        return _hooks(src, ctx)
    if src.name == ".agents":
        return _settings_fragment(src, ctx)
    raise ValueError(f"claude renderer has no mapping for {src.name!r}")


def _rel(path: Path, ctx: RenderContext) -> str:
    try:
        return path.relative_to(ctx.repo_root).as_posix()
    except ValueError:
        return PurePosixPath(".agents", path.relative_to(ctx.agents_dir).as_posix()).as_posix()


def _with_header(meta: dict[str, Any], body: str, header: str) -> str:
    """Put the generated header after the frontmatter (contract section 3)."""
    return frontmatter.join(meta, f"{header}\n{body}")


def _markdown_items(src: Path) -> list[tuple[Path, dict[str, Any], str]]:
    """Each *.md file with frontmatter, sorted. Files without frontmatter are docs."""
    items = []
    for path in sorted(src.glob("*.md")):
        meta, body = frontmatter.split(path.read_text(encoding="utf-8"))
        if meta:
            items.append((path, meta, body))
    return items


def map_model(value: Any) -> str | None:
    """Map a contract model value to Claude's. None means: leave the field out."""
    if value is None:
        return None
    if value == "inherit":
        return "inherit"
    if value in TIERS:
        return TIERS[value]
    raise ValueError(f"model must be inherit, fast, balanced or deep, not {value!r}")


def _agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        if meta.get("name") != path.stem:
            raise ValueError(f"{_rel(path, ctx)}: name must equal the file stem")
        new = dict(meta)  # Claude understands the contract fields; pass the rest through.
        model = map_model(new.pop("model", None))
        if model is not None:
            new["model"] = model
        out[PurePosixPath(path.name)] = _with_header(new, body, ctx.header(_rel(path, ctx)))
    return out


def _globs(meta: dict[str, Any]) -> list[str]:
    globs = meta.get("globs") or []
    if isinstance(globs, str):
        globs = [g.strip() for g in globs.split(",") if g.strip()]
    return [str(g) for g in globs]


def rule_frontmatter(meta: dict[str, Any]) -> dict[str, Any]:
    """The Claude frontmatter for one contract rule: ``globs`` become ``paths``.

    https://code.claude.com/docs/en/memory: `paths` is the only field Claude reads
    from a rule. A rule without `paths` loads at launch, so `always: true` drops it.
    Skills read `paths` the same way (https://code.claude.com/docs/en/skills).
    """
    globs = _globs(meta)
    new: dict[str, Any] = {}
    if globs and not meta.get("always", False):
        new["paths"] = globs
    return new


def _rules(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    out: dict[PurePosixPath, str] = {}
    for path, meta, body in _markdown_items(src):
        new = rule_frontmatter(meta)
        out[PurePosixPath(path.name)] = _with_header(new, body, ctx.header(_rel(path, ctx)))
    return out


def markdown_items(src: Path) -> list[tuple[Path, dict[str, Any], str]]:
    """Public alias of the frontmatter scan, for the plugin emitter."""
    return _markdown_items(src)


def agents(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """Render ``.agents/agents`` as Claude subagents (public, for the plugin emitter)."""
    return _agents(src, ctx)


HOOK_KEYS = frozenset({"event", "matcher", "command", "timeout"})


def hook_command(script: str, *, python: bool) -> str:
    """Shell-form command for one hook script.

    The whole path is double-quoted, so a root variable that expands to a path
    with spaces (``${CLAUDE_PROJECT_DIR}``, ``${CLAUDE_PLUGIN_ROOT}``) stays one
    shell word.
    """
    quoted = f'"{script}"'
    return f"python3 {quoted}" if python else quoted


def _hook_command(src: Path, entry: dict[str, Any], ctx: RenderContext) -> str:
    script = ctx.source_path(src.parent / entry["command"])
    if ctx.scope == "project":
        script = "${CLAUDE_PROJECT_DIR}/" + script
    return hook_command(script, python=entry["command"].endswith(".py"))


def _hooks(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    # Contract v1.1 (a): a project render names scripts under ${CLAUDE_PROJECT_DIR};
    # a global one (not wired in adapters/claude.toml) would use absolute paths.
    spec = json.loads(src.read_text(encoding="utf-8"))
    events = hook_events(spec, lambda entry: _hook_command(src, entry, ctx))
    text = json.dumps({"hooks": events}, indent=2) + "\n"
    return {PurePosixPath(SETTINGS_FRAGMENT): text}


def hook_events(
    spec: dict[str, Any], command: Callable[[dict[str, Any]], str]
) -> dict[str, list[dict[str, Any]]]:
    """Map a contract hooks.json to Claude's ``event -> [{matcher, hooks: [handler]}]``.

    https://code.claude.com/docs/en/hooks. Every contract event exists in Claude
    Code, and matchers use Claude spelling. ``command(entry)`` gives each
    handler's command. Extra keys on an entry (contract v1.1 g), such as
    onFailure, pass through to the handler.
    """
    events: dict[str, list[dict[str, Any]]] = {}
    for entry in spec.get("hooks", []):
        handler: dict[str, Any] = {"type": "command", "command": command(entry)}
        if "timeout" in entry:
            handler["timeout"] = entry["timeout"]
        for key, value in entry.items():
            if key not in HOOK_KEYS:
                handler[key] = value
        group: dict[str, Any] = {}
        if entry.get("matcher"):
            group["matcher"] = entry["matcher"]
        group["hooks"] = [handler]
        events.setdefault(entry["event"], []).append(group)
    return events


# --------------------------------------------------------------------------- permissions


def permission_translation(policy: perms.Policy) -> perms.Translation:
    """Every rule at its own level, in Claude Code's string form.

    https://code.claude.com/docs/en/permissions: rules are evaluated deny, then
    ask, then allow; Bash patterns, gitignore paths with ``!`` carve-outs,
    ``WebFetch(domain:...)`` and ``mcp__<server>__<tool>`` (``mcp__<server>__*``)
    are all native, so nothing is lossy."""
    out = perms.Translation()
    for rule in policy.rules:
        out.add(rule.level, rule, rule.claude())
    return perms.check_translation(policy, out, "claude")


def permission_block(policy: perms.Policy) -> dict[str, list[str]]:
    """``{"allow": [...], "ask": [...], "deny": [...]}``, empty levels left out."""
    translation = permission_translation(policy)
    block: dict[str, list[str]] = {}
    for level in perms.LEVELS:
        natives = [m.native for m in translation.at(level)]
        if natives:
            block[level] = natives
    return block


def _settings_fragment(src: Path, ctx: RenderContext) -> dict[PurePosixPath, str]:
    """``settings.cps.json``: the hooks fragment plus the permission rules.

    Both live in one file so one ``claude --settings .claude/settings.cps.json``
    loads them; Claude Code merges permission lists across settings sources."""
    doc: dict[str, Any] = {}
    hooks_json = src / "hooks" / "hooks.json"
    if hooks_json.is_file():
        doc.update(json.loads(_hooks(hooks_json, ctx)[PurePosixPath(SETTINGS_FRAGMENT)]))
    rules = perms.find(src)
    if rules.is_file():
        block = permission_block(perms.load(rules))
        if block:
            doc["permissions"] = block
    if not doc:
        return {}
    return {PurePosixPath(SETTINGS_FRAGMENT): json.dumps(doc, indent=2) + "\n"}
