"""Numbers and names in a script that nobody told Rushes (#904).

Whoever writes a script for somebody else (a model, an agent program) can make a number up. So a number or a name that is not
in the person's own words needs a source. This finds them by rule: numbers in digits and in English words by their value, so
that "two hundred" is 200 and 2.5 is not 25; loose amounts ("dozens", "half", "twice"); and words with a capital in the middle of
a sentence. It cannot tell whether a sentence is true, and a name at the very start of a sentence looks like any other word.

Invariants:
- The same number in another form is the same number. Test: tests/test_idea_facts.py::test_the_same_number_in_another_form
- Opposite numbers need separate sources. Test: tests/test_idea_facts.py::test_opposite_numbers_need_a_source
- The writer and the number check agree on a dash between clauses. Test: tests/test_idea_write.py::test_a_dash_between_clauses_keeps_the_number
- A number that is ten times as much is another one. Test: tests/test_idea_facts.py::test_another_number_is_found
"""

from __future__ import annotations

import re

from ..phrases import is_function

_ONES: dict[str, int] = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
    "nineteen".split()
)}  # fmt: skip
_TENS: dict[str, int] = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALE = {"hundred": 100, "thousand": 1000, "million": 10**6, "billion": 10**9, "trillion": 10**12}
_SMALL = (0, 1, 2, 3)  # "the two of them", "three reasons": counted, not claimed, unless a unit follows
_BEFORE_VALUE = re.compile(r"(?:[:=(]|\b(?:at|by|of|to|is|was|are|were|reach(?:ed|es)?|reads?|equals?|weighs?))$", re.I)
_TEMPERATURE = re.compile(r"(?:\d[\d.,]*|[a-z]+(?:[- ][a-z]+)?)\s*(?:°|degrees?\b|celsius\b|fahrenheit\b)", re.I)
_LOOSE = re.compile(
    r"(dozens?|hundreds|thousands|millions|billions|trillions|half|halves|twice|double|triple|thirds?|quarters?|fifths?|tenths?|percent)"
)
_UNIT = re.compile(
    r"(seconds?|minutes?|hours?|days?|weeks?|months?|years?|decades?|centur(?:y|ies)|degrees?|celsius|fahrenheit|"
    r"(?:kilo)?met(er|re)s?|miles?|kilos?|(?:kilo)?gram(?:me)?s?|pounds?|tons?|tonnes?|feet|foot|inch(?:es)?|"
    r"percent(?:ages?)?|lit(er|re)s?|gallons?|times|dollars?|euros?)"
)
_CALENDAR = frozenset(
    "monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october "
    "november december christmas easter internet earth i".split()
)
_SUP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_PARTS = {
    "°": " degrees ",
    "%": " percent ",
    "‰": " per thousand ",
    "½": " half ",
    "¼": " quarter ",
    "¾": " quarters ",
    "⅓": " third ",
    "⅔": " thirds ",
}
_SHORT = {
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "MM": 1e6,
    "mn": 1e6,
    "mio": 1e6,
    "Mio": 1e6,
    "B": 1e9,
    "bn": 1e9,
    "tn": 1e12,
}  # "12k", "$3M"; "5m" are metres
_WORD = re.compile(r"\d+(?:[.,]\d+)*(?:[⁰¹²³⁴⁵⁶⁷⁸⁹]+|(?:k|K|MM?|mn|[Mm]io|B|bn|tn)(?![^\W\d_]))?|[^\W\d_]+(?:['’][^\W\d_]+)*")


def _value(digits: str) -> float:
    """ "1,000" is a thousand, "2.5" and "2,5" are two and a half."""
    whole = re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", digits)
    if whole:
        return float(re.sub(r"[.,]", "", digits))
    head, _, tail = digits.replace(",", ".").rpartition(".")
    return float(f"{head.replace('.', '')}.{tail}" if head else tail)


def _digits(word: str) -> float:
    """What a number written in digits is worth, with what is written against it: "12k", "10⁶"."""
    digits = re.match(r"[\d.,]*\d", word)
    value, more = _value(digits[0] if digits else "0"), word[digits.end() if digits else 0 :]
    if not more:
        return value
    if more in _SHORT:
        return value * _SHORT[more]
    try:
        return value ** int(more.translate(_SUP))
    except OverflowError:
        return float("inf")


def clause_dashes(text: str) -> str:
    """Mark breaks like an em dash, keeping a possible minus with the value it introduces."""

    def mark(m: re.Match) -> str:
        if _BEFORE_VALUE.search(text, 0, m.start()) or _TEMPERATURE.match(text, m.end()):
            return m[0]
        return " — "

    return re.sub(r"\s+[-–]\s+", mark, text)


