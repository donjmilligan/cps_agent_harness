"""Helpers for the cps eval tests: case builders, canned results and a fake ``claude``.

No test here calls a real model. The fake ``claude`` is a script on PATH that
records its argv (and, for ``plugin eval``, the plugin folder's file list at
call time) to a JSON-lines log, then writes canned JSON where ``--json`` says.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cps_harness import cli

FIXED_NOW = datetime(2026, 11, 27, 12, 0, 0, tzinfo=UTC)
STAMP = "20261127T120000Z"

FAKE_CLAUDE = """\
#!{python}
import json, os, pathlib, sys

args = sys.argv[1:]
entry = {{"argv": args}}
if args[:2] == ["plugin", "eval"]:
    target = pathlib.Path(args[2])
    entry["tree"] = sorted(
        p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
    )
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(json.dumps(entry) + "\\n")
if args == ["--version"]:
    print(os.environ.get("FAKE_CLAUDE_VERSION", "2.1.332 (Claude Code)"))
    sys.exit(int(os.environ.get("FAKE_CLAUDE_VERSION_EXIT", "0")))
if args[:2] == ["plugin", "eval"]:
    group = args[args.index("--eval-dir") + 1].split("/")[-1]
    results = json.loads(pathlib.Path(os.environ["FAKE_CLAUDE_RESULTS"]).read_text())
    doc = results.get(group, results.get("*"))
    if doc is not None:
        pathlib.Path(args[args.index("--json") + 1]).write_text(json.dumps(doc))
    print("fake claude ran", group, file=sys.stderr)
    sys.exit(int(os.environ.get("FAKE_CLAUDE_EXIT", "1")))
sys.exit(64)
"""

SKILL = """\
---
name: greet
description: Greet the user by name. Use when someone says hello.
---

Say hello back.
"""

AGENT = """\
---
name: helper
description: Use for small helper tasks.
model: fast
---

# Helper

## Inputs
none
"""

COMMAND = """\
---
description: Say hello.
---

Run the greet skill.
"""

FIRED = """\
---
type: tool_used
tool: Skill
input_match: '"skill"\\s*:\\s*"(?:[\\w-]+:)?greet"'
arm: with-only
---
"""

JUDGE = """\
---
type: llm
---

PASS if the reply says hello.
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def make_case(
    evals: Path,
    name: str,
    *,
    prompt: str = "Hello there!\n",
    meta: str = "allowed_tools: [Read, Skill]\n",
    toml: str | None = None,
    graders: dict[str, str] | None = None,
) -> Path:
    case = evals / name
    front = f"---\n{meta}---\n\n" if meta else ""
    write(case / "prompt.md", front + prompt)
    default = {"skill-fired": FIRED, "says-hello": JUDGE}
    for gname, text in (default if graders is None else graders).items():
        write(case / "graders" / f"{gname}.md", text)
    if toml is not None:
        write(case / "case.toml", toml)
    return case


def run_doc(
    cases: dict[str, tuple[list[float | None], list[float | None] | None]],
    *,
    partial: bool = False,
) -> dict:
    """A ``claude plugin eval --json`` document. ``None`` in a score list is an
    errored run (score 0, error set)."""

    def runs(scores: list[float | None]) -> list[dict]:
        return [
            {
                "score": 0.0 if s is None else s,
                "passed": s == 1.0,
                "turns": 1,
                "costUsd": 0.0,
                "error": "API error 529" if s is None else None,
                "graders": [],
            }
            for s in scores
        ]

    out = []
    for name, (with_, without) in cases.items():
        arms = {"with": runs(with_)}
        aggregates = {"score": sum(s or 0 for s in with_) / len(with_), "passRate": 0.0}
        if without is not None:
            arms["without"] = runs(without)
            aggregates["delta"] = aggregates["score"] - sum(s or 0 for s in without) / len(without)
        out.append({"name": name, "arms": arms, "aggregates": aggregates})
    return {
        "schemaVersion": 1,
        "claudeVersion": "2.1.332",
        "partial": partial,
        **({"partialReason": "cost_ceiling"} if partial else {}),
        "cases": out,
    }


class FakeClaude:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.bin = root / "bin"
        self.bin.mkdir()
        self.log = root / "claude-log.jsonl"
        self.results = root / "claude-results.json"
        self.monkeypatch = monkeypatch
        exe = self.bin / "claude"
        exe.write_text(FAKE_CLAUDE.format(python=sys.executable), encoding="utf-8")
        exe.chmod(0o755)
        self.exe = str(exe)
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(self.log))
        monkeypatch.setenv("FAKE_CLAUDE_RESULTS", str(self.results))
        self.set_results({})

    def set_results(self, by_group: dict) -> None:
        self.results.write_text(json.dumps(by_group), encoding="utf-8")

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def evals(self) -> list[dict]:
        return [c for c in self.calls() if c["argv"][:2] == ["plugin", "eval"]]


def build_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    agents = root / ".agents"
    write(agents / "AGENTS.md", "# Project\n")
    write(agents / "skills" / "greet" / "SKILL.md", SKILL)
    write(agents / "skills" / "greet" / "references" / "tone.md", "Be warm.\n")
    write(agents / "skills" / "greet" / "__pycache__" / "x.pyc", "junk")
    write(agents / "agents" / "helper.md", AGENT)
    write(agents / "commands" / "hello.md", COMMAND)
    write(agents / "rules" / "core.md", "---\ndescription: Core.\nalways: true\n---\n\nBe good.\n")
    write(agents / "hooks" / "hooks.json", '{"hooks": []}\n')
    write(agents / "mcp.json", '{"mcpServers": {}}\n')
    evals = agents / "evals"
    make_case(evals, "greet-fires", toml='[expect]\nwith = "pass"\nwithout = "fail"\n')
    make_case(
        evals,
        "greet-stays-quiet",
        prompt="What is 2 + 2?\n",
        graders={
            "not-fired": FIRED.replace("arm: with-only", "min: 0\nmax: 0\narm: both"),
            "answers": "---\ntype: regex\npattern: '\\b4\\b'\n---\n",
        },
        toml='[expect]\nwith = "pass"\nwithout = "pass"\n',
    )
    fx = make_case(evals, "greet-fixture", toml='model = "fast"\nruns = 1\n')
    write(fx / "fixtures" / "names.txt", "Alex Example\n")
    return root


def plugin_dir(sandbox: Path) -> Path:
    return sandbox / "tmp" / f"cps-eval-{STAMP}-{os.getpid()}"


def report_dir(sandbox: Path) -> Path:
    return sandbox / "state" / "cps" / "eval" / STAMP


def cps(*argv: str) -> int:
    return cli.main(["eval", *argv])
