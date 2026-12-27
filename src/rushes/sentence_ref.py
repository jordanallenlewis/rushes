"""Which sentence of the finished video a request names: "remove the last sentence", "cut sentence 3", "drop the next line",
"remove the sentence “that is the whole idea”".

The sentences are the ones the video plays, in the order it plays them. The playhead only counts for "this", "that" and
"here", and as the place "previous" and "next" are seen from. A request that names a sentence in a way this module cannot
account for word by word is answered with a question, never with the sentence that happens to be on screen.

Invariants:

- Pure: nothing is read or written.
- One sentence or a question; never a guess. Test: tests/test_sentence_ref.py::test_unclear_is_a_question_and_names_nothing
- The playhead never stands in for a named sentence. Test: tests/test_sentence_ref.py::test_a_named_sentence_is_the_same_wherever_the_playhead_is
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .trims import norm

SHOWN = 4  # sentences a question lists at most
SHOWN_CHARS = 60  # characters of each

_NTH = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_COUNT = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_VERB = r"(?:remove|delete|erase|omit|skip|kill|scrap|strip|drop|cut(?: out)?|lose|get rid of|(?:take|leave|throw) out)"
_APART = r"(?:cut|take|leave|throw|get)"  # "take the last sentence out"
_NOUN = r"(?:sentence|line|phrase)"  # one thing somebody says
_VAGUE = r"(?:part|bit)"  # a sentence, a piece or a chapter: always asked about
_ORD = rf"(?:\d+(?:st|nd|rd|th)|{'|'.join(_NTH)})"
_LAST = r"(?:very )?(?:last|final)"
_VIDEO = r"(?: (?:of|in|from) (?:the|this|my) (?:(?:whole|finished|final|entire) )?(?:video|film|movie|edit))?"
_WHICH = (
    ("back", rf"(?:the )?(?P<n>{_ORD})[ -](?:(?:to|from)(?: the)?[ -])?last {_NOUN}{_VIDEO}"),
    ("back", rf"(?:the )?(?P<n>next)[ -]to(?: the)?[ -]last {_NOUN}{_VIDEO}|(?:the )?penultimate {_NOUN}{_VIDEO}"),
    ("back", rf"the {_NOUN} before (?:the )?last(?: one| {_NOUN})?{_VIDEO}"),
    ("last", rf"(?:the )?{_LAST} {_NOUN}{_VIDEO}"),
    ("nth", rf"(?:the )?(?:very )?(?P<n>{_ORD}) {_NOUN}{_VIDEO}"),
    ("nth", rf"(?:the )?{_NOUN} (?:number |no\.? ?|#)?(?P<n>\d+|{'|'.join(_COUNT)}){_VIDEO}"),
    ("previous", rf"(?:the )?(?:previous|prior|preceding) {_NOUN}|the {_NOUN} before(?: (?:this|that|it)(?: one)?)?"),
    ("next", rf"(?:the )?(?:next|following) {_NOUN}|the {_NOUN} after(?: (?:this|that|it)(?: one)?)?"),
    ("words", rf"(?:the )?{_NOUN}(?: (?:that (?:says|goes|reads)|which says|saying|with))?:? [\"“](?P<said>[^\"“”]+)[\"”]"),
    ("whole", r"[\"“](?P<said>[^\"“”]*\s[^\"“”]*)[\"”]"),  # words alone: only when they are the whole sentence
)
_ASK = (
    r"(?:(?:ok|okay|now|also|then|and|so|alright|please|kindly),? )*"
    r"(?:(?:can|could|would|will) you (?:please )?|(?:i(?:'d like| want| would like)(?: you)? to|let's|we should|i would|i'd) )?(?:just )?"
)
_WAYS = (
    rf"{_ASK}{_VERB} (?:{{0}})",
    rf"{_ASK}{_APART} (?:{{0}}) out",
    r"(?:(?:we|i|you) )?(?:don't|do not) (?:really )?need (?:{0})(?: any ?more)?",
)
_NAMED = [(kind, re.compile(way.format(which))) for kind, which in _WHICH for way in _WAYS]

# A request is about what is on screen only when a whole part of it says so: "this" and its kind, with nothing after it
# that says another place ("the sentence at 12 seconds", "it at the end").
_ORDINAL = rf"(?:{_ORD}|{_LAST}|previous|prior|preceding|next|following|other|opening|closing|middle|penultimate)"
_THERE = r"(?:in|on|at|of|from|for|during|under|over|before|after|between|around|with|to)"
# "this pause" is no sentence, and "cut this short" asks for less of it
_OTHER = (
    r"(?:pauses?|silences?|gaps?|words?|uhs?|ums?|captions?|subtitles?|zooms?|music|sounds?|noise|effects?|graphics?|cards?|titles?"
    r"|pictures?|inserts?|chapters?|short|shorter|longer|down|up|earlier|later|quieter|louder|all|and|or|out|now|again|too|first)"
)
_SHOWN = rf"(?:{_NOUN}|{_VAGUE})"
_NO_KIND = rf"(?:{_ORDINAL}|{_THERE}|about|where|who|which|when|not|isn't|\d+|{'|'.join(_COUNT[1:])})"
_THIS = (
    r"(?:here|it|all (?:of )?(?:this|that)|(?:this|that|these|those)"
    rf"(?: (?:(?!{_NO_KIND}\b)[\w'-]+ ){{0,3}}?(?!(?:{_OTHER}|{_NO_KIND}|{_SHOWN}s)\b)[\w'-]+)?"
    rf"|the (?:whole |entire |current )?{_SHOWN}|the {_SHOWN} (?:on (?:the )?screen|(?:i'm|we're|i am|we are) (?:on|at)|playing))"
)
_TRAIL = (
    r"(?: (?:out|here|right here|now|right now|immediately|please|too|again|first|away|entirely|completely|for me|for time|to save time"
    r"|(?:out of|from) (?:the|this|my) (?:video|film|edit)))*"
)
_LEAD = (
    r"(?:(?:i think|i'd|i would|i want to|i want you to|i'd like you to|maybe|perhaps|probably|actually|really|definitely|just|simply|you can|you could"
    r"|you should|we can|we could|we should|can you|could you|would you|will you|let's|please|kindly|ok|okay|hey|yes|no|so|and|then|also|now) )*"
)
_HERE = re.compile(
    rf"{_LEAD}(?:{_VERB}|{_APART}) {_THIS}{_TRAIL}"
    rf"|{_LEAD}(?:{_VERB}|{_APART}) (?=this|that|it){_THIS}{_TRAIL} (?:it's|it is|that's|that is) .*"
    rf"|{_LEAD}{_VERB}{_TRAIL}"
    rf"|{_LEAD}(?:(?:we|i|you) )?(?:really )?(?:don't|do not) (?:really )?need {_THIS}{_TRAIL}(?: any ?more)?"
    rf"|(?:{_THIS}(?:'s| is| seems| looks| feels)? )?(?:(?:just|so|quite|totally|really) )?unnecessary(?: here)?"
)
_NOT_NEEDED = re.compile(
    rf"{_LEAD}(?:(?:we|i|you) )?(?:really )?(?:don't|do not) (?:really )?need (?:this|that|it)(?: (?:{_SHOWN}|one|piece))?(?: here)?(?: any ?more)?"
)
_KEEPS = re.compile(r"\b(?:leave|keep) (?:it|this|that)\b|\bwait\b|\bisn't\b|\bnever\b")
_CLAUSE = re.compile(r"\s*\(|\s*[,;:.!?\u2026\u2013\u2014]+\s+|\s+(?:because|since|as|so|-)\s+")

# A part of a request that is about cutting a sentence it says something about. "Cut the music in the second part" and
# "remove the pause before the last sentence" are about something else.
_ONE = rf"(?:{_NOUN}s?|{_VAGUE}s?|{_ORDINAL} (?:one|two|three|\d+))"
_OBJECT = re.compile(
    rf"{_ASK}(?:(?:{_VERB}|{_APART}|trim)|(?:(?:we|i|you) )?(?:don't|do not) (?:really )?need)"
    rf" (?:(?:(?!{_THERE}\b)[\w'\"“”-]+ ){{0,6}}?{_ONE}\b|(?:everything|anything|all|the rest)\b.*\b{_ONE}\b|[\"“][^\"“”]*\s)"
    rf"|{_ASK}{_VERB} (?:the )?(?:first|{_LAST}|previous|next)$"
    rf"|(?:(?!{_THERE}\b)[\w'-]+ ){{0,4}}?{_ONE} (?:.*\b)?(?:(?:should|can|could|must|has to|needs? to)"
    r" (?:go|be (?:removed|deleted|cut|dropped|left out|taken out))|unnecessary|not needed)\b"
)
# a sentence that is told apart from the others: "the last sentence is bad, cut it" is about that one, not the screen
_REFERS = re.compile(
    rf"(?:\bnumber |\bno\.? |(?<!\w)#)(?:\d+|{'|'.join(_COUNT)})\b|^\d+ (?:is|was|sounds|looks|feels|drags)\b"
    rf"|\b{_ORDINAL} (?:{_NOUN}|{_VAGUE}|one)\b|\b(?:{_NOUN}|{_VAGUE}) (?:number |no\.? ?|#)?(?:\d+|{'|'.join(_COUNT)})\b"
    rf"|\b(?:{_NOUN}|{_VAGUE}) (?:about|at|near|where|that|with|saying)\b|[\"“][^\"“”]*\s"
)
# "the intro is boring, cut it", "at 12 seconds, cut the sentence": what "it" is was said before, and it is not on screen
_ELSEWHERE = re.compile(
    rf"{_LEAD}(?:the (?!{_SHOWN}\b(?! (?:about|at|near|where|that|with)))|where |when |at |in |near |go |on |after |before |from )"
)
_CAPTION = re.compile(rf"\b{_SHOWN}s? of (?:the|this|that) (?:captions?|subtitles?)\b|\b(?:captions?|subtitles?) {_SHOWN}s?\b")
_AND = re.compile(r",? (?:and then|and|then|but) ")
_NOT = re.compile(rf"\b(?:don't|do not|never|not)\b(?! (?:really )?need).*\b(?:{_VERB}|{_APART})\b")
_THING = re.compile(rf"\b(?:{_NOUN}|{_VAGUE})s?\b")
_PLACE = re.compile(rf"\b{_ORDINAL}\b|\b(?:{_NOUN}|{_VAGUE}) (?:about|where|that|with|\d)")
_QUOTE = re.compile(r"[\"“]([^\"“”]*\s[^\"“”]*)[\"”]")
_MANY = re.compile(rf"\b(?:{_NOUN}|{_VAGUE})s\b|\b(?:everything|anything|all|rest|both|two|three)\b| and ")
_LITTLE = frozenset(
    "a an the this that it of in on at to and or is are was i you we my me please about where when which who with says said saying"
    " sentence sentences line lines phrase part parts bit bits one video remove delete drop cut lose get rid take leave throw out"
    " first second third last final next previous before after not no can could would will your from for so just all whole entire thing".split()
)


@dataclass(frozen=True)
class Said:
    """One sentence as the finished video plays it. ``n``: its number, from 1."""

    n: int
    sid: int
    text: str
    out0: float
    out1: float
    piece: dict


@dataclass(frozen=True)
class Found:
    """The one sentence a request names (``row``), or the question it leads to (``ask``, with the ``options`` it lists)."""

    row: Said | None = None
    ask: str = ""
    options: tuple[Said, ...] = ()


def normal(text: str) -> str:
    """Lower case, one space, plain apostrophes and quotation marks, without end punctuation outside of them."""
    s = " ".join(str(text).lower().replace("\u2019", "'").replace("\u2018", "'").split())
    s = re.sub(r"(?<![\w])'([^']+\s[^']+)'(?![\w])", r'"\1"', s)  # 'the whole idea' in single marks
    while (t := re.sub(r"(?:[^\w\"“”]+|[\s,]+(?:please|thanks|thank you|now))$", "", s)) != s:
        s = t
    return s


def played(pack: dict, sentences: list[dict] | None = None) -> list[Said]:
    """The sentences of the finished video, in the order it plays them, each once: the copy of a line that opens the
    video (the cold open) does not count, a sentence in two pieces does once."""
    texts = {int(s["id"]): " ".join(str(s.get("text", "")).split()) for s in sentences or []}
    rows: dict[int, dict[str, Any]] = {}
    for p in sorted(pack.get("cuts") or [], key=lambda c: float(c["out0"])):
        if p.get("cold_open"):
            continue
        spans = {int(s["sid"]): (float(s["src0"]), float(s["src1"])) for s in p.get("sentences") or []}
        spans |= {int(s["id"]): (float(s["t0"]), float(s["t1"])) for s in sentences or []}
        at = lambda src, p=p: min(max(src, float(p["src0"])), float(p["src1"])) - float(p["src0"]) + float(p["out0"])  # noqa: E731
        sids = [int(s) for s in p.get("sids") or []]
        for sid in sorted(sids, key=lambda s: spans.get(s, (0.0, 0.0))[0]):
            a, b = (at(x) for x in spans[sid]) if sid in spans else (float(p["out0"]), float(p["out1"]))
            if sid in rows:
                rows[sid]["out1"] = max(rows[sid]["out1"], b)
                continue
            text = texts.get(sid) or (str(p.get("text", "")) if len(sids) == 1 else "")
            rows[sid] = {"sid": sid, "text": text, "out0": a, "out1": b, "piece": p}
    return [Said(n=n, **row) for n, row in enumerate(rows.values(), 1)]


def asks_to_cut(text: str) -> bool:
    """Whether the request, or a part of it, is to cut a sentence it says something about: "cut the last line, the music
    is too loud", "the first one should go"."""
    s = normal(text)
    if _CAPTION.search(s):
        return False
    clauses = _CLAUSE.split(s)
    if _elsewhere(clauses) or _elsewhere([part for c in clauses for part in _AND.split(c)]):
        return True
    parts = [part for clause in [s, *_CLAUSE.split(s)] for part in [clause, *_AND.split(clause)]]
    return not all(_HERE.fullmatch(p) or not _OBJECT.match(p) for p in parts) and not _plainly_here(s)