def numbers(text: str) -> dict[float | str, str]:
    """Numbers by signed value and loose amounts by name, each with its spelling in the text."""
    out: dict[float | str, str] = {}
    text = clause_dashes(text.strip())
    text = re.sub(r"(\d[%‰°])\s*[-–](?=\s*\d)", r"\1 ", text)  # ranges before expanding the symbols
    text = re.sub(r"([$€£]\s?\d[\d.,]*)m\b", r"\1M", text)  # "$3m" is money, "3m" a length
    text = re.sub(r"(\d)½", r"\1.5", text).replace("1/2", "½")
    for symbol, said in _PARTS.items():
        text = text.replace(symbol, said)
    matches = list(_WORD.finditer(text))
    words = [m[0] for m in matches]
    k = 0
    while k < len(words):
        w = words[k].lower()
        before = text[matches[k - 1].start() if k else 0 : matches[k].start()]
        sign = re.search(r"(?<!\w)(?:[-−–]|minus\b|negative\b)\s*(?:[$€£]\s*)?$", before, re.I)
        if sign and sign[0][0] in "-–" and re.search(r"\d\s+$", before[: sign.start()]):
            sign = None  # a range such as 10 - 20
        prefix = sign[0] if sign else ""
        if w[0].isdecimal():  # not "²", which is no number of its own
            value, j = _digits(words[k]), k + 1
            while j < len(words) and (more := _SCALE.get(words[j].lower()) or _SHORT.get(words[j])):  # "3 million", "5 bn"
                value, j = value * more, j + 1
            out.setdefault(-value if sign else value, prefix + " ".join(words[k:j]))
            k = j
            continue
        if w in _ONES or w in _TENS or (w == "a" and k + 1 < len(words) and words[k + 1].lower() in _SCALE):
            value, j = _spoken(words, k)
            after = words[j].lower() if j < len(words) else ""
            gap = text[matches[j - 1].end() : matches[j].start()] if after else ""
            measured = _UNIT.fullmatch(after) and gap.strip() in ("", "-") and not (value == 1 and after == "day")
            if sign or value not in _SMALL or measured:
                out.setdefault(-value if sign else value, prefix + " ".join(words[k:j]))
            k = j
            continue
        if w in _SCALE:
            out.setdefault(float(_SCALE[w]), words[k])
        elif m := _LOOSE.fullmatch(w):
            out.setdefault(m[1].rstrip("s"), words[k])
        k += 1
    return out


def _spoken(words: list[str], k: int) -> tuple[float, int]:
    """The number said from word ``k`` on, and the word after it: "one hundred and fifty" is 150."""
    total = part = 0
    j = k
    while j < len(words):
        w = words[j].lower()
        after = words[j + 1].lower() if j + 1 < len(words) else ""
        if w == "a" and j == k:
            part = 1
        elif w in _ONES and (j == k or part % 10 == 0 and _ONES[w] < 10 and part % 100 != 10 or part % 100 == 0):
            part += _ONES[w]
        elif w in _TENS and part % 100 == 0:
            part += _TENS[w]
        elif w == "hundred" and part:
            part *= 100
        elif w in _SCALE and part:
            total, part = total + part * _SCALE[w], 0
        elif not (w == "and" and (total or part >= 100) and (after in _ONES or after in _TENS)):
            break
        j += 1
    return float(total + part), max(j, k + 1)


def names(text: str) -> list[str]:
    """Words with a capital in the middle of a sentence, without the days, the months and "I"."""
    out = []
    start = True
    for m in re.finditer(r"\S+", text):
        raw = m[0]
        word = raw.strip("\"'“”‘’«»„()[]{}.,;:!?…–—-")
        if word and word[0].isupper() and not start and not is_function(word):
            bare = re.sub(r"['’]s$", "", word)
            if bare.split("'")[0].split("’")[0].lower() not in _CALENDAR:
                out.append(bare)
        if word:
            start = bool(re.search(r"[.!?…:][\"'”’)\]]*$", raw))
    return out


def unsourced(text: str, known: str, language: str = "en") -> str | None:
    """The number or the name in ``text`` that ``known`` does not hold, in words, or None. In languages other than English a
    capital says nothing about a name, so only numbers are looked at."""
    have = numbers(known)
    if odd := [w for v, w in numbers(text).items() if v not in have]:
        return f"the number {odd[0]}" if odd[0][0].isdigit() else f"the amount “{odd[0]}”"
    if language.split("-")[0].lower() not in ("en", "auto", ""):
        return None
    there = {re.sub(r"['’]s$", "", w.strip("\"'“”‘’«»„()[]{}.,;:!?…–—-")).casefold() for w in known.split()}
    odd_names = [n for n in names(text) if n.casefold() not in there]
    return f"the name {odd_names[0]}" if odd_names else None
