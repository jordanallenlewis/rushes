"""Which part of a clip fits what is said (#999): a map that runs from 1880 to 2023 shows its last years over "this
decade", and the 1950s over "in the 1950s".

``times`` reads the words: every time somebody names, as the years it spans (``NOW`` for the present). ``running`` tells
which years a clip runs through: from the profile (``years``), its file name ("warming_1880-2023.mp4") or the year
counter in its picture. ``fit`` puts the two together for the storyboard; the ``broll`` step reads the words the same way
and lays its own window over the years (``meant``). The
storyboard page does the same sum in ``ui/src/lib/clipTime.ts`` and ``tests/data/clip-time.json`` holds the examples both
must agree on.

A clip that is not known to run through years is left alone, and so is one over words that name no time. So is one over
words that are not clear ("now you see how it rose", "2000 people"): the clip then plays as it does without years, which
is better than years that contradict the words.

Invariants:
- The page and this module choose the same part. Test: tests/test_clips_in_time.py::test_the_page_and_the_build_choose_the_same_part
- Words that only look like a time ("ocean current", "2000 people", "Now, let us start") move nothing. Test: tests/test_clips_in_time.py::test_words_that_name_no_time
- The last year that is seen is the last one the words mean, or as early as the clip can end. Test: tests/test_clips_in_time.py::test_common_sentences_show_no_year_that_contradicts_them
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

NOW = 9999  # the present, as a year: the clip's end
BEFORE_S = 0.5  # a word said this shortly before the picture comes in still belongs to it
SENTENCE_S = 10.0  # a word of the same sentence further away than this is about something else (words without full stops)
NEAR_Y = 30  # a year this shortly before the clip's first is meant for its start; a later one than its last for its end
AFTER_Y = 30  # "after 1950": the years that came next
SPAN_MIN_Y = 3  # "2019-2020" in a file name is when it was filmed, not what it runs through
READS = 6  # frames looked at for a year counter
Run = list[list[float]]  # [[share of the clip, year], ...], both rising

_YEAR = re.compile(r"^(?:mid-)?(\d{4})('?s)?$")
_YEARS = re.compile(r"^(\d{4})[-–—](\d{4})$")
_SHORT_DECADE = re.compile(r"^('?)([2-9]0)'?s$")
_CENTURY = re.compile(r"^(\d{1,2})(?:st|nd|rd|th)$")
_ORDINALS: dict[str, int] = {
    w: n for n, w in enumerate("eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(), 11)
} | {"twenty-first": 21}  # fmt: skip
_TIME_OF = {"year", "years", "decade", "decades", "century", "centuries", "month", "months", "week", "weeks", "season", "summer",
            "winter", "spring", "autumn", "fall"}  # fmt: skip
_LONG = {"year": 1, "years": 1, "decade": 10, "decades": 10, "century": 100, "centuries": 100}
_MEASURED = {
    "miles", "mile", "kilometers", "kilometres", "km", "meters", "metres", "feet", "degrees", "dollars", "euros", "pounds", "tons",
    "tonnes", "percent", "times", "years", "hours", "days", "watts", "kilograms", "kilos", "pixels", "words",
}  # fmt: skip
_COUNTED = _MEASURED | {
    "people", "stations", "rows", "lines", "files", "frames", "items", "islands", "species", "homes", "houses", "families",
}  # fmt: skip
_UP_TO = {
    "to",
    "until",
    "till",
    "through",
    "and",
}  # between the two ends of a stretch: "from 1950 to now", "between 1950 and now"
_MONTHS = {
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
}
# in front of a number: it is a year, whatever comes after it
_IN = {"in", "since", "during", "until", "till", "year", "early", "mid", "late", "summer", "winter", "spring", "autumn", *_MONTHS}
# in front of a number: a year, or as many as that
_WHEN = {"from", "to", "through", "after", "before", "and", "between", "by", "the", "here"}
_BETWEEN = {"turn", "in", "the", "of", "it", "was", "were", "is", "with", "to", "what", "around", "about", "year", "those", "that", "back",
            "records", "record", "began", "keeping", "started", "at", "least", "early", "mid", "late", "roughly", "beginning", "end",
            "start", "middle"}  # fmt: skip
_CLICKS = {"click", "press", "open", "take", "watch", "scroll", "drag", "pick", "choose", "type", "select", "this", "that", "here",
           "here's", "for", "back", "to", "on", "comes", "let", "let's"}  # fmt: skip
_SHOWS = {"know", "go", "look", "turn", "move", "come", "get", "start", "begin", "talk", "show", "want", "will", "can", "learn",
          "explore", "build", "make", "cover", "discuss", "dive", "visit", "find", "use", "need", "take", "compare", "ask", "follow",
          "continue", "finish", "end"}  # fmt: skip
_OPENERS = {
    "so",
    "and",
    "but",
    "okay",
    "ok",
    "well",
    "alright",
    "all",
    "yes",
    "no",
    "oh",
    "hey",
    "um",
    "uh",
    "guys",
    "everyone",
    "because",
}
_BEFORE_TIME = (
    "us", "me", "subscribe", "for watching", "watch the video", "click on the map", "click on it", "press play",
    "uploaded this video", "made this video", "my camera broke", "my camera stopped",
)  # fmt: skip
_VIDEO = ("upload", "subscri", "video", "episode", "channel", "tutorial", "vlog", "film", "footage", "welcome", "thank", "sponsor",
          "livestream", "click", "comment", "lesson")  # fmt: skip
_WARMER = set(
    "more less fewer warmer hotter cooler colder higher lower larger bigger smaller thinner thicker drier wetter faster slower "
    "stronger weaker worse better deeper older younger longer shorter gone almost nearly hot cold warm cool dry wet melting".split()
)
_OF = {"of", "de", "del", "von", "en", "im", "anno"}  # "the map of 1900 shows", but "they played 2000 shows"
# after "1900" and the like: words that end in "s" and are no things to count, in English and where French, Spanish and
# German put a year in front of them
_NO_THINGS = set(
    "shows looks marks stands sees seems remains stays begins starts ends brings makes gives comes goes becomes feels means says tells "
    "lies lets takes keeps turns proves appears less does".split()
)
_LITTLE = set(  # these are never things to count
    "always perhaps besides across towards nevertheless versus unless thus dans sans sous vers mais puis après depuis alors "
    "pues antes después entonces menos eines dieses bereits damals".split()
)
# "today we are at 1.5 degrees", "today we have less ice": what we are and have is about the world where one of these is said
_WORLD = _WARMER | set(
    "warmest hottest coldest coolest driest wettest highest lowest twice half degree degrees percent record records seeing living losing "
    "emitting burning warming facing".split()
)
_TEENS: dict[str, int] = {
    w: n for n, w in enumerate("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), 10)
}
_TENS: dict[str, int] = {w: n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_ONES: dict[str, int] = {w: n for n, w in enumerate("one two three four five six seven eight nine".split(), 1)}


def _plain(word: str) -> str:
    word = re.sub(r"^(?:mid|early|late)-", "", word.casefold().replace("’", "'").strip('.,;:!?"“”()'))
    return word if _SHORT_DECADE.match(word) else re.sub(r"[^\w'-]+", "", word).strip("'-")


def _under_100(toks: list[str]) -> tuple[int, int] | None:
    """(number, how many words) of a number under a hundred that is written out."""
    if not toks:
        return None
    first, *rest = toks[0].split("-") + toks[1:2]
    if first in _TEENS:
        return _TEENS[first], 1
    if first in _TENS:
        joined = "-" in toks[0]
        one = _ONES.get(rest[0]) if rest else None
        return _TENS[first] * 10 + (one or 0), 1 if joined or one is None else 2
    return (_ONES[first], 1) if first in _ONES else None


def _spelled(toks: list[str]) -> tuple[int, int, bool] | None:
    """(year, how many words, a decade?) of a year that is written out: "nineteen fifty three", "the nineteen fifties"."""
    if toks[:2] == ["two", "thousands"]:
        return 2000, 2, True
    if toks[:2] == ["two", "thousand"]:
        rest = toks[2:]
        skip = rest[:1] == ["and"]
        n = _under_100(rest[skip:])
        return (2000 + n[0], 2 + skip + n[1], False) if n else (2000, 2, False)
    if toks and "-" in toks[0]:  # "twenty-ten"
        toks = [*toks[0].split("-"), *toks[1:]] if toks[0].split("-")[-1] in _TEENS else toks
        if toks[0] in _TENS and toks[1] in _TEENS:
            return (2000 + _TEENS[toks[1]], 1, False) if toks[0] == "twenty" else None
    head = {"eighteen": 1800, "nineteen": 1900, "twenty": 2000}.get(toks[0]) if toks else None
    if head is None or len(toks) < 2:
        return None
    if toks[1] == "hundreds" and head < 2000:
        return head, 2, True
    if toks[1] == "hundred" and head < 2000:
        n = _under_100(toks[3:]) if toks[2:3] == ["and"] else None
        return (head + n[0], 3 + n[1], False) if n else (head, 2, False)
    if toks[1] in ("oh", "o") and toks[2:] and toks[2] in _ONES:
        return head + _ONES[toks[2]], 3, False
    if toks[1].endswith("ies") and toks[1][:-3] + "y" in _TENS:
        return head + _TENS[toks[1][:-3] + "y"] * 10, 2, True
    n = _under_100(toks[1:])
    return (head + n[0], 1 + n[1], False) if n and n[0] >= 10 else None


def _in_a_year(tok: str) -> bool:
    """Whether a word can be part of a time that is written out: "fifty", "1950s", "20th", "century"."""
    known = _under_100([tok]) is not None or tok in ("hundred", "thousand", "hundreds", "oh")
    return (
        known or bool(_YEAR.match(tok) or _CENTURY.match(tok)) or tok in _ORDINALS or tok[:-3] + "y" in _TENS or tok in _TIME_OF
    )


def _ends_a_stretch(toks: list[str], i: int) -> bool:
    """Whether a word about now at ``i`` is where a stretch of years ends: "between 1950 and now", "from the 1950s to the
    present". Then it says when, whatever comes after it ("between 1950 and now you see how it rose")."""
    way = ("the", "right", "just", "up", "all", "way")  # "from 1950 all the way up to now"
    k = i - 1
    while k >= 0 and toks[k] in way:
        k -= 1
    if k < 1 or toks[k] not in _UP_TO:
        return False
    j = k - 1
    while j >= 0 and toks[j] in way:
        j -= 1
    others = 2  # "from the cool 1950s to now"
    while j >= 0 and toks[j] not in ("between", "from"):
        if toks[j] in _UP_TO and not (toks[j] == "and" and toks[j - 1] in ("hundred", "thousand")):
            return False  # it has its end already: "between 1950 and 1980, and now we go on"
        known = _in_a_year(toks[j]) or toks[j] in _MONTHS or toks[j] in _BETWEEN - {"it", "is", "was", "were"} or toks[j] == "ago"
        others -= not known
        if others < 0:
            return False
        j -= 1
    begins = toks[j] if j >= 0 else ""
    return any(_in_a_year(w) for w in toks[j + 1 : k]) and (begins == ("between" if toks[k] == "and" else "from"))


