"""What a request in plain words asks of a storyboard, read by rules: a length, what goes or comes back, the first and the
last line, the order, the title, the music.

``read`` takes the text apart into wishes, in the order they were said. A wish that no rule reads keeps its words and has
``do`` None, so that a model can be asked about it, or the person told (``why`` says what would help); nothing of a request is
ever dropped here.

A rule reads a whole wish or none of it, and a sentence that can mean two things is not read: a wrong guess is worse than a
question. So an amount is told apart from a goal ("cut 30 seconds", "cut it to 30 seconds"), "not the models" is an exception,
and a condition, a choice ("or"), a doubt or an amount of one part leaves the wish unread. Only what a wish is about is found
here (``what``); which parts that is, ``rushes.storyboard.wish`` finds.

A sentence must match a complete form, including every item in a list or joined request. An unread
condition, refusal or correction stops the whole message before any wish reaches the board.

Invariants:
- Every wish of a request comes back, read or not. Test: tests/test_storyboard_wish_words.py::test_nothing_is_dropped
- A condition or an exception is never read as if it were not there. Test: tests/test_storyboard_wish_words.py::test_half_of_a_wish_is_not_read
- A sentence and its opposite are never read as the same. Test: tests/test_storyboard_wish_words.py::test_the_grammar
- A title keeps the letters of the request. Test: tests/test_storyboard_wish.py::test_a_title_is_copied_letter_for_letter
- An unclear correction stops the whole message. Test: tests/test_storyboard_wish_rules.py::test_a_doubt_stops_the_whole_message
- Asking to keep the title cancels a change of title. Test: tests/test_storyboard_wish_rules.py::test_asking_to_keep_the_title_cancels_a_new_title
- A reason for a cut cannot cancel it. Test: tests/test_storyboard_wish_rules.py::test_a_reason_for_a_cut_does_not_keep_the_part
"""

from __future__ import annotations

import re
from collections.abc import Callable

_ONES = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
)
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety"
NUMBERS = {w: n for n, w in enumerate(_ONES.split(), 1)} | {w: 10 * n for n, w in enumerate(_TENS.split(), 2)}
PLACES = {
    w: n
    for n, w in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(),
        1,
    )
}
_WORD = "|".join(sorted(NUMBERS, key=len, reverse=True))
_COUNT = rf"(?:\d{{1,6}}(?:[.,]\d{{1,3}})?|(?:{'|'.join(_TENS.split())})[- ](?:{'|'.join(_ONES.split()[:9])})|{_WORD})"
_N = rf"(?:{_COUNT}|an?|half an?)"
_MIN, _SEC, _HOUR = r"(?:(?:minutes?|mins?|m)(?=\d|\b))", r"(?:seconds?|secs?|s)\b", r"(?:hours?|hrs?|h)\b"
_GAP = r"(?:(?<=\d)\s*-?|[\s-]+)"  # "3min", but "half as long" is no "half a s"
_HALF = r"(?:\s+and\s+a\s+half)"
LENGTH = re.compile(
    rf"\b(?:(?P<clock>\d{{1,3}}:[0-5]\d)(?:\s*(?:{_MIN}))?"
    rf"|(?P<hour>{_N})(?P<hh>{_HALF})?{_GAP}{_HOUR}(?P<hh2>{_HALF})?"
    rf"|(?P<min>{_N})(?P<h1>{_HALF})?{_GAP}{_MIN}(?P<h2>{_HALF})?(?:\s*(?:and\s+)?(?P<more>{_N}){_GAP}{_SEC}|\s*(?P<bare>[0-5]\d)(?![\w:.,%]|\s+{_MIN}))?"
    rf"|(?P<sec>{_N}){_GAP}{_SEC})",
    re.I,
)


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


def _seconds(m: re.Match) -> float:
    if m["clock"]:
        a, b = m["clock"].split(":")
        return int(a) * 60.0 + int(b)
    if m["hour"]:
        return 3600 * ((number(m["hour"]) or 0) + 0.5 * bool(m["hh"] or m["hh2"]))
    if m["min"]:
        total = 60 * ((number(m["min"]) or 0) + 0.5 * bool(m["h1"] or m["h2"]))
        return total + (number(m["more"]) or 0 if m["more"] else 0) + int(m["bare"] or 0)
    return number(m["sec"]) or 0.0


def seconds_in(text: str) -> tuple[float, int, int] | None:
    """The first length named in a text: (seconds, where it begins, where it ends)."""
    m = LENGTH.search(text)
    return (_seconds(m), m.start(), m.end()) if m else None


# --------------------------------------------------------------------------------------------------------- the length
# Lengths are taken out of the sentence first and stand as "@": what is left is a small grammar that is read as a whole.
_VIDEO = r"(?:video|film|movie|clip|storyboard|story|cut|edit|version|piece|thing)"
_WHOLE = r"(?:whole|entire|full|total|finished|final)"
_SPAN = r"(?:length|duration|running time|runtime)"
_ALL = rf"(?:it|this|that|everything|(?:the|this|my|our) (?:{_WHOLE} )?{_VIDEO}|(?:the|its) (?:{_WHOLE} )?{_SPAN}(?: of (?:it|this|the (?:{_WHOLE} )?{_VIDEO}))?)"
_BE = r"(?:(?:should|must|has to|needs to|ought to|can|shall|may|to)(?: (?:be|run|last|stay|take|come in at))?|be|run|last|stay)"
_MAKE = r"(?:make|keep|have|get|set|leave|hold|let|want|need|bring|take)"
_LESS = r"(?:cut|trim|shorten|reduce|shrink|condense)"
_MORE = r"(?:lengthen|extend|stretch|expand|increase)"
_OFF = r"(?:cut|trim|lose|shave|drop|remove|knock|chop|lop|delete|get rid of|leave out|(?:cut|take|trim|shave|knock|chop) (?:out|off|away))"
_EXTRA = r"(?:another|a further|an extra|an additional)"
_AGAIN = rf"(?:{_EXTRA} )?"
_NOW = r"(?: than (?:now|before|this|that|it is(?: now)?))?"
_FROM_IT = rf"(?: (?:off|out|away|less|more|shorter)| (?:(?:off|out) of|from|off) {_ALL})?"
_LONG = rf"(?: (?:long|(?:{_WHOLE} )?{_VIDEO}))?"
_LEAD = rf"(?:(?:(?:{_MAKE} {_ALL}|{_ALL}|{_BE}|{_MAKE} {_ALL} {_BE}|{_ALL} {_BE}|stay|(?:the )?{_SPAN}:?) )?(?:at |to )?)"
_LEAD_LESS = rf"(?:{_LEAD}|{_LESS} {_ALL} (?:down )?to |(?:bring|get|take) {_ALL} down to )"
_LEAD_MORE = rf"(?:{_LEAD}|{_MORE} {_ALL} to |(?:bring|get|take) {_ALL} up to )"
_NEVER = rf"(?:do not|never) (?:{_MAKE}|{_LESS}|{_MORE}) {_ALL} (?:be |run |go |get |last |take )?(?:to )?|(?:do not|never) (?:go|run|get) |{_ALL} (?:should|must|may|can) (?:not|never) (?:be |run |last |go |take |get )?"
_ABOVE, _BELOW = r"(?:longer than|more than|over|above|beyond|past)", r"(?:shorter than|less than|fewer than|under|below)"

