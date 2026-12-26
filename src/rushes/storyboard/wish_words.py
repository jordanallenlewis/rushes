"""What a request in plain words asks of a storyboard, read by rules: a length, what goes or comes back, the first and the
last line, the order, the title, the music.

``read`` takes the text apart into wishes, in the order they were said. A wish that no rule reads keeps its words and has
``do`` None, so that a model can be asked about it, or the person told (``why`` says what would help); nothing of a request is
ever dropped here.

A rule reads a whole wish or none of it, and a sentence that can mean two things is not read: a wrong guess is worse than a
question. So an amount is told apart from a goal ("cut 30 seconds", "cut it to 30 seconds"), "not the models" is an exception,
and a condition, a choice ("or"), a doubt or an amount of one part leaves the wish unread. Only what a wish is about is found
here (``what``); which parts that is, ``rushes.storyboard.wish`` finds.

Every sentence is read by itself. A wish that is not read says with ``sense`` what it is instead: something that has to stay,
a remark, or not understood (``wish_sense``). A reason after a wish ("..., because they are boring") is a sentence of its own.
"Actually", "no wait" and the like take back the wish before them, or put the one they bring in its place; what else was asked
still counts.

Invariants:
- Every wish of a request comes back, read or not. Test: tests/test_storyboard_wish_words.py::test_nothing_is_dropped
- A condition or an exception is never read as if it were not there. Test: tests/test_storyboard_wish_words.py::test_half_of_a_wish_is_not_read
- A sentence and its opposite are never read as the same. Test: tests/test_storyboard_wish_words.py::test_the_grammar
- A title keeps the letters of the request. Test: tests/test_storyboard_wish.py::test_a_title_is_copied_letter_for_letter
- A correction that is unclear stops the wish it refers to. Test: tests/test_storyboard_wish_rules.py::test_an_unclear_correction_stops_only_the_last_wish
- A word that takes back reaches the wish before it and no other. Test: tests/test_storyboard_wish_words.py::test_what_is_taken_back
"""

from __future__ import annotations

import re
from collections.abc import Callable
from itertools import islice
from typing import Any

from .wish_sense import KEPT_ELSEWHERE, NEGATION, points, senses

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
_AGAIN = r"(?:(?:another|a further|an extra|an additional) )?"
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
    (rf"(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?{_LOT}(?:shorter|less long){_NOW}|(?:{_ALL} is )?{_LOT}too long", lambda m: (0.9, 0.75, 0.5)[_much(m)]),
    (rf"(?:{_MAKE} {_ALL} |{_ALL} )?(?:{_BE} )?{_LOT}longer{_NOW}|(?:{_ALL} is )?{_LOT}too short", lambda m: (1.1, 1.25, 1.6)[_much(m)]),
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
APPROXIMATE = re.compile(r"\b(?:about|around|roughly|approximately|approx|circa|or so)\b", re.I)
_FILL = re.compile(r"\b(?:about|around|roughly|approximately|approx|circa|exactly|just|only|maybe|in total|in all|altogether|overall|please|in length|or so|if anything|a good|(?<!than )now(?=$|,))\b")  # fmt: skip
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
    found = [_seconds(m) for m in LENGTH.finditer(c)]
    c = re.sub(r"[\w']+", lambda m: _SHORT.get(m[0], m[0]), LENGTH.sub("@", c))
    c = " ".join(_FILL.sub(" ", c).split())
    c = _WOULD_DO.sub("", c)
    c = re.sub(r"^(?:down to|give me|go down to) (?=@)", "", c)
    while (less := _NOT_THIS.sub("", c)) != c:
        c = less
    return re.sub(r" +,", ",", c).strip(" ,:"), found


def _length(c: str) -> dict | None:
    """The wish is a length of the whole video and nothing else."""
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
_ONLY = re.compile(
    r"\b(?:except|unless|apart from|other than|rather than|instead|only|if|when(?:ever)? (?:he|she|they|i|we)|most of|some of|half of|"
    r"part of|one of|any of|a bit of|less of|more of|parts? of the|either|neither|but|or|nor|not|no|never|none|cannot|then|maybe|perhaps|\w+n['’]t)\b",
    re.I,
)
_TELLS = re.compile(
    r"\b(?:where|about|that|which|who|whom|when|with|on|of|in|for|around)\b", re.I
)  # what comes after describes it
_SMALL = re.compile(
    r"^(?:to|from|into|out|in|on|at|by|about|for|with|between|down|back|up|off|away|straight|short|over|through|it|they|them|he|she|you|me|us|i|we)\s+\S|"
    r"^(?:the\s+)?(?:very\s+)?(?:(?:start|beginning|end|middle|rest|remainder|top|last bit|first bit|title|length|order|name|sound|picture)\s+of|"
    r"some|most|many|few|a few|several|a couple|all but|any|enough|less|more|another|both of|next|previous|other|"
    r"(?:first|last|final|next|previous|opening|closing)\s+(?:few\s+)?(?:lines?|sentences?|words?|shots?|clips?|pictures?|questions?|things?|minutes?|seconds?|half))\b|"
    r"\b(?:down|short|shorter|longer|a bit|a little|a lot|slightly|in half|in two|back|faster|slower|tighter|earlier|later|louder|quieter|first|last|out|away|"
    r"(?:at|for|in|to|until|near) the (?:very )?(?:end|start|beginning|middle|front))$",
    re.I,
)
# "everything after the city", "all that has nothing to do with it": beside the thing, or its opposite
_WHERE = re.compile(r"\b(?:before|after|between|until|till|since|following|preceding|next to|behind|in front of|without|nothing|nobody|hardly|outside|up to)\b", re.I)  # fmt: skip
_CLAUSE = re.compile(r"\b(?:where|who|whom|which|what|when|about|how)\b|(?<=\w )that\b", re.I)
# little words that say more than which topic it is: "right to the city", "the city too much", "this without the city"
_MORE_SAID = re.compile(
    r"\b(?:to|from|up|down|around|too|much|so|yet|just|even|almost|nearly|right|straight|now|still|also|than|as|onwards?|again|rather|well|everything|all of|sorry|wait|actually|mean|if|because|please|definitely|always|keep|leave|bring|remove|cut|skip|delete|touch|stay|stays|goes|go|whatever|whenever|however)\b|"
    r"\b(?:in|on|off|over|at|for|with|of|there|here|later|sooner)$",
    re.I,
)
_SHARE_OF = re.compile(rf"^(?:the\s+)?{_F}(?:\s|$)", re.I)
_MANY = re.compile(rf"^(?:the\s+)?{_COUNT}\s+(?:\w+\s+)?(?:parts?|bits?|sections?|scenes?|pieces?|things?|sentences?|lines?|minutes?|seconds?)\b", re.I)  # fmt: skip
_DOES = re.compile(
    r"\b(?:should|must|can|could|would|will|does|did|do|is|are|was|were|has|have|had|be|being|half|and then)\b", re.I
)
_NO_PART = re.compile(r"\b(?:music|title|subtitles?|captions?|camera|order|length|zooms?|logo|transitions?|effects?)$|^(?:nothing|something|someone|anyone)\b", re.I)  # fmt: skip
# what a video has besides its parts, and words for all of it: no topic to look for
_OTHER = re.compile(
    r"^(?:the |my |its |their |a |an |any |all )?(?:\w+ )?(?:order|length|title|music|sound|sounds|noise|pace|style|tone|camera|pictures?|images?|captions?|subtitles?|"
    r"cards?|logo|colou?rs?|voice|zooms?|transitions?|effects?|video|film|storyboard|rest|others?|changes?|problems?|going|quiet|calm|short|simple)$|"
    # what somebody thinks of a part is not said in it
    r"^(?:the |my |all |any |some )*(?:(?:boring|dull|bad|worst|good|best|great|long|longest|short|slow|weak|weakest|strong|strongest|whole|entire|middle|main|important|unimportant|"
    r"unnecessary|first|last|next|previous|final|nice|funny|sad|same|wrong|right|less|more|few|old|new) )*(?:parts?|bits?|sections?|scenes?|story|stories|things?|stuff)$",
    re.I,
)
_ACTS = (
    "paint colour color speed slow zoom fade blur crop fix check explain mix lower raise soften brighten darken rename translate "
    "highlight stress focus shift combine merge split repeat reverse mute smooth tighten fill render export publish rewrite improve "
    "polish clean say show write play turn leave tell"
).replace(" ", "|")
NAMES_PART = _PART = re.compile(rf"\bparts?\s+(?:numbers?\s+)?#?-?(?:\d|(?:{_WORD})\b)", re.I)
_MASK = re.compile(r"\ue000(\d+)\ue001")


