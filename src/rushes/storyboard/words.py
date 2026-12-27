"""A change of the storyboard in plain words: "leave out part 5", "make it 3 minutes and end on the harbour" (#1034).

This reads a small set of requests by rules, on every computer, with or without an AI service. ``say`` turns a message into
the changes of ``steer.change``: one edit, checked like every other, and one undo takes it back.

It never guesses. A sentence has to fit one of the forms here from its first to its last word, and what it names has to
be one part. Everything else is answered with a question or with what works, and changes nothing: also when only half of a
message was understood. A question can be answered with "5", "part 5" or "yes" (``again`` keeps what was asked).

Invariants:
- A message with one thing in it that is not understood changes nothing. Test: tests/test_storyboard_words.py::test_what_is_taken_back_or_in_doubt_changes_nothing
- A name that fits two parts, or that only turns up in passing, is asked about. Test: tests/test_storyboard_words.py::test_unclear_names_are_asked_about
- A request made while looking at another version changes nothing. Test: tests/test_storyboard_words.py::test_a_storyboard_that_moved_on_is_not_changed
"""

from __future__ import annotations

import re
from collections.abc import Collection
from pathlib import Path
from typing import Any

from .. import origin
from ..broll import phrase_tokens
from ..contract import RushesError
from ..phrases import is_function
from . import edits, offers, steer, strategy
from .board import clock_text
from .fit_length import WHY

SHORTER = {"a bit": 0.9, "a little": 0.9, "a little bit": 0.9, "slightly": 0.9, "much": 0.5, "a lot": 0.5, "": 0.75}
PASSING_WORDS = 25  # a word or two in a longer part than this may only turn up there in passing
NAMES_MOST = 6
PART_LEAST_S = 1.0
VIDEO_S = 30.0  # "make it 40 seconds" right after a part was named: nobody means the part
LENGTH_LEAST_S = 10.0  # a whole video shorter than this is asked about
CAN = (
    "I can make the video shorter, leave parts out and bring them back, move and shorten them, choose what it opens and ends "
    "with, and change a picture, the title or the order. Name a part by its number or by words said in it."
)

_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NTH = "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split()
_COUNT = {w: i for i, w in enumerate(_ONES)} | {w: 10 * (i + 2) for i, w in enumerate(_TENS)}
_COUNT |= {f"{t}{sep}{o}": _COUNT[t] + _COUNT[o] for t in _TENS for o in _ONES[1:10] for sep in "- "}
_ORDER = {w: i + 1 for i, w in enumerate(_NTH)}

_N = r"(?:\d{1,3}|" + "|".join(sorted(_COUNT, key=len, reverse=True)) + ")"
_TH = r"(?:\d{1,3}(?:st|nd|rd|th)|" + "|".join(sorted(_ORDER, key=len, reverse=True)) + ")"
_PART = r"(?:parts?|scenes?|sections?|bits?|segments?|pieces?)"
_UNIT_S = r"(?:s|secs?|seconds?)"
_UNIT_M = r"(?:m|mins?|minutes?)"
_NUM = rf"(?:\d{{1,5}}(?:[.,]\d{{1,3}})?|{_N})"
_TIME = (
    rf"(?:\d{{1,2}}:[0-5]\d|(?:an? )?half an? minute|an? minute and an? half|an? minute|{_NUM} and an? half {_UNIT_M}"
    rf"|{_NUM}[ -]?{_UNIT_M}(?: (?:and )?{_NUM}[ -]?{_UNIT_S})?|\d{{1,3}}m ?\d{{1,2}}s|{_NUM}[ -]?{_UNIT_S})"
)
_SHARE = r"(?:half|an? third|an? quarter|\d{1,2} ?(?:%|percent))"
_WHOLE = r"(?:the (?:whole |entire |full )?(?:video|film|movie|clip|thing|storyboard|edit|cut|story)|this (?:video|film|movie|storyboard|edit|story)|everything|it all)"
_IT = r"(?:it|this|that)"
_ABOUT = r"(?:about|around|roughly|approximately|approx\.?|circa|some|ca\.?|~) ?"
_MOST = r"(?:at most|no (?:longer|more) than|not (?:longer|more) than|under|below|less than|shorter than|up to|max(?:imum)?)"
_LONG = r"(?: (?:long|in total|total|in all))?"
_NOT_THAT = rf"(?:,? (?:not|instead of|rather than) (?:{_TIME}|{_NUM}(?: and an? half)?))?"

_LEAD = re.compile(
    r"^(?:(?:please|now|then|also|and|ok|okay|so|hi|hello|hey|rushes)[, ]+)*"
    r"(?:(?P<asks>(?:can|could|would|will) (?:you|we)) |(?:i would|i'd|we'd|we would) like (?:you )?to |(?:i|we) want (?:you )?to |let's |let us )?"
    r"(?:(?:please|also|just|now|then) )*",
    re.I,
)  # fmt: skip
_TAIL = re.compile(r"(?:,? (?:please|thanks|thank you|now|then))+$", re.I)
_THANKS = re.compile(
    r"(?:ok(?:ay)?|thanks?|thank you|thanks a lot|thank you very much|great|good|perfect|nice|hi|hello|please)", re.I
)
_VERB = (
    r"(?:leave|remove|drop|cut|delete|skip|take|lose|bring|put|restore|add|include|move|swap|switch|exchange|replace|change|set|use|show"
    r"|start|open|begin|end|finish|close|stop|make|shorten|trim|tighten|keep|call|name|rename|title|the title|don't|do not|never|no"
    r"|extend|lengthen|stretch|double|turn|mute|hold|let|play|tell|give|scratch|undo|cancel|forget|speed|slow|zoom|crop|fix|undo)"
)  # fmt: skip
_JOIN = re.compile(rf"(?:,? and then |,? then |,? and |,? but |, )(?=(?:(?:please|also|then|just) )*{_VERB}\b)", re.I)
# What a name must not be: it is about the sound, the look or the whole, and not about what is said.
_NOT_A_PART = re.compile(
    r"^(?:the |any |all |my |some )?(?:background )?(?:music|sound|audio|noise|captions?|subtitles?|titles?|pauses?|silences?|ums?|uhs?|fillers?|filler words"
    r"|zooms?|numbers?|charts?|graphs?|lights?|lines?|texts?|words?|pictures?|images?|points?|camera(?: moves?)?|effects?|transitions?|colou?rs?|logo|watermark|cards?|speaker|voice|video|film|storyboard)$",
    re.I,
)
_UNSURE_TITLE = re.compile(
    r"[,;:?!()\[\]–—]|\b(?:if|unless|or|maybe|perhaps|instead|actually|not|don't|better|something|anything|else|shorter|longer|wait|until|because|when"
    r"|for now|none|nothing|too|more|less)\b|^(?:a|an|the one|the first|the second|the other|to) ",
    re.I,
)  # fmt: skip


class Unclear(Exception):
    """A question back, or what does not work. ``hole``: the words of the message the answer takes the place of; ``options``:
    the answers it names, as they would be written there; ``meant``: what this request becomes with the answer in it."""

    def __init__(self, text: str, hole: str = "", options: list[str] | None = None, *, meant: str = ""):
        super().__init__(text)
        self.text, self.hole, self.options, self.meant = text, hole, options or [], meant
        self.asked = ""  # the whole message, with {} where the answer goes


class NotRead(Unclear):
    """No form fits these words."""


def number(word: str) -> int:
    word = word.lower().strip()
    if m := re.match(r"\d+", word):
        return int(m[0])
    return _COUNT.get(word) or _ORDER.get(word) or 0


def seconds_of(text: str) -> float:
    """ "2:30", "a minute and a half", "three and a half minutes", "1 min 30 s": in seconds."""
    text = " ".join(text.lower().replace("-", " ").split())
    one = lambda w: float(w.replace(",", ".")) if w[:1].isdigit() else float(number(w))  # noqa: E731
    if m := re.fullmatch(r"(\d+):(\d\d)", text):
        return int(m[1]) * 60 + int(m[2])
    if re.fullmatch(r"(?:an? )?half an? minute", text):
        return 30.0
    if re.fullmatch(r"an? minute", text):
        return 60.0
    if re.fullmatch(r"an? minute and an? half", text):
        return 90.0
    if m := re.fullmatch(rf"(.+?) and an? half {_UNIT_M}", text):
        return (one(m[1]) + 0.5) * 60
    if m := re.fullmatch(r"(\d+)m ?(\d+)s", text):
        return int(m[1]) * 60 + int(m[2])
    if m := re.fullmatch(rf"(.+?) ?{_UNIT_M}\b(?: ?(?:and )?(\S+(?: \S+)?) ?{_UNIT_S})?", text):
        return one(m[1]) * 60 + (one(m[2]) if m[2] else 0.0)
    m = re.fullmatch(rf"(.+?) ?{_UNIT_S}", text)
    return one(m[1]) if m else 0.0


def _share(text: str) -> float:
    words = {"half": 0.5, "third": 1 / 3, "quarter": 0.25}
    return next((v for k, v in words.items() if text.lower().endswith(k)), 0.0) or float(re.sub(r"\D", "", text) or 0) / 100


