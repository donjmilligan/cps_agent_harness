"""Model-free content checks (docs/FINDINGS.md, Top 10 #2).

Each check is a pure function of the ``.agents/`` tree (it only reads files)
and returns a list of :class:`Finding`. Check ids, used as the finding
``category`` and in suppressions:

* ``frontmatter``           error - contract section 1 field rules
* ``description-missing``   error - no ``description``, empty, or not a string
* ``description-length``    error - over 1024 characters
* ``description-cue``       warn  - an agent or skill description with no routing cue
* ``description-collision`` error at cosine >= 0.75, warn at >= 0.5
* ``skill-link``            error - a ``references/`` or ``scripts/`` path a skill names
                                    that is not in the skill folder
* ``model-pin``             error - a dated vendor model ID anywhere in ``.agents/``
* ``codex-size``            error - ``.agents/AGENTS.md`` over Codex's 32 KiB budget
"""

from __future__ import annotations

import re
from pathlib import Path

from cps_harness.lint import tfidf
from cps_harness.lint.findings import ERROR, WARN, Finding, show
from cps_harness.lint.tree import Item

#: Population: skill descriptions in agentskills.io-portable skills.
#: Source: the Agent Skills field limits as encoded by SkillForge
#: ``scripts/_constants.py:72`` (``DESCRIPTION_MAX_LENGTH = 1024``, "agentskills.io
#: portability rules"), cited in docs/FINDINGS.md section 5.1 and Top 10 #2. We apply
#: it to every kind's description, a stricter reading than the standard's skills only.
DESCRIPTION_MAX = 1024

#: Population: agent-skills' own catalogue, 26 skill descriptions (``ls skills`` at
#: e997ac5), scored with the pipeline in ``tfidf.py``. Not ours: our agents and skills
#: are separate, smaller corpora (17 agents, 14 skills), and IDF over a small corpus
#: inflates shared terms, so expect more warnings than the source saw.
#: Source: agent-skills ``scripts/run-evals.js:61-62`` (``COLLISION_WARN = 0.5``,
#: ``COLLISION_ERROR = 0.75``), applied at ``:414-434``; cited in docs/FINDINGS.md 5.1.
COLLISION_ERROR = 0.75
COLLISION_WARN = 0.5

#: Population: Codex CLI's default ``project_doc_max_bytes``. Codex stops reading
#: instructions past it, so the end of an oversized AGENTS.md is silently dropped.
#: Source: ruler ``src/agents/CodexCliAgent.ts:12`` (``32 * 1024``) and ``:68-75``
#: (warns above it), at commit cb99402; cited in docs/FINDINGS.md section 3 ("Codex
#: 32 KiB instruction-size warning"). Not re-checked against Codex's own docs.
CODEX_MAX_BYTES = 32 * 1024

#: Kinds whose description a router reads to pick one (agent-config.md "Descriptions
#: route work"). Commands are invoked by name, rules load by glob or ``always``, and
#: checks are run by name, so they need a description but not a routing cue.
ROUTED_KINDS = ("agent", "skill")

#: The routing-cue heuristic, explicit so it can be tested and argued with. A
#: description has a cue when it contains any of:
#:
#: * a pick verb (use, uses, used, trigger, triggers, triggered, invoke, invokes,
#:   invoked, pick, choose), optionally followed by "this", "it", "me", "this agent"
#:   or "this skill", then a condition word (when, whenever, if, for, to, before,
#:   after, on, once, during, while): "Use when", "Trigger before", "use this for";
#: * "only" + when/if/after/before/once: "only after spec-reviewer returns";
#: * "for when".
#:
#: Widened from SkillForge ``_constants.py:80`` (``"use when", "use if",
#: "triggers", "for when"``), because this repo's descriptions also say "Use for",
#: "Use to", "Use before" and "Trigger when", which route just as well.
ROUTING_CUE = re.compile(
    r"\b(?:"
    r"(?:use[sd]?|trigger(?:s|ed)?|invoke[sd]?|pick|choose)"
    r"(?:\s+(?:this\s+(?:agent|skill)|this|it|me))?"
    r"\s+(?:when|whenever|if|for|to|before|after|on|once|during|while)"
    r"|only\s+(?:when|if|after|before|once)"
    r"|for\s+when"
    r")\b",
    re.IGNORECASE,
)

#: Agent Skills ``name``: lowercase letters, digits and single hyphens, at most 64.
#: Source: SkillForge ``scripts/_constants.py:71`` (``NAME_MAX_LENGTH = 64``).
SKILL_NAME_MAX = 64
KEBAB = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
TIERS = ("inherit", "fast", "balanced", "deep")