def _thing(what: str) -> bool:
    """Whether these words name something to look for in the recordings, and nothing else is said with them."""
    what = what.strip()
    if _MASK.fullmatch(what):
        return True
    if not what or part_numbers(what) or place(what) or _FROM_PART.fullmatch(what):
        return bool(what)
    head = _TELLS.split(what, maxsplit=1)[0].strip() if not re.match(r"(?:what|where|when)\b", what, re.I) else ""
    described = len(head) < len(what)
    return not (
        _ONLY.search(what)
        or _PART.search(what)
        or _SMALL.search(what)
        or _MANY.search(what)
        or _SHARE_OF.search(what)
        or _DOES.search(head)
        or _WHERE.search(what)
        or _MORE_SAID.search(
            _CLAUSE.split(
                re.sub(r"^(?:everything|anything|all)\s+(?=about|on|with|that|where)", "", what, flags=re.I), maxsplit=1
            )[0].strip()
        )
        or _NO_PART.search(head)
        or LENGTH.search(head)
        or re.fullmatch(r"[-\d\s.,:]+", what)
        or re.match(rf"(?:{_ACTS})\s", what, re.I)
        or (not described and _OTHER.match(what))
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
    if not choice and re.search(r"\b(?:or|nor)\b", _TELLS.split(what)[0] if "," not in what else what, re.I):
        return None
    what = re.sub(r"^both\s+(?=.+\sand\s)", "", what, flags=re.I)
    out: list[str] = []
    for piece in _LIST.split(what):
        piece = piece.strip()  # noqa: PLW2901
        if not piece:
            continue
        if out:
            piece = re.sub(r"^about\s+", "", piece, flags=re.I)  # noqa: PLW2901 - "about the models and about the city"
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
    head = re.split(r"\s*,?\s+(?:and\s+)?(?:not|instead of|rather than)\s+", what, maxsplit=1)[0]
    told = head if head != what and _thing(head) else what
    plain = _thing(told) and not re.search(r",|\s(?:and|&)\s|^(?:something|anything|someone)\b", told, re.I)
    named = _MASK.fullmatch(told) or re.match(r"(?:the|my|our|his|her|their|this|that|an?|parts?|what|where)\b", told, re.I)
    if ns := part_numbers(told):
        plain = len(ns) == 1
    if at and not _MASK.fullmatch(told):
        plain = False  # "start at part 4": first, or without what is before it?
    # "with the sea, not the land" can also be a line that was said: that is looked for first
    full = {"full": what} if told != what and not (part_numbers(told) or _MASK.fullmatch(told)) else {}
    return {"do": do, "what": told, **full, **({} if plain and (sure or named) else {"loose": True})}


_NEARLY = re.compile(r"\b(?:near(?:er|ly)?|towards?|close(?:r|st)?|almost|around|by|before|after)(?:\s+the)?$", re.I)


def _to_end(do: str) -> Callable[[re.Match], dict | None]:
    """ "Put the city at the end". "Near the end" is another place."""

    def make(m: re.Match) -> dict | None:
        if _NEARLY.search(m[1]):
            return {"do": None, "why": _WHICH_PLACE}
        return _end_of(do, m[1]) if _thing(m[1]) else None

    return make


def _move(m: re.Match) -> dict | None:
    if not (_thing(m[1]) and _thing(m[3])):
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
    """A title, unless the words only say what it should be like: "the title should be shorter"."""
    title = m[1].strip(" ,;:")
    if _MASK.fullmatch(title):
        return {"do": "title", "title": title}
    if not re.search(r"\w", title):
        return None
    says = re.search(r"\b(?:should be|must be|is)\s+$", m[0][: m.start(1) - m.start()], re.I)
    if (says and not title[:1].isupper()) or re.search(
        r"\bnot\b|\binstead of\b|\brather than\b|(?<!wondering )(?<!what )\bif\b|\bunless\b| or |\ue000", title, re.I
    ):
        return None
    if re.match(r"(?:something|anything|whatever|what(?= (?:you|we|they) (?:want|like|think))|be|a better|better|different|another|more|less|after|like|the same|upper ?case|lower ?case|capitals|bold|an? \w+er|part \w+|(?:in(?:to)? )?(?:english|german|french|spanish|italian|portuguese|dutch|polish|russian|turkish|arabic|hindi|chinese|japanese|korean|swedish|norwegian|danish|finnish|greek|czech|slovak|hungarian|romanian|bulgarian|croatian|serbian|ukrainian|hebrew|persian|urdu|bengali|thai|vietnamese|indonesian|malay|swahili|catalan|latin)$|to|by|say|match|an? (?:question|name|line|word|quote)|the (?:first|last|same|name|line|sentence|question))\b", title, re.I):  # fmt: skip
        return None
    return (
        None
        if re.fullmatch(r"(?:it )?(?:quits|none|nothing|done|off|good|out|(?:a |one )?(?:day|night)|\w+er)", title)
        else {"do": "title", "title": title}
    )


def _edge(side: str) -> Callable[[re.Match], dict]:
    return lambda m: {"do": "edge", "side": side, "what": f"part {m[1]}", "line": m[2]}


# ----------------------------------------------------------------------------------------------------------- the rules
_IDIOM = r"(?:a |any )?(?:doubt|problem|worries|rush|hurry|reason|need|point|way|sense|idea|offen[cs]e|question|matter|kidding|one|body|wonder|chance)\b"  # "no doubt" is not about a doubt
_GO = r"exclude|scrap|ditch|leave out|cut out|cut away|cut|remove|drop|skip|delete|omit|take out|get rid of|lose|throw out|kill"
_SAY = r"(?:on|with|by saying|at)"
_IT = r"(?:it|this|that|the (?:whole )?(?:video|film|storyboard|story))"
_NO = r"(?:do not|don['’]t|never|(?:must|should|can) not|(?:must|should|ca)n['’]t)"
_START = (
    rf"(?:{_GO}|leave|without|(?:end|finish|close|open|start|begin)\s+{_IT}\s+{_SAY}\s|no\s+(?!(?:more|less|longer|shorter)\b(?!\s+than))|not\s(?:over|under|more|less|longer|shorter)|do not|don['’]t|never(?!\s+(?:the|my|our|his|her|part)\b)|end\s+{_SAY}\s|end part|finish\s+(?:{_SAY}\s|part)|close\s+{_SAY}\s|"
    rf"open\s+{_SAY}\s|start\s+(?:{_SAY}\s|part)|begin\s+(?:{_SAY}\s|part)|make\s|move\s|put\s|place\s|bring\s|restore\s|add\s|"
    r"include\s|keep\s|call (?:it|this)|name (?:it|this)|change\s|use\s|swap\s|switch\s|shorten|lengthen|extend\s|trim\s|tell\s|let\s|"
    r"set\s|take\s|hold\s|give\s|have\s|replace\s|at (?:least|most)\s|the (?:title|ending|opening|last line|first line|music)\s|"
    rf"(?:{_ACTS})\s+(?:it|this|that|them|the|a|an|my|our|parts?|everything|more|some)\b|"
    r"(?:talk|speak|focus|concentrate|dwell|tell|say|show|hear)\s+(?:(?:more|less|only|mostly)\s+)?(?:about|on)\b)"
)
_STRESS = r"(?:please|definitely|absolutely|certainly|always|also|just|really|instead|then)"
# "I like the snow, but it has to go"
_IT_GOES = r"(?:it|they|he|she|that|this)\s+(?:(?:should|must|can|has to|have to|needs? to|ought to)\s+(?:go|stay|be (?:cut|removed|dropped|left out|kept))|goes|stays?)\s*(?:$|,)"
_JOIN = re.compile(rf"(\s*,\s*(?:(?:and|but|then|also|plus|just|so|{_STRESS})\s+)*(?={_START}|{_IT_GOES})|\s+(?:and then|and also|and|then|but|plus|so)\s+(?:{_STRESS}\s+)*(?={_START}|{_IT_GOES}))", re.I)  # fmt: skip
# "leave out the boats, the old ones stay", "keep the boats and the harbour goes"
_STAYS = re.compile(
    r"\s*(?:,(?:\s*(?:and|but))?|\s(?:and|but))\s+(?=(?:the|my|our|his|her|their|part)\s(?:(?!,|\band\b)[^,])+\s(?:stays?|goes|(?:should|must|can) (?:stay|go))\s*(?:,|$))",
    re.I,
)
_QUOTED = re.compile(r"[“”„\"«]([^“”„\"«»]+)[“”\"»]|(?<!\w)['‘](.+?)['’](?!\w)")
_POLITE = re.compile(
    r"^(?:please|if you ask me(?=\s*,)|(?:no|without(?: a| any)?) doubt(?=\s*,)|(?:just |only )(?=(?:leave out|cut|drop|remove|skip|delete|take out)\b)|(?:i think |i guess |maybe )?(?:it|that) (?:would|might) be (?:really |very |so )?(?:lovely|nice|great|good|better|best|perfect|wonderful|ideal|cool) (?:to|if (?:you|we) (?:could|can|would))|"
    r"(?:can|could|would|will) (?:you|we)(?: please)?|i want you to|i want to|i want|i need you to|i need|i would like you to|i would like to|i would like|"
    r"i['’]d like you to|i['’]d like to|i['’]d like|i think we should|i (?:think|guess)|we should|we need to|you should|let['’]?s|let us|make sure (?:to|that)|make sure(?= the| my| part)|go ahead and|try to|maybe|perhaps|kindly|otherwise|definitely|absolutely|certainly|really|"
    r"and|but|then|also|now|just|so|(?:first|finally|actually|ok(?:ay)?|hi|hello|well|yes|no)(?=,))\b[\s,]*",
    re.I,
)
_NOTHING = re.compile(
    r"^(?:thanks?(?: you)?(?: very much)?|thx|cheers|please|ok(?:ay)?|(?:hi|hello|hey)(?: there| again| all| everyone)?|good (?:morning|afternoon|evening|day)|yes|no|actually|well|oh|so|anyway)?$",
    re.I,
)
_IF_YOU_CAN = re.compile(
    r"\s*,?\s*\bif (?:you can|we can|you could|you would|you (?:do not|don['’]t) mind|you please|possible|at all possible|you like|that works|"
    r"(?:that|it)(?:['’]s| is) (?:ok(?:ay)?|possible|alright|all right|not too much (?:trouble|work)))\b\s*,?(?=\s*(?:$|[.!?;,]|\w))|,\s*please\s*,",
    re.I,
)
# a sentence that hangs on something, or that asks and does not tell
_DEPENDS = re.compile(
    r"^(?:if|when|whenever|unless|once|until|while|as long as|as soon as|in case|provided|assuming|either)\b", re.I
)
_ASKS = re.compile(
    r"^(?:why|what|how|where|who|which|does|did|is|are|was|were|has|shall|isn['’]t|should (?!be\b)|would (?:it|this|that)|could (?:it|this|that)|do (?:you|we|i|they|the)|may)\b",
    re.I,
)
_TAKEN_BACK = re.compile(
    r"^(?:(?:actually|no|oh|hm+|sorry),? (?:wait|no|keep|leave|do not|don['’]t)|(?:no|nope|not|stop|cancel|hold on|hang on)(?: that| it| this)?$|scratch (?:that|it)|cancel (?:that|it)|hang on|on reflection|not (?:that|this|the)\b|hm+,? (?:not|no|maybe)|(?:no,? )?wait|on second thoughts?|never ?mind|forget (?:it|that|this|what i said)|scrap that|undo (?:it|that|this)|or (?:maybe|rather|better)|"
    r"maybe not|better not|or not$|(?:that was |only |just )*(?:a joke|kidding|joking)|(?:sorry,? )?i mean[t]?|(?:but )?(?:only if|unless)|sorry|actually,? (?:keep|leave|no))\b|^no(?:,|\s+(?:the|my|our|his|her|their)\b)",
    re.I,
)

_MOODS = {"calm": "calm", "quiet": "calm", "soft": "calm", "warm": "warm", "friendly": "warm", "upbeat": "upbeat",
          "lively": "upbeat", "happy": "upbeat", "fast": "upbeat", "focus": "focus"}  # fmt: skip
_ANY = r"(?:the |any |all |some )?(?:background )?music"
_MODAL = r"(?:should|must|can|could|has to|have to|needs? to|ought to)"
_PUT = r"(?:move|put|place|play|show|bring|have|tell)"

_TITLE = (
    rf"(?:(?:(?:change|set|make)\s+(?:the\s+)?title\s+to|(?:the\s+)?(?:new\s+)?title\s*(?:should be|must be|is|:))\s*|"
    rf"(?:call|name|title)\s+{_IT}\s*:?\s+)"
)
_TITLE_TEXT = re.compile(rf"\b{_TITLE}(.+?)(?=[.!?;]+(?:\s|$)|{_JOIN.pattern}|$)", re.I | re.M)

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
        (rf"(?:{_PUT}|make|want)\s+(.+?)\s+(?:(?:to|at|as|in)\s+(?:the\s+)?)?(?:very\s+)?(?:first|start|beginning|front|opening)", _to_end("open")),
        (rf"(?:{_PUT}|make|want)\s+(.+?)\s+(?:(?:to|at|as)\s+(?:the\s+)?)?(?:very\s+)?(?:last|end|ending)", _to_end("end")),
        (rf"(.+?)\s+{_MODAL}\s+(?:come|go|be|play)\s+(?:right |just |directly )?(before|after)\s+(.+)", _move),
        (r"(?:move|put|bring)\s+(.+?)\s+(earlier|later|up|down|forward|back)", _step),
        # the ends
        (rf"(?:(?:let|have|make)\s+)?(?:{_IT}\s+)?(?:should |must |to )?(?:(?:end|ends|finish|close|conclude)(?:\s+{_IT})?\s+(?=on|with|by|at)|stop\s+(?=on|at))(on|with|by saying|at)\s+(.+)", lambda m: _end_of("end", m[2], at=m[1].lower() == "at")),
        (r"(?:the )?(?:very )?(?:ending|end|last (?:line|sentence|part|words?|thing))\s*(?:should be|must be|shall be|is|:)\s*(.+)", lambda m: _end_of("end", m[1], sure=False)),
        (rf"(?:(?:let|have|make)\s+)?(?:{_IT}\s+)?(?:should |must |to )?(?:open|opens|start|starts|begin|begins|lead)(?:\s+{_IT})?\s+(on|with|by saying|at)\s+(.+)", lambda m: _end_of("open", m[2], at=m[1].lower() == "at")),
        (r"(?:the )?(?:very )?(?:opening|start|beginning|first (?:line|sentence|part|words?|thing))\s*(?:should be|must be|shall be|is|:)\s*(.+)", lambda m: _end_of("open", m[1], sure=False)),
        (r"(.+?)\s+(?:can|could)\s+go\s+first", lambda m: _about("leave_out", m[1])),
        (rf"(.+?)\s+(?:{_MODAL} )?(?:comes?|go(?:es)?|be)\s+(?:first|the (?:opening|start|beginning))", lambda m: _end_of("open", m[1]) if _thing(m[1]) else None),
        (rf"(.+?)\s+(?:{_MODAL} )?(?:comes?|go(?:es)?|be)\s+(?:last|the (?:ending|end))", lambda m: _end_of("end", m[1]) if _thing(m[1]) else None),
        # what it is called
        (_TITLE + r"(.+)", _title),
        # what it is about: it opens where that is said
        (r"(?:the |a )?(?:one|main|only|single|key|central|big)?\s*(?:question|thing|idea|point|message|sentence|line)\s+(?:that\s+)?(?:carries|holds|leads|drives)\s+(?:it|this|everything|the (?:video|film|story))(?:\s+is)?\s*[:,]?\s*(.+)",
         lambda m: {"do": "open", "what": m[1], "point": True}),
        (r"(?:the |one )?(?:one |main |only )?(?:thing|point|message)\s+(?:people|somebody|they|viewers|everybody|to)\s*(?:should |must |have to )?remember(?:\s+is)?\s*[:,]?\s*(.+)",
         lambda m: {"do": "open", "what": m[1], "point": True}),
        # what goes, what comes back, what stays; the turned-round ones first
        (rf"{_NO}\s+(?:leave|keep)\s+(.+?)\s+in", lambda m: _about("leave_out", m[1], choice=True)),
        (rf"{_NO}\s+(?:leave|take|cut|throw)\s+(.+?)\s+(?:out|away)", lambda m: _about("keep", m[1], choice=True)),
        (rf"{_NO}\s+(?:{_GO})\s+(.+)", lambda m: _about("keep", m[1], choice=True)),
        (rf"(?:i\s+|we\s+)?{_NO}\s+(?:want|need|include|show|mention|talk about|use|keep)\s+(.+)", lambda m: _about("leave_out", m[1], choice=True)),
        (rf"(.+?)\s+{_NO}\s+(?:go|(?:be )?(?:cut|removed|dropped|left out|taken out))|(.+?)\s+(?:{_MODAL}\s+)?(?:stays?|be kept)(?: in)?", lambda m: _about("keep", m[1] or m[2])),
        (r"(.+?)\s+goes(?:\s+(?:out|away))?", lambda m: _about("leave_out", m[1])),
        (rf"(.+?)\s+{_MODAL}\s+(?:go|be (?:cut|removed|dropped|left out|taken out))|(?!{_PUT}|take|keep|leave)(.+?)\s+(?:gone|removed)", lambda m: _about("leave_out", m[1] or m[2])),
        (rf"(?:bring|put|add)\s+(.+?)\s+back(?:\s+in(?:to (?:it|the video))?)?|(?!{_PUT}|take|go|do)(.+?)\s+(?:{_MODAL}\s+come\s+)?back(?: in)?", lambda m: _about("bring_back", m[1] or m[2])),
        (r"(?:bring back|put back|add back|restore|include|add|put in)\s+(.+?)(?:\s+again)?", lambda m: _about("bring_back", m[1])),
        (r"(?:leave|take|cut|throw)\s+(?!out\b|away\b)(.+?)\s+(?:out|away)(?:\s+(?:of|from)\s+(?:it|the (?:video|film|story)))?", lambda m: _about("leave_out", m[1])),
        (rf"(?:{_GO})\s+(.+)", lambda m: _about("leave_out", m[1])),
        (r"(?:(?:i|we) (?:can|could) )?do without\s+(.+)", lambda m: _about("leave_out", m[1])),
        (rf"(?:without|no|nothing (?:about|on))\s+(?!\w+ing\b|{_IDIOM})(.+)", lambda m: _about("leave_out", m[1], choice=True)),
        (r"keep\s+(?!out\b)(.+?)\s+out(?:\s+of\s+(?:it|this|the (?:video|film|story)))?", lambda m: _about("leave_out", m[1])),
        (rf"{_NO}\s+(?:touch|change)\s+(.+)", lambda m: _about("keep", m[1], choice=True)),
        (r"leave\s+(.+?)\s+(?:alone|as (?:it is|they are))", lambda m: _about("keep", m[1])),
        (r"leave\s+(.+?)\s+in(?:\s+(?:it|the video))?", lambda m: _about("keep", m[1])),
        (r"keep\s+(.+?)(?:\s+in(?:\s+(?:it|the video))?)?", lambda m: _about("keep", m[1])),
    ]
]  # fmt: skip
LIMITS = re.compile(r"^(?:keep|do not|don['’]t|never|without|nothing|leave\b(?!.*\bout\b))\b", re.I)  # says what must not happen
A_PART = "I can only set the length of the whole video. For one part, say at which words it should start or end"
_HANGS = "I cannot tell whether this holds. Say it without the condition"
_TWO_WAYS = "“don't” can count for one of these or for both. Say them as two sentences"
_CHANGED_MIND = "you took something back and I am not sure what still counts"
UNCLEAR = "I am not sure what you want me to change"
_WHO_STAYS = "I am not sure which of these should stay. Say in one sentence what goes and in another what stays"
_WHICH_PLACE = "I can put a part first or last, or before or after another part. Say which"
_LESS_OR_TO = (
    "I do not know whether this is how much shorter it should be, or how long. Say “30 seconds shorter” or “make it 30 seconds”"
)
_A_QUESTION = "you ask this as a question, so I changed nothing. Say it without the question mark if you want it"
_ONLY_THIS = "I take out only what you name. Say which parts to leave out"
_TITLE_LIKE = "you did not say what the title should be. Put it in quotation marks"


