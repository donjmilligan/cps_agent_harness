"""Stemmed TF-IDF and cosine similarity over short descriptions. Stdlib only.

This re-implements, in Python, the lexical pipeline of agent-skills
``scripts/run-evals.js`` (MIT, (c) 2025 Addy Osmani; read at commit e997ac5,
lines 65-173): the same stop words, light suffix stripping, clipped-form
aliases, a document of name tokens twice plus description tokens, smoothed
IDF ``log(1 + n / (1 + df))`` and plain cosine. The collision thresholds in
``content.py`` were set against that pipeline, so this one follows it closely
rather than inventing a different weighting the numbers were never measured on.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping

STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "before",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "its",
        "my",
        "need",
        "needs",
        "of",
        "on",
        "or",
        "our",
        "so",
        "that",
        "the",
        "them",
        "this",
        "to",
        "use",
        "want",
        "we",
        "when",
        "with",
        "you",
        "your",
        "help",
        "me",
        "i",
    ]
)

#: Clipped forms people type that never share a stem with the long form.
ALIASES = {
    "doc": "document",
    "docs": "document",
    "config": "configuration",
    "configs": "configuration",
    "auth": "authenticate",
    "authentication": "authenticate",
    "repo": "repository",
    "repos": "repository",
    "dep": "dependency",
    "deps": "dependency",
}

_SUFFIXES = ("ally", "ing", "ations", "ation", "ed", "es", "al")
_NON_WORD = re.compile(r"[^a-z0-9\s-]")
_SPLIT = re.compile(r"[\s-]+")


def stem(token: str) -> str:
    """Light suffix stripping: ``conflicts``/``conflict``, ``branching``/``branch``."""
    t = token
    if len(t) > 10 and re.search(r"ifications?$", t):
        t = re.sub(r"ications?$", "i", t)
    for suffix in _SUFFIXES:
        if len(t) > len(suffix) + 3 and t.endswith(suffix):
            t = t[: -len(suffix)]
            break
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    if len(t) > 4 and t.endswith("e"):
        t = t[:-1]
    if len(t) > 4 and t[-1] == t[-2] and t[-1] not in "aeiou":
        t = t[:-1]
    if len(t) > 3 and t.endswith("y"):
        t = t[:-1] + "i"
    return t


def tokenize(text: str) -> list[str]:
    words = _SPLIT.split(_NON_WORD.sub(" ", text.lower()))
    return [stem(ALIASES.get(w, w)) for w in words if len(w) > 2 and w not in STOP_WORDS]


def document(name: str, description: str) -> Counter[str]:
    """Term counts for one item: its name tokens twice, then its description."""
    name_tokens = tokenize(name.replace("-", " "))
    return Counter([*name_tokens, *name_tokens, *tokenize(description)])


def idf(docs: Iterable[Mapping[str, int]]) -> dict[str, float]:
    docs = list(docs)
    df: Counter[str] = Counter()
    for doc in docs:
        df.update(doc.keys())
    n = len(docs)
    return {term: math.log(1 + n / (1 + count)) for term, count in df.items()}


def cosine(a: Mapping[str, int], b: Mapping[str, int], weights: Mapping[str, float]) -> float:
    va = {t: f * weights.get(t, 0.0) for t, f in a.items()}
    vb = {t: f * weights.get(t, 0.0) for t, f in b.items()}
    dot = sum(w * vb[t] for t, w in va.items() if t in vb)
    na = math.sqrt(sum(w * w for w in va.values()))
    nb = math.sqrt(sum(w * w for w in vb.values()))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


def similarities(items: Mapping[str, tuple[str, str]]) -> list[tuple[str, str, float]]:
    """Pairwise cosine for ``{key: (name, description)}``, keys in sorted order."""
    docs = {key: document(name, desc) for key, (name, desc) in items.items()}
    weights = idf(docs.values())
    keys = sorted(docs)
    return [
        (a, b, cosine(docs[a], docs[b], weights)) for i, a in enumerate(keys) for b in keys[i + 1 :]
    ]