# ------------------------------------------------------------------------------------------------------ what is meant
def _lasts(t: float) -> str:
    """A length as the page writes it: whole seconds that have passed."""
    return clock_text(int(t))


def _big(text: str) -> str:
    return text[:1].upper() + text[1:]


def _bare(words: list[str]) -> list[str]:
    """Words to compare: "harbours" and "the harbour's" meet "harbour"."""
    return [re.sub(r"'s$|(?<=[^s'])s$", "", w) if len(w) > 3 else w for w in words]


def _times(want: list[str], have: list[str]) -> int:
    return sum(have[k : k + len(want)] == want for k in range(len(have) - len(want) + 1)) if want else 0


class Reader:
    """One message on one storyboard."""

    def __init__(self, t: steer.Table, selected: str | None):
        self.t, self.selected = t, selected
        self.kept = [r for r in t.rows if r["keep"]]
        self.gone = [r for r in t.rows if not r["keep"]]
        self.named: dict | None = None  # the part named just before in this message: "it" may mean that one
        self.last: dict | None = None  # the part that the change before this message was about
        self.relative = False  # a length was given as more or less than it has now
        self.by_place = False  # a part was named by its number or its place, which other changes move

    # -- a part
    def name(self, row: dict) -> str:
        b = self.t.beats[row["id"]]
        return b.get("title") or strategy.clip(b["heard"]["text"], 40) or b["at"]["file"]

    def called(self, row: dict) -> str:
        return f"part {row['n']}, “{self.name(row)}”" if row["keep"] else f"“{self.name(row)}”"

    def _listed(self, rows: list[dict], numbers: bool = True) -> str:
        some = [self.called(r) if numbers else f"“{self.name(r)}”" for r in rows[:NAMES_MOST]]
        more = f" and {len(rows) - NAMES_MOST} more" if len(rows) > NAMES_MOST else ""
        return "; ".join(some) + more

    def said(self, row: dict) -> list[str]:
        """What is heard of a part as it plays now."""
        trims = self.t.beats[row["id"]]["heard"]["trims"]
        words = [w for w in self.t.said[row["id"]]["words"] if not edits.taken_out(w[1], w[2], trims)]
        return [w[0] for w in words if row["t0"] - edits.EPS <= w[1] and w[2] <= row["t1"] + edits.EPS]

    def numbered(self, n: int, words: str) -> dict:
        self.by_place = True
        hole = words if len(re.findall(rf"\b{_N}\b", words, re.I)) < 2 else ""  # of a list, the rest would be forgotten
        if not 1 <= n <= len(self.kept):
            raise Unclear(f"There is no part {n}. The parts are 1 to {len(self.kept)}. Which one do you mean?", hole)
        return self.kept[n - 1]

    def parts(self, words: str, among: str = "kept") -> list[dict]:
        """The parts that ``words`` name, in the order they are named. ``among``: ``kept`` or ``gone``, where they have to be."""
        words = words.strip()
        got = self._by_number(words, among)
        if got is None:
            got = self._by_name(words, among)
        return list({r["id"]: r for r in got}.values())

    def part(self, words: str) -> dict:
        got = self.parts(words)
        if len(got) != 1:
            raise Unclear(f"“{words}” is more than one part. Which one do you mean?", words)
        return got[0]

    def _by_number(self, words: str, among: str) -> list[dict] | None:
        low = re.sub(r"^the (?=parts? )", "", words.lower())
        if re.fullmatch(rf"(?:it|this|that|them|these|those|(?:this|that) {_PART}|(?:this|that) one|here)", low):
            row = next((r for r in self.t.rows if r["id"] == self.selected), None)
            if self.named and (row is None or row["id"] != self.named["id"]):
                if not self.named["keep"]:
                    raise Unclear(f"{self.called(self.named)} has to be back first. Bring it back, then say what to do with it.")
                both = [self.named] if row is None else [self.named, row]
                raise Unclear(f"Do you mean {' or '.join(map(self.called, both))}?", words, [self._short(r) for r in both])
            if row is None:
                raise Unclear("Which part do you mean? Select it, or say its number.", words)
            return [row]
        one = rf"(?:(?:{_PART} )?(?:number |no\.? ?|# ?)?{_N})"
        listed = rf"{one}(?:(?:, ?(?:and )?| and | & |, ?&  ?){one})*"
        out: list[int] | None = None
        if re.search(rf"^(?:{_PART}\b|number |no\.? ?\d|#)", low):
            if m := re.fullmatch(rf"(?:{_PART} )?(?:number |#)?({_N})(?: ?(?:to|through|until|-|–) ?)(?:{_PART} )?({_N})", low):
                a, b = number(m[1]), number(m[2])
                if a >= b:
                    raise Unclear(f"“{words}” runs backwards. Which parts do you mean?", words)
                out = list(range(a, b + 1))
            elif re.fullmatch(listed, low):
                out = [number(x) for x in re.findall(rf"\b{_N}\b", low)]
        elif m := re.fullmatch(rf"the ({_TH})(?:(?:, | and )(?:the )?({_TH}))? (?:{_PART}|one)", low):
            out = [number(x) for x in m.groups() if x]
        elif m := re.fullmatch(rf"the (first|last) ({_N}) {_PART}", low):
            n = number(m[2])
            if not 1 <= n <= len(self.kept):
                raise Unclear(f"There are {len(self.kept)} parts. Which ones do you mean?", words)
            out = list(range(1, n + 1)) if m[1] == "first" else list(range(len(self.kept) - n + 1, len(self.kept) + 1))
        elif re.fullmatch(rf"the last (?:{_PART}|one)", low):
            out = [len(self.kept)]
        elif re.fullmatch(rf"the (?:second to last|next to last|second last|last but one) (?:{_PART}|one)", low):
            out = [len(self.kept) - 1]
        elif m := re.fullmatch(rf"(?:everything|all(?: the)? parts|the parts|all) (after|before) (?:part )?({_N})", low):
            n = self.numbered(number(m[2]), words)["n"]
            out = list(range(n + 1, len(self.kept) + 1)) if m[1] == "after" else list(range(1, n))
            if not out:
                raise Unclear(f"There is nothing {m[1]} part {n}.")
        if out is None:
            return None
        if among == "gone":
            raise Unclear(f"{self._what_is_gone()} A part that is left out has no number.", words)
        return [self.numbered(n, words) for n in out]

    def _what_is_gone(self) -> str:
        if not self.gone:
            return "Nothing is left out."
        return f"Left out {'is' if len(self.gone) == 1 else 'are'}: {self._listed(self.gone)}."

    def _by_name(self, words: str, among: str) -> list[dict]:
        rows = self.kept if among == "kept" else self.gone
        whole = self._named(words, rows)
        pieces = [p for p in re.split(r",? and |, ", words) if p.strip()]
        several: list[dict] = []
        if len(pieces) > 1:
            each = [self._named(re.sub(r"^(?:about|the (?:part|bit)s? about) ", "", p), rows) for p in pieces]
            if all(len(x[0]) == 1 for x in each):
                several = [x[0][0] for x in each]
        if whole[0] and several and {r["id"] for r in whole[0]} != {r["id"] for r in several}:
            raise Unclear(f"Do you mean {self._listed(whole[0])}, or {self._listed(several)}? Say the numbers.", words)
        if several and not whole[0]:
            bad = next((x for x in each if x[1]), None)
            if bad is None:
                return several
            whole = (several, True)
        found, passing = whole
        if len(found) == 1 and not passing:
            return found
        if found:
            options = [f"part {r['n']}" if r["keep"] else f"“{self.name(r)}”" for r in found]
            if len(found) == 1:
                raise Unclear(f"Do you mean {self.called(found[0])}? “{self._core(words)}” only turns up in it.", words, options)
            raise Unclear(
                f"“{self._core(words)}” fits {len(found)} parts: {self._listed(found)}. Which do you mean?", words, options
            )
        others = self._named(words, self.gone if among == "kept" else self.kept)[0]
        if len(others) == 1:
            r = others[0]
            raise Unclear(
                f"“{self.name(r)}” is left out already."
                if among == "kept"
                else f"{_big(self.called(r))} is in the video already."
            )
        if among == "gone":
            raise Unclear(f"I found nothing like “{self._core(words)}” among what is left out. {self._what_is_gone()}", words)
        raise Unclear(f"I found no part about “{self._core(words)}”. Which part do you mean? Its number is enough.", words)

    @staticmethod
    def _core(words: str) -> str:
        """The name itself: "the part about the harbour" is about "the harbour"."""
        words = re.sub(
            rf"^(?:the |that |this |my )?(?:whole )?(?:{_PART}|story|stories|line|sentence|topic)(?: (?:about|on|with|called|named|titled|that says|where (?:i|we|he|she|they) (?:say|talk about|mention)))? (?=\S)"
            rf"|^(?:everything|anything|all) (?:about|on) ",
            "", words, flags=re.I)  # fmt: skip
        return re.sub(rf" {_PART}$", "", words, flags=re.I).strip(" “”\"'").strip()

    def _named(self, words: str, rows: list[dict]) -> tuple[list[dict], bool]:
        """(the parts a name fits, whether it may only turn up there in passing). A title goes before words that are said."""
        quoted = re.search(r"[“\"]", words) is not None
        core = self._core(words)
        if not quoted and _NOT_A_PART.match(core):
            raise Unclear(f"I can't change that here yet: “{core}”. If a part is called that, say its number.")
        want = _bare(phrase_tokens(core))
        short = _bare(phrase_tokens(re.sub(r"^(?:the|a|an|my|our) ", "", core, flags=re.I)))
        if re.match(rf"(?:it|{_WHOLE})\b", core, re.I) and not quoted:
            raise NotRead(words)
        if (
            not short
            or all(re.fullmatch(rf"{_N}|{_TH}|last|next|long|short", w) for w in short)
            or (all(is_function(w) for w in short) and not (quoted and len(short) > 1))
        ):
            return [], False
        rows = [r for r in rows if not self.t.beats[r["id"]].get("again")]
        title = {r["id"]: _bare(phrase_tokens(self.t.beats[r["id"]].get("title") or "")) for r in rows}
        bare = lambda ws: ws[1:] if ws[:1] in (["the"], ["a"], ["an"], ["my"], ["our"]) else ws  # noqa: E731
        if exact := [r for r in rows if title[r["id"]] and title[r["id"]] == want] or [
            r for r in rows if bare(title[r["id"]]) == short
        ]:
            return exact, False
        if named := [r for r in rows if _times(short, title[r["id"]])]:
            return named, False
        heard = {
            r["id"]: _bare(phrase_tokens(" ".join(self.said(r) if r["keep"] else self.t.beats[r["id"]]["heard"]["text"].split())))
            for r in rows
        }
        found = [r for r in rows if _times(short, heard[r["id"]])]
        lone = len(found) == 1 and len(short) < 3 and _times(short, heard[found[0]["id"]]) == 1 and not quoted
        # "the newspapers" may be one word of many; "the bit with the newspapers" says that a part is about them
        told = len(short) > 1 or re.match(rf"(?:the |that |this |my )?(?:{_PART}|story) \w+ ", words, re.I)
        return found, lone and (not told or len(heard[found[0]["id"]]) > PASSING_WORDS)

    # -- a picture
    def picture(self, words: str) -> dict:
        have = self.t.pictures()
        core = words.strip(" “”\"'")
        low = core.lower()
        found = [p for p in have if p["file"].lower() == low] or [p for p in have if Path(p["file"]).stem.lower() == low]
        if not found:
            want = _bare(
                phrase_tokens(
                    re.sub(
                        r"[-_.]+",
                        " ",
                        re.sub(r"^(?:the|a|an|my) |(?<=\w) (?:picture|image|photo|clip|video|shot)$", "", core, flags=re.I),
                    )
                )
            )
            text = lambda p: _bare(phrase_tokens(re.sub(r"[-_.]+", " ", f"{Path(p['file']).stem} | {p.get('shows', '')}")))  # noqa: E731
            found = [p for p in have if want and not all(map(is_function, want)) and _times(want, text(p))]
        if len(found) == 1:
            return found[0]
        names = [p["file"] for p in found] or self.others()
        told = ", ".join(names[:NAMES_MOST]) + (f" and {len(names) - NAMES_MOST} more" if len(names) > NAMES_MOST else "")
        if found:
            raise Unclear(f"“{core}” fits {len(found)} pictures: {told}. Which one?", words, names)
        if not names:
            raise Unclear("There is no other picture in this project yet. Add one first.")
        raise Unclear(
            f"There is no picture called “{core}”. There {'is' if len(names) == 1 else 'are'}: {told}. Which one?", words
        )

    def others(self) -> list[str]:
        """The pictures to choose from: not the recordings in which the parts are spoken."""
        spoken = {b["at"]["file"] for b in self.t.beats.values() if b["heard"]["text"]}
        return [p["file"] for p in self.t.pictures() if p["file"] not in spoken]

    def shown(self, row: dict) -> list[dict]:
        return offers.pictures(self.t.beats[row["id"]])

    # ------------------------------------------------------------------------------------------------------ one request
    def clause(self, text: str) -> list[tuple[dict, str]]:
        """What one request asks: ``[(a change of ``steer.change``, what to say about it)]``."""
        given = text
        lead = _LEAD.match(text)
        asks = bool(lead and lead["asks"])
        text = text[lead.end() :] if lead else text
        if text.rstrip().endswith("?") and not asks:
            raise NotRead(given)
        text = text.strip().rstrip(".!? ")
        if (got := self._title(text)) is not None:
            return got
        text = _TAIL.sub("", text).rstrip(",. ")
        for form in (
            self._length,
            self._order,
            self._picture_,
            self._edge,
            self._shorter,
            self._ends,
            self._move,
            self._out,
            self._back,
        ):
            if (got := form(text)) is not None:
                return got
        raise NotRead(given)

    def _short(self, row: dict) -> str:
        return f"part {row['n']}" if row["keep"] else f"“{self.name(row)}”"

    def _is_whole(
        self, words: str | None, meant: str = "", *, goal: float | None = None, off: float | None = None, can: bool = True
    ) -> bool:
        """Whether a length is meant for the whole video; False for the selected part. Asks where both can be meant: a part was
        named just before, and the length would suit it. ``goal``: how long it should be, ``off``: how much should go; ``meant``:
        the request with {} for what "it" is; ``can``: whether a part can have it."""
        if words and re.fullmatch(_WHOLE, words, re.I):
            return True
        chosen = next((r for r in self.t.rows if r["id"] == self.selected), None)
        other = self.named if self.named and (chosen is None or self.named["id"] != chosen["id"]) else None
        if chosen and words and not other:
            return False
        parts = [r for r in (other or (None if chosen else self.last), chosen) if r]
        total = sum(r["s"] for r in self.kept)
        if not parts and goal is not None and LENGTH_LEAST_S <= goal < min(VIDEO_S, total / 8):  # nearly everything would go
            raise Unclear(
                f"The whole video in {goal:g} s? It is {_lasts(total)} long. Say yes, or how long it should be.",
                meant="make the video {}",
                options=[f"{goal:g} seconds"],
            )
        if not parts or (goal is not None and goal >= max(VIDEO_S, *(r["s"] for r in parts))):
            return True
        if off is not None and off >= max(r["s"] for r in parts):  # more than the part has
            return True
        here = [r for r in parts if r["keep"]] if can else []
        options = ["the video", *(self._short(r) for r in here)]
        told = (
            f"Do you mean the whole video, or {' or '.join(map(self.called, here))}?" if here else "Do you mean the whole video?"
        )
        if can and (gone := next((r for r in parts if not r["keep"]), None)):
            told += f" To shorten {self.called(gone)}, bring it back first."
        raise Unclear(told, words or "", options, meant=meant)

    def _title(self, text: str) -> list | None:
        m = re.fullmatch(
            r"(?:(?:change|set|make) the (?:title|name) to|call (?:it|the video|this video)|(?:name|title|rename) (?:it|the video|this video)(?: to)?"
            r"|the title (?:should be|is)|title:|use(?= .+ as the title$))\s*(?P<to>.+)", text, re.I)  # fmt: skip
        if not m:
            return None
        to = re.sub(r" as the title$", "", m["to"].strip(), flags=re.I)
        to = re.sub(r"(?:,? (?:please|thanks|thank you))+$", "", to)
        quoted = re.fullmatch(r"[“\"«‘']([^“”\"«»]+)[”\"»’']", to)
        if not quoted:
            remark = re.match(r"the title is\b", text, re.I) is not None
            if _UNSURE_TITLE.search(to) or len(to.split()) > 10 or re.search(r"[“”\"]", to):
                raise Unclear(
                    "What exactly should the title be? Put it in quotes, for example: call it “First Frost”.", meant="call it {}"
                )
            main = [w for w in to.split() if not is_function(w.strip(".,'"))] or to.split()
            bare = len(to.split()) < 2 and not re.match(r"(?:call|name|title|rename)", text, re.I)
            if (
                remark or bare or not all(w[:1].isupper() or w[:1].isdigit() for w in [to, *main])
            ):  # it may be a remark: "the title is really bad"
                raise Unclear(
                    f"Should the title be “{to}”? Say yes, or put the one you want in quotes.",
                    meant="call it {}",
                    options=[f"“{to}”"],
                )
        to = " ".join((quoted[1] if quoted else to).split())
        if len(to) > edits.TITLE_MOST:
            raise Unclear(f"That title has {len(to)} characters. At most {edits.TITLE_MOST} fit.")
        return [({"do": "title", "text": to}, f"The title is “{to}” now")]

    def _length(self, text: str) -> list | None:
        total = sum(r["s"] for r in self.kept)
        on = rf"(?P<on>{_WHOLE}|{_IT})"
        limit = rf"(?:(?P<most>{_MOST}) |{_ABOUT})?"
        goal = rf"{limit}(?:an? )?(?P<t>{_TIME}){_LONG}(?P<less> (?:max(?:imum)?|or less|at most|tops))?{_NOT_THAT}"
        forms = (
            rf"(?:make|keep|get|have|(?:i|we) (?:want|need)) {on}(?: down)?(?: to(?: be)?)? {goal}",
            rf"(?:cut|shorten|trim|bring|reduce|tighten|condense|get|edit) {on}(?: down)? to {goal}",
            rf"{on} should (?:be|last|run) {goal}",
            rf"(?:lengthen|extend|stretch|bring) {on}(?: up| out)? to {goal}",
            rf"(?:i want|i'd like|i need|give me|make|make me|make it)? ?{limit}(?:an? )?(?P<t>{_TIME}) (?:long )?(?:version|video|cut|edit|film|one)(?P<less> (?:max(?:imum)?|or less|at most|tops))?{_NOT_THAT}",
            # "a minute" on its own is no length: "just a minute"
            rf"(?:aim for|go for)? ?{limit}(?!(?:an?|one|1) \w+$|(?:an? )?half an? )(?P<t>{_TIME})(?P<less> (?:max(?:imum)?|or less|at most|tops))?{_NOT_THAT}",
        )
        for form in forms:
            if m := re.fullmatch(form, text, re.I):
                got = m.groupdict()
                if m["t"] == "9:16":
                    raise Unclear(
                        "9:16 is a shape. The shape is chosen when a project starts. How long should the video be?",
                        meant="make the video {}",
                    )
                secs = seconds_of(m["t"])
                if secs <= 0:
                    return None
                if not self._is_whole(got.get("on"), "" if got.get("on") else f"make {{}} {m['t']}", goal=secs):
                    return None  # the selected part
                most = bool(got.get("most") or got.get("less"))
                if secs < LENGTH_LEAST_S <= total:
                    raise Unclear(
                        f"The whole video in {secs:g} s? It is {_lasts(total)} long. How long should it be?",
                        meant="make the video {}",
                    )
                return self._to_length(secs, most, text)
        share = rf"(?P<share>{_SHARE})"
        less = (
            rf"(?:cut|shorten|trim|reduce|tighten) {on} by (?:{_ABOUT})?(?:(?P<t>{_TIME})|{share})",
            rf"make {on} (?:{_ABOUT})?(?:(?P<t>{_TIME})|{share}) shorter",
            rf"(?:cut|trim|lose) (?:another )?(?:{_ABOUT})?(?P<t>{_TIME})(?: (?:from|off|out of) {on}| off)?",
            rf"take (?:another )?(?:{_ABOUT})?(?P<t>{_TIME}) (?:(?:from|off|out of) {on}|off)",
            rf"cut {on} in (?P<share>half)",
            rf"(?:make {on} )?(?P<share>half) as long",
            rf"(?:make {on} )?(?:(?P<how>{'|'.join(filter(None, SHORTER))}) )?shorter",
            rf"(?:shorten|tighten) {on}(?: (?P<how>a bit|a little|a little bit|slightly|a lot))?",
        )
        more = (
            rf"(?:lengthen|extend|stretch) {on} by (?:{_ABOUT})?(?P<t>{_TIME})",
            rf"make {on} (?:{_ABOUT})?(?P<t>{_TIME}) longer",
            rf"add (?:another )?(?:{_ABOUT})?(?P<t>{_TIME})(?: to {on})?",
            rf"(?:make {on} )?(?:(?P<how>{'|'.join(filter(None, SHORTER))}) )?longer",
            rf"(?:lengthen|extend) {on}(?: (?P<how>a bit|a little|a little bit|slightly|a lot))?",
        )
        for forms, sign in ((less, -1), (more, 1)):
            for form in forms:
                if not (m := re.fullmatch(form, text, re.I)):
                    continue
                got = m.groupdict()
                t, part, how = got.get("t"), got.get("share"), (got.get("how") or "").lower()
                by = seconds_of(t) if t else total * (_share(part) if part else 1 - SHORTER[how])
                it, longer = got.get("on"), sign > 0
                if part and " in " in form or not it and part:  # the words of the request with {} for what is meant
                    meant = "make {} half as long"
                elif it:
                    meant = ""
                elif t:
                    meant = f"add {t} to {{}}" if longer else f"cut {t} from {{}}"
                else:
                    meant = f"make {{}} {how} {'longer' if longer else 'shorter'}".replace("  ", " ")
                if not self._is_whole(it, meant, off=by if t and not longer else None, can=not longer):
                    return None
                self.by_place = self.relative = True  # shorter than what the person sees
                if total + sign * by < 1:
                    raise Unclear(f"The video is only {_lasts(total)} long. How long should it be?")
                return self._to_length(total + sign * by, False, text)
        return None

    def _to_length(self, secs: float, most: bool, text: str) -> list:
        change = {"do": "length", "seconds": edits.r3(secs), "text": text, **({"to": "most"} if most else {})}
        return [(change, "")]

    def _order(self, text: str) -> list | None:
        if re.fullmatch(
            r"(?:put|tell|play|show|keep|order|sort) (?:it|them|everything|the parts|the video|the story)(?: back)? (?:chronologically|in (?:the )?(?:chronological order|order (?:in which )?(?:it was|they were|i|we) (?:filmed|recorded|shot)(?: (?:it|them))?(?: in)?))",
            text, re.I):  # fmt: skip
            if strategy.filmed(strategy.Sheet(self.t.doc, self.t.said, self.t.history)) is None:
                raise Unclear("I cannot tell in which order these parts were filmed. Say for example: move part 5 before part 2.")
            return [({"do": "order", "to": "filmed", "text": text}, "The parts play in the order you filmed them now")]
        m = re.fullmatch(rf"(?:(?:the )?(?:new )?order(?: should be)?|reorder (?:them|the parts)(?: to| as)?|put (?:the parts|them) in (?:this|the) order):? (?P<all>{_N}(?:(?:, ?(?:and )?| and | ){_N})+)", text, re.I)  # fmt: skip
        if not m:
            return None
        order = [number(x) for x in re.findall(rf"\b{_N}\b", m["all"], re.I)]
        if sorted(order) != list(range(1, len(self.kept) + 1)):
            raise Unclear(
                f"An order names every part once: 1 to {len(self.kept)}. To move only some, say for example: move part 5 before part 2."
            )
        self.by_place = True
        rows = [self.kept[n - 1] for n in order]
        if order == sorted(order):
            raise Unclear("The parts are in this order already.")
        told = "The parts play in the order you gave now"
        return [({"do": "order", "parts": [r["id"] for r in rows], "text": strategy.clip(text, 200)}, told)]

    def _ends(self, text: str) -> list | None:
        what = r"(?P<what>.+?)"
        first = (
            rf"(?:start|open|begin|lead)(?: {_IT}| {_WHOLE})? (?:with|on|from) {what}",
            rf"(?:put|move) {what} (?:first|to the (?:very )?(?:start|beginning|front|top|opening)|at the (?:very )?(?:start|beginning|front|top))",
            rf"{what} (?:should|must|has to) (?:come|be|go|play) first",
            rf"make {what} the (?:opening|first part|start|beginning)",
            rf"(?:(?:i|we) want )?{what} (?:first|at the (?:start|beginning))",
        )
        last = (
            rf"(?:end|finish|close)(?: {_IT}| {_WHOLE})? (?:with|on) {what}",
            rf"(?:put|move) {what} (?:last|to the (?:very )?end|at the (?:very )?end)",
            rf"{what} (?:should|must|has to) (?:come|be|go|play) last",
            rf"make {what} the (?:ending|last part|end)",
            rf"(?:(?:i|we) want )?{what} (?:last|at the end)",
        )
        for forms, where in ((first, "first"), (last, "last")):
            for form in forms:
                m = re.fullmatch(form, text, re.I)
                if m and not re.match(rf"(?:not|{_VERB})\b", m["what"], re.I):
                    rows = self.parts(m["what"])
                    if any(not r["keep"] for r in rows):
                        raise Unclear(f"{self.called(rows[0])} is left out. Bring it back first.")
                    if where == "last":
                        return self._put_last(rows, m["what"])
                    if len(rows) == 1:
                        r = rows[0]
                        return [
                            ({"do": "open_with", "part": r["id"], "text": text}, f"The video opens with {self.called(r)} now")
                        ]
                    out = [({"do": "move", "part": r["id"], "to": "first"}, "") for r in reversed(rows)]
                    out[-1] = (out[-1][0], f"The video opens with {self._listed(rows)} now")
                    return out
        return None

    def _put_last(self, rows: list[dict], words: str) -> list:
        out = [({"do": "move", "part": r["id"], "to": "last"}, "") for r in rows]
        told = f"The video ends with {self._listed(rows)} now"
        if len(rows) == 1 and re.search(r"[“\"]", words):
            line, have = phrase_tokens(self._core(words)), phrase_tokens(" ".join(self.said(rows[0])))
            if line and _times(_bare(line), _bare(have)) and have[-len(line) :] != line:
                told += f". It goes on after these words. To stop there, say: end part {len(self.kept)} at “{self._core(words)}”"
        out[-1] = (out[-1][0], told)
        return out

    def _move(self, text: str) -> list | None:
        if m := re.fullmatch(
            r"(?:swap|switch|exchange) (?:(?:the )?(?:places|order) of )?(?P<a>.+?) (?:and|with) (?P<b>.+)", text, re.I
        ):
            both = m["a"] if re.fullmatch(rf"parts {_N}", m["a"], re.I) else ""
            a = self.part(both.replace("parts", "part") if both else m["a"])
            b = self.part(f"part {m['b']}" if re.fullmatch(_N, m["b"], re.I) else m["b"])
            if a["id"] == b["id"]:
                raise Unclear("That is the same part twice. Which two do you mean?")
            a, b = sorted((a, b), key=lambda r: r["n"])
            ids = [r["id"] for r in self.kept]
            i, j = ids.index(a["id"]), ids.index(b["id"])
            told = f"{_big(self.called(a))}, and {self.called(b)}, changed places"
            if j == i + 1:
                return [({"do": "move", "part": b["id"], "before": a["id"]}, told)]
            return [
                ({"do": "move", "part": b["id"], "before": a["id"]}, told),
                ({"do": "move", "part": a["id"], "after": ids[j - 1]}, ""),
            ]
        if m := re.fullmatch(r"(?:move|put|place|play) (?P<a>.+?) (?:right |just |directly )?(?P<how>before|in front of|ahead of|after|behind) (?P<b>.+)", text, re.I):  # fmt: skip
            rows, near = self.parts(m["a"]), self.part(m["b"])
            if near["id"] in {r["id"] for r in rows}:
                raise Unclear("A part cannot stand next to itself. Where should it go?")
            before = m["how"].lower() in ("before", "in front of", "ahead of")
            how = "before" if before else "after"
            out = [({"do": "move", "part": r["id"], how: near["id"]}, "") for r in (rows if before else reversed(rows))]
            out[-1] = (
                out[-1][0],
                f"{_big(self._listed(rows))} plays {'right ' if len(rows) == 1 else ''}{how} {self.called(near)} now",
            )
            return out
        if m := re.fullmatch(rf"(?:move|put|place) (?P<a>.+?) (?:to|in|at|into) (?:(?:position|place|spot|slot|number|#) ?)?(?P<n>{_N}|(?:the )?{_TH} (?:place|position|spot|slot))", text, re.I):  # fmt: skip
            row, n = (
                self.part(m["a"]),
                number(re.sub(r"^the ", "", m["n"], flags=re.I).split()[0] if " " in m["n"] and not number(m["n"]) else m["n"]),
            )
            return self._to_place(row, n)
        if m := re.fullmatch(rf"move (?P<a>.+?) (?P<way>up|down|earlier|later|forward|back)(?: (?:by )?(?P<n>one|{_N})(?: (?:places?|spots?|positions?))?)?", text, re.I):  # fmt: skip
            row = self.part(m["a"])
            if not row["keep"]:
                raise Unclear(f"{self.called(row)} is left out. Bring it back first.")
            if m["way"].lower() in ("forward", "back"):
                raise Unclear("Should it play earlier or later?", m["way"], ["earlier", "later"])
            step = number(m["n"]) if m["n"] else 1
            n = row["n"] + (step if m["way"].lower() in ("down", "later") else -step)
            if not 1 <= n <= len(self.kept) and m["n"] is None:
                raise Unclear(f"{_big(self.called(row))} is the {'last' if n > 1 else 'first'} part already.")
            return self._to_place(row, n)
        return None

    def _to_place(self, row: dict, n: int) -> list:
        self.by_place = True
        if not row["keep"]:
            raise Unclear(f"{self.called(row)} is left out. Bring it back first.")
        if not 1 <= n <= len(self.kept):
            raise Unclear(f"There are {len(self.kept)} places. Where should {self.called(row)} go?")
        if n == row["n"]:
            raise Unclear(f"{_big(self.called(row))} is there already.")
        rest = [r["id"] for r in self.kept if r["id"] != row["id"]]
        where = {"to": "first"} if n == 1 else {"after": rest[n - 2]}
        return [({"do": "move", "part": row["id"], **where}, f"“{self.name(row)}” is part {n} now")]

    def _picture_(self, text: str) -> list | None:
        pic = r"(?:pictures?|images?|photos?|shots?|b-?roll|footage|clips?)"
        on = r"(?:on|over|of|in|for|at|from|to)"
        if m := re.fullmatch(rf"(?:swap|change|replace|exchange) (?:the |this |that )?{pic}(?: (?P<k>{_N}))?(?: {on} (?P<part>.+?))?(?: (?:with|for|to|by) (?P<new>.+))?", text, re.I):  # fmt: skip
            row = self._one_with(m["part"])
            if not m["new"] or re.fullmatch(
                r"(?:another|a different|something else|an?other one|a better)(?: one| picture)?", m["new"], re.I
            ):
                names = self.others()
                if not names:
                    raise Unclear("There is no other picture in this project yet. Add one first.")
                raise Unclear(
                    f"Which picture should {self.called(row)} show? There {'is' if len(names) == 1 else 'are'}: {', '.join(names[:NAMES_MOST])}{' and more' if len(names) > NAMES_MOST else ''}. Say for example: show {names[0]} on part {row['n']}."
                )
            return self._show(row, m["new"], m["k"])
        if m := re.fullmatch(rf"(?:remove|drop|delete|take away|take off|leave out|no) (?:the |this |that )?{pic}(?: (?P<k>{_N}))?(?: {on} (?P<part>.+))?", text, re.I):  # fmt: skip
            row = self._one_with(m["part"])
            there = self.shown(row)
            if not there:
                raise Unclear(f"{_big(self.called(row))} shows what was filmed. There is no picture to take away.")
            k = self._which(row, there, m["k"])
            return [
                (
                    {"do": "no_picture", "part": row["id"], "which": k},
                    f"{_big(self.called(row))} no longer shows {there[k - 1]['file']}",
                )
            ]
        if m := re.fullmatch(
            r"(?:show|use|put) (?P<new>.+?) (?:(?:on|over|for|during|in) (?P<part>.+)|(?P<here>here))", text, re.I
        ):
            if re.fullmatch(_NOT_A_PART, m["new"]) or m["new"].lower() in ("it", "this", "that", "them", "me", "us"):
                raise NotRead(text)
            known = self.t.pictures()
            looks = re.search(r"\.\w{2,4}\W*$", m["new"]) or re.search(rf"\b{pic}\b", m["new"], re.I) or any(
                Path(p["file"]).stem.lower() == m["new"].lower().strip(" “”\"'") for p in known)  # fmt: skip
            if text.lower().startswith("put") and not looks:
                return None
            return self._show(self._one_with(m["part"] or "this"), m["new"], None)
        return None

    def _one_with(self, words: str | None) -> dict:
        row = self.part(words or "this")
        if not row["keep"]:
            raise Unclear(f"{self.called(row)} is left out. Bring it back first.")
        return row

    def _which(self, row: dict, there: list[dict], k: str | None) -> int:
        if k is None and len(there) == 1:
            return 1
        self.by_place = True
        listed = ", ".join(f"{i} {s['file']}" for i, s in enumerate(there, 1))
        if k is None:
            raise Unclear(
                f"{_big(self.called(row))} shows {len(there)} pictures: {listed}. Which one? Say for example: picture 2 of part {row['n']}."
            )
        if not 1 <= number(k) <= len(there):
            raise Unclear(f"{_big(self.called(row))} has no picture {k}. It shows: {listed or 'what was filmed'}.")
        return number(k)

    def _show(self, row: dict, words: str, k: str | None) -> list:
        there = self.shown(row)
        new = self.picture(words)
        which = self._which(row, there, k) if there or k else None
        old = there[which - 1]["file"] if which else ""
        if old == new["file"]:
            raise Unclear(f"{_big(self.called(row))} shows {old} already.")
        change = {"do": "picture", "part": row["id"], "file": new["file"], **({"which": which} if which else {})}
        return [(change, f"{_big(self.called(row))} shows {new['file']} now" + (f" instead of {old}" if old else ""))]

    def _edge(self, text: str) -> list | None:
        named = rf"(?P<part>{_PART} {_N}|the (?:{_TH}|last) {_PART}|this {_PART}|this|it)"
        m = re.fullmatch(rf"(?P<do>end|stop|finish|start|begin) {named} (?:at|after|with|on|from) (?P<word>.+)", text, re.I)
        if not m or (m["part"].lower() in ("it", "this") and self.selected is None):
            return None
        row = self._one_with(m["part"])
        side = "start" if m["do"].lower() in ("start", "begin") else "end"
        word = m["word"].strip(" “”\"'")
        if re.search(rf"\b{_PART} {_N}\b|^{_TIME}$", word, re.I):
            return None
        try:
            self.t.phrase(row, word)
        except RushesError as e:
            raise Unclear(f"{e.message} Which words should {self.called(row)} {side} with?", m["word"]) from None
        return [({"do": f"{side}_at", "part": row["id"], "word": word}, f"{_big(self.called(row))} {side}s with “{word}” now")]

    def _shorter(self, text: str) -> list | None:
        forms = (
            rf"(?:shorten|tighten|trim|cut) (?P<part>.+?) (?P<how>to|by) (?:{_ABOUT})?(?P<t>{_TIME})",
            rf"make (?P<part>.+?) (?:{_ABOUT})?(?P<t>{_TIME})(?P<how>(?: shorter| long)?)",
            rf"(?:cut|trim|take) (?:{_ABOUT})?(?P<t>{_TIME}) (?:from|off|out of) (?P<part>.+)",
            rf"(?:shorten|tighten|trim|cut) (?P<part>.+?) by (?P<share>{_SHARE})",
            rf"make (?P<part>.+?) (?P<share>{_SHARE}) shorter",
            r"make (?P<part>.+?) (?P<share>half) as long",
            rf"(?P<part>.+?) should (?:be|last) (?:{_ABOUT})?(?P<t>{_TIME})(?: long)?",
            r"(?:shorten|tighten|trim) (?P<part>.+?)(?: (?:a bit|a little|slightly))?",
            r"make (?P<part>.+?)(?: (?:a bit|a little|slightly|much))? shorter",
        )
        m = next((m for form in forms if (m := re.fullmatch(form, text, re.I))), None)
        if not m:
            return None
        row = self._one_with(m["part"])
        words = [
            w
            for w in self.t.said[row["id"]]["words"]
            if not edits.taken_out(w[1], w[2], self.t.beats[row["id"]]["heard"]["trims"])
        ]
        words = [w for w in words if row["t0"] - edits.EPS <= w[1] and w[2] <= row["t1"] + edits.EPS]
        called = self.called(row)
        if not words:
            raise Unclear(f"Nobody speaks in {called}, so I cannot shorten it in words. Pull its end on the storyboard.")
        said = m.groupdict()
        how = (said.get("how") or ("by" if text.lower().startswith(("cut", "trim", "take")) else "")).strip().lower()
        if not said.get("t") and not said.get("share"):  # its last sentence goes, where there is another one
            ends = [i for i, w in enumerate(words[:-1]) if re.search(r"[.?!…][\"')\]”]*$", w[0])]
            if not ends:
                raise Unclear(
                    f"{_big(called)} is one sentence of {row['s']:.1f} s. How long should it be, or which words should it end with? Say for example: {max(1, round(row['s'] / 2))} seconds.",
                    meant=f"shorten part {row['n']} to {{}}",
                )
            last = words[ends[-1]]
        else:
            share = said.get("share")
            secs = row["s"] * _share(share) if share else seconds_of(said["t"])
            goal = row["s"] - secs if share or how in ("by", "shorter") else secs
            if goal >= row["s"]:
                if re.fullmatch(_IT, m["part"], re.I):
                    raise Unclear(
                        f"{_big(called)} is only {row['s']:.1f} s long. For the whole video, say: make the video {m['t']}."
                    )
                raise Unclear(f"{_big(called)} is {row['s']:.1f} s long already.")
            if goal < PART_LEAST_S:
                raise Unclear(
                    f"{_big(called)} is {row['s']:.1f} s long. That would leave nothing of it. To leave it out, say: leave out part {row['n']}."
                )
            lengths = [(abs(self._until(row, w[2]) - goal), i) for i, w in enumerate(words[:-1])]
            if not lengths:
                raise Unclear(f"{_big(called)} is one word. Leave it out instead: leave out part {row['n']}.")
            near = min(lengths)[1]
            # a sentence or a clause that ends close by sounds better than the exact second
            stops = [i for d, i in lengths if d <= 0.2 * goal and re.search(r"[.?!…,;:]$", words[i][0])]
            near = min(
                stops,
                key=lambda i: (not re.search(r"[.?!…]$", words[i][0]), abs(self._until(row, words[i][2]) - goal)),
                default=near,
            )
            last = words[near]
        k = words.index(last)
        told = " ".join(w[0] for w in words[max(0, k - 4) : k + 1]).strip(" ,;:")
        return [
            (
                {"do": "end_at", "part": row["id"], "word": self._only(row, words[: k + 1])},
                f"{_big(called)} is {self._until(row, last[2]):.1f} s now, instead of {row['s']:.1f}. It ends with “{told}”",
            )
        ]

    def _only(self, row: dict, words: list[list]) -> str:
        """The last of ``words``, with as many before it as it takes to mean one place in the part."""
        for k in range(len(words) - 1, -1, -1):
            phrase = " ".join(w[0] for w in words[k:])
            try:
                if self.t.phrase(row, phrase)[1][2] == words[-1][2]:
                    return phrase
            except RushesError:
                pass
        raise Unclear(f"I cannot name that place in {self.called(row)}. Pull its end on the storyboard.")

    def _until(self, row: dict, t1: float) -> float:
        """How long a part is that ends at ``t1``."""
        return sum(
            b - a for a, b in edits._spans(self.t.said[row["id"]], row["t0"], t1, self.t.beats[row["id"]]["heard"]["trims"])
        )

    def _out(self, text: str) -> list | None:
        m = (
            re.fullmatch(r"(?:leave|take|cut) out (?P<what>.+)", text, re.I)
            or re.fullmatch(r"(?:leave|take|cut) (?P<what>.+?) out(?: of (?:the video|it))?", text, re.I)
            or re.fullmatch(r"(?:remove|drop|cut|delete|skip|lose|get rid of|omit|leave off) (?P<what>.+?)(?: from the (?:video|storyboard))?", text, re.I)
            or re.fullmatch(r"(?P<what>.+?) (?:should|can|has to|must) (?:go|be cut|be left out)", text, re.I)
            or re.fullmatch(r"(?:i|we) (?:don't|do not) want (?P<what>.+?)(?: in (?:it|the video|there))?", text, re.I)
        )  # fmt: skip
        if not m:
            return None
        what = m["what"]
        if re.search(rf"^(?:{_ABOUT})?{_TIME}\b|^the (?:first|last) {_TIME}", what, re.I):
            raise Unclear("Which part should go? I take away whole parts, or the end of one: shorten part 3 by 5 seconds.")
        try:
            rows = self.parts(what)
        except Unclear:
            rows = self._out_for_length(what)
            if not rows:
                raise
        if gone := next((r for r in rows if not r["keep"] and not self._for_length(r)), None):
            raise Unclear(f"{self.called(gone)} is left out already.")
        if len(rows) >= len(self.kept):
            raise Unclear("At least one part has to stay.")
        told = lambda r: f"Left out {self.called(r)}" if r["keep"] else f"{self.called(r)} stays out now, at every length"  # noqa: E731
        return [({"do": "leave_out", "part": r["id"]}, told(r)) for r in rows]

    def _out_for_length(self, what: str) -> list[dict]:
        """The parts that ``what`` names among those a length left out; [] when it names no such part. Asks about a word that
        only turns up in one."""
        if re.fullmatch(_IT, what, re.I):
            return []
        try:
            rows = self.parts(what, "gone")
        except Unclear as e:
            if len(e.options) != 1:
                return []
            try:
                if all(self._for_length(r) for r in self.parts(e.options[0], "gone")):
                    raise e from None
            except Unclear as other:
                if other is e:
                    raise
            return []
        return rows if all(self._for_length(r) for r in rows) else []

    def _for_length(self, row: dict) -> bool:
        """Whether a part is out only for the length of the video, so that another length could bring it back."""
        asked = (self.t.entries.get("strategy/length") or {}).get("entries") or []
        entry = f"beats/{row['id']}/keep"
        return not row["keep"] and (entry in asked or (entry not in self.t.entries and self.t.beats[row["id"]].get("why") == WHY))

    def _back(self, text: str) -> list | None:
        m = (
            re.fullmatch(r"bring back (?P<what>.+)", text, re.I)
            or re.fullmatch(r"(?:bring|put|take|add) (?P<what>.+?) (?:back(?: in(?:to the video)?)?)", text, re.I)
            or re.fullmatch(r"restore (?P<what>.+)", text, re.I)
        )
        if not m:
            return None
        if re.fullmatch(_IT, m["what"], re.I) and (self.selected is None or any(r["id"] == self.selected for r in self.kept)):
            raise Unclear(f"{self._what_is_gone()} Name the one that should come back." if self.gone else "Nothing is left out.")
        rows = self.parts(m["what"], "gone")
        if there := next((r for r in rows if r["keep"]), None):
            raise Unclear(f"{_big(self.called(there))} is in the video already.")
        return [({"do": "bring_back", "part": r["id"]}, f"Brought back {self.called(r)}") for r in rows]