_AMOUNTS: list[tuple[str, Callable[[list[float]], dict]]] = [
    # BY: a difference from what it is now
    (r"(?:[-–−—]|minus )@", lambda s: {"by": -s[0]}),
    (r"(?:\+ ?|plus )@", lambda s: {"by": s[0]}),
    (rf"(?:{_LESS}|bring|get|take)(?: {_ALL})?(?: down)? by {_AGAIN}@|(?:bring|get|take) {_ALL} down by {_AGAIN}@|{_OFF} {_AGAIN}@{_FROM_IT}|take {_AGAIN}@ (?:off|out|away)(?: (?:of )?{_ALL})?", lambda s: {"by": -s[0]}),
    (rf"(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?(?:by )?@ (?:shorter|less){_NOW}|(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?shorter by @|{_ALL} is (?:@ too long|too long by @)", lambda s: {"by": -s[0]}),
    (rf"{_MORE}(?: {_ALL})? by {_AGAIN}@|(?:bring|get|take) {_ALL} up by {_AGAIN}@|add {_AGAIN}@(?: more)?(?: (?:to|onto) {_ALL})?", lambda s: {"by": s[0]}),
    (rf"(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?(?:by )?@ (?:longer|more){_NOW}|(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?longer by @|{_ALL} is (?:@ too short|too short by @)", lambda s: {"by": s[0]}),
    # TO, with the way it should go
    (rf"{_LESS}(?: {_ALL})?(?: down)? to @{_LONG}|(?:{_LESS}|bring|get|take) {_ALL}(?: down)? from @(?: down)? to @{_LONG}|(?:bring|get|take) {_ALL} down to @{_LONG}", lambda s: {"seconds": s[-1], "way": "less"} if len(s) < 2 or s[0] > s[1] else {}),
    (rf"{_MORE}(?: {_ALL})? to @{_LONG}|{_MORE} {_ALL} from @(?: up)? to @{_LONG}|(?:bring|get|take) {_ALL} up(?: from @)? to @{_LONG}", lambda s: {"seconds": s[-1], "way": "more"} if len(s) < 2 or s[0] < s[1] else {}),
    # TO, as it is
    (rf"(?:{_ALL} )?(?:{_BE} )?@{_LONG}|(?:the )?{_SPAN}:? @|{_MAKE} {_ALL} (?:{_BE} |at |to )?@{_LONG}", lambda s: {"seconds": s[0]}),
    (rf"(?:(?:make|give me|want|need|do|have|get|keep) )?(?:{_ALL} )?(?:a|an) @ (?:long )?(?:{_WHOLE} )?{_VIDEO}|(?:aim|go) for @|target @|a {_SPAN} of @|stay at @|(?:tell|say|show|do) {_ALL} in @", lambda s: {"seconds": s[0]}),
    # a limit
    (rf"{_LEAD_LESS}(?:(?:no|not|never) {_ABOVE}|at (?:the )?most|a maximum of|maximum|max|{_BELOW}|within|up to) @{_LONG}", lambda s: {"seconds": s[0], "side": "most"}),
    (rf"{_LEAD_LESS}@(?:{_LONG} |, )(?:at (?:the )?most|maximum|max|tops|at the longest|or (?:less|shorter|under)|(?:(?:and|but) )?(?:no|not) (?:more|longer))", lambda s: {"seconds": s[0], "side": "most"}),
    (rf"(?:{_NEVER}){_ABOVE} @|(?:do not|never) exceed @|{_ALL} (?:should|must|may|can) not exceed @|fit {_ALL} (?:in|into) @", lambda s: {"seconds": s[0], "side": "most"}),
    (rf"{_LEAD_MORE}(?:(?:no|not|never) {_BELOW}|at least|a minimum of|minimum|min|{_ABOVE}) @{_LONG}", lambda s: {"seconds": s[0], "side": "least"}),
    (rf"{_LEAD_MORE}@(?:{_LONG} |, )(?:at least|minimum|min|at the shortest|or (?:more|longer|over)|(?:(?:and|but) )?(?:no|not) (?:less|shorter))", lambda s: {"seconds": s[0], "side": "least"}),
    (rf"(?:{_NEVER}){_BELOW} @", lambda s: {"seconds": s[0], "side": "least"}),
    (rf"{_LEAD}(?:between @ and @|@ (?:to|or) @){_LONG}|{_LEAD}@ ?[-–] ?@{_LONG}", lambda s: _between(s[0], s[1])),
]  # fmt: skip
_NUMBER_OF_IT = {"half": 1 / 2, "a half": 1 / 2, "a third": 1 / 3, "one third": 1 / 3, "two thirds": 2 / 3, "a quarter": 1 / 4,
                 "one quarter": 1 / 4, "three quarters": 3 / 4, "a fifth": 1 / 5, "one fifth": 1 / 5, "a tenth": 1 / 10}  # fmt: skip
_F = rf"({'|'.join(sorted(_NUMBER_OF_IT, key=len, reverse=True))}|{_COUNT} ?(?:%|percent|per cent))"
_LOT = r"(?:(much|a lot|far|way|considerably|significantly|a bit|a little|a little bit|slightly|somewhat|a touch|a tad) )?"
_SHARES: list[tuple[str, Callable[[re.Match], float | None]]] = [
    (rf"{_LESS}(?: {_ALL})?(?: down)? by {_F}|{_LESS} {_F}(?: (?:off|(?:off|out) of|of|from) {_ALL})?|take {_F} off(?: {_ALL})?|{_OFF} {_F} (?:of|off|from) {_ALL}", lambda m: 1 - _part_of(m)),
    (rf"(?:make {_ALL} |{_ALL} )?(?:{_BE} )?(?:by )?{_F} shorter{_NOW}", lambda m: 1 - _part_of(m)),
    (rf"{_LESS}(?: {_ALL})?(?: down)? to {_F}(?: (?:of )?{_ALL}| of what it is(?: now)?)?", lambda m: _part_of(m) if _part_of(m) < 1 else None),
    (rf"{_MORE}(?: {_ALL})? by {_F}|(?:make {_ALL} |{_ALL} )?(?:{_BE} )?(?:by )?{_F} longer{_NOW}", lambda m: 1 + _part_of(m)),
    (rf"{_LESS} {_ALL} in (?:half|two)|halve {_ALL}|(?:make {_ALL} |{_ALL} )?(?:{_BE} )?half (?:as long|(?:of )?the length|its length|as long as (?:now|it is(?: now)?))", lambda m: 0.5),
    (rf"double {_ALL}|(?:make {_ALL} |{_ALL} )?(?:{_BE} )?(?:twice|double) (?:as long|the length|its length|as long as (?:now|it is(?: now)?))", lambda m: 2.0),
    (rf"(?:make {_ALL} |{_ALL} )?(?:{_BE} )?({_COUNT}) times as long", lambda m: number(next(x for x in m.groups() if x)) or None),
    (rf"(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?{_LOT}(?:shorter|less long){_NOW}|{_LOT}too long", lambda m: (0.9, 0.75, 0.5)[_much(m)]),
    (rf"(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?{_LOT}longer{_NOW}|{_LOT}too short", lambda m: (1.1, 1.25, 1.6)[_much(m)]),
    (rf"(?:(?:shorten|trim|condense|shrink) |(?:cut|trim) (?=(?:it|this|that|the \w+(?: \w+)?) (?:down|back)\b)){_ALL}(?: down| back)?(?: (much|a lot|a bit|a little|a little bit|slightly|somewhat))?", lambda m: (0.9, 0.75, 0.5)[_much(m)]),
    (rf"(?:lengthen|extend|stretch|expand) {_ALL}(?: (much|a lot|a bit|a little|a little bit|slightly|somewhat))?", lambda m: (1.1, 1.25, 1.6)[_much(m)]),
]  # fmt: skip
_AMOUNT = [(re.compile(p), make) for p, make in _AMOUNTS]
_SHARE = [(re.compile(p), make) for p, make in _SHARES]
# "2-3 minutes": the unit counts for both; "not seven and a half" at the end says what it is not
_BOTH = re.compile(rf"\b({_COUNT})((?<=\d)\s*[-–]\s*(?=\d)|\s+(?:to|and|or)\s+)(?={_COUNT}{_GAP}({_MIN}|{_SEC}))", re.I)
_NOT_THIS = re.compile(rf",? (?:and )?(?:not|instead of|rather than) (?:(?:about|around) )?(?:@|{_N}{_HALF}?)$")
# "three minutes would be perfect", "90 seconds is plenty"
_WOULD_DO = re.compile(
    r"(?<=.)\s+(?:would|will|should|is|are)\s+(?:do(?: it| nicely| fine| just fine)?|be (?:\w+ )?(?:perfect|ideal|great|fine|good|nice|lovely|best|better|plenty|enough|right|ok|okay)|plenty|enough|ideal|perfect)$"
)
_FILL = re.compile(r"\b(?:about|around|roughly|approximately|approx|circa|exactly|just|only|in total|in all|altogether|overall|please|in length|or so|a good|(?<!than )now(?=$|,))\b")  # fmt: skip
_SHORT = {"it's": "it is", "that's": "that is", "don't": "do not", "shouldn't": "should not", "mustn't": "must not",
          "can't": "can not", "cannot": "can not", "video's": "video is", "film's": "film is", "won't": "will not"}  # fmt: skip