def _doing(verb: str, rest: Sequence[str]) -> bool:
    """Whether "we ``verb`` ``rest``" is what is done in the video ("we are looking at", "we have a map"), not how the world is
    ("we are at 1.5 degrees", "we have less ice"). Where nothing says that, it is taken for the video."""
    if verb in ("are", "were", "have", "use", "need", "find", "make", "we're", "you're", "we've", "you've"):
        return not _WORLD & set(rest)
    return verb in _SHOWS or (verb == "see" and bool(rest) and rest[0] in ("how", "what", "why", "where", "that", "the"))


def _to_us(said: Sequence[str]) -> bool:
    """ "now let us", "today I will show", "now you can see", "today we look at": the words after it are about the video, not a time."""
    who, does, rest = said[0] if said else "", said[1] if len(said) > 1 else "", said[2:]
    if who in ("we're", "you're", "we've", "you've"):
        return _doing(who, said[1:])
    return who in ("let", "let's", "lets", "we'll", "you'll") or (who in ("we", "you") and _doing(does, rest))


def _about_us(toks: list[str], i: int) -> bool:
    """Whether the words around a "today" are about the video or who made it: "I uploaded this today", "thanks for watching
    today". "I think it is warmer today" is not."""
    before = " " + " ".join(toks[:i])
    after = " ".join(toks[i + 1 :]) + " "
    return (
        any(before.endswith(" " + phrase) for phrase in _BEFORE_TIME)
        or after.startswith(("i will show ", "i want to show ", "i am going to show ", "i'll show ", "i uploaded ", "i filmed "))
        or (before.endswith(" i") and after.startswith(("made ", "recorded ", "uploaded ")))
        or (i >= 2 and toks[i - 2] in ("uploaded", "recorded", "filmed", "posted", "made") and toks[i - 1] in ("this", "it"))
    )