#: A dated vendor model ID: a vendor family prefix, then a date stamp as its own
#: hyphen-separated part: ``YYYYMMDD`` (claude-3-5-sonnet-20241022), ``YYYY-MM-DD``
#: (gpt-4o-2024-08-06, o1-2024-12-17), ``MM-DD`` (gemini-2.5-pro-preview-05-06) or
#: ``MMDD``/``YYMM`` (gpt-4-0613, mistral-large-2411, deepseek-v3-0324). An undated
#: alias (claude-sonnet-4-5, gpt-5) is not a *dated* pin; agent ``model`` fields are
#: held to tiers by the ``frontmatter`` check instead.
#: Widened from SkillForge ``_constants.py:76`` (``claude-.*-\d{8}``) to other vendors.
DATED_MODEL_PIN = re.compile(
    r"(?<![\w-])"
    r"(?:claude|gpt|chatgpt|o[1-9]|gemini|grok|mistral|codestral|deepseek|llama|qwen)"
    r"(?:-[\w.]+?)*?"
    r"-(?:20\d{2}-?\d{2}-?\d{2}|\d{2}-\d{2}|\d{4})"
    r"(?!\w)"
)

#: A ``references/...`` or ``scripts/...`` path written in a skill's Markdown, not
#: preceded by a path or URL character (so ``../scripts/x`` and ``https://.../scripts/x``
#: are someone else's), with an optional leading ``./``.
SKILL_LINK = re.compile(r"(?<![\w./-])(?:\./)?((?:references|scripts)/[^\s)\]`'\"|]*)")
#: A path holding one of these is a placeholder or pattern, not a link.
PLACEHOLDER_CHARS = set("<>{}*$")


def _description(item: Item) -> object:
    return (item.meta or {}).get("description")


def check_frontmatter(items: list[Item], agents_dir: Path) -> list[Finding]:
    out: list[Finding] = []

    def bad(item: Item, message: str) -> None:
        out.append(Finding("frontmatter", item.path, message, ERROR))

    for item in items:
        if item.meta is None:
            bad(item, item.problem or "no frontmatter")
            continue
        meta = item.meta
        if item.kind in ("agent", "skill", "check"):
            name = meta.get("name")
            what = "folder" if item.kind == "skill" else "file stem"
            if name is None:
                bad(item, f"`name` is required ({item.kind}s, contract section 1)")
            elif not isinstance(name, str) or not KEBAB.match(name):
                bad(item, f"`name` {name!r} is not kebab-case")
            elif name != item.name:
                bad(item, f"`name` {name!r} must equal the {what} {item.name!r}")
            if item.kind == "skill" and isinstance(name, str) and len(name) > SKILL_NAME_MAX:
                bad(item, f"`name` is {len(name)} characters; Agent Skills allow {SKILL_NAME_MAX}")
        if item.kind == "agent":
            tools = meta.get("tools")
            if tools is not None and not (
                isinstance(tools, list) and all(isinstance(t, str) and t for t in tools)
            ):
                bad(item, "`tools` must be a YAML list of tool names")
            model = meta.get("model")
            if model is not None and model not in TIERS:
                bad(item, f"`model` {model!r} is not a tier ({', '.join(TIERS)})")
        if item.kind == "rule":
            globs = meta.get("globs")
            if globs is not None and not (
                isinstance(globs, list) and all(isinstance(g, str) and g for g in globs)
            ):
                bad(item, "`globs` must be a YAML list of path globs")
            always = meta.get("always")
            if always is not None and not isinstance(always, bool):
                bad(item, f"`always` must be true or false, not {always!r}")
        if item.kind == "command":
            hint = meta.get("argument-hint")
            if hint is not None and not isinstance(hint, str):
                bad(item, "`argument-hint` must be a string")
        if item.kind == "check":
            sev = meta.get("severity-default")
            if sev is not None and not isinstance(sev, str):
                bad(item, "`severity-default` must be a string")

    agents_md = agents_dir / "AGENTS.md"
    if agents_md.is_file() and agents_md.read_text(encoding="utf-8", errors="replace").startswith(
        "---\n"
    ):
        out.append(
            Finding(
                "frontmatter",
                show(agents_dir, agents_md),
                "AGENTS.md is plain Markdown with no frontmatter (contract section 1)",
                ERROR,
            )
        )
    return out