# --------------------------------------------------------------------------------------------------------- a whole message
_QUOTED = re.compile(r"“[^”]+”|\"[^\"]+\"|«[^»]+»|(?<!\w)‘[^’]+’(?!\w)|(?<!\w)'[^']+'(?!\w)")


def _requests(text: str) -> list[list[str]]:
    """The sentences of a message, each with the requests it may hold. What is in quotes is never divided."""
    quotes: list[str] = []

    def hide(m: re.Match) -> str:
        quotes.append(m[0])
        return f"\x00{len(quotes) - 1}\x01"

    hidden = _QUOTED.sub(hide, " ".join(text.replace("’", "'").split()) if "‘" not in text else " ".join(text.split()))
    hidden = re.sub(r"\b(no|approx|ca)\. (?=\d)", r"\1 ", hidden, flags=re.I)
    shown = lambda x: re.sub(r"\x00(\d+)\x01", lambda m: quotes[int(m[1])], x)  # noqa: E731
    out = []
    for sentence in re.split(r"(?<=[.!?;…])\s+|(?<=;)", hidden):
        if sentence.strip(" .!;,…"):
            pieces, at = [], 0
            for m in _JOIN.finditer(sentence):
                pieces.append(sentence[at : m.start()])
                at = m.end()
            pieces.append(sentence[at:])
            out.append([shown(p.strip().rstrip(";")) for p in pieces if p.strip()])
    return out