def _much(m: re.Match) -> int:
    how = next((x for x in m.groups() if x), "")
    return 1 if not how else 0 if how.startswith(("a bit", "a little", "slight", "some", "a t")) else 2


def _part_of(m: re.Match) -> float:
    how = next(x for x in m.groups() if x)
    return _NUMBER_OF_IT.get(how) or (number(re.sub(r" ?(?:%|per ?cent)$", "", how)) or 0) / 100


def _between(low: float, high: float) -> dict:
    return {"seconds": (low + high) / 2, "within": (high - low) / 2} if 0 < low < high else {}


def _frame(c: str) -> tuple[str, list[float]]:
    """A sentence without its lengths, in small letters and long forms: ("cut it to @", [180.0])."""
    c = _BOTH.sub(lambda m: f"{m[1]} {m[3]}{m[2]}", c.lower().replace("’", "'"))
    c = re.sub(rf"\b({_EXTRA}) (?=(?:hour|minute|second)\b)", r"\1 one ", c)
    found = [_seconds(m) for m in LENGTH.finditer(c)]
    c = re.sub(r"[\w']+", lambda m: _SHORT.get(m[0], m[0]), LENGTH.sub("@", c))
    c = " ".join(_FILL.sub(" ", c).split())
    c = _WOULD_DO.sub("", c)
    c = re.sub(r"^(?:down to|give me|go down to) (?=@)", "", c)
    c = _NOT_THIS.sub("", c)
    return re.sub(r" +,", ",", c).strip(" ,:"), found


def _length(c: str) -> dict | None:
    """The wish is a length of the whole video and nothing else."""
    if "@" in c:
        return None
    frame, found = _frame(c)
    if "@" in frame:
        for pattern, make in _AMOUNT:
            if pattern.fullmatch(frame):
                got = make(found[: frame.count("@")])
                fits = got and all(abs(got.get(k, 3.0)) >= (3 if k == "seconds" else 1) for k in ("seconds", "by"))
                return {"do": "length", **got} if fits else None
        return None
    for shape, share in _SHARE:
        if m := shape.fullmatch(frame):
            got = share(m)
            return {"do": "length", "share": got} if got and 0.02 <= got <= 20 and got != 1 else None
    return None


# ------------------------------------------------------------------------------------------------- what a wish is about
CHANGED_MIND = re.compile(r"\bchang(?:e[ds]?|ing)\s+(?:my|our)\s+minds?\b", re.I)
_KEEP_TITLE = re.compile(
    r"(?:keep|leave|stick with|use)\s+(?:(?:the|its|my|our)\s+)?"
    r"(?:(?:old|original|current|previous|existing|same)\s+)?(?:title|name)\b",
    re.I,
)
CAUTION = re.compile(
    r"\b(?:not|never|no|nope|nor|neither|none|nobody|nothing|without|hardly|cannot|\w+n['’]t|"
    r"(?:do|does|did|is|are|was|were|wo|ca|could|should|would|must|has|have|had|need)nt|"
    r"actually|wait|hold\s+on|hang\s+on|sorry|scratch|forget|instead|rather|unless|if|but|cancel|undo|yet|any ?more|back|"
    rf"when|once|until|provided|assuming|depending|refuse|avoid|{CHANGED_MIND.pattern}|"
    r"stop|nevermind|i\s+meant?|on\s+second\s+thoughts?|on\s+reflection|kidding|joking|(?:was|is)\s+a\s+joke|ignore|except|otherwise)\b",
    re.I,
)
_WHEN = r"(?:any ?more|now|any longer)"
_CUT_REASON = re.compile(
    rf"(?:(?:i|we|you) (?:really )?(?=no longer |.* (?:keep|include|{_WHEN})\b)"
    r"(?:do not|don['’]t|no longer) (?:really )?need (?:to (?:keep|include) )?(?:it|that|this|them)(?: in)?"
    r"|(?:it|that|this|they) (?:really )?(?:(?:adds?|contributes?) (?:nothing|no value)"
    r"|(?:does not|doesn['’]t|do not|don['’]t) (?:really )?(?:add|contribute) (?:anything|(?:any )?value))"
    rf"(?: new| useful| of (?:value|use|interest|importance))?(?: at all)?(?: to (?:it|the {_VIDEO}))?(?: at all)?)"
    rf"(?: {_WHEN})?",
    re.I,
)
_ARTICLE = r"(?:the|my|our|his|her|their|this|that|these|those) "
_TOPIC = re.compile(
    rf"(?:(?:(?:the |all the |the entire |the whole )?(?:parts?|bits?|story|line|section|question) (?:about|on) (?:{_ARTICLE})?|{_ARTICLE})(?:[\w’-]+ )?)?"
    r"[\w’-]+(?: (?:of|in) (?:the )?(?!these\b|those\b)[\w’-]+)?(?: part| bit| story)?",
    re.I,
)
NAMES_PART = _PART = re.compile(rf"\bparts?\s+(?:numbers?\s+)?#?-?(?:\d|(?:{_WORD})\b)", re.I)
_MASK = re.compile(r"\ue000(\d+)\ue001")


def _thing(what: str) -> bool:
    """Whether these words name something to look for in the recordings, and nothing else is said with them."""
    what = what.strip()
    if _MASK.fullmatch(what):
        return True
    if not what or part_numbers(what) or place(what) or _FROM_PART.fullmatch(what):
        return bool(what)
    if re.fullmatch(r"(?:the )?part where [\w ’']+", what, re.I) and not CAUTION.search(what):
        return True
    return bool(
        _TOPIC.fullmatch(what)
        and not CAUTION.search(what)
        and not _PART.search(what)
        and not LENGTH.search(what)
        and not re.search(
            r"\b(?:to|from|for|by|before|after|at|in(?! [\w’-]+$)|or|out|down|up|off|away|only|just|either|most|some|"
            r"should|must|want|need|can|could|would|will|is|are|was|were|has|have|be|go|goes|stay|stays|"
            r"leave|cut|remove|drop|bring|put|keep|take|make|add|show|skip|end|start|please|too|again|because|"
            r"music|camera|title|sound|video|order|captions?|logo|shorter|longer|maybe|perhaps|everything|anything)\b|"
            r"\ba bit$|^(?:the )?(?:first|last) (?:line|sentence|word|shot|clip|stuff)|^(?:it|i|we|they|he|she) |(?:^| )(?:parts|bits|stuff|lines?|sentences?)$|"
            r"^(?:the )?(?:part|bit)$|^(?:thanks|thank you|paint|talk|give|without)\b| (?:left|gone|removed|dropped|missing|with|on|of|much|first|last|earlier|later)$|^[-\d]+$",
            what,
            re.I,
        )
    )