def _elsewhere(clauses: list[str]) -> bool:
    """Whether "cut it" is about a sentence another part names: before it ("the last sentence is bad, cut it"), or right
    after it and on its own ("cut it, the last sentence"). "Cut this, it repeats the first one" is about the screen."""
    here = [k for k, c in enumerate(clauses) if _HERE.fullmatch(c)]
    if not here:
        return False
    after = re.compile(
        rf"(?:(?:i mean|namely|no|and|then|also|not) )*(?:(?:the )?(?:{_REFERS.pattern})|the (?:[\w'-]+ ){{1,4}}{_SHOWN}$|the (?:[\w'-]+ ){{0,4}}?(?:one|thing)\b)"
    )
    if any(re.fullmatch(rf"(?:the )?{_ORDINAL} {_SHOWN}|{_SHOWN} \d+", c) for c in clauses):
        return True
    return any(_REFERS.search(c) for c in clauses[: here[-1]]) or any(after.match(c) for c in clauses[here[0] + 1 :])


def _plainly_here(s: str) -> bool:
    """ "Cut this, we say it later": one part points at the screen and no other one asks to cut anything."""
    clauses = _CLAUSE.split(s)
    if len(clauses) > 1 and re.search(rf"^{_ASK}\w+(?: \w+)? the (?:{_NOUN}|{_VAGUE})\b", s):
        return False  # "remove the sentence, hello and welcome": what follows may be its words
    here = next((k for k, c in enumerate(clauses) if _HERE.fullmatch(c)), None)
    if here is None or _elsewhere(clauses) or _KEEPS.search(s):
        return False
    if not re.search(r"\bthis\b", clauses[here]) and any(_ELSEWHERE.match(c) for c in clauses[:here]):
        return False
    if any(_ELSEWHERE.match(c) and re.match(r"(?:at|in|near|on|from|go)\b", c) for c in clauses[:here]):
        return False
    return not any(_OBJECT.match(c) and not _HERE.fullmatch(c) for c in clauses)