def _pieces(text: str) -> list[str]:
    """The requests of a message, without what is only polite."""
    return [p.rstrip(" .!") for ps in _requests(text) for p in ps if not _THANKS.fullmatch(p.strip(" .!,"))]


def read(r: Reader, text: str) -> tuple[list[tuple[dict, str]], list[str], list[str]]:
    """(the changes a message asks for, the requests that were read, the ones that were not)."""
    out: list[tuple[dict, str]] = []
    asked: list[list[dict]] = []  # the changes of each request
    good, bad = [], []
    pieces = _pieces(text)
    for i, piece in enumerate(pieces):
        try:
            got = r.clause(piece)
        except NotRead:
            bad.append(piece)
            continue
        except Unclear as e:
            there = rf"(?<!\w){re.escape(e.hole)}(?!\w)"
            hole = e.meant or (re.sub(there, "{}", piece) if e.hole and len(re.findall(there, piece)) == 1 else "")
            e.asked = ". ".join([*pieces[:i], hole, *pieces[i + 1 :]]) if hole else ""
            raise
        good.append(piece)
        parts = {c["part"] for c, _ in got if "part" in c and c["do"] != "leave_out"}
        if any("part" in c for c, _ in got):
            r.named = next((x for x in r.t.rows if len(parts) == 1 and x["id"] in parts), None)
        if [c for c, _ in got] not in asked:  # said twice is asked once
            out += got
            asked.append([c for c, _ in got])
    _agree(asked)
    # what comes back is there for the order, and the order for what is moved. A part can be named next to one that goes, and
    # the length works around everything that was asked for by name.
    turns = {"bring_back": -2, "order": -1, "leave_out": 1, "length": 2}
    out.sort(key=lambda x: turns.get(x[0]["do"], 0))
    return out, good, bad