_FROM_PART = re.compile(r"(?:(?:everything|anything|all|all the parts|the parts|the rest)\s+)?(?:after|before|from)\s+part\s+[\w-]+(?:\s+on(?:wards?)?)?", re.I)  # fmt: skip
_OUT_OF_IT = re.compile(rf"(?:\s+(?:from|(?:out )?of|in)\s+(?:the (?:whole |final )?{_VIDEO}|it|there|here)|\s+(?:completely|entirely|altogether|as well|too|again|now|for now))+$", re.I)  # fmt: skip
_EXCEPT = re.compile(r"\s*,?\s*(?:\b(?:and|but)\s+)?\b(not|never|except(?: for)?|apart from|other than|excluding)\s+", re.I)
_LIST = re.compile(r"\s*,\s*(?:and\s+|or\s+|nor\s+)?|\s+(?:and|or|nor|as well as|along with)\s+|\s*&\s*", re.I)


def _items(what: str, *, choice: bool) -> list[str] | None:
    """The things of a list, each on its own; None when one of them is not surely a thing. ``choice``: whether "or" joins
    ("no boats or birds") instead of leaving a choice open."""
    what = _OUT_OF_IT.sub("", what.strip(" ,;:"))
    if (part_numbers(what) and not re.search(r"\bor\b", what, re.I)) or _MASK.fullmatch(what):
        return [what]
    if not choice and re.search(r"\b(?:or|nor)\b", what, re.I):
        return None
    what = re.sub(r"^both\s+(?=.+\sand\s)", "", what, flags=re.I)
    out: list[str] = []
    for piece in _LIST.split(what):
        piece = piece.strip()  # noqa: PLW2901
        if not piece:
            return None
        if out:
            piece = re.sub(r"^(?:also\s+|about\s+){1,2}", "", piece, flags=re.I)  # noqa: PLW2901
        if out and part_numbers(out[-1]) and re.fullmatch(rf"#?{_COUNT}(?:\s*(?:-|–|to)\s*{_COUNT})?", piece, re.I):
            piece = f"part {piece}"  # noqa: PLW2901 - "part 5, 6 and the boat"
        if not (_thing(piece) or re.fullmatch(_ANY, piece, re.I)):
            return None
        out.append(piece)
    return out or None


_BARE_NUMBERS = re.compile(r"#?\d{1,3}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*|\s*[-–]\s*|\s+to\s+)#?\d{1,3})*")


def _about(do: str, what: str, *, choice: bool = False) -> dict | None:
    """What goes, stays or comes back: ``what``, with ``each`` thing of a list and those that are excepted as ``but``."""
    what, but = what.strip(" ,;:"), None
    if m := _EXCEPT.search(what):
        if re.search(r"\b(?:where|that|which|who|when|whether|is|are|was|were)\b", what[: m.start()], re.I):
            return None  # "the parts that are not about the city": this says which parts, and excepts none
        what, rest = what[: m.start()], what[m.end() :]
        joined = len(re.findall(r",", rest))
        if (
            do == "keep"
            or not what
            or re.search(r",\s*(?:and|or)\b", rest)
            and joined < 2
            or m[1].lower() in ("not", "never")
            and joined
        ):
            return None  # "not the models, and the city": is the city spared or not?
        but = _items(rest, choice=True)
        if but is None or re.match(r"(?:the\s+)?(?:rest|others?|everything|all)\b", rest, re.I):
            return None
    if re.fullmatch(r"(?:everything|anything|all(?: of it)?|the whole \w+)", what, re.I):
        return None  # "everything but the boat" leaves nearly nothing
    if do == "bring_back" and re.match(r"(?:an?|another|new)\s", what, re.I):
        return None  # something that was never recorded
    if _BARE_NUMBERS.fullmatch(what):
        what = f"parts {what}"  # "leave out 11 and 12"
    each = _items(what, choice=choice)
    if each is None and do in ("keep", "bring_back") and _LIST.search(what):
        return {"do": None, "why": KEEP_LIST}
    if each is None or (do != "leave_out" or len(each) == 1) and any(re.fullmatch(_ANY, x, re.I) for x in each):
        return None  # the music is no part, and there is only one kind of none
    return {
        "do": do,
        "what": _OUT_OF_IT.sub("", what),
        **({"each": each} if len(each) > 1 else {}),
        **({"but": but} if but else {}),
    }


def _end_of(do: str, what: str, *, sure: bool = True, at: bool = False) -> dict | None:
    """The first or the last thing of the video. ``loose``: these words count only when they are a line that was said."""
    what = what.strip(" ,;:")
    told = what
    if CAUTION.search(what) or "," in what and not part_numbers(what):
        return None
    plain = _thing(told) and not re.search(r",|\s(?:and|&)\s|^(?:something|anything|someone)\b", told, re.I)
    named = _MASK.fullmatch(told) or re.match(r"(?:the|my|our|his|her|their|this|that|an?|parts?|what|where)\b", told, re.I)
    if ns := part_numbers(told):
        plain = len(ns) == 1
    if at and not _MASK.fullmatch(told):
        plain = False  # "start at part 4": first, or without what is before it?
    return {"do": do, "what": told, **({} if plain and (sure or named) else {"loose": True})}


_NEARLY = re.compile(r"\b(?:near(?:er|ly)?|towards?|close(?:r|st)?|almost|around|by|before|after)(?:\s+the)?$", re.I)


def _to_end(do: str) -> Callable[[re.Match], dict | None]:
    """ "Put the city at the end". "Near the end" is another place."""

    def make(m: re.Match) -> dict | None:
        if _NEARLY.search(m[1]):
            return {"do": None, "why": _WHICH_PLACE}
        return _end_of(do, m[1]) if _thing(m[1]) else None

    return make


def _move(m: re.Match) -> dict | None:
    if not all(_thing(x) or _items(x, choice=False) for x in (m[1], m[3])):
        return None
    several = any(re.search(r",|\s(?:and|&)\s", x) and not part_numbers(x) for x in (m[1], m[3]))  # one name, or two parts?
    where = "after" if m[2].lower() in ("after", "behind") else "before"
    return {"do": "move", "what": m[1], "where": where, "near": m[3], **({"loose": True} if several else {})}


def _step(m: re.Match) -> dict | None:
    where = m[2].lower()
    if where == "back":
        return _about("bring_back", m[1]) if m[0].lower().startswith(("bring", "put")) else None
    return (
        {"do": "move", "what": m[1], "where": "earlier" if where in ("earlier", "up", "forward") else "later"}
        if _thing(m[1])
        else None
    )


def _swap(m: re.Match) -> dict | None:
    a, b = m[1], m[2]
    if re.fullmatch(_COUNT, a, re.I):
        a = f"part {a}"
    if not _thing(a) or re.search(r"\s(?:and|with)\s", b) or not (_thing(b) or re.fullmatch(_COUNT, b, re.I)):
        return None
    return {"do": "swap", "what": a, "near": b}