def points_here(text: str) -> bool:
    """Whether a request to cut is about what is on screen: "cut this", "remove the sentence", "we don't need that"."""
    return _plainly_here(normal(text))


def not_needed(text: str) -> bool:
    """ "We don't need this": the one request with a "don't" that asks to cut."""
    return not str(text).rstrip().endswith("?") and bool(_NOT_NEEDED.fullmatch(normal(text)))


def describes(text: str, pack: dict, sentences: list[dict] | None = None) -> bool:
    """ "Cut that hello sentence", "I say hello twice, cut it": a word that tells which one is said in a sentence of the
    video. A reason after "cut this" does not count."""
    clauses = _CLAUSE.split(normal(text))
    here = next((k for k, c in enumerate(clauses) if _HERE.fullmatch(c)), 0)
    m = re.search(r"\b(?:this|that) ((?:[\w'-]+ ?){1,4})", clauses[here])
    said = m[1] if m else ""
    if not re.search(r"\bthis\b", clauses[here]):
        said += " " + " ".join(clauses[:here])
    words = set(_plain(said).split()) - _LITTLE
    return bool(words) and any(words & set(_plain(r.text).split()) for r in played(pack, sentences))


def says_not_to_cut(text: str) -> bool:
    """ "Don't remove the last sentence"."""
    s = normal(text)
    return bool(_NOT.search(s) and _THING.search(s))