def _agree(asked: list[list[dict]]) -> None:
    """Refuse a message whose requests contradict each other."""
    ends = lambda c: "open" if c["do"] == "open_with" or c.get("to") == "first" else "end" if c.get("to") == "last" else c["do"]  # noqa: E731
    whole = [{ends(c) for c in changes} for changes in asked]
    for do, what in (
        ("length", "lengths"),
        ("title", "titles"),
        ("open", "openings"),
        ("end", "endings"),
        ("order", "orders"),
    ):
        if sum(do in x for x in whole) > 1:
            raise Unclear(f"You named two {what}. Which one should it be?")
    said: list[dict[str, set[str]]] = []
    for changes in asked:
        mine: dict[str, set[str]] = {}
        for c in changes:
            if "part" in c:
                mine.setdefault(c["part"], set()).add("place" if c["do"] in ("move", "open_with") else c["do"])
        for before in said:
            for part, does in mine.items():
                other = before.get(part, set())
                if does & other or (other and "leave_out" in does | other):
                    raise Unclear("Two of these wishes are about the same part and do not fit together. Which one do you want?")
        said.append(mine)


# ----------------------------------------------------------------------------------------------------------- the answer


def _answered(text: str, before: dict) -> str | None:
    """The request that a short answer to our question stands for; None when it is a message of its own; "" when it is a no;
    "?" when it names something the question did not offer."""
    options, asked = before.get("options") or [], before["text"]
    low = re.sub(r"(?:,? (?:please|thanks|thank you))+$", "", text.lower().strip(" .!?“”\"'"))
    if re.fullmatch(
        r"(?:no|nope|none|none of them|neither|never ?mind|cancel(?: that)?|stop|nothing|don't|(?:leave|keep) (?:it|that|this)(?: (?:as|like) (?:it|that) ?(?:is)?| alone)?"
        r"|(?:skip|drop|lose|forget|scrap) (?:it|that|this))",
        low,
    ):
        return ""
    low = re.sub(r"^(?:(?:yes|ok|okay)[, ]+(?=\S)|no[, ]+(?=\d|part |number |the (?:first|second|third|last)))", "", low)
    if re.fullmatch(r"(?:yes|yeah|yep|ok|okay|sure|right|exactly|correct|that one|do it|do that|go ahead)", low):
        return asked.replace("{}", options[0]) if len(options) == 1 else asked if "{}" not in asked else None
    if "{}" not in asked:
        return None
    if _HOW_LONG.search(asked):
        time = re.fullmatch(rf"(?:to |about |around )?({_TIME})(?: long)?", low)
        return asked.replace("{}", time[1]) if time else None
    fill = lambda some: asked.replace("{}", " and ".join(some))  # noqa: E731
    if "call it {}" in asked:
        name = text.strip(" .!")
        if re.fullmatch(r"[“\"«][^“”\"«»]+[”\"»]", name):
            return fill([name])
        main = [w for w in name.split() if not is_function(w)]
        sure = len(main) > 1 and all(w[:1].isupper() for w in main) and name[:1].isupper() and len(name.split()) <= 10
        sure = (
            sure
            and not _UNSURE_TITLE.search(name)
            and not re.match(rf"(?:{_VERB}|yes|yeah|ok|okay|sorry|well|hmm)\b", name, re.I)
        )
        return fill([f"“{name}”"]) if sure else None
    if options and re.fullmatch(r"(?:all|both|every one)(?: of them)?", low):
        return fill(options)
    if options and (m := re.fullmatch(rf"(?:the )?(?:({_TH})|last)(?: (?:one|{_PART}))?", low)):  # of those that were named
        k = number(m[1]) if m[1] else len(options)
        return fill([options[k - 1]]) if 1 <= k <= len(options) else "?"
    if re.fullmatch(rf"(?:{_PART} )?(?:number |# ?)?{_N}(?:(?:, ?(?:and )?| and | to |-)(?:part )?{_N})*", low):
        numbers = [number(x) for x in re.findall(rf"\b{_N}\b", low)]
        offered = [o for o in options if re.fullmatch(r"part \d+", o)]
        if offered:
            some = [f"part {n}" for n in numbers]
            return fill(some) if set(some) <= set(offered) and not re.search(r" to |-", low) else "?"
        return asked.replace("{}", low if re.match(_PART, low) else f"part{'s' if len(numbers) > 1 else ''} {low}")
    exact = [o for o in options if o.lower().strip("“”") == low]
    return fill(exact) if exact else None