def check_descriptions(items: list[Item]) -> list[Finding]:
    out: list[Finding] = []
    for item in items:
        if item.meta is None:
            continue  # check_frontmatter reports it
        desc = _description(item)
        if not isinstance(desc, str) or not desc.strip():
            why = "is missing" if desc is None else "is empty or not a string"
            out.append(Finding("description-missing", item.path, f"`description` {why}", ERROR))
            continue
        if len(desc) > DESCRIPTION_MAX:
            out.append(
                Finding(
                    "description-length",
                    item.path,
                    f"`description` is {len(desc)} characters; the limit is {DESCRIPTION_MAX}",
                    ERROR,
                )
            )
        if item.kind in ROUTED_KINDS and not ROUTING_CUE.search(desc):
            out.append(
                Finding(
                    "description-cue",
                    item.path,
                    '`description` has no routing cue ("Use when ...", "Use for ...", '
                    '"Trigger when ..."); a router cannot tell when to pick it',
                    WARN,
                )
            )
    return out


def check_collisions(items: list[Item]) -> list[Finding]:
    """Near-duplicate descriptions among agents, and among skills (never across)."""
    out: list[Finding] = []
    for kind in ROUTED_KINDS:
        corpus = {
            item.path: (item.name, desc)
            for item in items
            if item.kind == kind and isinstance(desc := _description(item), str) and desc.strip()
        }
        names = {item.path: item.name for item in items if item.path in corpus}
        for a, b, sim in tfidf.similarities(corpus):
            if sim >= COLLISION_ERROR:
                severity, word, limit = ERROR, "collide", COLLISION_ERROR
            elif sim >= COLLISION_WARN:
                severity, word, limit = WARN, "overlap", COLLISION_WARN
            else:
                continue
            out.append(
                Finding(
                    "description-collision",
                    a,
                    f"{kind} descriptions of {names[a]!r} and {names[b]!r} ({b}) {word}: "
                    f"TF-IDF cosine {sim:.2f} >= {limit}; say how each differs",
                    severity,
                )
            )
    return out


def _skill_markdown(skill_dir: Path) -> list[Path]:
    return sorted(p for p in skill_dir.rglob("*.md") if p.is_file())


def check_skill_links(agents_dir: Path) -> list[Finding]:
    out: list[Finding] = []
    skills = agents_dir / "skills"
    if not skills.is_dir():
        return out
    for skill_dir in sorted(p for p in skills.iterdir() if p.is_dir()):
        for md in _skill_markdown(skill_dir):
            text = md.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                for match in SKILL_LINK.finditer(line):
                    link = match.group(1).split("#", 1)[0].rstrip(".,;:!?")
                    if PLACEHOLDER_CHARS & set(link) or link.rstrip("/") in (
                        "references",
                        "scripts",
                    ):
                        continue
                    # A skill may cite its own files or a script the repo ships at its
                    # root (scripts/revert_to_base.py); stale means neither resolves.
                    if any(
                        (base / link).exists()
                        for base in (skill_dir, md.parent, agents_dir.parent)
                    ):
                        continue
                    out.append(
                        Finding(
                            "skill-link",
                            show(agents_dir, md),
                            f"line {lineno}: {link} does not exist in skill {skill_dir.name!r}",
                            ERROR,
                        )
                    )
    return out


def _text_files(agents_dir: Path) -> list[Path]:
    """Every text file under ``.agents/``, except the manifest and ``config/``.

    ``config/`` is project-owned and cps never reads it (contract v1.1 i).
    """
    out = []
    for path in sorted(agents_dir.rglob("*")):
        rel = path.relative_to(agents_dir)
        if not path.is_file() or rel.parts[0] == "config" or path.name == ".cps-manifest.json":
            continue
        if "__pycache__" in rel.parts:
            continue
        out.append(path)
    return out


def check_model_pins(agents_dir: Path) -> list[Finding]:
    out: list[Finding] = []
    for path in _text_files(agents_dir):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in DATED_MODEL_PIN.finditer(line):
                out.append(
                    Finding(
                        "model-pin",
                        show(agents_dir, path),
                        f"line {lineno}: dated vendor model ID {match.group(0)!r}; use a "
                        "tier (inherit, fast, balanced, deep) or leave the model to the runtime",
                        ERROR,
                    )
                )
    return out


def check_codex_size(agents_dir: Path) -> list[Finding]:
    agents_md = agents_dir / "AGENTS.md"
    if not agents_md.is_file():
        return []
    size = agents_md.stat().st_size
    if size <= CODEX_MAX_BYTES:
        return []
    return [
        Finding(
            "codex-size",
            show(agents_dir, agents_md),
            f"{size} bytes, over Codex's default {CODEX_MAX_BYTES}-byte (32 KiB) "
            "project_doc_max_bytes; Codex drops the rest. Move detail into rules",
            ERROR,
        )
    ]
