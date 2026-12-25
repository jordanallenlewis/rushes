"""What a request in plain words asks of a storyboard, read by rules: a length, what goes or comes back, the first and the
last line, the order, the title, the music.

``read`` takes the text apart into wishes, in the order they were said. A wish that no rule reads keeps its words and has
``do`` None, so that a model can be asked about it, or the person told; nothing of a request is ever dropped here.

A rule reads a whole wish or none of it: "leave out everything except the boat" is left alone, because half of it would do
the opposite. Only what a wish is about is found here (``what``); which parts that is, ``rushes.storyboard.wish`` finds.

Invariants:
- Every wish of a request comes back, read or not. Test: tests/test_storyboard_wish_words.py::test_nothing_is_dropped
- A condition or an exception is never read as if it were not there. Test: tests/test_storyboard_wish_words.py::test_half_of_a_wish_is_not_read
"""

from __future__ import annotations

import re
from typing import Any

_ONES = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
)
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety"
NUMBERS = {w: n for n, w in enumerate(_ONES.split(), 1)} | {w: 10 * n for n, w in enumerate(_TENS.split(), 2)}
PLACES = {w: n for n, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)}
_WORD = "|".join(sorted(NUMBERS, key=len, reverse=True))
_N = rf"(?:\d+(?:[.,]\d+)?|(?:{'|'.join(_TENS.split())})[- ](?:{'|'.join(_ONES.split()[:9])})|{_WORD}|an?|half an?)"
_MIN, _SEC, _HOUR = r"(?:minutes?|mins?|m)\b", r"(?:seconds?|secs?|s)\b", r"(?:hours?|hrs?|h)\b"
_GAP = r"(?:(?<=\d)\s*-?|[\s-]+)"  # "3min", but "half as long" is no "half a s"
_HALF = r"(?:\s+and\s+a\s+half)"
LENGTH = re.compile(
    rf"\b(?:(?P<clock>\d{{1,3}}:[0-5]\d)(?:\s*(?:{_MIN}))?"
    rf"|(?P<hour>{_N})(?P<hh>{_HALF})?{_GAP}{_HOUR}(?P<hh2>{_HALF})?"
    rf"|(?P<min>{_N})(?P<h1>{_HALF})?{_GAP}{_MIN}(?P<h2>{_HALF})?(?:\s+(?:and\s+)?(?P<more>{_N}){_GAP}{_SEC})?"
    rf"|(?P<sec>{_N}){_GAP}{_SEC})",
    re.I,
)
_NOT_LENGTH = re.compile(rf",?\s*\b(?:not|instead of|rather than)\s+(?:about\s+)?(?:\d+:\d\d|{_N}{_HALF}?)(?:\s*(?:{_MIN}|{_SEC}))?\s*$", re.I)  # fmt: skip
_AROUND_LENGTH = frozenset(
    "make making this it that the whole video film storyboard edit cut version about around roughly approximately approx "
    "circa at most least max maximum minimum no not more longer shorter less than under below over up to for long length "
    "should must can be is in total last run running of only exactly bring down get shorten trim keep hold aim target want "
    "wanted i we you please by and just all come go take lengthen extend stay a".split()
)
_ONLY = re.compile(
    r"\b(?:except|unless|apart from|but not|other than|only|if|when(?:ever)? (?:he|she|they|i|we)|most of|some of|half of|part of|"
    r"a bit of|less of|more of|parts? of the|instead)\b",
    re.I,
)