_HOW_LONG = re.compile(r"(?:make the video|shorten part (\d+) to) \{\}")  # a question that waits for a length


def say(
    take: Path,
    run: Path,
    prof: Any,
    text: str,
    *,
    selected: str | None = None,
    seen: dict | None = None,
    before: dict | None = None,
    question: str = "",
) -> dict:
    """Carry out a message, or ask. ``selected``: the part it was said about; ``seen``: ``{rev, ops}`` of the storyboard the
    person was looking at; ``before``: ``again`` of the question this may answer; ``question``: one of the storyboard's own that
    it answers. Returns ``{kind, status, text}`` and, for a change, ``changes`` and ``op``, or for a question ``again``. ``kind``:
    ``done``, ``ask``, or ``other`` when nothing in it is a request the storyboard knows."""
    t = steer.Table(take, run, prof)
    selected = selected if any(r["id"] == selected for r in t.rows) else None
    state = {"rev": t.rev, "ops": t.start}
    # "it" may mean the part that was changed or asked about last. A question itself counts only for the message after it.
    last = before.get("selected") if before and not before["text"] else None
    if before and (m := _HOW_LONG.search(before["text"])) and m[1]:
        last = next((x["id"] for x in t.rows if x["n"] == int(m[1])), None)
    carry = {"again": {"text": "", "selected": last, "state": {}}} if last else {}
    before = before if before and before["text"] else None
    no = lambda told, kind="ask", **more: {"kind": kind, "status": "unchanged", "text": told, **more}  # noqa: E731
    moved = seen is not None and {k: seen.get(k) for k in state} != state

    def reads(words: str, part: str | None, near: str | None = last) -> tuple[Reader, str, Any]:
        reader = Reader(t, part if part in t.beats else None)
        reader.last = next((x for x in reader.kept if x["id"] == near), None)
        try:
            return reader, words, read(reader, words)
        except Unclear as e:
            return reader, words, e

    lost = lambda got: isinstance(got, Unclear) or bool(got[2]) or not got[0]  # noqa: E731
    meant = _answered(text, before) if before else None
    dropped: list[str] = []  # what was asked together with something that got a "no"
    if before and meant is None and len(pieces := _pieces(text)) > 1:  # "12, and make it 3 minutes"
        first, rest = _answered(pieces[0], before), ". ".join(pieces[1:])
        if first == "":
            dropped = [p for p in _pieces(before["text"]) if "{}" not in p] if "{}" in before["text"] else []
            text, before = rest, None
        elif first and first != "?":
            meant = f"{first}. {rest}"
    if meant == "":
        return no("All right. Nothing has changed.")
    if before and meant == "?":
        told = f"That is not one of them. Do you mean {' or '.join(before['options'])}? Nothing has changed yet."
        return no(told, again=before)
    if before and meant is not None:
        if before["state"] != state:
            return no("The storyboard changed since I asked. Look at it, and say again what should change.")
        moved = False
        r, asked, got = reads(meant, before.get("selected"))
    else:
        tries, plain = [(text, selected, last)], None
        words = text.strip(" .!")
        if re.match(r"how should it open", question, re.I):  # "with the harbour"
            tries.append(("open with " + re.sub(r"^(?:with|on) ", "", text, flags=re.I), selected, last))
        elif before and before["state"] == state and "{}" in before["text"]:
            asked, mine = before["text"], before.get("selected")
            if (m := _HOW_LONG.search(asked)) and m[1]:  # how long that part should be, or which words it should end with
                named = re.sub(rf"\b{_IT}\b", f"part {m[1]}", words, count=1, flags=re.I)
                own = [named] if named != words else [f"make part {m[1]} {words}", f"end part {m[1]} at {words}"]
                tries = [(asked.replace(m[0], x), mine, last) for x in own]
                plain = (asked.replace(m[0], words), mine, last)
                tries = [plain, *tries] if named == words and re.match(_VERB + r"\b", words, re.I) else [*tries, plain]
            elif not m and "call it {}" not in asked and len(text.split()) <= 6:  # "the city", said after "which part?"
                tries.append((asked.replace("{}", words), mine, last))
        done = []
        for one in tries:
            got = reads(*one)
            guess = one[0] != text and bool(before) and _HOW_LONG.search(before["text"]) and one != plain
            if (
                guess
                and not lost(got[2])
                and not any(c["do"] in ("start_at", "end_at") and c["part"] == last for c, _ in got[2][0])
            ):
                continue  # "the end" after "end part 5 at" is no word of the part
            if guess and lost(got[2]) and not (isinstance(got[2], Unclear) and _HOW_LONG.search(got[2].asked)):
                continue  # what a guess of ours did not find is nobody's question
            done.append(got)
            if not lost(got[2]):
                break
        # nothing was carried out: the question that fits best. A guess of ours that found nothing says less than the message.
        waits = bool(before and _HOW_LONG.search(before["text"]))
        open_ = [d for d in done if isinstance(d[2], Unclear) and d[2].asked]
        if not waits and isinstance(done[0][2], Unclear):
            open_ = done[:1]
        elif not waits:
            open_ = [d for d in open_ if d[2].options or _HOW_LONG.search(d[2].asked)]
        if waits and not open_ and (not done or lost(done[-1][2])):
            again = {k: v for k, v in (before or {}).items() if k != "options"}
            told = "I did not understand that. How long should it be? Say for example: 9 seconds. Nothing has changed yet."
            return no(told, again=again)
        r, asked, got = done[-1] if not lost(done[-1][2]) else (open_ or done[:1])[0]
    if isinstance(got, Unclear):
        again = {"text": got.asked, "options": got.options, "state": state}
        if r.selected:
            again["selected"] = r.selected
        told = got.text + " Nothing has changed yet." * ("already" not in got.text)
        return no(told, **({"again": again} if got.asked else carry))
    wanted, good, bad = got
    if bad:
        if good:
            told = " and ".join(f"“{x}”" for x in good)
            left = " and ".join(f"“{x}”" for x in bad)
            return no(
                f"I understood {told}, but not {left}. Nothing has changed yet. Should I do only the first? Say yes, or say it another way."
                if len(good) == 1
                else f"I understood {told}, but not {left}. Nothing has changed yet. Should I do what I understood? Say yes, or say it another way.",
                again={"text": ". ".join(good), "options": [], "state": state} | ({"selected": r.selected} if r.selected else {}),
            )
        return no(f"I can't do that on the storyboard yet. Nothing has changed. {CAN}{_wider(prof)}", "other", **carry)
    if not wanted:
        return no(f"Say what should change. {CAN}", **carry)
    if before and "call it {}" in before["text"] and meant is None and any(c["do"] == "length" for c, _ in wanted):
        if not re.search(rf"\b{_WHOLE}\b", text, re.I):  # "shorten it", said about the title
            told = "I asked about the title. To change the length, say for example: make the video shorter. Nothing has changed."
            return no(told, **carry)
    if moved and r.by_place:
        return no(
            "The storyboard changed while you wrote, so the numbers may mean other parts now. Look at it, and say it again. Nothing has changed."
        )
    out = _carry_out(t, r, wanted, no)
    if dropped:
        out["text"] += f" I did not do the rest of the message before: {' and '.join(f'“{x}”' for x in dropped)}."
    return out