def names_one(text: str) -> bool:
    """Whether a request to put something back says which sentence it means: not the one at the playhead."""
    s = normal(text)
    return bool(_QUOTE.search(s) or (_THING.search(s) and _PLACE.search(s)))


def find(text: str, pack: dict, sentences: list[dict] | None = None, *, at: float | None = None) -> Found | None:
    """The sentence of the finished video that a request to cut names, read as a whole: every word has to be accounted
    for. None when it does not say so; `unclear` is the question for one that names a sentence in another way."""
    s = normal(text)
    for kind, pat in _NAMED:
        if m := pat.fullmatch(s):
            ahead = {int(x) for p in pack.get("cuts") or [] if p.get("cold_open") for x in p.get("sids") or []}
            return _named(kind, m.groupdict(), played(pack, sentences), at, ahead)
    return None


def unclear(text: str, pack: dict, sentences: list[dict] | None = None) -> Found:
    """The question for a request that names a sentence, but not in words that say exactly one."""
    rows, s = played(pack, sentences), normal(text)
    if says_not_to_cut(s):
        return Found(ask="Nothing is cut. To cut a sentence, say for example “remove the last sentence”.")
    if rows and _MANY.search(_QUOTE.sub("", s)):
        hints = _hints(s, rows) if " and " in s and not re.search(r"s\b", " ".join(_THING.findall(s))) else []
        q = _question(rows, hints)
        return Found(ask=f"One sentence at a time, please. {q.ask}", options=q.options)
    return _question(rows, _hints(s, rows))


