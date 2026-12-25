"""Which part of a clip fits what is said (#999): a map that runs from 1880 to 2023 shows its last years over "this
decade", and the 1950s over "in the 1950s".

``times`` reads the words: every time somebody names, as the years it spans (``NOW`` for the present). ``running`` tells
which years a clip runs through: from the profile (``years``), its file name ("warming_1880-2023.mp4") or the year
counter in its picture. ``window`` puts the two together. One rule for the storyboard and for the ``broll`` step; the
storyboard page does the same sum in ``ui/src/lib/clipTime.ts`` and ``tests/data/clip-time.json`` holds the examples both
must agree on.

A clip that is not known to run through years is left alone, and so is one over words that name no time.

Invariants:
- The page and this module choose the same part. Test: tests/test_clips_in_time.py::test_the_page_and_the_build_choose_the_same_part
- Words that only look like a time ("ocean current", "2000 people", "Now, let us start") move nothing. Test: tests/test_clips_in_time.py::test_words_that_name_no_time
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
NEAR_Y = 30  # a year this close outside the clip's years is meant for the clip's nearer end
SPAN_MIN_Y = 3  # "2019-2020" in a file name is when it was filmed, not what it runs through
READS = 6  # frames looked at for a year counter
Run = list[list[float]]  # [[share of the clip, year], ...], both rising

_YEAR = re.compile(r"^(\d{4})('?s)?$")
_YEARS = re.compile(r"^(\d{4})[-–](\d{4})$")
_SHORT_DECADE = re.compile(r"^('?)([2-9]0)'?s$")
_TIME_OF = {"year", "years", "decade", "decades", "century", "centuries", "month", "months", "week", "weeks", "season", "summer",
            "winter", "spring", "autumn"}  # fmt: skip
_LONG = {"year": 1, "years": 1, "decade": 10, "decades": 10, "century": 100, "centuries": 100}
_COUNTED = {
    "people", "miles", "mile", "kilometers", "kilometres", "km", "meters", "metres", "feet", "degrees", "dollars", "euros",
    "pounds", "tons", "tonnes", "percent", "stations", "times", "years", "hours", "days", "watts", "kilograms", "kilos",
    "rows", "lines", "files", "frames", "pixels", "items", "islands", "species", "words", "homes", "houses", "families",
}  # fmt: skip
_WHEN = {
    "in",
    "since",
    "from",
    "to",
    "until",
    "till",
    "through",
    "after",
    "before",
    "and",
    "between",
    "year",
    "by",
    "during",
    "the",
    "here",
}
_BETWEEN = {"in", "the", "of", "it", "was", "were", "is", "with", "to", "what", "around", "about", "year", "those", "that", "back",
            "records", "record", "began", "keeping", "started"}  # fmt: skip
_CLICKS = {"click", "press", "open", "take", "watch", "scroll", "drag", "pick", "choose", "type", "select", "this", "that", "here",
           "here's", "for", "back"}  # fmt: skip
_SHOWS = {"go", "look", "turn", "move", "come", "get", "start", "begin", "talk", "show", "want", "will", "are", "can", "have"}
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
    if toks[1] == "hundred" and head < 2000:
        n = _under_100(toks[3:]) if toks[2:3] == ["and"] else None
        return (head + n[0], 3 + n[1], False) if n else (head, 2, False)
    if toks[1] in ("oh", "o") and toks[2:] and toks[2] in _ONES:
        return head + _ONES[toks[2]], 3, False
    if toks[1].endswith("ies") and toks[1][:-3] + "y" in _TENS:
        return head + _TENS[toks[1][:-3] + "y"] * 10, 2, True
    n = _under_100(toks[1:])
    return (head + n[0], 1 + n[1], False) if n and n[0] >= 10 else None


def _to_us(who: str, does: str) -> bool:
    """ "now let us", "today I", "now you can see", "today we look at": about the video, not about a time."""
    return who in ("let", "let's", "lets", "i", "i'm", "i'd", "i'll", "i've", "we're", "we'll", "you'll") or (
        who in ("we", "you") and does in _SHOWS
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
    if tok.isdigit():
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


def _named(raw: list[str], toks: list[str]) -> list[tuple[int, int, int]]:
    """The times of one sentence: ``(word, first year, last year)``."""
    out: list[tuple[int, int, int]] = []
    warm = any(t.startswith(("degree", "temperature", "fahrenheit", "celsius")) for t in toks)
    at = lambda i: toks[i] if 0 <= i < len(toks) else ""  # noqa: E731
    i = 0
    while i < len(toks):
        t, n = toks[i], 1
        year = None
        if m := _YEARS.match(raw[i].strip('.,;:!?"“”()')):
            out.append((i, int(m[1]), int(m[2])))
        elif (m := _YEAR.match(t)) and "," not in raw[i].rstrip(",") and "." not in raw[i].rstrip("."):
            year = (int(m[1]), bool(m[2]))
        elif (m := _SHORT_DECADE.match(t)) and (m[1] or at(i - 1) in ("the", "early", "mid", "late")) and not warm:
            year = (1900 + int(m[2]), True)
        elif got := _spelled(toks[i : i + 6]):
            year, n = (got[0], got[2]), got[1]
        elif at(i - 1) in ("the", "early", "mid", "late") and t.endswith("ies") and t[:-3] + "y" in _TENS and not warm:
            year = (1900 + 10 * _TENS[t[:-3] + "y"], True)  # "the fifties"
        if (
            year is not None
            and 1000 <= year[0] <= 2199
            and (
                year[1]
                or not (
                    _counts(year[0], at(i - 1), at(i + n))
                    or (at(i + n) == "by" and at(i + n + 1).isdigit())
                    or (at(i - 1) == "by" and at(i - 2).isdigit())
                )
            )
        ):
            out.append((i, year[0], year[0] + (9 if year[1] else 0)))
        elif span := _present(raw, toks, i):
            out.append((i, *span))
        i += n
    return _compared(toks, out)


def _counts(year: int, before: str, after: str) -> bool:
    """Whether a number between these two words says how many: "2000 trees", but not "in 2000 scientists found" and not "the
    1998 floods"."""
    several = year % 100 == 0 and len(after) > 3 and after.endswith("s") and after not in ("this", "was", "has", "its")
    return after in _COUNTED or after == "of" or (several and before not in _WHEN)