def _one(c: str) -> dict | None:
    if got := _length(c):
        return got
    if KEPT_ELSEWHERE.match(c):
        return None  # "I need to keep my job"
    for pattern, make in _RULES:
        if (m := pattern.fullmatch(c)) and (got := make(m)):
            return got
        if m and make is _title:
            return {"do": None, "why": _TITLE_LIKE}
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


def _names(c: str) -> bool:
    """Whether these words only name something, "the city", and ask nothing yet."""
    c = _bare_start(c)
    return not re.match(rf"{_START}|(?:i|we|you|he|she|it|they|this|that)\b", c, re.I) and bool(_items(c, choice=False)) and not _one(c)  # fmt: skip


def one_more(text: str) -> str:
    """What "and the city, please" or "my father too" adds to the wish before it; "" for any other sentence."""
    c = _bare_start(text)
    m = re.fullmatch(r"(.+?)\s+(?:too|as well|also)", c, re.I)
    if not (m or re.match(r"\W*(?:(?:oh|please),?\s+)?(?:and|also|plus)\b", text, re.I)):
        return ""
    return what if (what := m[1] if m else c) and "“" not in what and _names(what) and not _DOES.search(what) else ""


def _whole_wish(c: str) -> tuple[int, int] | None:
    """Where a wish for the whole video ends, and where what is only named after it begins."""
    for m in re.finditer(r"\s*,\s*(?:(?:and|but)\s+)?|\s+(?:and|but)\s+", c):
        if (_one(_bare_start(c[: m.start()])) or {}).get("do") in ("length", "order", "music", "camera"):
            return m.span() if _names(c[m.end() :]) else None
    return None


