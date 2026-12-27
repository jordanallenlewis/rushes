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
_VERB = r"(?:remove|delete|drop|cut(?: out)?|lose|get rid of|(?:take|leave|throw) out)"
_APART = r"(?:cut|take|leave|throw)"  # "take the last sentence out"
_NOUN = r"(?:sentence|line|phrase)"  # one thing somebody says
_VAGUE = r"(?:part|bit)"  # a sentence, a piece or a chapter: always asked about
_ORD = rf"(?:\d+(?:st|nd|rd|th)|{'|'.join(_NTH)})"
_LAST = r"(?:very )?(?:last|final)"
_VIDEO = r"(?: (?:of|in|from) (?:the|this|my) (?:(?:whole|finished|final|entire) )?(?:video|film|movie|edit))?"
_WHICH = (
    ("back", rf"the (?P<n>{_ORD})[ -](?:(?:to|from)(?: the)?[ -])?last {_NOUN}{_VIDEO}"),
    ("back", rf"the (?P<n>next)[ -]to(?: the)?[ -]last {_NOUN}{_VIDEO}|the penultimate {_NOUN}{_VIDEO}"),
    ("last", rf"the {_LAST} {_NOUN}{_VIDEO}"),
    ("nth", rf"the (?:very )?(?P<n>{_ORD}) {_NOUN}{_VIDEO}"),
    ("nth", rf"(?:the )?{_NOUN} (?:number |no\.? ?|#)?(?P<n>\d+|{'|'.join(_COUNT)}){_VIDEO}"),
    ("previous", rf"the (?:previous|prior|preceding) {_NOUN}|the {_NOUN} before(?: (?:this|that|it)(?: one)?)?"),
    ("next", rf"the (?:next|following) {_NOUN}|the {_NOUN} after(?: (?:this|that|it)(?: one)?)?"),
    ("words", rf"(?:the )?{_NOUN}(?: (?:that (?:says|goes|reads)|which says|saying|with))?:? [\"“](?P<said>[^\"“”]+)[\"”]"),
    ("whole", r"[\"“](?P<said>[^\"“”]*\s[^\"“”]*)[\"”]"),  # words alone: only when they are the whole sentence
)
_ASK = r"(?:(?:please|kindly),? )?(?:(?:can|could|would|will) you (?:please )?)?"
_WAYS = (rf"{_ASK}{_VERB} (?:{{0}})", rf"{_ASK}{_APART} (?:{{0}}) out")
_NAMED = [(kind, re.compile(way.format(which))) for kind, which in _WHICH for way in _WAYS]

# "this" and its kind: what the playhead stands for
_HERE = re.compile(
    rf"\b(?:{_VERB}|{_APART}|need) (?:this|that|it|here|the (?:whole |entire )?(?:{_NOUN}|{_VAGUE}))\b"
    rf"|^{_VERB}$|(?:^|\b(?:this|that|it|{_NOUN}|{_VAGUE})\b.*)\bunnecessary\b"
)
# a word that says which one, so the request is not (only) about the one on screen
_PLACE = re.compile(
    rf"\b(?:first|{_LAST}|previous|prior|preceding|next|following|opening|closing|middle|penultimate|other|both|all|every|each"
    rf"|before|after|above|below|earlier|later|{'|'.join(_NTH[2:])}|\d+(?:st|nd|rd|th))\b"
    rf"|\bsecond (?:{_NOUN}|{_VAGUE}|one|to|last)|\b(?:{_NOUN}|{_VAGUE})s\b"
    rf"|\b(?:{_NOUN}|{_VAGUE}) (?:(?:number |no\.? ?|#)?(?:\d+|{'|'.join(_COUNT)})|about|on|where|when|which|who|with|without"
    rf"|containing|saying|mentioning|starting|ending|between|until|at \d|that (?:says|starts|begins|ends|goes|reads))\b"
    rf"|\b(?:this|that) about\b"
)
_QUOTE = re.compile(r"[\"“]([^\"“”]*\s[^\"“”]*)[\"”]")
_THING = re.compile(rf"\b(?:{_NOUN}|{_VAGUE})s?\b")
_CUTS = re.compile(rf"\b{_VERB}\b|\b{_APART}\b.* out\b|\bunnecessary\b|\bneed\b")
_STARTS = re.compile(rf"{_ASK}(?:{_VERB}|{_APART})\b")
_LITTLE = frozenset(
    "a an the this that it of in on at to and or is are was i you we my me please about where when which who with says said saying"
    " sentence sentences line lines phrase part parts bit bits one video remove delete drop cut lose get rid take leave throw out"
    " first second third last final next previous before after not no can could would will your from for so just all".split()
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
    s = re.sub(r"[.!?]+$", "", s).strip()
    return re.sub(r",? (?:please|thanks|thank you|now)$", "", s)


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


def points_here(text: str) -> bool:
    """Whether a request to cut is about what is on screen: "cut this", "remove the sentence", "we don't need that"."""
    s = normal(text)
    return bool(_HERE.search(s)) and not _PLACE.search(s) and not _QUOTE.search(s)


def names_one(text: str) -> bool:
    """Whether a request to cut or to put back says which sentence it means: not the one on screen."""
    s = normal(text)
    if _QUOTE.search(s) or (_THING.search(s) and _PLACE.search(s)):
        return True
    return bool(_THING.search(s) and _CUTS.search(s)) and not points_here(s)  # "cut the boring sentence"


def asks_to_cut(text: str) -> bool:
    """Whether the request opens as one to cut something ("could you take out ...")."""
    return bool(_STARTS.match(normal(text)))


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
    q = _question(rows, _hints(s, rows))
    if rows and re.search(rf"\b(?:{_NOUN}|{_VAGUE})s\b| and ", _QUOTE.sub("", s)):
        return Found(ask=f"Say it for one sentence at a time. {q.ask}", options=q.options)
    return q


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
    at += [int(x) for x in re.findall(r"\b(\d{1,6})(?:st|nd|rd|th)?\b", s) if 1 <= int(x) <= last]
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