def ask_among(rows: list[Said]) -> str:
    """The question for a piece that is selected and says more than one sentence."""
    return _question(rows, rows).ask


def _named(kind: str, m: dict, rows: list[Said], at: float | None, ahead: set[int]) -> Found:
    """``ahead``: the sentences the video plays a copy of before everything else (the cold open)."""
    total = f"The video has {len(rows)} sentence{'' if len(rows) == 1 else 's'}"
    if not rows:
        return Found(ask="There is no sentence in the video.")
    if kind in ("words", "whole"):
        said = _plain(m["said"])
        same = [r for r in rows if _plain(r.text) == said]
        near = [r for r in rows if said and f" {said} " in f" {_plain(r.text)} "]
        hits = same or near
        if len(hits) == 1 and (same or kind == "words"):
            return Found(hits[0])
        if hits:
            return _question(rows, hits)
        return Found(ask=f"No sentence in the video says “{m['said'].strip()}”.")
    if kind in ("previous", "next"):
        return _beside(kind, rows, at, ahead)
    if kind == "last":
        return Found(rows[-1])
    word = m.get("n") or "next"
    n = 2 if word == "next" else _number(word)
    if not 1 <= n <= len(rows):
        return Found(ask=f"{total}, so there is no such one.")
    if kind == "nth" and n == 1 and ahead:  # the first words heard are a copy of a later sentence
        q = _question(rows, [r for r in rows if r.sid in ahead or r.n == 1])
        return Found(ask=f"The video opens with a preview of a later sentence. {q.ask}", options=q.options)
    return Found(rows[n - 1] if kind == "nth" else rows[-n])