def _title(m: re.Match) -> dict | None:
    title = m[1].strip()
    if _MASK.fullmatch(title):
        return {"do": "title", "title": title}
    if not title[:1].isupper() or re.search(r'["“”‘«»]|\bor\b', title, re.I):
        return None
    if " " not in title and re.match(r"change ", m[0], re.I):
        return None  # "change the title to German" could be a translation
    return {"do": "title", "title": title}


def _edge(side: str) -> Callable[[re.Match], dict]:
    return lambda m: {"do": "edge", "side": side, "what": f"part {m[1]}", "line": m[2]}


# ----------------------------------------------------------------------------------------------------------- the rules
_IDIOM = r"(?:a |any )?(?:doubt|problem|worries|rush|hurry|reason|need|point|way|sense|idea|offen[cs]e|question|matter|kidding|one|body|wonder|chance)\b"  # "no doubt" is not about a doubt
_GO = r"exclude|scrap|ditch|leave out|cut out|cut away|cut|remove|drop|skip|delete|omit|take out|get rid of|lose|throw out|kill"
_SAY = r"(?:on|with|by saying|at)"
_IT = r"(?:it|this|that|the (?:whole )?(?:video|film|storyboard|story))"
_NO = r"(?:do not|don['’]t|never|(?:must|should|can) not|(?:must|should|ca)n['’]t)"
_JOIN = re.compile(
    r"(?:\s*,\s*(?:(?:and|but|then)\s+)?|\s+(?:and then|and|then|but)\s+)"
    rf"(?=(?:please |definitely |also )?(?:{_GO}|leave|take|keep|end|finish|close|open|start|begin|make|move|put|bring|restore|"
    r"add|include|call|name|title|change|set|use|swap|switch|shorten|lengthen|extend|trim|at least|at most|no music|"
    r"no longer|no more|never more|don['’]t|do not|never cut|hold the camera|turn off)\b)",
    re.I,
)
_QUOTED = re.compile(r"[“”„\"«]([^“”„\"«»]+)[“”\"»]|(?<!\w)['‘](.+?)['’](?!\w)")
_POLITE = re.compile(
    r"^(?:and )?(?:(?:can|could|would|will) (?:you|we)|i (?:want you to|want to|would like to|would like)|i[’\x27]d(?= (?:cut|open|call|start|end) )|"
    r"i['’]d like(?: to)?|let['’]?s|please|definitely|kindly|just|also)[ ,]+(?:please )?",
    re.I,
)
_NOTHING = re.compile(r"(?:(?:hi|hello|hey),? )?(?:thanks?(?: you)?|please|ok(?:ay)?|hi|hello|hey)", re.I)
_MOODS = {"calm": "calm", "quiet": "calm", "soft": "calm", "warm": "warm", "friendly": "warm", "upbeat": "upbeat",
          "lively": "upbeat", "happy": "upbeat", "fast": "upbeat", "focus": "focus"}  # fmt: skip
_ANY = r"(?:the |any |all |some )?(?:background )?music"
_MODAL = r"(?:should|must|can|could|has to|have to|needs? to|ought to)"
_STAYS = rf"(?:{_MODAL} )?stays?(?: in(?: it| the {_VIDEO})?)?"
_WITH = r"(?:along with|as well as)"
_PUT = r"(?:move|put|place|play|show|bring|have|tell)"

