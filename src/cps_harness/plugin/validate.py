"""Run ``claude plugin validate --json`` on a built plugin or marketplace.

https://code.claude.com/docs/en/plugins/cli-reference ("plugin validate",
checked 2026-11-27): exit 0 passed (maybe with warnings), 1 failed, 2 the
validator itself failed (nothing on stdout). With ``--json`` stdout is one
object whose ``success`` matches the exit code and whose ``contents`` holds
per-file ``errors`` and ``warnings``.

Without ``claude`` on PATH the check is **skipped, and says so**: the outcome
is ``skipped``, never a silent pass.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TIMEOUT_S = 120


@dataclass
class Outcome:
    status: str  # "passed" | "failed" | "skipped" | "error"
    exit_code: int
    lines: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return self.status in ("failed", "error")


def _issues(report: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    results = []
    if isinstance(report.get("manifest"), dict):
        results.append(report["manifest"])
    results += [c for c in report.get("contents") or [] if isinstance(c, dict)]
    for result in results:
        where = result.get("file") or report.get("target") or "?"
        for level in ("errors", "warnings"):
            for issue in result.get(level) or []:
                if isinstance(issue, dict):
                    text = issue.get("message") or json.dumps(issue, sort_keys=True)
                    path = issue.get("path")
                    text = f"{path}: {text}" if path else text
                else:
                    text = str(issue)
                lines.append(f"{level[:-1]}: {where}: {text}")
    return lines


def run(target: Path, *, strict: bool = False, binary: str | None = None) -> Outcome:
    exe = binary or shutil.which("claude")
    if not exe:
        return Outcome("skipped", 0, ["validate: skipped: `claude` is not on PATH"])
    cmd = [exe, "plugin", "validate", "--json"]
    if strict:
        cmd.append("--strict")
    cmd.append(str(target))
    try:
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Outcome("error", 2, [f"validate: error: could not run {exe}: {exc}"])
    try:
        report = json.loads(proc.stdout) if proc.stdout.strip() else None
    except json.JSONDecodeError:
        report = None
    if not isinstance(report, dict):
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        reason = detail[-1] if detail else "no output"
        return Outcome(
            "error",
            proc.returncode or 2,
            [f"validate: error: exit {proc.returncode}, no JSON report: {reason}"],
        )
    lines = _issues(report)
    passed = proc.returncode == 0 and report.get("success") is not False
    verdict = "passed" if passed else "failed"
    warnings = sum(line.startswith("warning:") for line in lines)
    suffix = f" with {warnings} warning(s)" if passed and warnings else ""
    lines.append(f"validate: {verdict}{suffix} (claude plugin validate, exit {proc.returncode})")
    return Outcome(verdict, 0 if passed else (proc.returncode or 1), lines)
