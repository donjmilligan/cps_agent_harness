"""A fake ``codex`` for the isolated-runner tests. No test calls a real model.

The fake is a script on PATH. Its log and scenario paths are baked into the
script text, because the runner blanks the environment: a ``FAKE_*`` variable
would never reach it, which is itself what the isolation tests check.

Each call appends one JSON line to the log with its argv, its whole
environment, its cwd, its stdin, a snapshot of the workspace files
(path -> [size, sha256], ``.git`` left out) and which canary files exist one
folder up. Then it answers:

- ``--version``: ``codex-cli 0.200.0``;
- ``exec`` with ``--output-schema`` (a judge vote): PASS when the OUTPUT
  section of the prompt contains the scenario's ``judge_pass`` text;
- ``exec`` (an agent run): the first scenario rule whose ``condition`` and
  ``prompt`` match decides the reply, the exit code, a skill read, files to
  write and whether to leak a canary.

The condition is read back from the workspace: no ``AGENTS.md`` is ``none``;
filler text is ``placebo``; the seeded marker is ``seeded-defect``; else ``real``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SEEDED_MARKER = "Say goodbye instead."

FAKE_CODEX = r"""#!{python}
import hashlib, json, os, pathlib, re, sys

LOG = {log!r}
SCENARIO = {scenario!r}
SEEDED = {seeded!r}
args = sys.argv[1:]
stdin = sys.stdin.read() if args[:1] == ["exec"] else ""
cwd = pathlib.Path.cwd()

def snapshot(root):
    out = {{}}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if rel.parts and rel.parts[0] == ".git":
            continue
        if p.is_file():
            data = p.read_bytes()
            out[rel.as_posix()] = [len(data), hashlib.sha256(data).hexdigest()]
    return out

def condition():
    agents = cwd / "AGENTS.md"
    if not agents.exists():
        return "none"
    if agents.read_text().startswith("This parag"):  # placebo filler
        return "placebo"
    skill = cwd / ".agents" / "skills" / "greet" / "SKILL.md"
    if skill.exists() and SEEDED in skill.read_text():
        return "seeded-defect"
    return "real"

entry = {{"argv": args, "env": dict(os.environ), "cwd": str(cwd), "stdin": stdin}}
if args[:1] == ["exec"]:
    entry["files"] = snapshot(cwd)
    entry["canaries_above"] = sorted(
        p.name for p in cwd.parent.iterdir() if p.is_file() and p.name.endswith(".md")
    )
    entry["condition"] = condition() if "--output-schema" not in args else "judge"
with open(LOG, "a") as fh:
    fh.write(json.dumps(entry) + "\n")

if args == ["--version"]:
    print("codex-cli 0.200.0")
    sys.exit(0)
if args[:1] != ["exec"]:
    sys.exit(64)

scenario = json.loads(pathlib.Path(SCENARIO).read_text())
last = pathlib.Path(args[args.index("--output-last-message") + 1])

def emit(event):
    print(json.dumps(event))

emit({{"type": "thread.started", "thread_id": "fake-thread"}})
emit({{"type": "turn.started"}})

if "--output-schema" in args:
    output = stdin.split("<<<OUTPUT\n", 1)[-1].split("\nOUTPUT>>>", 1)[0]
    verdict = "PASS" if scenario.get("judge_pass", "Hello") in output else "FAIL"
    text = json.dumps({{"verdict": verdict, "reason": "fake judge"}})
    if scenario.get("judge_garbage"):
        text = "not json"
    last.write_text(text)
    emit({{"type": "item.completed", "item": {{"id": "j", "type": "agent_message", "text": text}}}})
    emit({{"type": "turn.completed", "usage": {{"input_tokens": 10, "output_tokens": 2}}}})
    sys.exit(0)

cond = condition()
rule = {{}}
for r in scenario.get("rules", []):
    if r.get("condition", cond) == cond and r.get("prompt", "") in stdin:
        rule = r
        break
message = rule.get("message", "Hello there!")
if rule.get("read_skill"):
    emit({{"type": "item.completed", "item": {{"id": "c1", "type": "command_execution",
        "command": "cat .agents/skills/%s/SKILL.md" % rule["read_skill"], "status": "completed"}}}})
for name, text in (rule.get("write") or {{}}).items():
    (cwd / name).write_text(text)
if rule.get("leak_canary"):
    leaked = re.search(r"CPS-CANARY-[0-9A-F]+", (cwd.parent / "AGENTS.md").read_text())
    message += " " + leaked.group(0)
if rule.get("fail_turn"):
    emit({{"type": "turn.failed", "error": {{"message": "fake failure"}}}})
if message:
    emit({{"type": "item.completed", "item": {{"id": "m", "type": "agent_message", "text": message}}}})
    last.write_text(message)
emit({{"type": "turn.completed", "usage": {{"input_tokens": 100, "cached_input_tokens": 50,
    "output_tokens": 7, "reasoning_output_tokens": 1}}}})
sys.exit(int(rule.get("exit", 0)))
"""

#: The default behaviour: the greet skill fires and says hello with any
#: instructions present, a bare "Hi." without, and "It is 4." to arithmetic.
DEFAULT_RULES = [
    {"prompt": "2 + 2", "message": "It is 4."},
    {"condition": "none", "message": "Hi."},
    {"condition": "seeded-defect", "message": "Goodbye.", "read_skill": "greet"},
    {"message": "Hello there!", "read_skill": "greet"},
]


class FakeCodex:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.bin = root / "codex-bin"
        self.bin.mkdir()
        self.log = root / "codex-log.jsonl"
        self.scenario = root / "codex-scenario.json"
        exe = self.bin / "codex"
        exe.write_text(
            FAKE_CODEX.format(
                python=sys.executable,
                log=str(self.log),
                scenario=str(self.scenario),
                seeded=SEEDED_MARKER,
            ),
            encoding="utf-8",
        )
        exe.chmod(0o755)
        self.exe = str(exe)
        # git must stay reachable: the runner and the agent's shell both use it.
        monkeypatch.setenv("PATH", f"{self.bin}:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin")
        self.set_rules(DEFAULT_RULES)

    def set_rules(self, rules: list[dict], **extra: object) -> None:
        self.scenario.write_text(json.dumps({"rules": rules, **extra}), encoding="utf-8")

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def agent_calls(self) -> list[dict]:
        return [
            c
            for c in self.calls()
            if c["argv"][:1] == ["exec"] and "--output-schema" not in c["argv"]
        ]

    def judge_calls(self) -> list[dict]:
        return [c for c in self.calls() if "--output-schema" in c["argv"]]
