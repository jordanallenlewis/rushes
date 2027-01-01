"""Scenes by rule (#1048): which stretch of the words is worth drawing, and what is drawn for it. No model.

`scene_for` reads one stretch: places make a map, values with years a chart, everything else a chain in which each thing
comes out of the last. `choose` tries every stretch of whole sentences and keeps the best ones that do not touch.

Invariants:
- Words that name nothing to draw get no scene. Test: tests/test_scenes_plan.py::test_plain_talk_gets_no_scene
- What the rules make always passes the check. Test: tests/test_scenes_plan.py::test_a_planned_scene_is_sound
- A chart has no value below zero, and leaves none out. Test: tests/test_scenes_plan.py::test_a_value_below_zero_is_no_column
- A chart is drawn at an ordinary pace of speech, not only when it is hurried.
  Test: tests/test_scenes_plan.py::test_a_chart_is_found_at_an_ordinary_pace
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from . import say as Y
from .doc import MANY, ROW, opens

BETWEEN_S = 0.26  # two changes are at least this far apart
ROOM_S = 0.7  # and this far when a picture has to leave for the next one
MIN_S, MAX_S = 3.9, 24.0
QUIET_S = 4.5  # a longer time without a change is dull
PACE_S, BAR_PACE_S = 1.9, 4.2  # a change this often keeps a scene alive; every value of a chart has a sentence of its own
HOLD_S = 0.9  # the last picture stays at least this long after its last change
ENOUGH = 3.2  # what a scene must be worth
INTO = {"into", "become", "becomes", "became", "turns", "turn", "turned"}


@dataclass
class Scene:
    t0: float
    t1: float
    i0: int  # its first word
    i1: int
    doc: dict
    worth: float = 0.0
    why: str = ""
    notes: list[str] = field(default_factory=list)
    entry: str = ""  # of the row it was written in, for whoever asked for it


class _Chain:
    def __init__(self, words: Sequence[Y.Word]):
        self.words = words
        self.objects: dict[str, dict] = {}
        self.steps: list[dict] = []
        self.stage: list[tuple[str, str]] = []  # (object, pictogram)
        self.crowd: dict[str, int] = {}
        self.worth = 0.0

    def t(self, i: int) -> float:
        return self.words[i].t0

    def free(self, i: int) -> bool:
        return not self.steps or self.t(i) - self.t(self.steps[-1]["word"]) >= BETWEEN_S

    def later(self, i: int, most: int = 6) -> int | None:
        """The first word from ``i`` on that is far enough from the last change."""
        return next((k for k in range(i, min(len(self.words), i + most)) if self.free(k)), None)

    def name(self, icon: str) -> str:
        base = icon.replace("-", "_")[:20]
        k = 1
        while (id_ := base if k == 1 else f"{base}_{k}") in self.objects:
            k += 1
        self.objects[id_] = {"icon": icon}
        return id_

    def step(self, word: int, do: str, of: str, worth: float, **more: Any) -> None:
        self.steps.append({"word": word, "do": do, "of": of, **{k: v for k, v in more.items() if v is not None}})
        self.worth += worth

    def bring(self, icon: str, word: int, label: tuple[int, int] | None, alone: bool = False) -> str | None:
        """``icon`` on the stage, coming out of the last one; its object, or None when there is no time for it."""
        if self.stage and self.stage[-1][1] == icon:
            return self.stage[-1][0]
        if (at := self.later(word, 2)) is None:
            return None
        if len(self.stage) >= ROW and self.t(at) - self.t(self.steps[-1]["word"]) < ROOM_S:
            return None
        ref = list(label) if label else None
        if not self.stage:
            id_ = self.name(icon)
            self.step(at, "show", id_, 0.8, label=ref)
            self.stage = [(id_, icon)]
            return id_
        last, old = self.stage[-1]
        id_ = self.name(icon)
        here = not any(Y.stops(w.text) for w in self.words[self.steps[-1]["word"] : at])
        if Y.linked(self.words, at, old):  # the words say one leads to the other
            if alone or {Y.bare(w.text) for w in self.words[max(0, at - 5) : at]} & INTO:
                self.step(at, "become", id_, 1.0, label=ref, **{"from": last})
                self.stage[-1] = (id_, icon)
            else:
                self.step(at, "next", id_, 0.9, label=ref, **{"from": last})
                self.stage = [*self.stage, (id_, icon)][-ROW:]
        elif here and not alone:
            self.step(at, "beside", id_, 0.8, label=ref)
            self.stage = [*self.stage, (id_, icon)][-ROW:]
        else:
            self.step(at, "fresh", id_, 0.8, label=ref)
            self.stage = [(id_, icon)]
        return id_

    # -- one thing that was said
    def thing(self, x: Y.Thing) -> None:
        if any(icon == x.icon for _, icon in self.stage):
            return
        self.bring(x.icon, x.i, Y.phrase(self.words, x))

    def amount(self, x: Y.Amount) -> None:
        if x.below:
            return  # the scene has no way to show it, and would show another number
        number, label = [x.i0, x.i1], list(x.label) if x.label else None
        if x.icon and x.size >= 2 and x.size == int(x.size):
            id_ = self.bring(x.icon, x.i0, None, alone=x.size >= MANY)
            if id_ is None or (at := self.later(x.i1 if x.i1 > x.i0 else x.noun)) is None:
                return
            if x.size >= MANY:
                self.stage = [(id_, x.icon)]
            self.crowd[id_] = int(x.size)
            self.step(at, "count", id_, 1.4, number=number, label=label)
        elif x.format["after"].startswith("%") and not x.label:
            return  # a share of what?
        elif (
            self.stage
            and Y.speaks_of(self.words, x.i0, self.stage[-1][1])
            and self.about(x)
            and (at := self.later(x.i0)) is not None
        ):
            self.number(x, self.stage[-1][0], at, label)
        return None

    def about(self, x: Y.Amount) -> bool:
        """Whether a number says something about the picture that is there: it is money, a share, a measure or a time, or
        what that has ("a violin has four strings"). "Two onions" beside an egg would be wrong."""
        if x.format["before"].strip("~<") or x.format["after"].strip("+"):
            return True
        if not x.label:
            return False
        said = {Y.bare(w.text) for w in self.words[x.label[0] : x.label[1] + 1]}
        return bool(said & Y.UNITS) or Y.bare(self.words[max(0, x.i0 - 1)].text) in ("has", "have", "with")

    def number(self, x: Y.Amount, id_: str, at: int, label: list[int] | None) -> None:
        self.step(at, "number", id_, 1.1, number=[x.i0, x.i1], label=label)

    def share(self, x: Y.Share) -> None:
        if not x.icon:
            return
        id_ = self.bring(x.icon, x.i0, None)
        at = self.later(x.at) if id_ else None
        if id_ is None or at is None:
            return
        self.step(at, "count", id_, 0.0, number=[x.i0, x.i1])
        k = self.later(max(at + 1, x.label[1] if x.label else at + 1))
        if k is None:
            self.steps.pop()
            return
        self.crowd[id_] = x.whole
        self.step(k, "share", id_, 2.4, number=[x.i0, x.i1], label=list(x.label) if x.label else None)


def scene_for(words: Sequence[Y.Word]) -> tuple[dict, float, str] | None:
    """A document for these words, what it is worth and why; None when they name too little."""
    seen = Y.found(words)
    places = [x for x in seen if isinstance(x, Y.Place)]
    if len({p.name for p in places}) >= 2:
        return _map(words, seen, places)
    if (chart := _values(words, seen)) is not None:
        return _chart(words, seen, chart)
    c = _Chain(words)
    for x in seen:
        if isinstance(x, Y.Thing):
            c.thing(x)
        elif isinstance(x, Y.Amount):
            c.amount(x)
        elif isinstance(x, Y.Share):
            c.share(x)
    if len(c.steps) < 3 or not any(s["do"] in ("count", "number", "share") for s in c.steps):
        if len({s["of"] for s in c.steps}) < 3:
            return None
    return {"objects": c.objects, "steps": c.steps}, c.worth, "things that come out of each other"


def _map(words: Sequence[Y.Word], seen: list, places: list[Y.Place]) -> tuple[dict, float, str] | None:
    c = _Chain(words)
    for x in seen:  # who travels: the last thing named before the first place
        if isinstance(x, Y.Thing) and x.i < places[0].i:
            c.objects, c.steps, c.stage, c.worth = {}, [], [], 0.0
            c.bring(x.icon, x.i, None)
    c.objects["map"] = {"kind": "map"}
    done: set[str] = set()
    for x in seen:
        if isinstance(x, Y.Place) and x.name not in done and c.free(x.i):
            c.step(x.i, "map" if not done else "place", "map", 1.3, place=[x.i, x.j])
            done.add(x.name)
        elif (
            isinstance(x, Y.Amount)
            and not x.below
            and len(done) >= 2
            and (at := c.later(x.i0)) is not None
            and (x.label or x.format["after"])
        ):
            done_ = [c.t(s["word"]) for s in c.steps if s["do"] == "number"]
            if not done_ or (len(done_) < 2 and c.t(at) - done_[-1] > 1.6):
                c.step(at, "number", "map", 1.1, number=[x.i0, x.i1], label=list(x.label) if x.label else None)
    if len(done) < 2:
        return None
    return {"objects": c.objects, "steps": c.steps}, c.worth, "places in a row"


def _values(words: Sequence[Y.Word], seen: list) -> list[tuple[Y.Year, Y.Amount]] | None:
    rows: list[tuple[Y.Year, Y.Amount]] = []
    if any(isinstance(x, Y.Amount) and x.below for x in seen) or _hidden(words, seen):
        return None  # its columns stand on zero, and a chart without that value would hide it
    year = None
    for x in seen:
        if isinstance(x, Y.Year):
            if rows and rows[-1][1].i1 < x.i0 and year is None and not any(Y.ends(w.text) for w in words[rows[-1][1].i1 : x.i0]):
                pass  # "4 percent in 2010": the year of the value before it is taken below
            year = x
        elif isinstance(x, Y.Amount) and year is not None:
            rows.append((year, x))
            year = None
    if len(rows) < 2 or len({unit(a) for _, a in rows}) != 1:
        return None
    if len({Y.single(Y.bare(words[a.noun if a.noun >= 0 else a.label[0]].text)) for _, a in rows if a.label}) > 1:
        return None  # five men and then eight ships
    if Y.subject(words, rows[0][1]) is None:
        return None  # values of what?
    if len({y.value for y, _ in rows}) != len(rows) or len(rows) > 6 or max(a.size for _, a in rows) <= 0:
        return None
    return rows


def _hidden(words: Sequence[Y.Word], seen: list) -> bool:
    """Whether a value was said that no column can show: "$-17", "minus one in ten", "point five"."""
    read = {i for x in seen if isinstance(x, Y.Amount) for i in range(x.i0, x.i1 + 1)}
    if any(Y._of_a_point(words, i) and Y._figure(words, i) for i in range(len(words))):
        return True
    return any(
        Y._below(words, i, i)
        for i, w in enumerate(words)
        if i not in read and (Y._share(words, i) or any(c.isdigit() for c in w.text))
    )


def unit(a: Y.Amount) -> str:
    before, after = a.format["before"].strip("~"), a.format["after"].strip("+")
    if before or after == "¢":
        return "money"
    return after if after == "%" else "things"


def _chart(words: Sequence[Y.Word], seen: list, rows: list[tuple[Y.Year, Y.Amount]]) -> tuple[dict, float, str]:
    c = _Chain(words)
    first = next((x for x in seen if isinstance(x, Y.Thing) and x.i < rows[0][1].i0), None)
    if first:
        c.bring(first.icon, first.i, None)
    c.objects["chart"] = {"kind": "chart"}
    for y, a in rows:
        if (at := c.later(a.i0, 1)) is not None:
            c.step(at, "bar", "chart", 1.4, number=[a.i0, a.i1], label=[y.i0, y.i1])
    return {"objects": c.objects, "steps": c.steps}, c.worth, "values over the years"


def _finish(got: tuple[dict, float, str], words: Sequence[Y.Word], i0: int, end: float) -> Scene | None:
    doc, worth, why = got
    steps = doc["steps"]
    if not steps:
        return None
    ts = [words[k].t0 for k in (opens(doc, words), *(s["word"] for s in steps))]
    t0, t1 = ts[0], end  # it opens on the word of its first picture, never on an empty stage
    longest = max([b - a for a, b in zip(ts, ts[1:])] or [0.0])
    if not MIN_S <= t1 - t0 <= MAX_S or longest > QUIET_S + 1.5:
        return None
    chart = steps[-1]["do"] == "bar"
    worth -= 0.5 * max(0.0, longest - (QUIET_S if chart else 3.0)) + 0.35 * max(0.0, t1 - ts[-1] - 3.5)
    worth -= 0.12 * max(0.0, (t1 - t0) - (BAR_PACE_S if chart else PACE_S) * len(steps))
    return Scene(t0, t1, i0, i0 + len(words) - 1, doc, round(worth, 2), why)


def scene_of(doc: dict, words: Sequence[Y.Word], i0: int, i1: int, why: str) -> Scene:
    """A document written by someone else, on words ``i0..i1``."""
    first, last = (words[i0 + k].t0 for k in (opens(doc, words[i0 : i1 + 1]), doc["steps"][-1]["word"]))
    return Scene(first, max(words[i1].t1 + 0.1, last + HOLD_S), i0, i1, doc, 0.0, why)


@Y.word_cache()
def choose(
    words: Sequence[Y.Word], most: int = 3, apart: float = 8.0, enough: float = ENOUGH, busy: Sequence[tuple[float, float]] = ()
) -> list[Scene]:
    """The best scenes of a video, in time order: at most ``most``, ``apart`` seconds between them, none over ``busy``
    stretches (where something else already fills the frame)."""
    from . import doc as D  # noqa: PLC0415

    ends = [k for k, w in enumerate(words) if Y.stops(w.text) or k == len(words) - 1]
    starts = [0, *[k + 1 for k in ends[:-1]]]
    tried: list[Scene] = []
    for a, i in enumerate(starts):
        for j in ends[a:]:
            if words[j].t1 - words[i].t0 > MAX_S:
                break
            part = words[i : j + 1]
            got = scene_for(part)
            if got is None:
                continue
            end = words[j].t1
            nxt = words[j + 1].t0 if j + 1 < len(words) else end + HOLD_S
            last = part[got[0]["steps"][-1]["word"]].t0
            s = _finish(got, part, i, min(max(end + 0.1, last + HOLD_S), max(end, nxt)))
            if s is None or s.worth < enough or any(s.t0 < q and p < s.t1 for p, q in busy) or D.problems(s.doc, part):
                continue
            tried.append(s)
    out: list[Scene] = []
    for s in sorted(tried, key=lambda s: (-s.worth, s.t0)):
        if len(out) < most and all(s.t1 + apart <= o.t0 or o.t1 + apart <= s.t0 for o in out):
            out.append(s)
    return sorted(out, key=lambda s: s.t0)