def _wider(prof: Any) -> str:
    """What helps with a wish about the whole story, which no rule can carry out."""
    none = prof.get("llm.provider", "auto") == "none"
    return (
        " For a wish about the whole story, write it as what the video is for, and make the storyboard again."
        " That needs an AI service" + (", and No AI is chosen for this profile." if none else ".")
    )


def _carry_out(t: steer.Table, r: Reader, wanted: list[tuple[dict, str]], no: Any) -> dict:
    was = sum(x["s"] for x in r.kept)
    by = origin.at_page()
    try:
        with origin.acting(by):
            done = steer.change(t.take, t.run, t.prof, [c for c, _ in wanted], most=max(steer.CHANGES_MOST, len(wanted)))
    except RushesError as e:
        if "already" in e.message and (goal := next((c for c, _ in wanted if c["do"] == "length"), None)):
            return no(_no_nearer(t, r, goal, was))
        if "already" in e.message:
            return no("The storyboard is like this already. Nothing has changed.")
        return no(f"{e.message} Nothing has changed.")
    now_ = steer.Table(t.take, t.run, t.prof)
    changes = [told for _, told in wanted if told]
    if goal := next((c for c, _ in reversed(wanted) if c["do"] == "length"), None):
        changes.append(_length_told(t, r, now_, goal, wanted, was, done["seconds"]))
    told = ". ".join(changes) + "."
    if not goal and abs(done["seconds"] - was) >= 0.5:
        told += f" The video is {_lasts(done['seconds'])} long now."
    out = {"kind": "done", "status": "applied", "text": told, "changes": changes, "op": done["op"]}
    parts = {c["part"] for c, _ in wanted if "part" in c}
    if len(parts) == 1 and not goal and all(c["do"] != "leave_out" for c, _ in wanted):  # "it" may mean this part next
        out["again"] = {"text": "", "selected": parts.pop(), "state": {}}
    return out


