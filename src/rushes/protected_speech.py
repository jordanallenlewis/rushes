"""Compare complete English statements before accepting automatic take removals.

Invariants:
- Diagnostics never become cut flags. Test: tests/test_protected_speech.py::test_complete_comparisons
- Script ranking and retakes use the same facts. Test: tests/test_native_retakes.py::test_protected_speech
"""

from __future__ import annotations

import re

from . import clip_time, trims
from .caption_english import NUMBER_WORDS

GROUPS = {
    "number": NUMBER_WORDS | {"minus", "plus", "negative", "positive"},
    "date": clip_time._MONTHS | set("monday tuesday wednesday thursday friday saturday sunday yesterday today tomorrow".split()),
    "negation": trims._NEGATIONS,
    "condition": {"if", "unless", "when", "until", "provided", "otherwise"},
    "step": set("first second third fourth fifth sixth seventh eighth ninth tenth next then finally last".split()),
}
_DAYS = {str(i) for i in range(1, 32)}
CONTEXT = (trims.FUNCTION_WORDS, clip_time._MONTHS, _DAYS, clip_time._TENS, clip_time._ONES)
# Keep the sign, currency, decimal point and percent sign with the number.
_TOKEN = re.compile(r"[+−$£€-]{0,2}(?:\d+(?:[.,:/-]\d+)*|\.\d+)%?|,|[^\W_]+(?:'[^\W_]+)*")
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


def tokens(text: str) -> list[str]:
    """Keep signed quantities intact and give contracted negations a word of their own."""
    words = []
    for word in _TOKEN.findall(text.lower().replace("’", "'")):
        if word == "cannot":
            words.extend(["can", "not"])
        elif "'" in word:
            words.extend(trims.tokens(word))
        else:
            words.append(word)
    return words


def _fact_bits(word: str) -> int:
    bits = sum(1 << i for i, group in enumerate(GROUPS.values()) if word in group)
    digits = sum(c.isdecimal() for c in word)
    if digits:
        bits |= 1
        year = digits == len(word) == 4 and word.isascii() and word.startswith(("19", "20"))
        if year or word.count("/") + word.count("-") == 2:
            bits |= 2
    if word.endswith("n't"):
        bits |= 4
    return bits


def facts(words: list[str]) -> list[list[str]]:
    """Preserve order and multiplicity. Record which side of a contrast is negated."""
    result: list[list[str]] = [[] for _ in GROUPS]
    contrast = False
    for i, word in enumerate(words):
        bits = _fact_bits(word)
        if i and word == "but":
            contrast = True
        if contrast and bits & 4:
            result[2].append("but")
        if i and words[i - 1] == "step" and bits & 1:
            bits |= 16
        for k, values in enumerate(result):
            if bits & (1 << k):
                values.append(word)
    return result


def _single_fact(words: list[str]) -> int:
    """Classify just the changed span. A year or ISO date has two bits but is one fact."""
    if not 1 <= len(words) <= 2:
        return 0
    bits = _fact_bits(words[0])
    if len(words) == 2:
        if words[0] in clip_time._MONTHS and words[1] in _DAYS:
            return 2
        return 1 if words[0] in clip_time._TENS and words[1] in clip_time._ONES else 0
    return 2 if bits & 2 else bits & 5


# "In 2018 we won the cup. In 2019 we won the cup." are two events: an opening like this says which one is meant.
_FRAMES = set("in on at by from during for after before since under over around".split())


def _framed(a: list[str], b: list[str]) -> bool:
    """The changed fact opens the sentence, so it names a case of its own and corrects nothing."""
    return a[0] in _FRAMES or a[:2] != b[:2]


_PARALLEL = 32
_CORRECTION = 64


