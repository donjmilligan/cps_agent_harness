"""Plugin and marketplace names, checked before anything is written.

Rules from https://code.claude.com/docs/en/plugins-reference ("name") and
https://code.claude.com/docs/en/plugins/marketplace-reference ("Reserved
names", "Top-level fields"), checked 2026-11-27. ``claude plugin validate``
remains the authority; these checks only stop a build that it would fail.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

PLUGIN_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MARKETPLACE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

RESERVED_PLUGIN_PREFIXES = ("claude-", "anthropic-", "anthropics-", "cc-plugin-")
RESERVED_PLUGIN_NAMES = frozenset(
    {"claude", "anthropic", "anthropics", "claude-code", "claude-mods"}
)
RESERVED_MARKETPLACE_NAMES = frozenset(
    {
        "claude-code-marketplace",
        "claude-code-plugins",
        "claude-plugins-official",
        "anthropic-marketplace",
        "anthropic-plugins",
        "agent-skills",
        "anthropic-agent-skills",
        "life-sciences",
        "knowledge-work-plugins",
        "claude-for-legal",
        "claude-for-financial-services",
        "financial-services-plugins",
        "first-party-plugins",
        "claude-tag-plugins",
        "claude-community",
        "claude-plugins-community",
        "healthcare",
        "anthropic-plugin-directory",
        "claude-plugin-directory",
        "inline",
        "builtin",
        "skills-dir",
        "synced",
        "claude-plugin-test",
    }
)


class PluginNameError(ValueError):
    """A name Claude Code would refuse."""


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def check_plugin(name: str) -> str:
    if not PLUGIN_NAME.match(name):
        raise PluginNameError(
            f"plugin name {name!r} must be kebab-case (a-z, 0-9 and single hyphens)"
        )
    tokens = name.split("-")
    if (
        name in RESERVED_PLUGIN_NAMES
        or name.startswith(RESERVED_PLUGIN_PREFIXES)
        or ("official" in tokens and ({"claude", "anthropic"} & set(tokens)))
    ):
        raise PluginNameError(
            f"plugin name {name!r} is reserved: it passes as one of Anthropic's own"
        )
    return name


def check_marketplace(name: str) -> str:
    if not MARKETPLACE_NAME.match(name) or ".." in name:
        raise PluginNameError(
            f"marketplace name {name!r} may use only letters, digits, '.', '_' and '-', "
            "starting with a letter or digit"
        )
    if name.lower() in RESERVED_MARKETPLACE_NAMES or name.lower().startswith("claudeai-"):
        raise PluginNameError(f"marketplace name {name!r} is reserved")
    return name


def default_name(repo: Path) -> str:
    """The repo's folder name as a slug; in a git worktree, the primary checkout's.

    A worktree folder is named after the task (``w3-plugin``), not the project,
    so ``git rev-parse --git-common-dir`` finds the shared ``.git`` and its
    parent names the project.
    """
    folder = repo.resolve()
    try:
        out = subprocess.run(
            [
                "git",
                "-C",
                str(folder),
                "rev-parse",
                "--path-format=absolute",
                "--show-toplevel",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.split("\n")
    except (OSError, subprocess.SubprocessError):
        out = []
    if len(out) >= 2 and Path(out[0]).resolve() == folder:
        common = Path(out[1].strip())
        if common.name == ".git":
            folder = common.parent
    return slug(folder.name) or "agents"