def _no_nearer(t: steer.Table, r: Reader, goal: dict, was: float) -> str:
    want = goal["seconds"]
    if (goal.get("to") and was <= want) or (not r.relative and abs(was - want) <= strategy.CLOSE * want):
        return f"The video is {_lasts(was)} long already. Nothing has changed."
    if want > was:
        return f"The video is {_lasts(was)} long, and nothing I left out for its length can come back. {r._what_is_gone()} Name what should come back. Nothing has changed."
    if r.relative:
        return "Leaving out whole parts gets no nearer to that. Shorten one instead, for example: shorten part 3 by 5 seconds. Nothing has changed."
    return f"I can't get nearer to {clock_text(want)} than {_lasts(was)} by leaving parts out.{_held(t, r)} Name a part that can go. Nothing has changed."


def _held(t: steer.Table, r: Reader, named: Collection[Any] = ()) -> str:
    """The parts a length does not touch because somebody set them."""
    s = strategy.Sheet(t.doc, t.said, t.history)
    mine = [x for x in r.kept if s.touched_by_hand(x["id"]) and x["id"] not in named]
    if not mine:
        return ""
    return f" I left alone what was set by hand: {r._listed(mine)}."


def _length_told(t: steer.Table, r: Reader, now_: steer.Table, goal: dict, wanted: list, was: float, is_: float) -> str:
    kept = {x["id"] for x in now_.rows if x["keep"]}
    named = {c.get("part") for c, _ in wanted if c["do"] in ("leave_out", "bring_back")}
    every = {c.get("part") for c, _ in wanted}
    out = [x for x in r.kept if x["id"] not in kept and x["id"] not in named]
    back = [x for x in r.gone if x["id"] in kept and x["id"] not in named]
    told = f"The video is {_lasts(is_)} long now, instead of {_lasts(was)}"
    if out:
        told += f". I left out {len(out)} part{'s' if len(out) != 1 else ''} for it: {r._listed(out, numbers=False)}"
    if back:
        told += f". Back in it {'is' if len(back) == 1 else 'are'}: {r._listed(back)}"
    want = goal["seconds"]
    if abs(is_ - want) > 0.1 * want and not (goal.get("to") and is_ <= want):
        told += f". That is as near to {clock_text(want)} as whole parts get." + _held(now_, r, every)
    elif held := _held(now_, r, every):
        told += "." + held
    return told.rstrip(".")
