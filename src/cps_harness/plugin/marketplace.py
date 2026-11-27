"""A self-hosted marketplace: ``.claude-plugin/marketplace.json`` plus the plugin.

https://code.claude.com/docs/en/plugin-marketplaces and
https://code.claude.com/docs/en/plugins/marketplace-reference (checked
2026-11-27):

- The marketplace root is the folder that contains ``.claude-plugin/``. A
  relative ``source`` resolves from that root, must start with ``./`` and may
  not contain ``..``.
- ``name``, ``owner`` (with ``owner.name``) and ``plugins`` are required; a
  missing ``description`` is a validate warning.
- Keep the entry ``name`` equal to the plugin's own ``name``.
- Leave ``version`` off the entry: ``plugin.json`` wins and validate warns
  when both are set. With no version anywhere, a relative-path plugin in a
  git-hosted marketplace is versioned by commit SHA, so users get every push.
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Any

from cps_harness.plugin import names
from cps_harness.plugin.build import Result
from cps_harness.plugin.tree import Tree

MARKETPLACE = PurePosixPath(".claude-plugin/marketplace.json")
PLUGINS_DIR = PurePosixPath("plugins")


def relative_source(plugin_dir: PurePosixPath) -> str:
    """``./plugins/<name>``: from the marketplace root, never climbing out of it."""
    if plugin_dir.is_absolute() or ".." in plugin_dir.parts or not plugin_dir.parts:
        raise ValueError(f"plugin folder must sit inside the marketplace root: {plugin_dir}")
    return "./" + plugin_dir.as_posix()


def manifest(
    *, name: str, owner: str, description: str, plugins: list[tuple[PurePosixPath, Result]]
) -> dict[str, Any]:
    entries = []
    for folder, built in plugins:
        entries.append(
            {
                "name": built.manifest["name"],
                "source": relative_source(folder),
                "description": built.manifest["description"],
            }
        )
    return {
        "name": names.check_marketplace(name),
        "description": description,
        "owner": {"name": owner},
        "plugins": entries,
    }


def render_marketplace(*, name: str, owner: str, description: str, built: Result) -> Tree:
    """The marketplace tree: the manifest plus the plugin under ``plugins/<name>``."""
    folder = PLUGINS_DIR / built.manifest["name"]
    tree = Tree()
    data = manifest(name=name, owner=owner, description=description, plugins=[(folder, built)])
    tree.add(MARKETPLACE, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    tree.graft(folder, built.tree)
    return tree
