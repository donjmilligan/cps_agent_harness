"""Validate .agents/recipes/ against a real goose binary, with no model and no tokens.

Skipped unless GOOSE_BIN names a goose executable. Run it with
`tests/workflows/goose_validate.sh [path/to/goose]`.

Ported from goose_harness `recipes/tests/test_goose_live.py`, recipe part
only: `goose recipe validate`, `--explain` and `--render-recipe` on every
recipe, and that goose refuses to render without the required parameters.
The MCP-server probes and the post-install discovery checks belonged to
goose_harness's install.sh and servers; they move with those (see
docs/import-map/workflows.md).

Everything runs in a throwaway sandbox: GOOSE_PATH_ROOT and HOME point at a
temporary directory, so the real ~/.config/goose and ~/.agents are never read
or written.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

GOOSE_BIN = os.environ.get("GOOSE_BIN", "")
pytestmark = pytest.mark.skipif(
    not (GOOSE_BIN and os.access(GOOSE_BIN, os.X_OK)),
    reason="set GOOSE_BIN to a goose executable to run the live goose validation",
)

REPO = Path(__file__).resolve().parents[2]
RECIPE_PATHS = sorted((REPO / ".agents" / "recipes").glob("*.yaml"))
TIMEOUT = 300
SCRUBBED_ENV = {
    "VIRTUAL_ENV",
    "XDG_CONFIG_HOME",
    "XDG_STATE_HOME",
    "XDG_DATA_HOME",
    "CLICKUP_API_TOKEN",
    "SLACK_BOT_TOKEN",
    "GOOSE_PROVIDER",
    "GOOSE_MODEL",
    "GOOSE_MODE",
    "GOOSE_RECIPE_PATH",
}


@pytest.fixture(scope="session")
def sandbox(tmp_path_factory) -> dict[str, Any]:
    base = tmp_path_factory.mktemp("goose-sandbox")
    (base / "root").mkdir()
    (base / "home").mkdir()
    env = {k: v for k, v in os.environ.items() if k not in SCRUBBED_ENV}
    env.update(
        GOOSE_PATH_ROOT=str(base / "root"),
        HOME=str(base / "home"),
        GOOSE_DISABLE_KEYRING="1",
    )
    return {"base": base, "env": env}


def goose(sandbox, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [GOOSE_BIN, *args],
        cwd=sandbox["base"],
        env=sandbox["env"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=TIMEOUT,
        check=False,
    )
    if check:
        assert result.returncode == 0, f"goose {' '.join(args)}\n{result.stdout}\n{result.stderr}"
    return result


def test_there_are_recipes_to_check():
    assert len(RECIPE_PATHS) >= 7


@pytest.mark.parametrize("path", RECIPE_PATHS, ids=lambda p: p.stem)
def test_goose_recipe_validate_accepts_recipe(sandbox, path):
    result = goose(sandbox, "recipe", "validate", str(path))
    assert "recipe file is valid" in result.stdout


@pytest.mark.parametrize("path", RECIPE_PATHS, ids=lambda p: p.stem)
def test_goose_explain_lists_every_declared_parameter(sandbox, path):
    declared = yaml.safe_load(path.read_text(encoding="utf-8"))["parameters"]
    out = goose(sandbox, "run", "--recipe", str(path), "--explain").stdout
    shown = set(re.findall(r"^\s+- ([a-z_]+) \(", out, re.MULTILINE))
    assert shown == {p["key"] for p in declared}
    required = {p["key"] for p in declared if p["requirement"] == "required"}
    missing = set(re.findall(r"--params ([a-z_]+)=your_value", out))
    assert missing == required


def _required_params(path: Path) -> dict[str, str]:
    params = yaml.safe_load(path.read_text(encoding="utf-8"))["parameters"]
    return {p["key"]: f"SENTINEL-{p['key']}" for p in params if p["requirement"] == "required"}


@pytest.mark.parametrize("path", RECIPE_PATHS, ids=lambda p: p.stem)
def test_goose_renders_recipe_with_its_required_params(sandbox, path):
    values = _required_params(path)
    args = [a for k, v in values.items() for a in ("--params", f"{k}={v}")]
    out = goose(sandbox, "run", "--recipe", str(path), "--render-recipe", *args).stdout
    assert not re.search(r"\{\{|\{%", out), "unrendered template left in the recipe"
    rendered = yaml.safe_load(out)
    assert rendered["title"] == yaml.safe_load(path.read_text(encoding="utf-8"))["title"]
    for key, value in values.items():
        assert value in out, f"{key} was not substituted"
    for check in (rendered.get("retry") or {}).get("checks", []):
        assert "SENTINEL-project_dir" in check["command"]


@pytest.mark.parametrize("path", RECIPE_PATHS, ids=lambda p: p.stem)
def test_goose_refuses_to_render_without_required_params(sandbox, path):
    # Positive control for the render test: goose does enforce `required`.
    result = goose(sandbox, "run", "--recipe", str(path), "--render-recipe", check=False)
    assert result.returncode != 0
    assert "--params" in result.stdout + result.stderr