def _beside(kind: str, rows: list[Said], at: float | None, ahead: set[int]) -> Found:
    """The sentence before or after the one at the playhead; between two, the one that was just said or comes now."""
    if at is None:
        return Found(ask=f"Which one is {kind}? Move the playhead to a sentence first, then say it again.")
    if ahead and at < rows[0].piece["out0"]:
        return _question(rows, [])
    now = next((i for i, r in enumerate(rows) if r.out0 <= at < r.out1), None)
    if kind == "previous":
        before = rows[:now] if now is not None else [r for r in rows if r.out1 <= at]
        return Found(before[-1]) if before else Found(ask="There is no sentence before this one.")
    after = rows[now + 1 :] if now is not None else [r for r in rows if r.out0 > at]
    return Found(after[0]) if after else Found(ask="There is no sentence after this one.")


def _number(word: str) -> int:
    if word in _NTH:
        return _NTH.index(word) + 1
    if word in _COUNT:
        return _COUNT.index(word) + 1
    return int(re.sub(r"\D", "", word)[:9] or 0)


def _plain(text: str) -> str:
    return " ".join(w for w in (norm(x) for x in str(text).split()) if w)


def _short(text: str) -> str:
    return text if len(text) <= SHOWN_CHARS else text[: SHOWN_CHARS - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _hints(s: str, rows: list[Said]) -> list[Said]:
    """The sentences an unclear request may be about: the ones at the places it names, else the ones that say its words."""
    last = len(rows)
    at = [i for i, w in enumerate(_NTH, 1) if re.search(rf"\b{w}\b", s) and i <= last]
    at += [int(x) for x in re.findall(r"(?<![\d.])(\d{1,6})(?:st|nd|rd|th)?\b(?!\.\d)", s) if 1 <= int(x) <= last]
    if re.search(rf"\b{_LAST}\b", s) and last:
        at.append(last)
    if at:
        return [rows[i - 1] for i in dict.fromkeys(at)]
    words = set(_plain(s).split()) - _LITTLE
    return [r for r in rows if words & set(_plain(r.text).split())]


def _question(rows: list[Said], hints: list[Said]) -> Found:
    if not rows:
        return Found(ask="There is no sentence in the video.")
    few = tuple(hints if 0 < len(hints) <= SHOWN else rows if not hints and len(rows) <= SHOWN else ())
    name = lambda r: f"sentence {r.n}" + (f", “{_short(r.text)}”" if r.text else "")  # noqa: E731
    if len(few) == 1:
        return Found(ask=f"Do you mean {name(few[0])}? Then say “remove sentence {few[0].n}”.", options=few)
    if few:
        listed = "; ".join(name(r) for r in few)
        return Found(ask=f"Which one do you mean: {listed}? Say for example “remove sentence {few[0].n}”.", options=few)
    ways = f"“remove sentence 3” (the video has {len(rows)}), “remove the last sentence”, or “remove the sentence” with its words in quotation marks"
    return Found(ask=f"Which sentence do you mean? Say it like this: {ways}.")