def _pieces(sentence: str) -> list[tuple[str, str]]:
    """The wishes of a sentence, each with why it cannot be read as it stands ("" when it may be)."""
    out, start = [], 0
    for m in _STAYS.finditer(sentence):  # "leave out the boats, the old ones stay"
        left, also = sentence[start : m.start()], re.search(r"\band\b", m[0], re.I)
        if _names(left) and (also or re.match(r"\s*(?:the|my|our|his|her|their|parts?)\b", left, re.I)):
            continue  # "the city and my father should stay" is said of both
        if ends := _whole_wish(left):  # "make it 2 minutes, the city and my father stay"
            out += _joined(left[: ends[0]])
            start += ends[1]
            continue
        if also and re.search(r",|\s(?:and|&)\s", _JOIN.split(left)[-1]) and re.match(_START, _bare_start(_JOIN.split(left)[-1]), re.I):  # fmt: skip
            return [(sentence, _WHO_STAYS)]  # "leave out the boats, the harbour and the city should stay"
        out += _joined(left)
        start = m.end()
    return out + _joined(sentence[start:])


def _joined(sentence: str) -> list[tuple[str, str]]:
    parts = _JOIN.split(sentence)
    out = [(parts[0], "")]
    for joint, piece in zip(parts[1::2], parts[2::2]):
        before = _bare_start(out[-1][0])
        if re.fullmatch(r"\s+and(?: also)?\s+", joint, re.I) and re.match(rf"{_NO}\b", before, re.I) and not re.match(rf"{_NO}\b", piece, re.I):  # fmt: skip
            out[-1] = (f"{out[-1][0]}{joint}{piece}", _TWO_WAYS)
        elif (
            piece[:4].lower() == "the "
            and _names(before)
            and (_one(piece) or {}).get("do") in ("keep", "leave_out", "bring_back")
        ):
            out[-1] = (f"{out[-1][0]}{joint}{piece}", "")  # "the city and the opening should stay"
        else:
            out.append((piece, ""))
    return out