_TITLE = (
    rf"(?:(?:(?:change|set|make)\s+(?:the\s+)?title\s+to|(?:the\s+)?(?:new\s+)?title\s*(?:should be|must be|is|:))\s*|"
    rf"(?:call|name|title)\s+{_IT}\s*:?\s+)"
)
_RULES: list[tuple[re.Pattern[str], Callable[[re.Match], dict | None]]] = [
    (re.compile(p, re.I), make)
    for p, make in [
        # the sound and the camera first: "no music" is no topic to leave out
        (rf"(?:no|without|{_GO}|turn off|mute)\s+{_ANY}|(?:music|sound):? (?:none|off)|(?:turn|switch|leave|take) {_ANY} (?:off|out)|{_NO} (?:add|use|play|want|need|have|put in|include)\s+{_ANY}|i {_NO} (?:want|need)\s+{_ANY}",
         lambda m: {"do": "music", "to": "none"}),
        (rf"(?:(?:add|use|play|put|with|make|have|want)\s+)?(?:some |the |a )?({'|'.join(_MOODS)})\s+(?:background )?music",
         lambda m: {"do": "music", "to": _MOODS[m[1].lower()]}),
        (rf"(?:make |set |change |switch )?(?:the )?music(?:\s*:|\s+should be|\s+to be|\s+to)?\s+({'|'.join(_MOODS)})", lambda m: {"do": "music", "to": _MOODS[m[1].lower()]}),
        (rf"(?:no|without)\s+(?:any )?(?:zoom(?:s|ing)?|camera mov(?:es?|ements?))|(?:hold|keep)\s+the (?:camera|picture)\s+still|{_NO} (?:zoom(?: in)?|move the camera|let the camera move)|the camera (?:should|must) (?:stay|be|hold) still|the camera {_NO} move",
         lambda m: {"do": "camera", "to": "still"}),
        (r"(?:let|have|make) the camera move(?: in)?|move the camera|the camera (?:should|must|can) move", lambda m: {"do": "camera", "to": "push-in"}),
        # one edge of one part
        (rf"(?:end|finish|stop)\s+part\s+([\w-]+)\s+{_SAY}\s+(.+)", _edge("end")),
        (rf"(?:start|begin|open)\s+part\s+([\w-]+)\s+{_SAY}\s+(.+)", _edge("start")),
        # the order
        (r"(?:(?:put|tell|play|show|keep|use|make)\s+)?(?:it|them|everything|the parts|the story)?\s*(?:be\s+)?(?:in\s+)?(?:the\s+)?(?:chronological(?:ly)?(?:\s+order)?|"
         r"(?:original |recorded |filmed )order|order\s+(?:it was |they were |i |we |you )(?:\w+\s+)?(?:filmed|recorded|shot|happened|said)(?:\s+(?:it|them|in))?)",
         lambda m: {"do": "order"}),
        (r"(?:swap|switch)\s+(.+?)\s+(?:and|with)\s+(.+)", _swap),
        (rf"{_PUT}\s+(.+?)\s+(?:right |just |directly |straight )?(before|after|behind|in front of)\s+(.+)", _move),
        (rf"(?:{_PUT}|make|i want)\s+(.+?)\s+(?:(?:to|at|as|in)\s+(?:the\s+)?)?(?:very\s+)?(?:first|start|beginning|front|opening)", _to_end("open")),
        (rf"(?:{_PUT}|make|i want)\s+(.+?)\s+(?:(?:to|at|as)\s+(?:the\s+)?)?(?:very\s+)?(?:last|end|ending)", _to_end("end")),
        (rf"(.+?)\s+{_MODAL}\s+(?:come|go|be|play)\s+(?:right |just |directly )?(before|after)\s+(.+)", _move),
        (r"(?:move|put|bring)\s+(.+?)\s+(earlier|later|up|down|forward|back)", _step),
        # the ends
        (rf"(?:(?:let|have|make)\s+)?(?:{_IT}\s+)?(?:should |must |to )?(?:(?:end|ends|finish|close|conclude)(?:\s+{_IT})?\s+(?=on|with|by|at)|stop\s+(?=on|at))(on|with|by saying|at)\s+(.+)", lambda m: _end_of("end", m[2], at=m[1].lower() == "at")),
        (r"(?:the )?(?:very )?(?:ending|end|last (?:line|sentence|part|words?|thing))\s*(?:should be|must be|shall be|is|:)\s*(.+)", lambda m: _end_of("end", m[1], sure=False)),
        (rf"(?:(?:let|have|make)\s+)?(?:{_IT}\s+)?(?:should |must |to )?(?:open|opens|start|starts|begin|begins|lead)(?:\s+{_IT})?\s+(on|with|by saying|at)\s+(.+)", lambda m: _end_of("open", m[2], at=m[1].lower() == "at")),
        (r"(?:the )?(?:very )?(?:opening|start|beginning|first (?:line|sentence|part|words?|thing))\s*(?:should be|must be|shall be|is|:)\s*(.+)", lambda m: _end_of("open", m[1], sure=False)),
        (rf"(.+?)\s+(?:{_MODAL} )?(?:comes?|go(?:es)?|be)\s+(?:first|the (?:opening|start|beginning))", lambda m: _end_of("open", m[1]) if _thing(m[1]) else None),
        (rf"(.+?)\s+(?:{_MODAL} )?(?:comes?|go(?:es)?|be)\s+(?:last|the (?:ending|end))", lambda m: _end_of("end", m[1]) if _thing(m[1]) else None),

        # what it is about: it opens where that is said
        (r"(?:the |a )?(?:one|main|only|single|key|central|big)?\s*(?:question|thing|idea|point|message|sentence|line)\s+(?:that\s+)?(?:carries|holds|leads|drives)\s+(?:it|this|everything|the (?:video|film|story))(?:\s+is)?\s*[:,]?\s*(.+)",
         lambda m: {"do": "open", "what": m[1], "point": True}),
        (r"(?:the |one )?(?:one |main |only )?(?:thing|point|message)\s+(?:people|somebody|they|viewers|everybody|to)\s*(?:should |must |have to )?remember(?:\s+is)?\s*[:,]?\s*(.+)",
         lambda m: {"do": "open", "what": m[1], "point": True}),
        # what goes, what comes back, what stays; the turned-round ones first
        (r"i want (.+?) (?:out|gone)", lambda m: _about("leave_out", m[1])),
        (rf"(.+?) (?:{_STAYS},? (?:(?:and so|as) (?:should|must|does|do)|{_WITH})|"
         rf"(?:is|are) (?:essential|needed),? (?:(?:and so|as) (?:is|are)|{_WITH})) (.+)",
         lambda m: _about("keep", f"{m[1]} and {m[2]}")),
        (r"(?:i|we) need (.+)|(.+?) (?:(?:is|are) (?:(?:both|all) )?(?:a must|needed|essential)|must be in it|has to be in it)|(?:i would like|i want) (.+?) to stay",
         lambda m: _about("keep", m[1] or m[2] or m[3])),
        (rf"{_NO}\s+(?:leave|keep)\s+(.+?)\s+in", lambda m: _about("leave_out", m[1], choice=True)),
        (rf"{_NO}\s+(?:leave|take|cut|throw)\s+(.+?)\s+(?:out|away)", lambda m: _about("keep", m[1], choice=True)),
        (rf"{_NO}\s+(?:{_GO})\s+(.+)", lambda m: _about("keep", m[1], choice=True)),
        (rf"(?:(?:i|we) )?{_NO} want ((?:the |my |our )?(?!it\b|this\b|that\b|them\b)[\w’-]+|parts? {_COUNT}|{_MASK.pattern}|.+ in (?:it|there|the video))", lambda m: _about("leave_out", m[1])),
        (rf"(?:i\s+|we\s+)?{_NO}\s+(?:include|show|mention|use|keep)\s+(.+)", lambda m: _about("leave_out", m[1], choice=True)),
        (rf"(.+?)\s+{_NO}\s+(?:go|(?:be )?(?:cut|removed|dropped|left out|taken out))|(.+?)\s+(?:{_MODAL}\s+)?(?:(?:both|all) )?(?:stays?|be kept)(?: in)?", lambda m: _about("keep", m[1] or m[2])),
        (r"(.+?)\s+goes(?:\s+(?:out|away))?", lambda m: _about("leave_out", m[1])),
        (rf"(.+?)\s+{_MODAL}\s+(?:go|be (?:cut|removed|dropped|left out|taken out))|(?!{_PUT}|take|keep|leave)(.+?)\s+(?:gone|removed)", lambda m: _about("leave_out", m[1] or m[2])),
        (rf"(?:bring|put|add|have|i want)\s+(.+?)\s+back(?:\s+in(?:to (?:it|the video))?)?|(.+?)\s+{_MODAL}\s+come\s+back(?: in)?", lambda m: _about("bring_back", m[1] or m[2])),
        (r"(?:bring back|put back|add back|restore|include|add|put in)\s+(.+?)(?:\s+again)?", lambda m: _about("bring_back", m[1])),
        (r"(?:leave|take|cut|throw)\s+(?!out\b|away\b)(.+?)\s+(?:out|away)(?:\s+(?:of|from)\s+(?:it|the (?:video|film|story)))?(?: for now)?", lambda m: _about("leave_out", m[1])),
        (rf"(?:{_GO})\s+(.+)", lambda m: _about("leave_out", m[1])),
        (r"(?:(?:i|we) (?:can|could) )?do without\s+(.+)", lambda m: _about("leave_out", m[1])),
        (rf"(?:without|no|nothing (?:about|on))\s+(?!\w+ing\b|{_IDIOM})(.+)", lambda m: _about("leave_out", m[1], choice=True)),
        (r"keep\s+(?!out\b)(.+?)\s+out(?:\s+of\s+(?:it|this|the (?:video|film|story)))?(?: for now)?", lambda m: _about("leave_out", m[1])),
        (rf"{_NO}\s+(?:touch|change)\s+(.+)", lambda m: _about("keep", m[1], choice=True)),
        (r"leave\s+(.+?)\s+(?:alone|as (?:it is|they are))", lambda m: _about("keep", m[1])),
        (r"leave\s+(.+?)\s+in(?:\s+(?:it|the video))?(?: for now)?", lambda m: _about("keep", m[1])),
        (r"keep\s+(.+?)(?:\s+in(?:\s+(?:it|the video))?)?(?: for now)?", lambda m: _about("keep", m[1])),
    ]
]  # fmt: skip
A_PART = "I can only set the length of the whole video. For one part, say at which words it should start or end"
UNCLEAR = "send each change you want in a separate sentence"
KEEP_LIST = "name each part to keep in a separate sentence"
_WHICH_PLACE = "I can put a part first or last, or before or after another part. Say which"
_LESS_OR_TO = (
    "I do not know whether this is how much shorter it should be, or how long. Say “30 seconds shorter” or “make it 30 seconds”"
)
_ONLY_THIS = "I take out only what you name. Say which parts to leave out"
_TITLE_LIKE = "put the exact title in quotation marks"


def _one(c: str) -> dict | None:
    if got := _length(c):
        return got
    for pattern, make in _RULES:
        if (m := pattern.fullmatch(c)) and (got := make(m)):
            if (got.get("point") or got["do"] == "edge") and CAUTION.search(c):
                return None
            return got
    if re.match(r"(?:only keep|keep (?:only|just|nothing but))\b", c, re.I):
        return {"do": None, "why": _ONLY_THIS}
    if re.match(r"[-–−—]\s", c) and _length(c[1:].strip()):
        return {"do": None, "why": _LESS_OR_TO}
    if LENGTH.search(c) or re.search(r"\b(?:shorter|longer|in half|twice as long)\b", c, re.I):
        return (
            {"do": None, "why": A_PART}
            if _PART.search(c) or re.search(r"\b(?:intro|ending|opening|first|last)\b", c, re.I)
            else None
        )
    return None