def _parallel(a: list[str], b: list[str]) -> bool:
    """Two replacements around a shared word or clause boundary, ignoring a longer ending."""
    if min(len(a), len(b)) < 3 or (a[0] in trims.FUNCTION_WORDS and b[0] in trims.FUNCTION_WORDS):
        return False
    if "," in a[1:] and "," in b[1:]:
        i, j = a.index(",", 1), b.index(",", 1)
    else:
        i = j = next((k for k in range(1, min(len(a), len(b))) if a[k] == b[k]), len(a))
    while i < len(a) and j < len(b) and a[i] == b[j]:
        i += 1
        j += 1
    return i < len(a) and j < len(b)


def _compare(a: list[str], b: list[str], minimum: int) -> int:
    if a == b:
        return 0
    n = min(len(a), len(b))
    start = end = 0
    while start < n and a[start] == b[start]:
        start += 1
    while start + end < n and a[-end - 1] == b[-end - 1]:
        end += 1
    # "twenty" to "twenty five" changes one number. Keep its shared tens word.
    if start and start + end == n and a[start - 1] in clip_time._TENS:
        start -= 1
    x, y = a[start : len(a) - end], b[start : len(b) - end]
    left, right = facts(a), facts(b)
    bits = sum(1 << i for i, (u, v) in enumerate(zip(left, right)) if u != v and (i < 3 or (u and v)))
    if bits:
        if start + end >= minimum and bits < 8:
            lkind, rkind = _single_fact(x), _single_fact(y)
            if (lkind and lkind == rkind) or (lkind == 4 and not y) or (rkind == 4 and not x):
                bits |= _CORRECTION
        return bits
    # Replacing the entire requirement ("if paid" vs "if approved") changes eligibility.
    if not end and start and a[start - 1] == "if" and len(x) == len(y) == 1:
        return 8
    if not _parallel(x, y):
        return 0
    return 8 if left[3] else 16 if left[4] else _PARALLEL


def conflicts(pairs: list[tuple[list[str], list[str]]], minimum: int = 3) -> list[int]:
    """One bit per reason, plus a marker for a possible single-fact correction."""
    return [_compare(a, b, minimum) for a, b in pairs]


def protect(
    flags: dict[int, list[str]],
    sents: list[dict],
    restarts: list[list[int]],
    script: dict | None = None,
    *,
    minimum: int = 3,
    corrections: list[dict] | None = None,
    native: bool = False,
) -> list[dict]:
    """Compare complete statements. A script choice already settles all attempts of that line."""
    scripted = {sid for row in (script or {}).get("lines", []) for a in row["attempts"] for sid in a["sids"]}
    proposed = dict(restarts)
    records, pairs = [], []
    for i, a in enumerate(sents[:-1]):
        # A correction can come before the third word. Check the rest of the sentence too.
        j = proposed.get(i, i + 1)
        b = sents[j]
        if a["id"] in scripted or not _END.search(a["text"]) or not _END.search(b["text"]):
            continue
        if i not in proposed and (flags[a["id"]] or set(flags[b["id"]]) - {"retake"} or b["id"] in scripted):
            continue
        records.append((a["id"], b["id"], j == i + 1))
        pairs.append((tokens(a["text"]), tokens(b["text"])))
    if not pairs:
        return []
    if native:
        from .native.exact import pick
        from .native.retakes import speech_conflicts

        results = pick(
            "speech_conflicts", lambda: speech_conflicts(pairs, minimum), lambda: conflicts(pairs, minimum), strict=True
        )
    else:
        results = conflicts(pairs, minimum)
    protected = []
    for (sid, other, adjacent), (a, b), bits in zip(records, pairs, results, strict=True):
        if not bits:
            continue
        reasons = [name for i, name in enumerate((*GROUPS, "parallel")) if bits & (1 << i)]
        record = {"sids": [sid], "against": [other], "reasons": reasons}
        if adjacent and bits & _CORRECTION and ("retake" in flags[sid] or not _framed(a, b)):
            if "retake" not in flags[sid]:
                flags[sid].append("retake")
            if corrections is not None:
                corrections.append(record | {"uncertain": True})
        elif "retake" in flags[sid]:
            flags[sid].remove("retake")
            protected.append({"rule": "retake"} | record)
    return protected