_ING = {"cutt": "cut", "remov": "remove", "leav": "leave", "tak": "take", "dropp": "drop", "skipp": "skip", "delet": "delete", "mak": "make",
        "putt": "put", "los": "lose", "mov": "move", "clos": "close", "beginn": "begin", "trimm": "trim", "swapp": "swap", "us": "use"}  # fmt: skip
_TURNED: list[tuple[re.Pattern[str], Any]] = [  # the same said the other way round
    (re.compile(r"^(?:let['’]?s|can (?:you|we)|could (?:you|we)|would you|please) not\s+", re.I), "don't "),
    (
        re.compile(
            r"^(?:i['’]d|i would|we (?:can|could)|you (?:can|could)) (?=(?:cut|remove|drop|leave|take|keep|open|start|begin|end|finish|close|make|put|move|bring|lose|skip|go for|do without)\s)(?!leave it to)",
            re.I,
        ),
        "",
    ),
    (re.compile(r"^dont\b", re.I), "don't"),
    (re.compile(r"^(?:can|could|may) (?:we|i) (?:please )?have (.+) back$", re.I), r"bring back \1"),
    (re.compile(r"\bthem (?:both|all)\b(?=.)", re.I), "them"),
    (re.compile(r"^(?:would|do) you mind (?:please )?(\w+)ing\b", re.I), lambda m: _ING.get(m[1].lower(), m[1])),
    (
        re.compile(r"^i(?: want| need| would like|['’]d like) (.+) (first|last|at the (?:very )?(?:start|beginning|end))$", re.I),
        r"put \1 \2",
    ),
    (re.compile(r"^i(?: want| need| would like|['’]d like) (.+) (?:out|gone)$", re.I), r"leave out \1"),
    (re.compile(r"^(?:i|we) (?:do not|don['’]t) want (?:you )?to\s+", re.I), "don't "),
    (re.compile(rf"^(?:i|we) (?:do not|don['’]t) want ({_IT}) to\s+", re.I), r"\1 should not "),
    (re.compile(rf"^(?:can|could) ({_IT}) (?=(?:be|end|open|start|begin|last|run)\b)", re.I), r"\1 should "),
]


REASONS_MOST = 12  # places in a sentence where a reason could begin
_PERSON = r"(?:wife|husband|partner|boss|client|customer|mother|mom|mum|dad|father|sister|brother|son|daughter|kids?|children|family|teacher|friends?|team|editor|producer|colleagues?|sponsor|neighbou?r|aunt|uncle|grand\w+)"
# a reason that is said after a wish: "..., because they are boring", "..., it is dull", "... (nobody needs them)"
_WHO = r"(?:it|they|he|she|that|this|these|those|we|i|you|nobody|no one|everybody|everyone|people)"
_REASON = re.compile(
    rf"\s*,?\s+(?:because|cause|given that|so that|despite|(?:even )?though|although|even if)\s+(?=\w)|\s*,?\s+since\s+(?={_WHO}\b|(?:the|my|our)\s+\w+\s+(?:is|are|was|were|has|does)\b)|"
    r"\s*,?\s+as\s+(?=(?:it|they|he|she|that|we|nobody)\s+(?:(?:is|are|was|were)(?:\s+(?!filmed|recorded|shot|said|told|now\b)\w+)|(?!is\b|are\b|was\b|were\b)\w+)|(?:the|my|our)\s+\w+\s+(?:is|are|was|were|gets?|has|have|needs?|wants?|\w+ed)\b)|"
    r"\s+(?=to\s+(?:save|win|gain)\s+(?:(?:some\s+)?time\b|\w+\s+(?:minutes?|seconds?)\b))|\s+so\s+(?=(?:it|we|the video)\s+\w+)|"
    rf"\s*(?:,|\s[-–—]+|\()\s*(?=(?:{_WHO}|which|who)(?:['’]\w+)?\s+\w)|"
    r"\s*(?:,|\s[-–—]+)\s*(?=(?:my|our|his|her|the)\s+\w+\s+(?:is|are|was|were|has|have|had|(?:really |also |just )?(?:\w+ed|adores?|insist|loves?|likes?|wants?|hates?|says?|said|built|made|wrote|thinks?|needs?|finds?|gets?))\b)|"
    rf"\s*(?:,|\s[-–—]+)\s*(?=(?:my|our|his|her|the)\s+{_PERSON}\s+(?:\w+ly\s+)?(?:\w+s|\w+ed|\w+t)\b)|"
    rf"\s*(?:,|\s[-–—]+)\s*(?=(?:too|so|very|really)\s+\w+$)",
    re.I,
)