def _limits(rows: list[dict]) -> list[dict]:
    """ "At least 2 minutes and at most 3" is one length."""
    out: list[dict] = []
    for w in rows:
        a = out[-1] if out else {}
        if w["do"] == a.get("do") == "length" and {w.get("side"), a.get("side")} == {"least", "most"}:
            low, high = sorted((a, w), key=lambda x: x["side"])
            both = _between(low["seconds"], high["seconds"])
            text = f"{a['text']} and {w['text']}"
            out[-1] = (
                {"text": text, "do": "length", **both}
                if both
                else {"text": text, "do": None, "why": "these two do not go together"}
            )
        else:
            out.append(w)
    return out


_CALLED = re.compile(
    r"(?:\b(?:the|my|our) (?:whole |entire )?|(?<=\bout )|(?<=\bback )|(?<=\bwith )|(?<=\bon )|(?<=\band )|(?<=\bkeep )|(?<=\bremove )|(?<=\bafter )|(?<=\bbefore ))"
    r"(?:whole )?(?:parts?|chapters?|bits?|sections?|scenes?|lines?|sentences?),? (?:called |named |titled |that says |where it says )?(?=\ue000)",
    re.I,
)


def _line(x: str) -> str:
    """A line of a list without what counts it. "-2 minutes" and "- 30 seconds" may still mean less there."""
    rest = re.sub(r"^\s*(?:[-–−—•*]\s*(?=\w)|[-–−—•*]\s+|(?:\d{1,2}[.)-]|\(?\w{1,2}\))\s+)", "", x)
    m = LENGTH.fullmatch(rest.strip(" .!,;")) if re.match(r"\s*[-–−—]", x) else None
    return f"- {rest}" if m and (_seconds(m) < 60 or re.match(r"\s*\S\S", x)) else rest


def _form(piece: str, guarded: bool) -> dict | None:
    c = _POLITE.sub("", piece.strip())
    if _KEEP_TITLE.match(c):
        return None
    if c.lower() == "keep it all":
        return {"do": "keep", "what": "everything"}
    if re.fullmatch(rf"{_TITLE}{_MASK.pattern},? please", c, re.I):
        c = re.sub(r",? please$", "", c, flags=re.I)
    if m := re.fullmatch(_TITLE + r"(.+)", c, re.I):
        if _MASK.fullmatch(m[1]) or not guarded and "," not in c and not _JOIN.search(m[1]) and not _MASK.search(c):
            if got := _title(m):
                return got
        return {"do": None, "why": _TITLE_LIKE}
    if m := re.fullmatch(rf"use ({_MASK.pattern}) as the title", c, re.I):
        return {"do": "title", "title": m[1]}
    c = re.sub(r"(?:[ ,]+(?:please|pls|thank you|thanks|ok(?:ay)?))+$", "", c, flags=re.I)
    if c.lower().startswith("i want ") and (length := _length(c[2:])):
        return length
    got = _one(_CALLED.sub("", c))
    if got and got["do"] == "keep" and piece.lower().startswith("just keep "):
        got["only"] = True
    return got


def changed_mind(s: str) -> bool:
    if CHANGED_MIND.search(s) or _KEEP_TITLE.match(_POLITE.sub("", s)):
        return True
    if m := re.search(r"\bafter\s+all\b", s, re.I):
        return bool(m.start() or _form(s[m.end() :].lstrip(" ,"), guarded=True))
    return False


def read(text: str) -> list[dict]:
    """Read complete sentences, keeping quoted words out of the grammar."""
    held: list[str] = []

    def mask(m: re.Match) -> str:
        held.append(m[1] or m[2])
        ends = re.search(r"[.!?]$", held[-1]) and re.match(r"\s+[A-Z]", m.string[m.end() :])
        return f"\ue000{len(held) - 1}\ue001{'.' if ends else ''}"

    def plain(s: str) -> str:
        return _MASK.sub(lambda m: f"“{held[int(m[1])]}”", s)

    def bare(s: str) -> str:
        return _MASK.sub(lambda m: held[int(m[1])], s)

    def unpack(piece: str, got: dict) -> dict:
        w = {"text": plain(piece), **got}
        for key in ("what", "near", "line", "title"):
            if key in got:
                if _MASK.fullmatch(got[key]):
                    w["quoted"] = True
                w[key] = bare(got[key])
        for key in ("each", "but"):
            if key in got:
                w[key] = [{"what": bare(x), "quoted": bool(_MASK.fullmatch(x))} for x in got[key]]
        return w

    def sentence_of(s: str, stop: str) -> list[dict]:
        parts = [s] if _length(s) else _JOIN.split(s)
        if len(parts) == 1 and (
            join := re.search(
                r"(?:, ?(?:and |but )?| (?:and|but) )(?=(?:the |my |part )[^,]+? (?:stays?|goes|should stay|should go)$)", s, re.I
            )
        ):
            left, right = s[: join.start()], s[join.end() :]
            if first := _form(left, guarded):
                if first["do"] in ("leave_out", "keep") and re.search(r",|\band\b", left + " " + right, re.I):
                    return []
                parts = [left, right]
        if len(parts) > 1 and re.match(rf"{_NO}\b", _POLITE.sub("", parts[0]), re.I) and " but " not in s.lower():
            return []
        rows = []
        for piece in parts:
            got = _form(piece, guarded)
            if not got or not got["do"]:
                return []
            if got["do"] == "title" and not _MASK.fullmatch(got["title"]):
                if piece != parts[-1] or "," in s:
                    return []
                got["title"] += stop.strip(".;")
            if got["do"] == "leave_out" and "each" in got:
                each = [x for x in got["each"] if not re.fullmatch(_ANY, x, re.I)]
                if len(each) < len(got["each"]):
                    if not each:
                        return []
                    rows.append({"text": "no music", "do": "music", "to": "none"})
                    if len(each) == 1:
                        got.pop("each")
                        got["what"] = each[0]
                    else:
                        got["each"] = each
            rows.append(unpack(piece, got))
        if "?" in stop and not re.match(r"(?:please|(?:can|could|would|will) (?:you|we))\b", s, re.I):
            if len(rows) != 1 or not (rows[0].get("point") or rows[0]["do"] == "title" or re.search(r"\bok$", s, re.I)):
                return []
        return _limits(rows)

    lines = text.splitlines()
    if sum(bool(re.match(r"\s*(?:[-–−—•*]|(?:\d{1,2}[.)-]|\(?\w{1,2}\))\s)", x)) for x in lines) > 1:
        text = "\n".join(_line(x) for x in lines)
    masked = _QUOTED.sub(mask, re.sub("[\ue000-\uf8ff]", "", text))
    guarded = bool(CAUTION.search(text))
    rows = []
    pieces = re.split(r"([.!?;]+(?=\s|$)|\n+)", masked)
    for no, (sentence, stop) in enumerate(zip(pieces[::2], [*pieces[1::2], ""])):
        s = sentence.strip()
        if not s or _NOTHING.fullmatch(s):
            continue
        got = sentence_of(s, stop.strip())
        if not got or any(not w["do"] for w in got):
            why = (_form(s, guarded) or {}).get("why", "")
            if re.search(rf"\b{_TITLE}", s, re.I):
                why = _TITLE_LIKE
            got = [{"text": plain(s), "do": None, **({"why": why} if why else {})}]
            reason = rows and rows[-1]["do"] == "leave_out" and "?" not in stop and _CUT_REASON.fullmatch(" ".join(s.split()))
            if reason:
                got[0]["remark"] = True
            elif CAUTION.search(plain(s)) or changed_mind(s):
                got[0]["blocked"] = True
        rows.extend(w | {"sentence": no} for w in got)
    if any(w.get("blocked") for w in rows):
        return [
            {
                "text": w["text"],
                "do": None,
                "sentence": w["sentence"],
                "blocked": w.get("blocked", False),
                "why": w.get("why", UNCLEAR),
            }
            for w in rows
        ]
    return rows


