"""Compare complete English statements before accepting automatic take removals.

Invariants:
- Diagnostics never become cut flags. Test: tests/test_protected_speech.py::test_complete_comparisons
- One comparison pass covers ordinary and scripted takes. Test: tests/test_native_retakes.py::test_protected_speech
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from . import clip_time, trims
from .caption_english import NUMBER_WORDS

GROUPS = {
    "number": NUMBER_WORDS | {"minus", "plus", "negative", "positive"},
    "date": clip_time._MONTHS | set("monday tuesday wednesday thursday friday saturday sunday yesterday today tomorrow".split()),
    "negation": trims._NEGATIONS,
    "condition": {"if", "unless", "when", "until", "provided", "otherwise"},
    "step": set("first second third fourth fifth sixth seventh eighth ninth tenth next then finally last".split()),
}
# Keep the sign, currency, decimal point and percent sign with the number.
_TOKEN = re.compile(r"[+−$£€-]{0,2}(?:\d+(?:[.,:/-]\d+)*|\.\d+)%?|[^\W_]+(?:'[^\W_]+)*")
_END = re.compile(r"""(?<!\.)[.?!]["'”’)]*\s*$""")
_MEASURE = re.compile(r"\s+(?:cups|tablespoons|teaspoons|ounces|pounds|grams|litres|liters|pinches|slices)\s+of\s+\w", re.I)


def editor_match(s: dict, patterns: list[re.Pattern], protected: list[dict]) -> bool:
    """A measured quantity is not a take marker. Respect any other matching direction."""
    instruction = False
    for pattern in patterns:
        for m in pattern.finditer(s["text"]):
            if m[0].lower() != "take two" or not _MEASURE.match(s["text"], m.end()):
                return True
            instruction = True
    if instruction:
        protected.append({"rule": "editor", "sids": [s["id"]], "reasons": ["instruction"]})
    return False


def _facts(words: list[str]) -> list[list[str]]:
    """Include the word after a negation or step marker, and the whole condition or sequence."""
    facts = {name: [] for name in GROUPS}
    after_negation = after_step = sequence = False
    for word in words:
        digits = sum(c.isdecimal() for c in word)
        if digits or word in GROUPS["number"]:
            facts["number"].append(word)
        year = digits == len(word) == 4 and word.isascii() and word.startswith(("19", "20"))
        if word in GROUPS["date"] or year or (digits and word.count("/") + word.count("-") == 2):
            facts["date"].append(word)
        negation = word in GROUPS["negation"] or word.endswith("n't")
        if negation or after_negation:
            facts["negation"].append(word)
        after_negation = negation
        if facts["condition"] or word in GROUPS["condition"]:
            facts["condition"].append(word)
        sequence |= word == "then"
        if sequence or after_step or word in GROUPS["step"]:
            facts["step"].append(word)
        after_step = word == "step" or word in GROUPS["step"]
    return list(facts.values())


def conflicts(pairs: list[tuple[list[str], list[str]]]) -> list[int]:
    """One bit per differing group, in GROUPS order, for every candidate in the recording."""
    return [sum(1 << i for i, (x, y) in enumerate(zip(_facts(a), _facts(b))) if x != y) for a, b in pairs]


def _pairs(sents: list[dict], restarts: list[list[int]], script: dict | None) -> Iterator[tuple[dict, str, str]]:
    lines = script["lines"] if script else []
    manual = {sid for row in lines if row["by"] == "edits" for a in row["attempts"] for sid in a["sids"]}
    for i, j in restarts:
        a, b = sents[i], sents[j]
        if a["id"] not in manual and _END.search(a["text"]) and _END.search(b["text"]):
            yield {"rule": "retake", "sids": [a["id"]], "against": [b["id"]]}, a["text"], b["text"]
    for row in lines:
        if row["by"] == "edits" or row["chosen"] is None:
            continue
        b = row["attempts"][row["chosen"]]
        if not (b["complete"] or _END.search(b["text"])):
            continue
        for a in row["attempts"]:
            if a is not b and (a["complete"] or _END.search(a["text"])):
                yield {"rule": "other_take", "line": row["line"], "sids": a["sids"], "against": b["sids"]}, a["text"], b["text"]


def protect(
    flags: dict[int, list[str]], sents: list[dict], restarts: list[list[int]], script: dict | None = None, *, native: bool = False
) -> list[dict]:
    """Withdraw conflicting automatic flags only. Keep their reasons separate from the cut list."""

    def tokens(text: str) -> list[str]:
        return _TOKEN.findall(text.lower().replace("’", "'"))

    records, pairs = [], []
    for record, a, b in _pairs(sents, restarts, script):
        records.append(record)
        pairs.append((tokens(a), tokens(b)))
    if not pairs:
        return []
    if native:
        from .native.exact import pick
        from .native.retakes import speech_conflicts

        results = pick("speech_conflicts", lambda: speech_conflicts(pairs), lambda: conflicts(pairs), strict=True)
    else:
        results = conflicts(pairs)
    protected = []
    for record, bits in zip(records, results, strict=True):
        if bits and any(record["rule"] in flags[sid] for sid in record["sids"]):
            for sid in record["sids"]:
                flags[sid][:] = [f for f in flags[sid] if f not in {"retake", record["rule"]}]
            protected.append(record | {"reasons": [name for i, name in enumerate(GROUPS) if bits & (1 << i)]})
    return protected