def _reason(sentence: str) -> tuple[str, str]:
    """A sentence without the reason at its end, and that reason; "" when there is none after a wish that can be read, or
    after something that has to stay ("my father must be in it, because the family is coming")."""

    def asks(x: str) -> bool:
        c = _bare_start(x)
        return bool((_wants(c) or {}).get("do") or {"stay", "need"} & {k for k, _ in senses(x)})

    for m in islice(_REASON.finditer(sentence), REASONS_MOST):
        head, tail = sentence[: m.start()], sentence[m.end() :].rstrip(") ")
        if not head.strip() or not any(asks(x) for x, why in _pieces(head) if not why):
            continue
        if re.match(r"(?:my|our|his|her|the)\s", tail, re.I) and any(asks(x) for x, _ in _pieces(tail)):
            continue  # "leave out the city, my father stays"
        return head, tail
    if _wants(_bare_start(sentence)):
        return sentence, ""
    for m in islice(
        _LOOSELY.finditer(sentence), REASONS_MOST
    ):  # "make it 2 minutes, the slot grew", "drop the snow it is boring"
        head, tail = sentence[: m.start()], sentence[m.end() :]
        got = _wants(_bare_start(head)) or {}
        if re.match(r"\W*(?:without|no)\b", head, re.I):
            break  # "without my father it is nothing"
        if (got.get("do") == "length" or m[0][:1] != "," and got.get("do")) and not any(asks(x) for x, _ in _pieces(tail)):
            return head, tail
    return sentence, ""


_LOOSELY = re.compile(
    r",\s+(?!(?:or|but|and|not|no|never|then|at|max|maximum|minimum|with|without|except|only|if|unless)\b)|"
    r"(?<!\bwhere)(?<!\bwhen)(?<!\bthat)(?<!\bas)(?<!\bif)(?<!\border)(?<!\bhow)(?<!\bwhy)(?<!\bwhat)\s+(?=(?:it|they|he|she)(?:\s+(?:is|are|was|were)|['’](?:s|re))\s+\w)",
    re.I,
)


_SOMEBODY = re.compile(r"^(?:he|she|they|everybody|everyone|(?:my|our|the) \w+) (?:want|need|would like)s?\s+(?:to\s+)?", re.I)


def _wants(c: str) -> dict | None:
    """A wish, also one that somebody else has: "he wants the city gone"."""
    theirs = _one(c[m.end() :]) if (m := _SOMEBODY.match(c)) else None
    return theirs if theirs and theirs["do"] else _one(c)


def _bare_start(c: str) -> str:
    sign = re.match(r"[\s,;:.]*([-–−—]\s?)\s*", c)  # "-30 seconds" is less, and no 30 seconds
    less = sign[1] if sign and LENGTH.match(c, sign.end()) else ""
    c = less + c.strip(" ,;:-–−—.!?•*")
    for shape, plain in _TURNED:
        c = shape.sub(plain, c)
    while (short := _POLITE.sub("", c)) != c:
        c = short
    if not re.match(r"(?:call|name|title|(?:the |change the |set the )?title)\b", c, re.I):
        c = re.sub(
            r"(?:[\s,]+(?:instead|though|then|after all|anyway|(?:and )?nothing else|(?:all|both) of (?:them|it)))+$",
            "",
            c,
            flags=re.I,
        )
        c = re.sub(rf"\s*\((?:{LENGTH.pattern})\)$", "", c, flags=re.I)  # "part 5 (18 seconds)"
    polite = (
        r"(?:[\s,]+(?:please|thanks?|thank you|pls)|(?:,\s*|(?<=minutes|seconds)\s+)ok(?:ay)?)+$"  # "Everything is ok" is a title
    )
    return re.sub(polite, "", c, flags=re.I).strip(" ,;:")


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
    r"(?:\w+ )?(?:parts?|chapters?|bits?|sections?|scenes?|lines?|sentences?),? (?:called |named |titled |that says |where it says )?(?=\ue000)",
    re.I,
)


def _line(x: str) -> str:
    """A line of a list without what counts it. "-2 minutes" and "- 30 seconds" may still mean less there."""
    rest = re.sub(r"^\s*(?:[-–−—•*]\s*(?=\d)|[-–−—•*]\s+|(?:\d{1,2}[.)-]|\(?\w{1,2}\))\s+)", "", x)
    m = LENGTH.fullmatch(rest.strip(" .!,;")) if re.match(r"\s*[-–−—]", x) else None
    return f"- {rest}" if m and (_seconds(m) < 60 or re.match(r"\s*\S\S", x)) else rest