def _number_before(toks: list[str], end: int) -> int | None:
    """The number written before word ``end``: "a hundred and forty", "25", "a few"; None: none that can be counted."""
    k = end
    while k > 0 and (_count(toks[k - 1]) is not None or (toks[k - 1] == "and" and k > 1 and toks[k - 2] == "hundred")):
        k -= 1
    if k > 0 and toks[k - 1].startswith(("thousand", "million", "billion")) or (k > 0 and toks[k - 1] == "and"):
        return None
    total = 0
    for tok in toks[k:end]:
        if tok != "and":
            n = _count(tok) or 0
            total = max(1, total) * 100 if tok == "hundred" else total + n
    return total or None


def _count(tok: str) -> int | None:
    if re.fullmatch(r"[0-9]{1,6}", tok):
        return int(tok)
    n = _under_100([tok])
    return n[0] if n else {"a": 1, "an": 1, "few": 5, "couple": 2, "several": 5, "hundred": 100}.get(tok)


def times(words: Sequence[tuple[str, float]], ends: Sequence[int] | None = None) -> list[list[float]]:
    """Every time that is named in ``words`` (``(text, second)``): ``[second, from second, to second, first year, last
    year]``. The two seconds are those of the first and the last word of its sentence. The present is ``NOW``; "forty years
    ago" is ``NOW - 40``. ``ends``: the last word of every sentence, where that is known better than from the full stops."""
    raw = [str(w[0]).strip() for w in words]
    toks = [_plain(w) for w in raw]
    if ends is None:
        ends = [i for i, w in enumerate(raw) if re.search(r"[.!?][\"'”’)]*$", w)]
    out: list[list[float]] = []
    start = 0
    for end in [*ends, len(raw) - 1]:
        if end < start:
            continue
        for i, a, b in _named(raw[start : end + 1], toks[start : end + 1]):
            out.append([words[start + i][1], words[start][1], words[end][1], a, b])
        start = end + 1
    return out


