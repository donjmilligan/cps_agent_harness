"""Find ``claude``, check its version, and build and run ``claude plugin eval``.

Flags verified on 2026-11-27 against code.claude.com/docs/en/plugin-evals.md
and ``claude plugin eval --help`` on Claude Code 2.1.332 (docs/evals.md).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from cps_harness.eval.plugin import Group

#: The docs' stated minimum for ``claude plugin eval`` ("Requirements":
#: "Claude Code v2.1.269 or later"), checked 2026-11-27.
MIN_VERSION = (2, 1, 269)
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


class ClaudeUnavailable(Exception):
    """``claude`` is missing, too old, or won't report a version (exit 3)."""


@dataclass(frozen=True)
class Claude:
    exe: str
    version: str


def _fmt(version: tuple[int, ...]) -> str:
    return ".".join(str(n) for n in version)


def find_claude() -> str | None:
    return shutil.which("claude")


def check_claude() -> Claude:
    """Return the ``claude`` on PATH and its version, or raise ClaudeUnavailable."""
    exe = find_claude()
    if exe is None:
        raise ClaudeUnavailable(
            "claude not found on PATH; cps eval needs Claude Code "
            f"{_fmt(MIN_VERSION)} or later (https://code.claude.com/docs/en/setup)"
        )
    try:
        proc = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ClaudeUnavailable(f"could not run {exe} --version: {exc}") from exc
    match = VERSION.search(proc.stdout)
    if proc.returncode != 0 or match is None:
        raise ClaudeUnavailable(
            f"{exe} --version exited {proc.returncode} without a version: "
            f"{(proc.stdout + proc.stderr).strip()[:200]!r}"
        )
    found = tuple(int(n) for n in match.groups())
    if found < MIN_VERSION:
        raise ClaudeUnavailable(
            f"claude {_fmt(found)} is older than {_fmt(MIN_VERSION)}, the minimum for "
            "claude plugin eval; run `claude update`"
        )
    return Claude(exe=exe, version=_fmt(found))


def build_command(
    exe: str,
    plugin_dir: Path,
    group: Group,
    json_path: Path,
    output_dir: Path,
    *,
    judge_model: str | None = None,
    max_cost_usd: float | None = None,
) -> list[str]:
    """The argv for one group. The target comes first: ``--json`` takes an
    optional value and would read a target placed after it as its path."""
    cmd = [
        exe,
        "plugin",
        "eval",
        str(plugin_dir),
        "--eval-dir",
        group.eval_dir,
        "--ablation",
        group.ablation,
        "--runs",
        str(group.runs),
        "--model",
        group.model,
        # --json can't stop at the first-run trust prompt; the plugin is this
        # repo's own .agents/, rendered by cps a moment ago.
        "--trust-plugin",
        # Keep the HTML report local: it holds prompts and replies.
        "--no-publish",
        "--output-dir",
        str(output_dir),
    ]
    if judge_model:
        cmd += ["--judge-model", judge_model]
    if max_cost_usd is not None:
        cmd += ["--max-cost-usd", f"{max_cost_usd:g}"]
    cmd += ["--json", str(json_path)]
    return cmd


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one ``claude plugin eval``. Its exit code is recorded, not trusted:
    it is 1 whenever any case scores below 1.0, which a stays-quiet case or a
    without-arm expectation makes normal."""
    return subprocess.run(cmd, capture_output=True, text=True, check=False)