def read(text: str) -> list[dict]:
    """The wishes of a request: ``{"text": its words, "do": what is asked or None, ...}``. A named line or topic that stood in
    quotation marks has ``quoted``. One that is not read has ``why`` or ``sense``."""
    held: list[str] = []
    titles: dict[int, bool] = {}

    def mask(m: re.Match) -> str:
        held.append(m[1] or m[2])
        ends = re.search(r"[.!?]$", held[-1]) and re.match(r"\s+[A-Z]", m.string[m.end() :])
        return f"\ue000{len(held) - 1}\ue001{'.' if ends else ''}"

    def title_text(m: re.Match) -> str:
        if _MASK.search(m[1]):
            return m[0]
        titles[len(held)] = bool(_title(m))
        end = re.match(r"[!?]+", m.string[m.end() :])
        held.append(m[1].strip() + (end[0] if end else ""))
        return m[0][: -len(m[1])] + f"\ue000{len(held) - 1}\ue001"

    def plain(s: str) -> str:
        return _MASK.sub(lambda m: held[int(m[1])] if int(m[1]) in titles else f"“{held[int(m[1])]}”", s)

    def bare(s: str) -> str:
        return _MASK.sub(lambda m: held[int(m[1])], s).strip(" ,;:")

    def named(x: str) -> dict:
        return {"what": bare(x), "quoted": bool(_MASK.fullmatch(x.strip()))}

    def unread(piece: str) -> dict:
        said = plain(piece).strip(" ,;:.!")
        return {"text": said, "do": None, "sense": senses(said)}

    def row(piece: str, why: str) -> list[dict]:
        c = _bare_start(piece)
        said = plain(c)
        got = {"do": None, "why": why} if why else _wants(c)
        if got is None:
            return [unread(piece)]
        if got["do"] is None:
            return [{"text": said, "do": None, "why": got["why"]}]
        out: list[dict] = []
        if got["do"] in ("leave_out", "keep", "bring_back"):
            each = [x for x in got.get("each", []) if not re.fullmatch(_ANY, x, re.I)]
            if len(each) < len(got.get("each", [])):  # "leave out the music and the boat"
                if got["do"] != "leave_out":
                    return [unread(piece)]
                out.append({"text": "no music", "do": "music", "to": "none"})
                got = {**{k: v for k, v in got.items() if k != "each"}, "what": each[0] if len(each) == 1 else got["what"],
                       **({"each": each} if len(each) > 1 else {})}  # fmt: skip
        w: dict[str, Any] = {"text": said, **got}
        if got["do"] == "keep" and re.match(r"\W*(?:please |so |and )*(?:just|only) keep\b", piece, re.I):
            w["only"] = True  # and the rest?
        if any(k in got and _MASK.fullmatch(got[k].strip(" ,;:.")) for k in ("what", "line")):
            w["quoted"] = True
        if "title" in w and (m := _MASK.fullmatch(w["title"])):
            if not titles.get(int(m[1]), True):
                return [{"text": said, "do": None, "why": _TITLE_LIKE}]
            w["title"] = held[int(m[1])]
        for k in ("what", "near", "line", "full"):
            if k in w:
                w[k] = bare(w[k])
        for k in ("each", "but"):
            if k in w:
                w[k] = [named(x) for x in w[k]]
        return [*out, w]

    def because(reason: str, sentence: str) -> list[dict]:
        """What stands after a wish and gives its reason: a remark, unless it asks for something itself. After "because" and
        "even though" nothing that is said of "it" takes the wish back."""
        rows = [w for piece, unsure in _pieces(reason) for w in row(piece, unsure)] if reason else []
        told = re.search(r"\b(?:because|since|as|though|although|if|that)\s+$", sentence[: len(sentence.rstrip(") ")) - len(reason)], re.I)  # fmt: skip
        kind = lambda k, x: "remark" if not k or told and points(x)[0] else k  # noqa: E731
        return [w | {"sense": [(kind(k, x), x) for k, x in w["sense"]]} if "sense" in w else w for w in rows]

    def sentence_of(sentence: str, stop: str) -> list[dict]:
        """The wishes of one sentence, read by itself."""
        start = sentence.strip(" ,;:-–.!?•*")
        first = _bare_start(sentence)
        why = _HANGS if _DEPENDS.match(first) else ""
        if _TURNS.search(sentence):
            why = _CHANGED_MIND
        asks = bool(_ASKS.match(first)) and not _LEADS.match(start)
        if why or asks:
            return [] if _NOTHING.match(first) else [{"text": plain(first), "do": None, **({"why": why} if why else {})}]
        rows: list[dict] = []
        if _ALL_BUT.match(first):  # "anything but the snow can go" is one thing, not two
            return [unread(first)]
        head, reason = _reason(sentence)
        whole = _one(first) if reason else None
        if whole and whole["do"] in ("open", "end"):  # it may be one line that was said, or be a reason
            rows = row(sentence, "")
            rows[-1]["short"] = [*(w for piece, unsure in _pieces(head) for w in row(piece, unsure)), *because(reason, sentence)]
        else:
            for piece, unsure in _pieces(head):
                if not _NOTHING.match(_bare_start(piece)):
                    rows += row(piece, unsure)
            rows += because(reason, sentence)
        if "?" in stop and not _FOR_SURE.search(start):  # a line or a title may be a question itself
            rows = [w if w["do"] in ("open", "end", "edge", "title") or "why" in w else {"text": w["text"], "do": None, **({"why": _A_QUESTION} if w["do"] else {})} for w in rows]  # fmt: skip
        if NEGATION.search(sentence):
            actions = {w["do"] for w in rows if w["do"]}
            for w in rows:
                if w["do"] or w.get("why") or not NEGATION.search(w["text"]) or all(k for k, _ in w.get("sense", [("", "")])):
                    continue
                c = _bare_start(w["text"])
                leave = re.fullmatch(rf"{_NO} (?:touch|change) (?:the )?(music|title|camera|order|length)", c, re.I)
                if leave and leave[1].lower() not in actions:
                    continue
                if actions == {"length"} and (unit := re.search(r"\b(minutes?|seconds?)\b", sentence, re.I)):
                    limit = _length(f"{c} {unit[1]}")
                    if limit and limit.get("side"):
                        w.update(limit)
                        continue
                if actions:
                    return [{"text": plain(start), "do": None, "why": UNCLEAR}]
                refers = _REFERS.search(c) or re.search(rf"\b{_POINTS.pattern}\b", c, re.I) or _refused_restore(c)
                w["why"] = UNCLEAR if refers else "say what you want instead"
        return rows

    lines = text.split("\n")
    if (
        sum(bool(re.match(r"\s*(?:[-–−—•*]|(?:\d{1,2}[.)-]|\(?\w{1,2}\))\s)", x)) for x in lines) > 1
    ):  # a list: its dashes are no minus, or nobody can tell
        text = "\n".join(_line(x) for x in lines)
    text = re.sub("[\ue000-\uf8ff]", "", text)  # private letters: ours stand for what was in quotation marks
    text = _TITLE_TEXT.sub(title_text, _QUOTED.sub(mask, text))
    text = re.sub(r"\bi(?: was|['’]m| am) (?:just )?wondering if (?:you|we) (?:could|can|would)\b", "please", text, flags=re.I)
    masked = _IF_YOU_CAN.sub(
        lambda m: ", " if len(m[0]) > 2 and m[0].strip()[0] == m[0].strip()[-1] == "," else " ",
        " ".join(re.sub(r"\n+", ". ", text.strip()).split()),
    )
    masked = _CALLED.sub("", masked)  # "the part “The city”" is "“The city”"
    rows: list[dict] = []
    told = re.split(r"((?<=\S)\s*[.!?;]+(?=\s|$))", masked)
    for no, (sentence, stop) in enumerate(zip(told[::2], [*told[1::2], ""])):
        original = sentence.strip()
        if not rows and re.match(r"\W*(?:(?:hm+|oh|no|actually|well|sorry|wait)\b[\s,.]*)+", sentence, re.I) and (m := _BACK_LEAD.match(_WELL.sub("", sentence.lstrip()))):  # fmt: skip
            sentence = _WELL.sub("", sentence.lstrip())[m.end() :] or sentence  # noqa: PLW2901 - "hmm, no, drop the snow"
        start = sentence.strip(" ,;:-–.!?•*")
        if not rows and re.fullmatch(r"(?:never ?mind|(?:scratch|scrap|ignore|forget|cancel|undo) (?:it|that|this)|undo)", _WELL.sub("", start), re.I):  # fmt: skip
            rows.append({"text": plain(start), "do": None, "why": _PRESS_UNDO, "sentence": no})
        elif rows and _takes_back(start):
            start = _WELL.sub("", start)
            rest = _BACK_LEAD.sub("", start)
            named_ = re.match(r"not\s+(?:the|my|our|his|her|their|parts?|\ue000)\b", start, re.I)  # "not the city": what stays
            rows = _corrected(rows, plain(start), sentence_of(rest, stop) if named_ or rest and rest != start else [], no)
        else:
            got = sentence_of(sentence, stop)
            if any(w.get("why") == UNCLEAR for w in got):
                last = next((w for w in reversed(rows) if w["do"]), {})
                refused = _refused_restore(_bare_start(start))
                same = last.get("do") == "bring_back" and (
                    _POINTS.fullmatch(refused) or refused.casefold() == last["what"].casefold()
                )
                if rows and (_REFERS.search(start) or same):
                    rows = _corrected(rows, plain(original), [], no)
                    continue
                if original != sentence.strip():
                    got = [{"text": plain(original), "do": None, "why": UNCLEAR}]
            rows += [w | {"sentence": no} for w in got]
    vague = [w for w in rows if "share" in w and re.search(r"\btoo (?:long|short)$", w["text"], re.I)]
    if len([w for w in rows if w["do"] == "length" and w not in vague]) == 1:  # "it is too long, make it 2 minutes"
        rows = [w for w in rows if w not in vague]
    return _limits(rows)


_ALL_BUT = re.compile(r"(?:anything|everything|all|whatever)\b[^,]*?\b(?:but|except|other than|apart from|besides)\b", re.I)