_GO = r"leave out|cut out|cut away|cut|remove|drop|skip|delete|omit|take out|get rid of|lose|throw out"
_SAY = r"(?:on|with|by saying|at)"
_IT = r"(?:it|this|that|the (?:whole )?(?:video|film|storyboard|story))"
_START = (
    rf"(?:{_GO}|leave|without|no\s|do not|don['’]t|never|end\s+{_SAY}\s|end part|finish\s+(?:{_SAY}\s|part)|close\s+{_SAY}\s|"
    rf"open\s+{_SAY}\s|start\s+(?:{_SAY}\s|part)|begin\s+(?:{_SAY}\s|part)|make\s|move\s|put\s|place\s|bring\s|restore\s|add\s|"
    r"include\s|keep\s|call (?:it|this)|name (?:it|this)|change\s|use\s|swap\s|switch\s|shorten|lengthen|trim\s|tell\s|let\s|"
    r"set\s|take\s|hold\s|give\s|have\s|replace\s|the (?:title|ending|opening|last line|first line)\s)"
)
_JOIN = re.compile(rf"\s*,\s*(?:(?:and|but|then|also|plus)\s+)*(?={_START})|\s+(?:and then|and also|and|then|but|plus)\s+(?={_START})", re.I)  # fmt: skip
_QUOTED = re.compile(r"[“”„\"«]([^“”„\"«»]+)[“”\"»]|(?<!\w)['‘](.+?)['’](?!\w)")
_MASK = re.compile(r"\ue000(\d+)\ue001")
_POLITE = re.compile(
    r"^(?:please|can you|could you|would you|i want you to|i want to|i want|i would like you to|i would like to|i['’]d like you to|i['’]d like to|"
    r"we should|you should|let['’]?s|and|but|then|also|now|just|so|(?:first|finally|ok(?:ay)?|hi|hello|well)(?=,))\b[\s,]*",
    re.I,
)
_NOTHING = re.compile(r"^(?:thanks?(?: you)?(?: very much)?|thx|cheers|please|ok(?:ay)?|hi|hello)?$", re.I)
_LIST = re.compile(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+|\s*&\s*", re.I)

_MOODS = {"calm": "calm", "quiet": "calm", "soft": "calm", "warm": "warm", "friendly": "warm", "upbeat": "upbeat",
          "lively": "upbeat", "happy": "upbeat", "fast": "upbeat", "focus": "focus"}  # fmt: skip


def number(text: str) -> float | None:
    """ "7", "2.5", "seven", "twenty-five", "a", "half a" as a number."""
    text = " ".join(text.lower().replace("-", " ").split())
    if re.fullmatch(r"\d+(?:[.,]\d+)?", text):
        return float(text.replace(",", "."))
    if text in ("a", "an"):
        return 1.0
    if text in ("half a", "half an"):
        return 0.5
    known = [NUMBERS.get(w) for w in text.split()]
    return float(sum(n or 0 for n in known)) if known and all(known) else None


def seconds_in(text: str) -> tuple[float, int, int] | None:
    """The first length named in a text: (seconds, where it begins, where it ends)."""
    m = LENGTH.search(text)
    if not m:
        return None
    if m["clock"]:
        a, b = m["clock"].split(":")
        return int(a) * 60.0 + int(b), m.start(), m.end()
    if m["hour"]:
        return 3600 * ((number(m["hour"]) or 0) + 0.5 * bool(m["hh"] or m["hh2"])), m.start(), m.end()
    if m["min"]:
        total = 60 * ((number(m["min"]) or 0) + 0.5 * bool(m["h1"] or m["h2"]))
        return total + (number(m["more"]) or 0 if m["more"] else 0), m.start(), m.end()
    return number(m["sec"]) or 0.0, m.start(), m.end()


def _length(c: str) -> dict | None:
    """The wish is a length and nothing else."""
    bare = _NOT_LENGTH.sub("", c) if seconds_in(_NOT_LENGTH.sub("", c)) else c
    got = seconds_in(bare)
    rest = f"{bare[: got[1]]} {bare[got[2] :]}" if got else bare
    words = re.findall(r"[\w'’-]+", rest.lower())
    if got and got[0] >= 1 and set(words) <= _AROUND_LENGTH and not re.search(r"\bnot\b", rest, re.I):
        than = "than" in words or "no" in words
        if ("shorter" in words or "longer" in words) and not than:
            return {"do": "length", "by": -got[0] if "shorter" in words else got[0]}
        if {"at", "least"} <= set(words) or "minimum" in words or (("more" in words or "longer" in words) and "no" not in words):
            return {"do": "length", "seconds": got[0], "side": "least"}
        capped = set(words) & {"most", "max", "maximum", "under", "below", "less", "shorter"} or "no" in words or "up" in words
        return {"do": "length", "seconds": got[0], **({"side": "most"} if capped else {})}
    if got:
        return None
    if re.search(r"\b(?:half as long|half the length|half its length|in half)\b", c, re.I):
        return {"do": "length", "share": 0.5} if len(words) <= 9 else None
    if re.search(r"\btwice as long\b", c, re.I):
        return {"do": "length", "share": 2.0} if len(words) <= 9 else None
    degree = {"much": 2, "a lot": 2, "far": 2, "a bit": 0, "a little": 0, "slightly": 0}
    m = re.fullmatch(rf"(?:(?:make|cut|have|let)\s+)?(?:{_IT}\s+)?(?:should be |must be |be |is )?(much|a lot|far|a bit|a little|slightly)?\s*(shorter|longer)", c, re.I)  # fmt: skip
    m = m or re.fullmatch(rf"(?P<x>)(shorten|lengthen)\s+{_IT}(?:\s+(?:a bit|a little|a lot))?", c, re.I)
    if not m:
        return None
    how = degree.get((m[1] or "").lower(), 1)
    less = m[2].lower() in ("shorter", "shorten")
    return {"do": "length", "share": (0.9, 0.75, 0.5)[how] if less else (1.1, 1.25, 1.6)[how]}


_RULES: list[tuple[re.Pattern[str], Any]] = [
    (re.compile(p, re.I), make)
    for p, make in [
        # the sound and the camera first: "no music" is no topic to leave out
        (rf"(?:no|without|leave out|{_GO}|turn off)\s+(?:the |any |all )?(?:background )?music", lambda m: {"do": "music", "to": "none"}),
        (rf"(?:(?:add|use|play|put|with|make|have|i want)\s+)?(?:some |the |a )?({'|'.join(_MOODS)})\s+(?:background )?music",
         lambda m: {"do": "music", "to": _MOODS[m[1].lower()]}),
        (rf"(?:the )?music(?:\s*:|\s+should be|\s+to be)?\s+({'|'.join(_MOODS)})", lambda m: {"do": "music", "to": _MOODS[m[1].lower()]}),
        (r"(?:no|without)\s+(?:any )?(?:zoom(?:s|ing)?|camera mov(?:es?|ements?))|(?:hold|keep)\s+the (?:camera|picture)\s+still",
         lambda m: {"do": "camera", "to": "still"}),
        # one edge of one part
        (rf"(?:end|finish|stop)\s+part\s+([\w-]+)\s+{_SAY}\s+(.+)", lambda m: {"do": "edge", "side": "end", "what": f"part {m[1]}", "line": m[2]}),
        (rf"(?:start|begin|open)\s+part\s+([\w-]+)\s+{_SAY}\s+(.+)", lambda m: {"do": "edge", "side": "start", "what": f"part {m[1]}", "line": m[2]}),
        # the order
        (r"(?:(?:put|tell|play|show|keep|use|make)\s+)?(?:it|them|everything|the parts|the story)?\s*(?:be\s+)?(?:in\s+)?(?:the\s+)?(?:chronological(?:ly)?(?:\s+order)?|"
         r"(?:original |recorded |filmed )order|order\s+(?:\w+\s+){1,3}(?:filmed|recorded|shot|happened|said)(?:\s+(?:it|them|in))?)",
         lambda m: {"do": "order"}),
        (r"(?:swap|switch)\s+(.+?)\s+(?:and|with)\s+(.+)", lambda m: {"do": "swap", "what": m[1], "near": m[2]}),
        (r"(?:move|put|place|play|show|bring|have|tell)\s+(.+?)\s+(?:right |just |directly |straight )?(before|after|behind|in front of)\s+(.+)",
         lambda m: {"do": "move", "what": m[1], "where": "after" if m[2].lower() in ("after", "behind") else "before", "near": m[3]}),
        (r"(?:move|put|place|play|show|bring|have|tell)\s+(.+?)\s+(?:(?:to|at|as|in)\s+(?:the\s+)?)?(?:very\s+)?(?:first|start|beginning|front|opening)",
         lambda m: {"do": "open", "what": m[1]}),
        (r"(?:move|put|place|play|show|bring|have|tell)\s+(.+?)\s+(?:(?:to|at|as)\s+(?:the\s+)?)?(?:very\s+)?(?:last|end|ending)",
         lambda m: {"do": "end", "what": m[1]}),
        (r"(?:move|put|bring)\s+(.+?)\s+(earlier|later|up|down|forward|back)", lambda m: {"do": "bring_back", "what": m[1]} if m[2].lower() == "back" and m[0].lower().startswith(("bring", "put")) else
         {"do": "move", "what": m[1], "where": "earlier" if m[2].lower() in ("earlier", "up", "forward") else "later"}),
        # the ends
        (rf"(?:(?:let|have|make)\s+)?(?:{_IT}\s+)?(?:should |must |to )?(?:end|ends|finish|close|stop|conclude)(?:\s+{_IT})?\s+{_SAY}\s+(.+)", lambda m: {"do": "end", "what": m[1]}),
        (r"(?:the )?(?:very )?(?:ending|end|last (?:line|sentence|part|words?|thing))\s*(?:should be|must be|is|shall be|:)\s*(.+)", lambda m: {"do": "end", "what": m[1]}),
        (rf"(?:(?:let|have|make)\s+)?(?:{_IT}\s+)?(?:should |must |to )?(?:open|opens|start|starts|begin|begins|lead)(?:\s+{_IT})?\s+{_SAY}\s+(.+)", lambda m: {"do": "open", "what": m[1]}),
        (r"(?:the )?(?:very )?(?:opening|start|beginning|first (?:line|sentence|part|words?|thing))\s*(?:should be|must be|is|shall be|:)\s*(.+)", lambda m: {"do": "open", "what": m[1]}),
        (r"(.+?)\s+(?:should |must |has to )?(?:comes?|goes?|be)\s+first", lambda m: {"do": "open", "what": m[1]}),
        (r"(.+?)\s+(?:should |must |has to )?(?:comes?|goes?|be)\s+last", lambda m: {"do": "end", "what": m[1]}),
        # what it is called
        (r"(?:(?:change|set|make)\s+)?(?:the\s+)?title\s*(?:to|should be|is|:)\s*(.+)", lambda m: {"do": "title", "title": m[1]}),
        (rf"(?:call|name|title)\s+{_IT}\s*:?\s+(.+)", lambda m: {"do": "title", "title": m[1]}),
        # what it is about: it opens where that is said
        (r"(?:the |a )?(?:one|main|only|single|key|central|big)?\s*(?:question|thing|idea|point|message|sentence|line)\s+(?:that\s+)?(?:carries|holds|leads|drives)\s+(?:it|this|everything|the (?:video|film|story))(?:\s+is)?\s*[:,]?\s*(.+)",
         lambda m: {"do": "open", "what": m[1], "point": True}),
        (r"(?:the |one )?(?:one |main |only )?(?:thing|point|message)\s+(?:people|somebody|they|viewers|everybody|to)\s*(?:should |must |have to )?remember(?:\s+is)?\s*[:,]?\s*(.+)",
         lambda m: {"do": "open", "what": m[1], "point": True}),
        # what goes, what comes back, what stays
        (rf"(?:do not|don['’]t|never)\s+(?:{_GO}|leave)\s+(.+?)(?:\s+out)?", lambda m: {"do": "keep", "what": m[1]}),
        (r"(?:i\s+|we\s+)?(?:do not|don['’]t)\s+(?:want|need|include|show|mention|talk about|use|keep)\s+(.+)", lambda m: {"do": "leave_out", "what": m[1]}),
        (r"(?:bring|put|take|add)\s+(.+?)\s+back(?:\s+in)?", lambda m: {"do": "bring_back", "what": m[1]}),
        (r"(?:bring back|put back|add back|restore|include|add|put in)\s+(.+?)(?:\s+again)?", lambda m: {"do": "bring_back", "what": m[1]}),
        (rf"(?:{_GO})\s+(.+)", lambda m: {"do": "leave_out", "what": m[1]}),
        (r"(?:leave|take|cut|throw)\s+(.+?)\s+(?:out|away)", lambda m: {"do": "leave_out", "what": m[1]}),
        (r"(?:without|no)\s+(.+)", lambda m: {"do": "leave_out", "what": m[1]}),
        (r"keep\s+(.+?)(?:\s+in(?:\s+(?:it|the video))?)?", lambda m: {"do": "keep", "what": m[1]}),
    ]
]  # fmt: skip


def _one(c: str) -> dict | None:
    if got := _length(c):
        return got
    for pattern, make in _RULES:
        if m := pattern.fullmatch(c):
            got = make(m)
            # half of "everything except the boat" would do the opposite of the whole
            said = " ".join(str(got.get(k, "")) for k in ("what", "near"))
            return None if _ONLY.search(said) else got
    return None


def read(text: str) -> list[dict]:
    """The wishes of a request: ``{"text": its words, "do": what is asked or None, ...}``. A named line or topic that stood in
    quotation marks has ``quoted``."""
    held: list[str] = []

    def mask(m: re.Match) -> str:
        held.append((m[1] or m[2]).strip())
        return f"\ue000{len(held) - 1}\ue001"

    def plain(s: str) -> str:
        return _MASK.sub(lambda m: f"“{held[int(m[1])]}”", s)

    def bare(s: str) -> str:
        return _MASK.sub(lambda m: held[int(m[1])], s).strip(" ,;:")

    out: list[dict] = []
    masked = _QUOTED.sub(mask, " ".join(re.sub(r"\n+", ". ", text.strip()).split()))
    for sentence in re.split(r"(?<=[^\d\s])[.!?;]+(?=\s|$)|(?<=\d)[.!?;]+(?=\s|$)", masked):
        for piece in _JOIN.split(sentence):
            c = piece.strip(" ,;:-–.!?")
            while (short := _POLITE.sub("", c)) != c:
                c = short
            c = re.sub(r"[\s,]+(?:please|thanks?|thank you)$", "", c, flags=re.I).strip(" ,;:")
            if _NOTHING.match(c):
                continue
            got = _one(c)
            said = plain(c)
            if got is None:
                out.append({"text": said, "do": None})
                continue
            quoted = {k: True for k in ("what", "line", "title") if _MASK.fullmatch(str(got.get(k, "")).strip(" ,;:."))}
            row: dict[str, Any] = {"text": said, **got, **({"quoted": True} if quoted.get("what") or quoted.get("line") else {})}
            topics = _LIST.split(got["what"]) if got["do"] in ("leave_out", "bring_back", "keep") and "what" in got else []
            topics = [x for x in topics if x and x.strip()]
            for k in ("what", "near", "line", "title"):
                if k in row:
                    row[k] = bare(row[k])
            if len(topics) > 1 and not _MASK.fullmatch(got["what"]) and not _numbers(got["what"]):
                row["each"] = [{"what": bare(x), "quoted": bool(_MASK.fullmatch(x.strip()))} for x in topics]
            out.append(row)
    return out


def _numbers(what: str) -> bool:
    return bool(re.match(r"(?:the )?parts?\s+(?:number\s+)?[\d\w]", what, re.I)) and part_numbers(what) is not None


def part_numbers(what: str) -> list[int] | None:
    """ "part 5", "parts 3 to 5", "parts two and four" as numbers; None when it names no part by its number."""
    m = re.fullmatch(r"(?:the )?parts?\s+(?:numbers?\s+)?(.+)", what.strip(), re.I)
    if not m:
        return None
    out: list[int] = []
    for piece in _LIST.split(re.sub(r"\bparts?\s+", "", m[1], flags=re.I)):
        ends = [number(x) for x in re.split(r"\s*(?:-|–|\bto\b|\bthrough\b|\buntil\b)\s*", piece.strip()) if x]
        if not ends or len(ends) > 2 or any(n is None or n != int(n) for n in ends):
            return None
        a, b = int(ends[0] or 0), int(ends[-1] or 0)
        if b < a or b - a > 200:
            return None
        out += range(a, b + 1)
    return list(dict.fromkeys(out)) or None