_ORDINAL = rf"(?:\d{{1,3}}(?:st|nd|rd|th)|(?:{'|'.join(sorted(PLACES, key=len, reverse=True))}))"
_ORDINALS = re.compile(
    rf"(?=.*\bparts?\b)(?:the\s+)?{_ORDINAL}(?:\s+part)?(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*|\s*[-–]\s*|\s+to\s+)(?:the\s+)?{_ORDINAL}(?:\s+part)?)+(?:\s*parts?)?",
    re.I,
)


def part_numbers(what: str) -> list[int] | None:
    """ "part 5", "parts 3 to 5", "parts two and four" as numbers; None when it names no part by its number."""
    if _ORDINALS.fullmatch(what.strip()):  # "the 5th and 6th parts"
        what = "parts " + re.sub(rf"\b{_ORDINAL}\b", lambda x: str(PLACES.get(x[0].lower()) or int(x[0][:-2])), re.sub(r"\b(?:the|parts?)\b", "", what, flags=re.I), flags=re.I)  # fmt: skip
        what = re.sub(r"\s*(?:-|–|\bto\b)\s*", " to ", " ".join(what.split()))
    what = re.sub(r"^(?:(?:numbers?|nos?\.?|nr\.?)\s+|#\s*)(?=\d)", "part ", what.strip(), flags=re.I)
    m = re.fullmatch(r"(?:the )?parts?\s+(?:numbers?\s+)?(.+)", what, re.I)
    if not m:
        return None
    out: list[int] = []
    for piece in _LIST.split(re.sub(r"\b(?:parts?|numbers?)\s+", "", m[1], flags=re.I)):
        span = re.fullmatch(rf"#?({_COUNT})(?:\s*(?:-|–|\bto\b|\bthrough\b|\buntil\b)\s*#?({_COUNT}))?", piece.strip(), re.I)
        ends = [number(x) for x in span.groups() if x] if span else []
        if not ends or any(n is None or n != int(n) for n in ends):
            return None
        a, b = int(ends[0] or 0), int(ends[-1] or 0)
        if b < a or b - a > 200:
            return None
        out += range(a, b + 1)
    return list(dict.fromkeys(out)) or None


_ONE_OF = rf"(?:\d{{1,3}}(?:st|nd|rd|th)|(?:{'|'.join(sorted(PLACES, key=len, reverse=True))})\b|(?:#\s*)?{_COUNT})"
_AND_SO = r"(?:\s*(?:,\s*and|,\s*or|,|&|\+|/)\s*|\s+(?:and|or)\s+)"
_UP_TO = r"(?:\s*(?:-|–|—|…)\s*|\s+(?:up to|to|thru|through|until|till)\s+)"
# numbers with nothing but a list or a run between them: "11, 12 and 14", "the third to the fifth"
_CHAIN = re.compile(
    rf"(?<![\w:.,%]){_ONE_OF}(?:(?:{_AND_SO}|{_UP_TO})(?:the\s+)?(?:parts?\s+)?{_ONE_OF})*(?![\w%:]|[.,]\d)", re.I
)
_OF_PARTS = re.compile(r"(?:\bparts?|\bnumbers?|\bno\.?|#|\bbetween)\W*$", re.I)
_WANTED = re.compile(r"\b(?:need|want|keep|love|like)\s*$", re.I)  # "I need 11 and 12"
_DOES_SO = re.compile(
    r"\s+(?:is|are|was|were|has|have|must|should|needs?|can|cannot|may not|stays?|matters?|means?|ones?|parts?\s+(?:is|are|must|should|needs?|matter))\b",
    re.I,
)


def numbers_named(text: str, most: int) -> tuple[set[int], bool]:
    """The numbers of parts a sentence could mean, up to ``most``, and whether it names a run of them. Numbers count after
    "part", or when something is said of them: "11 and 12 are a must", but not "the meeting is at 12"."""
    out: set[int] = set()
    runs = False
    text = re.sub(r"\.\.+", "…", text.replace("’", "'"))
    of = lambda x: PLACES.get(x) or number(re.sub(r"(?<=\d)(?:st|nd|rd|th)$", "", x.strip("# ")))  # noqa: E731
    for m in _CHAIN.finditer(text):
        head, tail = text[: m.start()], text[m.end() :]
        near = _OF_PARTS.search(head) or m[0].startswith("#")
        near = near or m[0][:1].isdigit() and _WANTED.search(head) and re.match(r"\s*(?:$|[.,;!]|(?:in|too|for|because)\b)", tail)
        if not near and (not _DOES_SO.match(tail) or m[0].lower() in ("one", "two")):
            continue
        found = [
            (int(n), x.start(), x.end()) for x in re.finditer(_ONE_OF, m[0], re.I) if (n := of(x[0].lower())) and n == int(n)
        ]
        ns = {n for n, _, _ in found}
        for (a, _, end), (b, begin, _) in zip(found, found[1:]):
            if a < b and re.fullmatch(rf"{_UP_TO}(?:the\s+)?(?:parts?\s+)?", m[0][end:begin], re.I):
                ns |= set(range(a, min(b, most) + 1))
                runs = True
        if ns and near and not runs:  # "part 11 and up", "until part 4", "between 11 and 14"
            low, high = min(ns), max(ns)
            if re.search(r"\bbetween\b[^.]*$", head, re.I):
                ns, runs = set(range(low, high + 1)), True
            elif re.match(
                r"\s*(?:,\s*)?(?:onwards?|and (?:up|later|after|on|beyond|onwards?|everything after))\b", tail, re.I
            ) or re.search(r"\bfrom\s+(?:the\s+)?parts?\s*$", head, re.I):
                ns, runs = set(range(low, most + 1)), True
            elif re.search(r"\b(?:up to|until|till)\s+(?:the\s+)?parts?\s*$", head, re.I):
                ns, runs = set(range(1, high + 1)), True
        out |= {n for n in ns if 1 <= n <= most}
    return out, runs


_BIT = r"(?:parts?|bits?|sections?|scenes?|ones?|pieces?)"


def place(what: str) -> tuple[int, int] | None:
    """A part by where it plays, as (from, to) counted from 0, from the end below it: "the last two parts" is (-2, -1)."""
    word = re.sub(r"^the\s+(?:very\s+)?", "", " ".join(what.lower().split()))
    if re.fullmatch(rf"(?:last|final|closing){f' {_BIT}'}|ending|end|outro", word):
        return -1, -1
    if re.fullmatch(rf"opening(?: {_BIT})?|intro(?:duction)?|beginning|start", word):
        return 0, 0
    if word in ("penultimate part", "last but one", "last part but one") or re.fullmatch(
        rf"(?:second|2nd)[ -](?:to[ -])?last(?: {_BIT})?", word
    ):
        return -2, -2
    if m := re.fullmatch(rf"(first|last|final) ({_COUNT}) {_BIT}", word):
        n = number(m[2]) or 0
        return None if n < 1 or n != int(n) else (0, int(n) - 1) if m[1] == "first" else (-int(n), -1)
    if m := re.fullmatch(rf"(?:(\d+)(?:st|nd|rd|th)|({'|'.join(PLACES)})) {_BIT}", word):
        n = int(m[1]) if m[1] else PLACES[m[2]]
        return (n - 1, n - 1) if n else None
    return None