# ---------------------------------------------------------------------------------------------- taking something back
_PRESS_UNDO = "“Undo” below the last answer takes that request back"
_CORRECTED = "you corrected it yourself"
_ONCE = {"length", "open", "end", "title", "music", "camera", "order"}  # of these a video has one: the later one counts
# a word that takes back stands alone, or before what counts instead: "never mind the gap" and "sorry for the noise" take nothing back
_ALONE = r"(?=\s*(?:[,.:;–—-]|$)|\s+(?:no|wait|keep|leave|put|bring|make|do|don['’]t|i|actually|better|rather|the|my|our|his|her|their|not|part)\b)"
_NOT_ALONE = r"(?=\s*(?:[,.:;–—-]|$)|\s+(?:no|wait|keep|leave|do not|don['’]t|i mean|actually)\b)"
_BACK_LEAD = re.compile(
    rf"^(?:(?:oh\b|hm+\b|nope\b|actually\b|on reflection\b|on second thoughts?\b|better\b|(?:sorry|wait|hang on|hold on|never ?mind){_NOT_ALONE}|(?:scratch|scrap|ignore|forget|cancel|undo) (?:it|that|this)\b|"
    rf"i meant?\b|(?:or|even) (?:maybe|rather|better)\b|no{_ALONE})[\s,.:]*)+",
    re.I,
)
_SOFTLY = re.compile(
    r"^(?:actually|on reflection|on second thoughts?|hm+|better)\b(?![\s,]+(?:no|wait)\b)", re.I
)  # it may bring one thing more
_ALL_OF_IT = re.compile(r"^(?:stop|cancel|never ?mind|forget (?:it|what i said)|hold on|hang on|(?:oh |actually |so )*(?:no|nope|wait)|.*\b(?:joke|kidding|joking))$", re.I)  # fmt: skip
_POINTS = re.compile(r"(?:it|that|this|them|they|those|these|both|him|her|he|she)(?: one)?", re.I)


_WELL = re.compile(
    r"^(?:(?:oh|ah|um+|uh|oops|whoops|hm+|ok(?:ay)?|well|but|and|so)\b[\s,.…]+)+(?=(?:actually|no|never|wait|sorry|better|ignore|i mean|on|scratch|forget|stop|cancel|hang|hold)\b)",
    re.I,
)


_DOUBT = re.compile(
    r"(?:(?:i|we)(?:['’]m|['’]re| am| are) )?not sure(?: about (?:it|that|this))?|i (?:do not|don['’]t) think so", re.I
)
_REFERS = re.compile(
    rf"\b(?:do|doing) (?:it|that|this)\b|^(?:wait|sorry|actually)\b|\b(?:{_GO}|keep|touch) (?:it|that|this|them)\b", re.I
)


def _refused_restore(c: str) -> str:
    if m := re.match(rf"(?:{_NO}|no need to) (.+)", c, re.I):
        wish = _one(m[1])
        if wish and wish["do"] == "bring_back":
            return wish["what"]
    return ""


def _takes_back(start: str) -> bool:
    start = _WELL.sub("", start)
    little = set(re.findall(r"[\w']+", _bare_start(start).lower().replace("’", "'")))
    if little & _DENIED and little <= _BARE or _DOUBT.fullmatch(start):
        return True
    return bool(_TAKEN_BACK.match(start) and (_BACK_LEAD.match(start) or not re.match(r"(?:sorry|wait|hang on|hold on|never ?mind|no)\b", start, re.I)) or re.match(r"(?:actually|on second thoughts?|ignore (?:it|that|this)$|better\b)", start, re.I))  # fmt: skip


def _corrected(rows: list[dict], said: str, got: list[dict], no: int) -> list[dict]:
    """The wishes before a sentence that takes something back, and what it brings (``got``) in their place. Without a word
    of its own it takes back the sentence before it; "stop" and "never mind" all of the request so far."""
    new = [w | {"sentence": no} for w in got]
    some = got
    kinds_of = lambda w: {k for k, _ in w.get("sense", [("", "")])}  # noqa: E731 - a question has none
    got = [w for w in got if w["do"] or "why" in w or kinds_of(w) != {"remark"}]  # without its reason
    if some and not got and not NEGATION.search(said) and not _ALL_OF_IT.match(re.split(r"[,.]", said)[0]):
        return [*rows, *new]  # "sorry, they are boring" takes nothing back
    wished = [w["sentence"] for w in rows if w["do"] or {"stay", "need", "praise"} & {k for k, _ in w.get("sense", [])}]
    last = {wished[-1]} if wished else set()

    def without(gone: Callable[[dict], bool], why: str) -> list[dict]:
        return [{"text": w["text"], "do": None, "why": why, "sentence": w["sentence"], "back": True} if gone(w) else w for w in rows]  # fmt: skip

    more = re.search(r"\b(?:too|also|as well)\b", said, re.I)
    if got and all(w["do"] and not _POINTS.fullmatch(w.get("what", "")) for w in got):
        kinds = {w["do"] for w in got}
        if kinds <= {"keep", "bring_back"}:  # "no, keep the city": that one stays, the rest counts
            return [*rows, *(w | {"back": True} for w in new)]
        if kinds <= _ONCE and any(w["do"] in kinds for w in rows):
            return [*without(lambda w: w["do"] in kinds, _CORRECTED), *new]
        if _SOFTLY.match(said) and (more or not any(w["do"] in kinds for w in rows)):
            return [*rows, *new]
        if not _SOFTLY.match(said):
            return [*without(lambda w: w["sentence"] in last, _CORRECTED), *new]
    if {k for w in got for k in kinds_of(w)} in ({"stay"}, {"need"}) and not any(re.search(rf"\b{_POINTS.pattern}\b", w["text"], re.I) for w in got):  # fmt: skip
        return [*rows, *(w | {"back": True} for w in new)]
    lead = _BACK_LEAD.match(said)
    rest = said[lead.end() :] if lead else ""
    if re.fullmatch(r"(?:really|seriously|honestly|thanks?|thank you|for .*)", rest, re.I) or re.fullmatch(
        r"sorry\W*", said, re.I
    ):
        return rows  # a courtesy, or "no, really"
    if some and (_ASKS.match(rest) or _DEPENDS.match(rest)):
        return [*rows, *new]  # "sorry, where was I?"
    every = _ALL_OF_IT.match(said) or some and not got and not NEGATION.search(said)
    why = UNCLEAR if NEGATION.search(said) and not every else _CHANGED_MIND
    out = without(lambda w: bool(every) or w["sentence"] in last, why)
    return out if re.fullmatch(r"(?:no|yes|ok)", said, re.I) else [*out, {"text": said, "do": None, "why": why, "sentence": no}]


_TURNS = re.compile(
    r",\s*(?:(?:oh|no),?\s+)?(?:actually|wait|sorry|i mean|or better|or rather|on second thoughts?|never ?mind(?=\s*(?:$|[,.]))|no (?:wait|sorry|keep|leave|not|the|my|our|his|her|their)|scratch that|on reflection|hang on|nope|no$|no,)(?=[\s,]|$)",
    re.I,
)
# a "don't" with nothing of its own to deny takes back what was said before it
_DENIED = {"not", "never", "don't", "dont"}
_BARE = {*_DENIED, *"or please just really rather but so do you i we to it that this yet now after all no".split()}
_FOR_SURE = re.compile(r"^(?:please|(?:can|could|would|will) (?:you|we))\b|\b(?:please|ok(?:ay)?|thanks|thank you)$", re.I)
_LEADS = re.compile(r"^(?:can|could|would|will) (?:you|we)\b", re.I)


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
