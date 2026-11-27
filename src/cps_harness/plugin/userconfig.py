"""Plugin ``userConfig`` from ``.agents/mcp.json`` and ``.env.example``.

The options are the environment variables the MCP servers need, by **name**:
the list is ``x-env-passthrough`` in ``.agents/mcp.json``. Nothing here reads a
value. ``.env.example`` (empty values, committed) only supplies each option's
help text and says which server a variable belongs to.

Schema (https://code.claude.com/docs/en/plugins-reference, "User
configuration", checked 2026-11-27): keys are letters, digits and underscores
and can't start with a digit; each option is a strict object needing ``type``,
``title`` and ``description``; ``sensitive: true`` masks the input and keeps
the value in secure storage. MCP ``env`` reads a saved value as
``${user_config.KEY}``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PASSTHROUGH_KEY = "x-env-passthrough"

_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=")
_SECTION = re.compile(r"^#\s*---\s*(.*?)\s*$")
_SENSITIVE = ("_TOKEN", "_SECRET", "_KEY", "_PASSWORD")


@dataclass(frozen=True)
class EnvVar:
    """One variable as ``.env.example`` documents it."""

    name: str
    section: str = ""
    help: str = ""


@dataclass
class EnvExample:
    variables: dict[str, EnvVar] = field(default_factory=dict)


def parse_env_example(text: str) -> EnvExample:
    """Read names, ``# --- <section>`` headers and the comment block above each name.

    Values are ignored on purpose: a ``.env.example`` should hold none, and the
    plugin must never carry one.
    """
    out = EnvExample()
    section = ""
    comments: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        header = _SECTION.match(line)
        if header:
            section = header.group(1).rstrip(".")
            comments = []
            continue
        if line.startswith("#"):
            comments.append(line.lstrip("#").strip())
            continue
        match = _ASSIGN.match(line)
        if match:
            name = match.group(1)
            help_text = " ".join(c for c in comments if c)
            out.variables.setdefault(name, EnvVar(name, section, help_text))
        comments = []
    return out


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def servers_for(var: str, servers: list[str], example: EnvExample) -> list[str]:
    """Which servers get ``var``: those named in the variable or in its
    ``.env.example`` section. A variable that names no server goes to all of
    them (for example ``HARNESS_ENV_FILE``)."""
    documented = example.variables.get(var)
    haystack = _norm(var) + " " + _norm(documented.section if documented else "")
    matched = [s for s in servers if _norm(s) and _norm(s) in haystack]
    return matched or list(servers)


def is_sensitive(var: str) -> bool:
    return var.upper().endswith(_SENSITIVE)


def option(var: str, example: EnvExample) -> dict[str, Any]:
    documented = example.variables.get(var)
    description = (documented.help if documented else "") or (
        f"Value for the {var} environment variable of the plugin's MCP servers."
    )
    spec: dict[str, Any] = {"type": "string", "title": var, "description": description}
    if is_sensitive(var):
        spec["sensitive"] = True
    return spec


def passthrough(mcp: dict[str, Any]) -> list[str]:
    names = mcp.get(PASSTHROUGH_KEY) or []
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError(f".agents/mcp.json: {PASSTHROUGH_KEY} must be a list of names")
    bad = [n for n in names if not _KEY.match(n)]
    if bad:
        raise ValueError(f".agents/mcp.json: not a valid userConfig key: {', '.join(bad)}")
    return list(dict.fromkeys(names))


def build(mcp: dict[str, Any], env_example: Path | None) -> tuple[dict[str, Any], dict[str, dict]]:
    """Return (userConfig, {server: env additions}).

    ``env additions`` maps each variable to ``${user_config.<VAR>}``.
    """
    names = passthrough(mcp)
    text = env_example.read_text(encoding="utf-8") if env_example and env_example.is_file() else ""
    example = parse_env_example(text)
    servers = sorted(mcp.get("mcpServers", {}))
    user_config = {var: option(var, example) for var in names}
    env: dict[str, dict[str, str]] = {s: {} for s in servers}
    for var in names:
        for server in servers_for(var, servers, example):
            env[server][var] = "${user_config." + var + "}"
    return user_config, env
