"""Turn ``claude plugin eval --json`` results into flips, k/n counts and a table.

The result shape (``schemaVersion: 1``) is documented at
code.claude.com/docs/en/plugin-evals.md ("JSON result", checked 2026-11-27);
the per-run ``score`` and ``error`` fields were read from the result schema in
Claude Code 2.1.332. Only these fields are read::

    {"schemaVersion": 1, "claudeVersion": "...", "partial": false,
     "cases": [{"name": "...",
                "arms": {"with": [{"score": 1.0, "error": null}, ...],
                         "without": [...]},          # absent when one arm ran
                "aggregates": {"delta": 0.67}}]}     # absent when one arm ran

The maths (docs/evals.md, "How cps scores a case"):

- A **run passes** when its score is at least the threshold (default 1.0,
  the same default as ``claude plugin eval --threshold``).
- A run whose ``error`` is not null (an API error, a timeout, a refused
  sandbox) is **not graded**: it is counted in ``errors`` and left out of k/n.
  "Not reported" is never a zero.
- An arm's **k/n** is passing runs over graded runs. Its **verdict** is
  ``pass`` when k > n/2 (a strict majority), ``fail`` otherwise, and ``none``
  when n is 0.
- A case's **flip** compares its two verdicts: ``gain`` (without fails, with
  passes), ``loss`` (without passes, with fails), ``same-pass``, ``same-fail``,
  ``single-arm`` (no without-arm ran) or ``no-data`` (an arm has n = 0).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from cps_harness.eval.cases import Expect

DEFAULT_THRESHOLD = 1.0
FLIPS = ("gain", "loss", "same-pass", "same-fail", "single-arm", "no-data")
REPORT_SCHEMA = "cps-eval-report/1"


@dataclass(frozen=True)
class ArmStats:
    k: int
    n: int
    errors: int
    verdict: str  # pass | fail | none

    def kn(self) -> str:
        return f"{self.k}/{self.n}" + (f" ({self.errors} err)" if self.errors else "")


@dataclass
class CaseResult:
    name: str
    group: str
    with_: ArmStats
    without: ArmStats | None
    delta: float | None
    flip: str
    expect: Expect
    met: bool
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "group": self.group,
            "with": asdict(self.with_),
            "without": asdict(self.without) if self.without else None,
            "delta": self.delta,
            "flip": self.flip,
            "expect": {"with": self.expect.with_, "without": self.expect.without},
            "met": self.met,
            "reasons": self.reasons,
        }


NO_RUNS = ArmStats(k=0, n=0, errors=0, verdict="none")


def arm_stats(runs: list[dict[str, Any]], threshold: float = DEFAULT_THRESHOLD) -> ArmStats:
    graded = [r for r in runs if r.get("error") is None]
    k = sum(1 for r in graded if float(r.get("score", 0.0)) >= threshold)
    n = len(graded)
    if n == 0:
        verdict = "none"
    else:
        verdict = "pass" if 2 * k > n else "fail"
    return ArmStats(k=k, n=n, errors=len(runs) - n, verdict=verdict)


def flip(with_: ArmStats, without: ArmStats | None) -> str:
    if without is None:
        return "single-arm"
    if "none" in (with_.verdict, without.verdict):
        return "no-data"
    return {
        ("pass", "fail"): "gain",
        ("fail", "pass"): "loss",
        ("pass", "pass"): "same-pass",
        ("fail", "fail"): "same-fail",
    }[(with_.verdict, without.verdict)]


def check_expect(expect: Expect, with_: ArmStats, without: ArmStats | None) -> list[str]:
    """Reasons the expectation is unmet; an empty list means it is met."""
    reasons = []
    for arm, wanted, stats in (("with", expect.with_, with_), ("without", expect.without, without)):
        if wanted == "any":
            continue
        if stats is None:
            reasons.append(f"expected {arm} {wanted}, but no {arm}-arm ran")
        elif stats.verdict == "none":
            reasons.append(f"expected {arm} {wanted}, but the {arm}-arm has no graded runs")
        elif stats.verdict != wanted:
            reasons.append(f"expected {arm} {wanted}, got {stats.verdict} ({stats.kn()})")
    return reasons


def case_result(
    name: str,
    group: str,
    expect: Expect,
    entry: dict[str, Any] | None,
    threshold: float = DEFAULT_THRESHOLD,
) -> CaseResult:
    """Score one case from its entry in a result document (None: missing)."""
    if entry is None:
        return CaseResult(
            name,
            group,
            NO_RUNS,
            None,
            None,
            "no-data",
            expect,
            False,
            ["case missing from claude's result"],
        )
    arms = entry.get("arms") or {}
    with_ = arm_stats(arms.get("with") or [], threshold)
    raw_without = arms.get("without")
    without = None if raw_without is None else arm_stats(raw_without, threshold)
    delta = (entry.get("aggregates") or {}).get("delta")
    reasons = check_expect(expect, with_, without)
    return CaseResult(
        name, group, with_, without, delta, flip(with_, without), expect, not reasons, reasons
    )


def compare(current: list[CaseResult], previous: dict[str, Any]) -> list[dict[str, str]]:
    """With-arm verdict changes against an earlier cps report (``--compare``)."""
    before = {c["name"]: c["with"]["verdict"] for c in previous.get("cases", [])}
    changes = []
    for case in current:
        old = before.get(case.name)
        new = case.with_.verdict
        if old == "pass" and new == "fail":
            changes.append({"case": case.name, "change": "regressed", "was": old, "now": new})
        elif old == "fail" and new == "pass":
            changes.append({"case": case.name, "change": "fixed", "was": old, "now": new})
    return changes


def flip_counts(results: list[CaseResult]) -> dict[str, int]:
    counts = dict.fromkeys(FLIPS, 0)
    for r in results:
        counts[r.flip] += 1
    return counts


def _delta(value: float | None) -> str:
    return "-" if value is None else f"{value:+.2f}"


def table(results: list[CaseResult]) -> str:
    header = ("CASE", "WITH", "W/OUT", "DELTA", "FLIP", "EXPECT", "OK")
    rows = [
        (
            r.name,
            r.with_.kn(),
            r.without.kn() if r.without else "-",
            _delta(r.delta),
            r.flip,
            f"{r.expect.with_}/{r.expect.without}",
            "yes" if r.met else "NO",
        )
        for r in results
    ]
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    lines = [
        "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip()
        for row in [header, *rows]
    ]
    met = sum(r.met for r in results)
    counts = ", ".join(f"{k} {v}" for k, v in flip_counts(results).items() if v)
    lines.append("")
    lines.append(f"{len(results)} case(s): {met} met, {len(results) - met} unmet; flips: {counts}")
    return "\n".join(lines)


def markdown(results: list[CaseResult], meta: dict[str, Any]) -> str:
    out = ["# cps eval report", ""]
    for key in ("created", "claude_version", "threshold"):
        out.append(f"- {key}: `{meta.get(key)}`")
    for group in meta.get("groups", []):
        out.append(
            f"- group `{group['name']}`: model `{group['model']}`, runs {group['runs']}, "
            f"ablation {group['ablation']}, claude exit {group.get('exit_code')}"
        )
    out += [
        "",
        "| Case | With k/n | Without k/n | Delta | Flip | Expect | Met |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        out.append(
            f"| `{r.name}` | {r.with_.kn()} | {r.without.kn() if r.without else '-'} | "
            f"{_delta(r.delta)} | {r.flip} | {r.expect.with_}/{r.expect.without} | "
            f"{'yes' if r.met else '**no**'} |"
        )
    unmet = [r for r in results if not r.met]
    if unmet:
        out += ["", "## Unmet", ""]
        out += [f"- `{r.name}`: {'; '.join(r.reasons)}" for r in unmet]
    return "\n".join(out) + "\n"