def _compared(toks: list[str], found: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """The times of a sentence without what something is compared with: "warmer today than in 1950" and "warmer than it was in
    1950" are about now, "unlike today, 1950 was cool" about 1950. "The warmest since 1950" too; "since 1950" with no
    word about now stays that year."""

    def beside(f: tuple[int, int, int], *words: str) -> bool:
        k = f[0] - 1
        while k >= 0 and toks[k] in _BETWEEN:
            k -= 1
        return k >= 0 and (toks[k] in words or (toks[k] == "like" and k > 0 and toks[k - 1] == "nothing" and "than" in words))

    now, years = [f for f in found if f[2] == NOW], [f for f in found if f[2] != NOW]
    if now and years:
        now = [f for f in now if not beside(f, "unlike", "than", "compared")]
    left = [f for f in years if not beside(f, "unlike", "than", "compared", *(("since",) if now else ()))]
    if years and not left and not now:
        return [(years[0][0], NOW, NOW)]
    return sorted([*now, *left]) or found


def _present(raw: list[str], toks: list[str], i: int) -> tuple[int, int] | None:
    """The years of words about now, or counted back from now, that start at word ``i``."""
    at = lambda k: toks[k] if 0 <= k < len(toks) else ""  # noqa: E731
    t, two, now = toks[i], (at(i), at(i + 1)), (NOW, NOW)
    if t in ("today", "today's", "nowadays", "currently", "tonight"):  # "today I want to show you" is about the video
        shows = t == "today" and (_to_us(at(i + 1), at(i + 2)) or toks[i + 1 : i + 4] == ["is", "all", "about"])
        return None if shows or (t == "today's" and at(i + 1) in ("video", "episode", "topic", "show")) else now
    if t == "now":  # "Now, let us start" says nothing about a time
        opens = (
            (i == 0 and raw[0].endswith(",")) or at(i + 1) in ("if", "look", "imagine", *_CLICKS) or _to_us(at(i + 1), at(i + 2))
        )
        return (
            None
            if opens or two == ("now", "and") and at(i + 2) in ("then", "again") or (at(i - 1), at(i + 1)) == ("from", "on")
            else now
        )
    if t in ("this", "current", "present") and at(i + 1) in (*_TIME_OF, "day", "rate", "level", "levels", "record"):
        return now
    if two in (("these", "days"), ("so", "far"), ("than", "ever"), ("at", "present"), ("to", "date"), ("until", "present")):
        return now
    if t in ("recently", "lately") or (
        t in ("recent", "latest") and at(i + 1) in (*_TIME_OF, "times", "data", "record", "figures")
    ):
        return now
    if two == ("the", "moment") and at(i - 1) == "at":
        return now
    if t in ("last", "past") and at(i - 1) in ("the", "in", "this", "over", "these", "our", ""):
        if at(i + 1) in ("week", "weeks"):
            return None  # "I made this last week"
        k = i + 1
        while at(k) in ("few", "couple", "several", "of"):
            k += 1
        n = _count(at(k))
        unit = at(k + 1) if n is not None else at(k)
        if unit in _TIME_OF:
            back = (n if n is not None else 1) * _LONG.get(unit, 0)
            return NOW - back, NOW
    if t == "last" and at(i + 1) in _TIME_OF and at(i + 1) != "week":
        return now
    if t == "century" and toks[max(0, i - 3) : i] == ["turn", "of", "the"]:
        return 2000, 2000
    if t == "ago" and (long := _LONG.get(at(i - 1))):
        n = _number_before(toks, i - 1)
        if n is None and (long == 1 or at(i - 2).startswith(("thousand", "million", "billion"))):
            return None  # "years ago", "a million years ago"
        back = (n or 3) * long // (2 if (at(i - 3), at(i - 2)) == ("half", "a") else 1)
        return NOW - back, NOW - back
    return None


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
    during = [(m[3], m[4]) for m in marks if t0 - BEFORE_S <= m[0] < t1]
    near = [m for m in marks if m[1] - BEFORE_S <= t0 <= m[2] + BEFORE_S and abs(m[0] - t0) <= SENTENCE_S]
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
        if b < y0 - NEAR_Y or a > y1 + NEAR_Y:
            continue
        out.append((min(max(a, y0), y1), min(max(b, y0), y1)))
    return (min(a for a, _ in out), max(b for _, b in out)) if out else None


def fit(
    seconds: float, shown: float, run: Run, named: Sequence[Sequence[float]], *, at_s: float | None = None, window: str = "auto",
    cumulative: bool = False, inside: tuple[float, float] | None = None,
) -> float | None:  # fmt: skip
    """The second of a clip of ``seconds`` it starts at so that the part of ``shown`` seconds fits. ``named``: ``heard``.
    None: nothing says which part, so it stays where it is. ``inside``: the stretch of the clip it may come from. The last
    year that is meant is the last picture, so nobody sees a later one."""
    lo, hi = inside or (0.0, seconds)
    last = max(lo, hi - shown)
    if at_s is not None and at_s >= 0:
        return round(min(at_s, last), 2)
    if window == "start":
        return round(lo, 2)
    if run and (years := meant(run, named)):
        ends = seconds * share_at(run, years[1])
        return round(min(last, max(lo, math.ceil((ends - shown) * 100 - 1e-6) / 100)), 2)  # not a frame before that year
    return round(last, 2) if window == "end" or cumulative else None