def _qualified(toks: list[str], i: int, a: int, b: int) -> tuple[int, int]:
    """The part of the years ``a`` to ``b`` (a century, a decade) that the words before word ``i`` ask for: "the early 20th
    century", "at the beginning of this century"."""
    k = i - 1
    many, skip = 1, ("the", "of", "in", "this", "half", "last", "years", "days", "part", "parts", "decades", "stages")
    while (
        k >= 0
        and (toks[k] in skip or toks[k] in _ONES or toks[k] == "few")
        and not (toks[k] == "last" and "decades" in toks[k:i])
    ):
        many = _ONES.get(toks[k], many)
        k -= 1
    word, size = toks[k] if k >= 0 else "", b - a + 1
    if word == "decade" and k and toks[k - 1] in ("first", "last"):
        return (a, a + size // 10 - 1) if toks[k - 1] == "first" else (b - size // 10 + 1, b)
    if word == "turn":
        return a - 1, a - 1
    if word in ("before", "until", "till") or (word == "to" and k and toks[k - 1] == "up"):
        return a - 1, a - 1
    if word in ("early", "first", "opening") and size > 10:
        between = toks[k:i]
        long = size // 2 if "half" in between else 10 * many if "decades" in between and many > 1 else size * 3 // 10
        return a, a + long - 1
    if word in ("beginning", "start", "dawn"):
        return a, a + size // 10 - 1
    if word in ("mid", "middle") and size > 10:
        return a + size * 4 // 10 - 1, a + size * 6 // 10 - 1
    return a, b


def _century(raw: list[str], toks: list[str], i: int) -> tuple[int, int, int] | None:
    """(first year, last year, how many words) of a century: "20th century", "twentieth", "twenty first", "19th and 20th
    centuries"."""
    at = lambda k: toks[k] if 0 <= k < len(toks) else ""  # noqa: E731
    word, n = at(i), 1
    joined = word.endswith("-century")
    word = word.removesuffix("-century")
    if word == "twenty" and at(i + 1) == "first":
        word, n = "twenty-first", 2
    c = int(m[1]) if (m := _CENTURY.match(word)) else _ORDINALS.get(word)
    if c is None or not 10 <= c <= 21:
        return None
    after = at(i + n)
    if not joined and not after.startswith("centur"):
        other = _century(raw, toks, i + n + 1) if after in ("and", "to", "or", "through") else None
        if other is None:
            return None
    n += not joined and after.startswith("centur")
    a, b = _qualified(toks, i, c * 100 - 99, c * 100)
    if re.match(r"\W*(mid|early|late)-", raw[i].casefold()):
        a, b = _qualified([re.sub(r"\W", "", raw[i].casefold().partition("-")[0]), ""], 1, c * 100 - 99, c * 100)
    return a, b, n


def _decade(raw: list[str], toks: list[str], i: int, found: list[tuple[int, int, int]], warm: bool) -> int | None:
    """The first year of a decade that is said without its century: "the '80s", "the early fifties". Not an age ("in her
    early thirties", "in his 30s") and not a temperature."""
    t, before = toks[i], toks[i - 1] if i else ""
    if m := _SHORT_DECADE.match(t):
        tens = int(m[2])
    elif t.endswith("ies") and t[:-3] + "y" in _TENS:
        tens = 10 * _TENS[t[:-3] + "y"]
    else:
        return None
    if warm or {"highs", "lows", "reached", "reach", "hit", "topped", "thermometer"} & set(toks):
        return None
    named = before == "the" or (before in ("early", "mid", "late") and i > 1 and toks[i - 2] == "the")
    beside = i > 1 and before in ("and", "to", "or") and any(f[0] == i - 2 and f[2] == f[1] + 9 for f in found)
    short = raw[i].lstrip('(“"').startswith(("'", "’", "‘")) and before not in ("his", "her", "their", "my", "your", "our")
    return 1900 + tens if named or beside or short else None


def _named(raw: list[str], toks: list[str]) -> list[tuple[int, int, int]]:
    """The times of one sentence: ``(word, first year, last year)``."""
    out: list[tuple[int, int, int]] = []
    warm = any(t.startswith(("degree", "temperature", "fahrenheit", "celsius")) for t in toks)
    bare = [r.strip('.,;:!?"“”()…–—').strip("'‘’") for r in raw]
    i = 0
    while i < len(toks):
        t, n = toks[i], 1
        year = None
        if m := _YEARS.match(bare[i]):
            if 1000 <= int(m[1]) < int(m[2]) <= 2199:
                out.append((i, int(m[1]), int(m[2])))
        elif (m := _YEAR.match(t)) and re.match(r"^(?:mid-|early-|late-)?\d{4}(?:['’]?s)?$", bare[i].casefold()):
            year = (int(m[1]), bool(m[2]))  # "$2000", "2000%" and "2,000" are none
        elif found := _century(raw, toks, i):
            a, b, n = found
            out.append((i, a, b))
        elif got := _spelled(toks[i : i + 6]):
            year, n = (got[0], got[2]), got[1]
        elif (tens := _decade(raw, toks, i, out, warm)) is not None:
            year = (tens, True)
        if year is not None and 1000 <= year[0] <= 2199:
            if year[1]:  # "the 1800s" are a hundred years; "the 1900s" and "the 2000s" may be ten, which lie in both
                last = year[0] + (99 if year[0] % 100 == 0 and year[0] < 1900 else 9)
                part = re.match(r"\W*(mid|late)\b", raw[i].casefold()) or re.match("(mid|late)$", toks[i - 1] if i else "")
                if year[0] == 1900 and part:  # "the late 1900s" are not the ten years from 1900 on
                    last = 1999 if part[1] == "late" else 1959
                before = "before" in (toks[i - 1] if i else "", toks[i - 2] if i > 1 else "")
                out.append((i, year[0], year[0] if before else last))
            elif not _counts(raw, toks, i, n, year[0]):
                out.append((i, year[0], year[0]))
        elif year is None and (span := _present(raw, toks, i, bool(out))):
            out.append((i, *span))
        i += n
    return _compared(raw, toks, out)


def _counts(raw: list[str], toks: list[str], i: int, n: int, year: int) -> bool:
    """Whether the number of ``n`` words at ``i`` says how many and not when: "2000 trees", but not "in 2012 people noticed",
    "in 2000 scientists found" or "the 1998 floods"."""
    at = lambda k: toks[k] if 0 <= k < len(toks) else ""  # noqa: E731
    before, after, then, round_ = at(i - 1), at(i + n), at(i + n + 1), year % 100 == 0
    if after == "by" and then.isdigit() or before == "by" and at(i - 2).isdigit():
        return True  # "1920 by 1080"
    if before == "than" and at(i - 2) in ("more", "less", "fewer", "greater"):
        return True
    if raw[i + n - 1][-1:] in tuple(",;:"):
        return False  # "in 2000, people noticed"
    if before in _IN:
        return after in _MEASURED and round_  # "in 2000 miles"
    if before in ("to", "and", "until", "through") and (
        re.fullmatch(r"\d{4}", at(i - 2)) or at(i - 2) in {**_ONES, **_TENS, **_TEENS}
    ):
        return False  # "from 1900 to 2000 people moved"
    if i == 1 and before in ("from", "by", "before", "after", "around"):  # "by 2000 people had left"
        return after in _MEASURED and round_
    if after in _COUNTED:
        return round_ or before not in _WHEN
    several = (
        round_
        and len(after) > 3
        and after.endswith("s")
        and after != "this"
        and after not in _LITTLE
        and not (after in _NO_THINGS and before in _OF)
    )
    return after == "of" or (several and before not in _WHEN and then not in ("a", "an", "the", "its"))


_IS = {"is", "are", "it's", "they're", "that's", "has", "have", "we're", "there's", "today", "now"}


def _compared(raw: list[str], toks: list[str], found: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """The times of a sentence that say when. A year that is named comes first: a word about now counts beside it only where
    the two are joined ("from 1950 to today") or set against each other ("in 1950 it was cool, but now it is hot"), not in
    "in 1950 there was more ice than today". What something is compared with does not count: "warmer than in 1950" is about
    now. "Since 1950" is about that year and all that came after it, unless another year is what the sentence is about."""
    at = lambda k: toks[k] if 0 <= k < len(toks) else ""  # noqa: E731
    if not found:
        return found

    def beside(f: tuple[int, int, int], *words: str) -> bool:
        k = f[0] - 1
        while k >= 0 and (toks[k] in _BETWEEN or (ago(f) and _count(toks[k]) is not None) or toks[k] in _LONG):
            k -= 1
        return k >= 0 and (toks[k] in words or (toks[k] == "like" and k > 0 and toks[k - 1] == "nothing" and "than" in words))

    ago = lambda f: NOW - 1000 < f[2] < NOW  # noqa: E731
    base = lambda f: beside(f, "above", "below", "over", "under") and at(f[0] + 1) in ("level", "levels", "average", "values")  # noqa: E731
    versus = lambda f: base(f) or beside(f, "unlike", "than", "compared")  # noqa: E731

    def goes_on(f: tuple[int, int, int]) -> int | None:
        """The last year of "since 1950" and "from 1950 on" (now), and of "after 1950" (the time after it, not "two years after
        1950" or "shortly after 1950")."""
        k = f[0] - 1
        while at(k) in ("the", "early", "mid", "late", "about", "around"):
            k -= 1
        on = any(at(f[0] + n) in ("onward", "onwards") for n in (1, 2)) or (
            at(k) == "from" and at(f[0] + 1) == "on" and at(f[0] + 2) != "average"
        )
        if on or beside(f, "since"):
            return NOW
        near = at(k - 1) in (
            "shortly",
            "soon",
            "just",
            "right",
            "immediately",
            "long",
            "day",
            "week",
            "month",
            "year",
            "decade",
            "looked",
        )
        return f[2] + AFTER_Y if at(k) == "after" and not near and _count(at(k - 2)) is None else None

    def joined(year: tuple[int, int, int], now: tuple[int, int, int]) -> bool:
        k, between = now[0], [w for w in toks[year[0] + 1 : now[0]] if not _in_a_year(w)]
        ranged = bool(_UP_TO & set(between)) and set(between) <= _UP_TO | {"up", "right", "just", "all", "the", "way"}
        opens = at(k - 1) in ("but", "while", "whereas", "yet", "and") or raw[k - 1][-1:] in tuple(",;:")
        return k > year[0] and (ranged or (opens and at(k) in ("now", "today", "nowadays", "currently", "this", "these")))

    now = [f for f in found if f[2] == NOW and not versus(f)]
    backs = [f for f in found if ago(f) and not versus(f)]
    years = [f for f in found if f[2] <= NOW - 1000]
    named = [f for f in years if not versus(f)]
    since = [f for f in named if goes_on(f) == NOW]
    plain = [f for f in named if f not in since]
    if fine := [f for f in plain if f[2] - f[1] < 90]:
        plain = fine  # "the driest summer of the last century was 1976"
    if plain:
        if len(plain) == 1 and (last := goes_on(plain[0])):
            plain = [(*plain[0][:2], last)]
        return sorted([*plain, *(f for f in now if any(joined(y, f) for y in plain))])
    if now and backs and backs[0][0] < now[0][0] and not beside(backs[0], "since"):
        now = [f for f in now if any(joined(y, f) for y in backs)]  # "forty years ago there was twice as much ice as today"
    if now:
        return sorted(now)
    if since:
        return [(i, a, NOW) for i, a, _ in since]
    if backs:
        return [(i, a, NOW) if beside((i, a, b), "since") else (i, a, b) for i, a, b in backs]
    # only what something is compared with is left: it is about now where the sentence is, else about that year
    cut = next((k for k, t in enumerate(toks) if t == "than"), len(toks))
    nothing = {"no", "nothing", "none", "never", "few", "not"} & set(toks[:cut])
    if _IS & set(toks[:cut]) and not nothing:
        return [(found[0][0], NOW, NOW)]
    return years


def _present(raw: list[str], toks: list[str], i: int, dated: bool = False) -> tuple[int, int] | None:
    """The years of words about now, or counted from now, that start at word ``i``. ``dated``: a year was said before in the
    same sentence. Words that are as often about the video ("now", "today", "so far") count only where they are not."""
    at = lambda k: toks[k] if 0 <= k < len(toks) else ""  # noqa: E731
    t, a, two, now = toks[i], at(i + 1).removesuffix("'s"), (at(i), at(i + 1)), (NOW, NOW)
    ours = lambda: _about_us(toks, i)  # noqa: E731
    if dated and t in ("now", "today", "nowadays", "present") and _ends_a_stretch(toks, i):
        return now
    if t == "today":
        shows = _to_us(toks[i + 1 :]) or two == ("today", "about")
        shows = (
            shows
            or (a in ("is", "it's") and at(i + 2) in ("about", "all", "special"))
            or two == ("today", "is")
            and at(i + 3) == "special"
        )
        return None if shows or ours() else now
    if t == "today's":
        return (
            None
            if a.startswith(_VIDEO) or a in ("topic", "show", "guest", "question", "story", "class", "project", "post")
            else now
        )
    ours_too = t == "currently" and at(i - 1) in ("we're", "you're")
    if t == "nowadays" or (t in ("currently", "tonight", "recently", "lately") and not ours_too and not ours()):
        return now
    if t == "now":
        return now if _now(raw, toks, i, dated) and not ours() else None
    if t == "this":
        if a in ("decade", "century"):
            size = _LONG[a]
            asks = _qualified(toks, i, 2001, 2000 + size)
            return asks if a == "century" and asks != (2001, 2100) else now
        return now if (a == "day" and at(i - 1) == "to") or (a in _TIME_OF and not ours()) else None
    if t in ("current", "present") and (a in _TIME_OF or a in ("day", "rate", "level", "levels", "record")):
        return now
    if t == "present" and (at(i - 2), at(i - 1)) in (
        ("to", "the"),
        ("until", "the"),
        ("till", "the"),
        ("through", "the"),
        ("at", "the"),
    ):
        return now
    if two in (("these", "days"), ("at", "present"), ("until", "present")):
        return now
    if two == ("to", "date"):
        return None if at(i - 1) in ("up", "date") or ours() else now
    if two == ("than", "ever"):  # "in 1936 it was hotter than ever" is about 1936
        return None if dated or {"was", "were", "had"} & set(toks) else now
    if two == ("so", "far"):
        away = ("so", "away", "from", "apart", "off", "in", "we", "we've", "we're", "you", "you've", "you're", "as", "good")
        return None if at(i + 2) in away or at(i - 1) in ("not", "is", "was", "and") or ours() else now
    if t in ("recent", "latest") and (a in _TIME_OF or a in ("times", "data", "record", "figures")):
        return now
    if two == ("the", "moment") and at(i - 1) == "at":
        return None if at(i + 2) in ("of", "when", "that", "the", "he", "she", "they") or ours() else now
    if t in ("next", "coming") and at(i - 1) in ("the", "over", "in"):
        k = i + 1
        while at(k) in ("few", "couple", "several", "of", "hundred") or _count(at(k)) is not None:
            k += 1
        return now if at(k) in ("years", "decade", "decades", "century", "centuries") and not ours() else None
    if two == ("the", "century") and toks[max(0, i - 4) : i] == ["by", "the", "end", "of"]:
        return now
    if t in ("last", "past"):
        return _lately(toks, i)
    if t == "century" and toks[max(0, i - 3) : i] == ["turn", "of", "the"]:
        return 2000, 2000
    if t == "ago" and (long := _LONG.get(at(i - 1))):
        n = _number_before(toks, i - 1)
        if n is None and (long == 1 or at(i - 2).startswith(("thousand", "million", "billion"))):
            return None  # "years ago", "a million years ago"
        back = (n or 3) * long // (2 if (at(i - 3), at(i - 2)) == ("half", "a") else 1)
        return (NOW - back, NOW - back) if back < 1000 else None
    return None


def _lately(toks: list[str], i: int) -> tuple[int, int] | None:
    """ "the last ten years", "over the past century", "last year"; "in the last century" is the one that ended in 2000."""
    at = lambda k: toks[k] if 0 <= k < len(toks) else ""  # noqa: E731
    k, before = i + 1, at(i - 1)
    while at(k) in ("few", "couple", "several", "of"):
        k += 1
    n = _count(at(k))
    unit = at(k + 1) if n is not None else at(k)
    if unit not in _TIME_OF or at(k + 1 + (n is not None)) == "of":  # "the last year of the war"
        return None
    if unit == "century" and n is None and toks[i] == "last":
        over = {"over", "during", "through", "throughout", "within", "for"} & set(toks[max(0, i - 2) : i])
        return (NOW - 100, NOW) if over else _qualified(toks, i, 1901, 2000)
    if unit not in _LONG and (unit.startswith("week") or _about_us(toks, i)):
        return None  # "I made this last week"
    if before in ("the", "this", "over", "these", "our", "in", "") and (toks[i] == "last" or n is not None or before != "in"):
        back = (n if n is not None else 1) * _LONG.get(unit, 0)
        return (NOW - back, NOW) if back < 1000 else None
    return (NOW, NOW) if toks[i] == "last" and not _about_us(toks, i) else None


def _now(raw: list[str], toks: list[str], i: int, dated: bool) -> bool:
    """Whether a "now" says when: "it is now warmer", "in 1950 it was cool, now it is hot". Not where it only leads on ("now
    you see how", "so now the map") or is about what is done ("you can now see", "click on it now")."""
    at = lambda k: toks[k] if 0 <= k < len(toks) else ""  # noqa: E731
    who, before, a, b = at(i - 2), at(i - 1), at(i + 1), at(i + 2)
    if a in ("if", "look", "imagine", "you", "called", "known", "see", "understand", *_CLICKS) or _to_us(toks[i + 1 :]):
        return False
    if (
        (a == "and" and b in ("then", "again"))
        or (before, a) == ("from", "on")
        or before in ("for", "just", "you", "we'll", "let's")
    ):
        return False
    if (
        (who, before) == ("you", "see")
        or (before == "we" and _doing(a, toks[i + 2 :]))
        or (before != "we" and before[:2] == "we" and _doing(before, toks[i + 1 :]))
    ):
        return False
    if who in ("we", "you") and (
        before in ("can", "will", "could", "should", "must", "may") or (a and _doing(before, toks[i + 1 :]))
    ):
        return False
    opens = i == 0 or raw[i - 1][-1:] in tuple(",;:") or all(t in _OPENERS for t in toks[:i])
    if not opens and not (dated and before in ("but", "and")):
        return True
    # "now it is hotter", "and now the ice is gone", but not "and now the interesting part" or "now it is time for the map"
    if a in ("it", "it's", "they", "they're", "there", "there's", "that", "that's", "we", "we're"):
        return dated or any(t in _WORLD for t in toks[i + 2 : i + 8])
    if b in ("next", "first", "last", "map", "question"):
        return False
    return bool({"is", "are", "has", "have"} & set(toks[i + 2 : i + 6])) and any(t in _WORLD for t in toks[i + 3 : i + 8])


# --------------------------------------------------------------------------------------------- the years of a clip
def _pair(a: Any, b: Any) -> Run:
    return [[0.0, int(a)], [1.0, int(b)]] if int(b) > int(a) else []


def named_run(name: str) -> Run:
    """The years a file name says the clip runs through: "warming_1880-2023.mp4"."""
    stem = Path(name).stem
    for m in re.finditer(r"(?<!\d)(1[5-9]\d\d|20\d\d)[ _]*(?:-|–|_| |to)[ _]*(1[5-9]\d\d|20\d\d)(?!\d)", stem):
        dated = re.search(r"(?:19|20)\d\d[-_.]?\d\d[-_.]?\d\d", stem[: m.start()])
        if dated and all(int(x[2:]) < 60 and int(x[:2]) < 24 for x in m.groups()):
            continue  # after a date it is a time of day: "2024-05-01_1530-2045"
        if int(m[2]) - int(m[1]) >= SPAN_MIN_Y:
            return _pair(m[1], m[2])
    return []


def running(years: Sequence[int] | None, name: str, seen: Run | None = None) -> Run:
    """Which years a clip runs through, by the surest source there is: the profile, its picture (``seen``: ``counter``),
    its file name. Empty: it is not known to run through years."""
    if years and len(years) >= 2 and int(years[1]) > int(years[0]):
        return _pair(years[0], years[1])
    return seen or named_run(name)


def years_in(texts: Sequence[str]) -> set[int]:
    return {int(y) for text in texts for y in re.findall(r"(?<![\d.,])(1[5-9]\d\d|20\d\d)(?![\d.,]*\d)", str(text))}


def counter(frames: Sequence[tuple[float, Sequence[str]]]) -> Run:
    """The year counter in a clip's picture: ``frames`` as ``(share of the clip, the texts in it)``. Years that stand still
    (a title, an axis) are none; what is left has to rise from the first frame to the last."""
    got = [(float(share), years_in(texts)) for share, texts in frames]
    still = set.intersection(*(y for _, y in got)) if got else set()
    rows = [(share, max(y - still)) for share, y in got if y - still]
    rising = all(a[1] <= b[1] for a, b in zip(rows, rows[1:]))
    if len(rows) < 3 or not rising or rows[-1][1] - rows[0][1] < SPAN_MIN_Y:
        return []
    out: Run = []
    for share, year in rows:
        if not out or year > out[-1][1]:  # a year that stands a while begins where it is first seen
            out.append([round(share, 4), year])
    (s0, y0), (s1, y1) = rows[0], rows[-1]
    pace = (y1 - y0) / (s1 - s0)
    # the frames were taken a little inside the clip's two ends; a counter that stands still there goes on doing so
    if s0 > 0:
        out.insert(0, [0.0, round(y0 - pace * s0) if rows[1][1] > y0 else y0])
    if s1 < 1:
        moves = y1 > rows[-2][1]
        out = [p for p in out if p[0] < s1] if moves else out
        out.append([1.0, round(y1 + pace * (1 - s1)) if moves else y1])
    return out


def year_at(run: Run, share: float) -> int:
    """The year on screen at ``share`` of the clip."""
    share = min(1.0, max(0.0, share))
    for (s0, y0), (s1, y1) in zip(run, run[1:]):
        if share <= s1:
            return int(y0 + (y1 - y0) * (share - s0) / max(1e-9, s1 - s0) + 1e-6)
    return int(run[-1][1])


def frame_years(run: Run, seconds: float, first: float, end: float, fps: float | None) -> list[int]:
    """The years on the first and last frames. A uniform counter gives each year, including the last, its own frames."""
    if not fps:
        return [year_at(run, t / seconds) for t in (first, end)]
    count = max(1, round(seconds * fps))

    def year(t: float) -> int:
        frame = min(count - 1, max(0, int(t * fps + 1e-6)))
        if len(run) == 2:
            return int(run[0][1] + frame * (run[1][1] - run[0][1] + 1) // count)
        return year_at(run, frame / count)

    return [year(first), year(max(first, end - 0.5 / fps))]


def share_at(run: Run, year: float) -> float:
    """Where in the clip ``year`` is on screen, as a share of it."""
    if year <= run[0][1]:
        return run[0][0]
    if year >= run[-1][1]:
        return run[-1][0]
    for (s0, y0), (s1, y1) in zip(run, run[1:]):
        if year <= y1:
            return s0 + (s1 - s0) * (year - y0) / max(1e-9, y1 - y0)
    return run[-1][0]


# -------------------------------------------------------------------------------------------------------- together
def heard(marks: Sequence[Sequence[float]], t0: float, t1: float) -> list[tuple[float, float]]:
    """The times that count for a picture shown from ``t0`` to ``t1``: those said while it shows, else those of the
    sentence it comes in on."""
    all_ = [m for m in marks if t0 - BEFORE_S <= m[0] < t1]
    # "In 1950 it was cool. Today it is hot.": the year was there first, and a word about now in a later sentence leaves it
    first = min((m[1] for m in all_ if m[4] < NOW - 1000), default=math.inf)
    during = [(m[3], m[4]) for m in all_ if m[4] < NOW - 1000 or m[1] <= first]
    near = [m for m in marks if m[1] - BEFORE_S <= t0 <= m[2] + 0.05 and abs(m[0] - t0) <= SENTENCE_S]
    return during or [(m[3], m[4]) for m in near]


def counted(named: Sequence[Sequence[float]]) -> Sequence[Sequence[float]]:
    """The times that count together: now beside a year only where it is said last, "from 1950 to today"."""
    return [m for m in named if m[1] != NOW] if named and named[-1][1] != NOW else named


def meant(run: Run, named: Sequence[Sequence[float]]) -> tuple[float, float] | None:
    """The first and the last year the words ask of a clip with these years; None: they ask for nothing it has."""
    y0, y1 = run[0][1], run[-1][1]
    out = []
    for first, last in counted(named):
        a, b = (y1 - (NOW - y) if y > NOW - 1000 else y for y in (first, last))  # now is where the clip ends
        if b < y0 - NEAR_Y:
            continue
        out.append((min(max(a, y0), y1), min(max(b, y0), y1)))
    return (min(a for a, _ in out), max(b for _, b in out)) if out else None


def fit(
    seconds: float, shown: float, run: Run, named: Sequence[Sequence[float]], *, at_s: float | None = None, window: str = "auto",
    cumulative: bool = False, inside: tuple[float, float] | None = None,
) -> float | None:  # fmt: skip
    """The second of a clip of ``seconds`` it starts at so that the part of ``shown`` seconds fits. ``named``: ``heard``.
    None: nothing says which part, so it stays where it is. ``inside``: the stretch of the clip it may come from. The last
    year that is meant is the last picture; where it comes sooner than ``shown`` seconds into the clip, later ones follow it."""
    lo, hi = inside or (0.0, seconds)
    last = max(lo, hi - shown)
    if at_s is not None and at_s >= 0:
        return round(min(at_s, last), 2)
    if window == "start":
        return round(lo, 2)
    if run and (years := meant(run, named)):
        share = share_at(run, years[1])
        if len(run) == 2:
            # The end is exclusive. Leave room for a frame of the named year even near the start of a uniform counter.
            middle = (years[1] - run[0][1] + 0.5) / (run[1][1] - run[0][1] + 1)
            share = max(share, middle)
        ends = seconds * share
        return round(min(last, max(lo, math.ceil((ends - shown) * 100 - 1e-6) / 100)), 2)  # not a frame before that year
    return round(last, 2) if window == "end" or cumulative else None
