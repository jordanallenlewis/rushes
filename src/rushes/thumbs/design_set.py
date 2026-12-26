"""A set of thumbnails from ideas: written, compared, looked at cheaply, drawn, improved in rounds, and held to a bar.

The stage (`rushes.stages.thumbnails`) gives a `Workshop`: what the recording offers (`formats.Material`) and the two things
only it can do, taking a frame out of the recording and cutting a person out. `make_set` then goes from cheap to costly:

1. ideas in words, compared blind (`rushes.thumbs.ideas`);
2. small drafts of the best ideas, without any cut-out, looked at as a list of videos shows them;
3. the ones that are chosen get their cut-outs;
4. rounds of repairs on small drafts (`rushes.thumbs.rounds`);
5. the bar, and only what passes is drawn at full size.

`remake` changes one thumbnail: other words, another frame, another layout or another idea. It touches nothing else.

Invariants:
- Drafts need no cut-out, and only chosen people are cut out. Test: tests/test_thumbs_formats_stage.py::test_cheap_looks_come_first
- Every step says how long it took. Test: tests/test_thumbs_formats_stage.py::test_every_step_says_how_long_it_took
- What fails the bar is left out, and one is always made. Test: tests/test_thumbs_formats_stage.py::test_what_fails_the_bar_is_not_shown
- A frame a person chose is never exchanged. Test: tests/test_thumbs_formats_change.py::test_the_frame_a_person_chose_stays
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from . import ideas as thinking
from . import rounds as rounds_module
from .draw import Drawn, draw, subject_box
from .formats import BY_ID, Material, supported
from .rounds import Card, Look, improve, look, passes, start

DRAFT = (480, 270)
PAIRS = ("contrast", "before_after")  # layouts of two pictures
DRAFTS = 10  # ideas that are drawn small
WAITING = 8  # ideas kept for a thumbnail that has to start again
PEOPLE_FIRST = ("number", "statement", "callout", "episode", "chart")  # layouts that a speaker carries


@dataclass
class Workshop:
    """What the stage lends: ``grab(shot)`` gives the file of a frame, ``cut(shot)`` the file of the person cut out of it (None
    when that cannot be done), ``cleared(text)`` whether words may be shown."""

    material: Material
    grab: Callable[[dict], Path]
    cut: Callable[[dict], Path | None]
    cleared: Callable[[str], bool]
    accent: str = "auto"
    first: dict | None = None  # the frame that a person chose for the first thumbnail
    words: str = ""  # the words that a person gave to all of them
    eyes: Callable[[Card, Card, bool], str | None] | None = None
    seen_faults: Callable[[list[Card]], list[list[str]]] | None = None
    told: Callable[[float, str], None] = lambda _fraction, _what: None
    size: tuple[int, int] = (1280, 720)
    seconds: float = 90.0  # the rounds stop starting new work after this
    cuts: dict[str, Path | None] = field(default_factory=dict)

    def small(self, size: tuple[int, int]) -> tuple[int, int]:
        """``size`` with the proportions of the finished thumbnail."""
        return size[0], max(8, round(size[0] * self.size[1] / self.size[0]))


def _screens(shots: list[dict]) -> list[dict]:
    return [shot for shot in shots if shot.get("kind") == "screen"]


def _name(shot: dict) -> str:
    return str(shot.get("still") or f"{shot.get('file', '')}@{float(shot['t']):.3f}")


def cut_out(shop: Workshop, shot: dict) -> Path | None:
    """The person of a shot, cut out once and kept."""
    name = _name(shot)
    if name not in shop.cuts:
        shop.cuts[name] = shop.cut(shot)
    return shop.cuts[name]


def picture_of(shop: Workshop, shot: dict, *, cut: bool) -> dict:
    """The part of a design that names a frame: its file, what counts in it, and the cut-out when there is one."""
    path = shop.grab(shot)
    out: dict[str, Any] = {"path": str(path), "kind": shot.get("kind") or "thing", "t": shot.get("t")}
    if shot.get("face"):
        out["face"] = [float(v) for v in shot["face"]]
        out["focus"] = out["face"]
    elif shot.get("focus"):
        out["focus"] = [float(v) for v in shot["focus"]]
    else:
        from .draw import read  # noqa: PLC0415

        out["focus"] = list(subject_box(read(path)))
    if cut and out["kind"] == "person":
        made = cut_out(shop, shot)
        if made is not None:
            out["cutout"] = str(made)
    return out


def _apart(shot: dict, at: float | None) -> float:
    """Seconds between a moment and the time a shot stands in the video."""
    if at is None or shot.get("t") is None:
        return 6.0
    a, b = shot.get("span") or (shot["t"], shot["t"])
    return max(0.0, float(a) - at, at - float(b))


def _parts(text: str) -> set[str]:
    return {part for part in re.findall(r"[^\W_]+", text.lower().replace(",", "")) if len(part) > 3 or part.isdigit()}


def line_of(shot: dict, *said: str) -> list[float] | None:
    """The line of a recorded screen that shows what is said: the one that shares most with the words, numbers first."""
    best: tuple[float, list[float]] | None = None
    for text, _sure, box in shot.get("lines") or []:
        shown = _parts(str(text))
        value = 0.0
        for weight, words in zip((3.0, 1.0), said, strict=False):
            both = shown & _parts(words)
            value += weight * (2 * sum(part.isdigit() for part in both) + sum(not part.isdigit() for part in both))
        value *= 0.6 + min(1.0, float(box[3]) * 12)  # large on the screen is large on the thumbnail
        if value and (best is None or value > best[0]):
            best = value, [float(v) for v in box]
    return best[1] if best else None


def nearest(
    shots: list[dict], at: float | None, leave: dict | None = None, said: str = "", *, strong: float = 1.0, close: float = 1.0
) -> list[dict]:
    """Shots by how well they carry something said at ``at``: shown while it is said, strong, and a screen on which the very
    words can be read before all. ``strong`` and ``close``: how much each counts."""
    pool = [shot for shot in shots if shot is not leave]
    numbers = {part for part in _parts(said) if part.isdigit()}

    def reads(shot: dict) -> float:
        shown = set().union(*(_parts(str(line[0])) for line in shot.get("lines") or []))
        return 1.5 if numbers and numbers <= shown else 0.0

    def value(shot: dict) -> float:
        away = _apart(shot, at)
        return reads(shot) + min(1.0, float(shot.get("strength") or 0) * 1.4) * strong - (0.4 * (away > 0) + away / 6) * close

    return sorted(pool, key=lambda shot: -value(shot))


def _about(shots: list[dict], at: float | None) -> list[dict]:
    """The shots that are shown while something is said, or all of them when there is none: other words need another picture."""
    return [shot for shot in shots if _apart(shot, at) < 0.5] or shots


HOT = frozenset("hot burning burn burns fire flame heat melts boils".split())
COLD = frozenset("cold frozen freezing icy ice snow frost freeze freezes".split())
APART = 6.0  # how much warmer or lighter (CIELAB) one of two pictures must be to stand for its word


def _fits_words(words: list[str], one: dict, other: dict, idea: dict) -> bool:
    """Whether each of two opposing words stands on the picture it is about. Heat and light can be seen; everything else has
    to be shown while it is said, or be written on the screen. In doubt the pair is not drawn: "ice" on a fire is worse
    than no idea."""
    first, second = (word.lower() for word in words[:2])
    warm, light = ([shot.get(name) for shot in (one, other)] for name in ("warm", "light"))
    if first in HOT | COLD and second in HOT | COLD and None not in warm:
        return (warm[0] - warm[1]) * (1 if first in HOT else -1) > APART
    if "dark" in (first, second) and None not in light:
        return (light[1] - light[0]) * (1 if first == "dark" else -1) > APART
    if any(c.isdigit() for c in first + second) and all(line_of(shot, word) for shot, word in ((one, first), (other, second))):
        return True
    return _apart(one, idea.get("at")) < 0.5 and _apart(other, idea.get("second")) < 0.5


def options(material: Material, idea: dict, turn: int = 0) -> list[list[dict]]:
    """The pictures an idea can be drawn with, best first: each a list of one or two shots. ``turn``: the number of the
    thumbnail, so that two of them do not begin with the same frame of the speaker."""
    shots, people, kind = material.shots, material.people, idea["format"]
    if kind == "before_after":
        return [[shots[a], shots[b]] for a, b in ([idea["pair"]] if idea.get("pair") else material.pairs)]
    if kind == "contrast":
        every = [*shots, *people]
        out = []
        how = {"strong": 0.3, "close": 2.0}  # each word needs the picture it is about, more than a pretty one
        for one in nearest(every, idea.get("at"), said=idea["words"][0], **how):
            others = nearest(every, idea.get("second"), leave=one, said=idea["words"][1], **how)
            out += [[one, other] for other in others if _fits_words(idea["words"], one, other, idea)]
        return out[:4]
    if idea.get("shot") is not None:
        return [[shots[idea["shot"]]]]
    if idea.get("person") is not None:
        return [[people[idea["person"]]]]
    things = _about(nearest(shots, idea.get("at"), said=" ".join(idea["words"])), idea.get("at"))
    turned = [people[(turn + k) % len(people)] for k in range(len(people))] if people else []
    behind = things[:1] if things and things[0].get("kind") != "screen" else []
    with_people = [[person, *behind] for person in turned]
    alone = [[thing] for thing in things if thing.get("strength") is None or float(thing["strength"]) >= 0.1] or [
        [t] for t in things
    ]
    if kind in PEOPLE_FIRST or kind == "object" and not shots:
        near = [row for row in alone if _apart(row[0], idea.get("at")) < 0.5 and row[0] in _screens(shots)]
        return [*near, *with_people, *(row for row in alone if row not in near)]
    return [*alone, *with_people]


class _Maker:
    """Gives a design its pictures. ``cut``: whether people may be cut out yet."""

    def __init__(self, shop: Workshop, *, cut: bool):
        self.shop, self.cut = shop, cut
        self.fixed: dict[str, dict] = {}  # idea id: the frame a person chose for it
        self.turn: dict[str, int] = {}

    def __call__(self, idea: dict, design: dict) -> dict | None:
        chosen = self.fixed.get(str(idea.get("id")))
        number = int(design.get("picture") or 0)
        if chosen is not None:
            if number:
                return None
            rows = [[chosen]]
        else:
            rows = options(self.shop.material, idea, self.turn.get(str(idea.get("id")), 0))
        if not 0 <= number < min(len(rows), 6):
            return None
        out = {
            "side": "left",
            "accent": self.shop.accent,
            **_words_of(idea),
            **design,
            "format": idea["format"],
            "picture": number,
        }
        cut = self.cut and not out.get("plain")
        out["pictures"] = [picture_of(self.shop, shot, cut=cut) for shot in rows[number]]
        for place, (shot, picture) in enumerate(zip(rows[number], out["pictures"], strict=True)):
            if picture["kind"] != "screen":
                continue
            words = idea["words"][place] if idea["format"] == "contrast" and place < 2 else " ".join(idea["words"])
            found = idea.get("box") or line_of(shot, words, str(idea.get("quote") or ""))
            picture["focus"] = list(found or picture["focus"])
        if out.get("over") and not (out["pictures"][0].get("cutout") and len(out["pictures"]) > 1):
            return None if design.get("over") else {**out, "over": False}
        return out


def _words_of(idea: dict) -> dict:
    """What a design says: the parts of an idea that are drawn."""
    names = ("words", "figure", "unit", "before", "after", "mark", "number", "values", "exact")
    return {name: idea[name] for name in names if idea.get(name) is not None}


def _edge(design: dict, drawn: Drawn) -> float | None:
    return drawn.metrics.get("edge_halo")


def _strength(material: Material, idea: dict) -> float:
    rows = options(material, idea)
    if not rows:
        return 0.0
    values = [
        1.0 if shot.get("kind") == "person" and shot.get("face") else float(shot.get("strength") or 0.2) / 0.6 for shot in rows[0]
    ]
    return min(1.0, sum(values) / len(values))


def exact_ideas(material: Material, text: str) -> list[dict]:
    """The words a person gave to every thumbnail, as they are, in the layouts that carry any words."""
    words = text.split()
    many = max(3, len(material.people) + len(material.shots))
    kinds = ["statement", "object", *["statement"] * many]
    rows = []
    for index, kind in enumerate(kinds[: many + 2]):
        rows.append(
            {
                "id": f"i{index + 1}",
                "format": kind,
                "words": words,
                "quote": "",
                "at": None,
                "by": "person",
                "exact": True,
                "spread": index,
                "wins": float(-index),
            }
        )
    return [{**row, "promise": f"“{text}”: your own words"} for row in rows]


def wanted_formats(setting: Any) -> tuple[str, ...] | None:
    """The layouts a person named in ``thumbnails.formats``; None for ``auto``."""
    names = [setting] if isinstance(setting, str) else list(setting or [])
    named = tuple(dict.fromkeys(name for name in names if name in BY_ID))
    return named or None


def make_set(shop: Workshop, cfg: dict[str, Any], count: int, setting: Any = "auto") -> dict:
    """The thumbnails of a recording: ``cards`` that pass, every idea, what each layout needs, what the rounds did, what was
    left out and why, and the seconds of each step."""
    steps: dict[str, float] = {}
    clock = time.monotonic()

    def done(name: str) -> None:
        nonlocal clock
        now = time.monotonic()
        steps[name] = steps.get(name, 0.0) + now - clock
        clock = now

    material, attempts = shop.material, []
    allowed = wanted = wanted_formats(setting)
    if shop.words:
        found = exact_ideas(material, shop.words)
        fits = supported(material, found)
        ranked, allowed = found, None
    else:
        can = lambda idea: shop.cleared(" ".join(idea["words"])) and bool(options(material, idea))  # noqa: E731
        found, attempts = thinking.write(cfg, material, can=can)
        fits = supported(material, found)
        found = [idea for idea in found if fits[idea["format"]]["fits"]]
        ranked = thinking.numbered(thinking.shortlist(thinking.compare(found, [_strength(material, idea) for idea in found])))
    done("ideas")
    shop.told(0.1, f"comparing {len(ranked)} ideas")

    maker = _Maker(shop, cut=False)
    drafts = _drafts(shop, maker, ranked, allowed, count)
    done("drafts")
    shop.told(0.35, "choosing the ideas")
    order = sorted(drafts, key=lambda row: -row[1])
    for idea, value in order:
        idea["value"] = round(value, 3)
        idea["shows"] = _main_picture(material, idea)
        idea["speaker"] = any(rows and rows[0][0].get("kind") == "person" for rows in [options(material, idea)])
    pool = [idea for idea, _value in order]
    pool += [idea for idea in ranked if not any(idea is other for other in pool)]
    chosen = _chosen(shop, pool, count, allowed)
    waiting = [idea for idea in pool if not any(idea is other for other in chosen)]
    # a person who named the layouts gets no other one in their place
    waiting = [idea for idea in waiting if wanted is None or idea["format"] in wanted][:WAITING]

    maker = _Maker(shop, cut=True)
    cards: list[Card] = []
    sides = ("left", "right", "left")
    if shop.first is not None and chosen:
        best = next((i for i, idea in enumerate(chosen) if idea["format"] not in PAIRS), None)
        if best is not None:
            chosen.insert(0, chosen.pop(best))
        else:  # their own frame is never half of a pair
            alone = {"id": "i0", "format": "cinematic", "words": [], "quote": "", "at": None, "by": "person"}
            single = next((idea for idea in waiting if idea["format"] not in PAIRS), None)
            waiting = [idea for idea in waiting if idea is not single]
            chosen[0] = single or {**alone, "promise": thinking.promise(alone)}
        maker.fixed[chosen[0]["id"]] = shop.first
    for idea in ranked:
        maker.turn[idea["id"]] = 0
    speaking = 0
    for place, idea in enumerate(chosen):
        maker.turn[idea["id"]] = int(idea.get("spread", speaking))
        speaking += 1
        design = maker(idea, {"side": sides[place % 3], "picture": _unused(shop, maker, idea, cards)})
        if design is not None:
            cards.append(start(idea, design, shop.small(rounds_module.SMALL), [card.drawn for card in cards], _edge))
    done("cutout")
    shop.told(0.55, "improving the thumbnails")

    began = time.monotonic()
    log = improve(
        cards,
        waiting,
        maker,
        size=shop.small(rounds_module.SMALL),
        edge=_edge,
        eyes=shop.eyes,
        seen_faults=shop.seen_faults,
        stop=lambda: time.monotonic() - began > shop.seconds,
        fits=lambda idea, others: _differs(idea, others),
    )
    done("rounds")
    shop.told(0.85, "drawing the finished thumbnails")

    left_out: list[dict] = []
    finished: list[Card] = []
    for card in cards:
        ready = _finish(shop, card, finished)
        spare = [idea for idea in waiting if _differs(idea, [*finished, *(c for c in cards if c is not card)])][:3]
        while not passes(ready.look) and spare and not _is_first(shop, maker, card):
            idea = spare.pop(0)
            waiting.remove(idea)
            design = maker(idea, {"side": "left"})
            if design is None:
                continue
            other = _finish(shop, start(idea, design, shop.small(rounds_module.SMALL), [], _edge), finished)
            if passes(other.look):
                log.append(
                    {
                        "round": "bar",
                        "candidate": len(finished) + 1,
                        "faults": ready.look.said(),
                        "score": ready.look.score,
                        "tried": [],
                        "started_again": {"because": ready.look.said() or ["it is weaker than the bar"], "idea": idea["id"]},
                        "score_after": other.look.score,
                    }
                )
                ready = other
        if passes(ready.look) or _is_first(shop, maker, ready):
            finished.append(ready)
        else:
            why = ready.look.said()[0] if ready.look.faults else "it is weaker than the others"
            left_out.append({"idea": ready.idea["id"], "why": why, "card": ready})
    if not finished and left_out:  # one is always made: the best there is, and it says what is wrong with it
        best = max(left_out, key=lambda row: row["card"].look.score)
        left_out.remove(best)
        finished.append(best["card"])
    if shop.first is None:
        finished.sort(key=lambda card: -card.look.score - 0.004 * float(card.idea.get("wins") or 0))
    done("finish")
    same = len({card.idea["format"] for card in finished})
    return {
        "cards": finished,
        "ideas": ranked,
        "formats": fits,
        "rounds": log,
        "left_out": [{"idea": row["idea"], "why": row["why"]} for row in left_out],
        "steps": {name: round(value, 3) for name, value in steps.items()},
        "attempts": attempts,
        "few_formats": wanted is None and same < min(count, len(finished)),
        "unfit": [name for name in wanted or () if not fits.get(name, {}).get("fits")],
    }


def _drafts(
    shop: Workshop, maker: _Maker, ranked: list[dict], allowed: tuple[str, ...] | None, count: int
) -> list[tuple[dict, float]]:
    """The best ideas drawn small, each with the value of its idea and of what is seen. No more than three of a layout."""
    pool: list[dict] = []
    if allowed is not None and sum(idea["format"] in allowed for idea in ranked) < count:
        allowed = None  # others fill the places
    for idea in ranked:
        if allowed is not None and idea["format"] not in allowed:
            continue
        if sum(other["format"] == idea["format"] for other in pool) < 3 and len(pool) < max(DRAFTS, 2 * count):
            pool.append(idea)
    most = max((float(idea.get("wins") or 0) for idea in ranked), default=1.0) or 1.0
    out = []
    for idea in pool:
        design = maker(idea, {"side": "left"})
        if design is None:
            continue
        seen = look(draw(design, shop.small(DRAFT)))
        stray = 0.4 * (1 - float(idea.get("about", 1.0)))  # a line that could stand on any video
        out.append((idea, 0.5 * float(idea.get("wins") or 0) / most + seen.score - stray))
    return out


def _chosen(shop: Workshop, pool: list[dict], count: int, allowed: tuple[str, ...] | None) -> list[dict]:
    if shop.words:
        return pool[:count]
    return thinking.choose(pool, count, allowed)


def _main_picture(material: Material, idea: dict) -> float | None:
    """The moment of the picture an idea is drawn with first; none for two pictures side by side."""
    rows = options(material, idea)
    return (
        None
        if not rows or idea["format"] in ("contrast", "before_after") or rows[0][0].get("kind") == "person"
        else rows[0][0].get("t")
    )


def _unused(shop: Workshop, maker: _Maker, idea: dict, cards: list[Card]) -> int:
    """The first of an idea's pictures that no thumbnail shows yet: the same frame twice is one choice less."""
    if str(idea.get("id")) in maker.fixed:
        return 0
    shown = {
        picture.get("t")
        for card in cards
        for picture in card.design["pictures"][: 2 if card.idea["format"] in ("contrast", "before_after") else 1]
    }
    rows = options(shop.material, idea, maker.turn.get(str(idea.get("id")), 0))[:4]
    single = idea["format"] not in ("contrast", "before_after")
    for number, row in enumerate(rows):
        fits = not idea["words"] or row[0].get("kind") == "person" or idea.get("at") is None or _apart(row[0], idea["at"]) < 0.5
        if single and fits and row[0].get("t") not in shown and float(row[0].get("strength") or 0) >= 0.2:
            return number
    return 0


def _differs(idea: dict, others: list[Card]) -> bool:
    """Whether an idea is another promise than the ones that are shown, in another layout when there still is one."""
    if any(
        thinking.alike(idea, card.idea) or not idea["words"] and thinking.same_picture(idea, card.idea) for card in others
    ) and not idea.get("exact"):
        return False
    return not any(
        idea["format"] == card.idea["format"] and (not idea["words"]) == (not card.idea["words"]) for card in others
    ) or idea.get("exact", False)


def _is_first(shop: Workshop, maker: _Maker, card: Card) -> bool:
    return shop.first is not None and str(card.idea.get("id")) in maker.fixed


def _finish(shop: Workshop, card: Card, beside: list[Card]) -> Card:
    """The card at full size, looked at again: a rough edge shows only there."""
    images = [other.drawn for other in beside]
    done = start(card.idea, card.design, shop.size, images, _edge)
    if "rough_edge" in done.look.faults:
        for change in ({"over": False}, {"over": False, "plain": True}):
            again = {**card.design, **change}
            if change.get("plain"):
                again["pictures"] = [{k: v for k, v in picture.items() if k != "cutout"} for picture in again["pictures"]]
            other = start(card.idea, again, shop.size, images, _edge)
            if "rough_edge" not in other.look.faults and not other.look.serious:
                done = other
                break
    done.history = card.history
    return done


# -- one thumbnail again ------------------------------------------------------------------------------------------------
def words_for(kind: str, text: str) -> dict:
    """The words a person typed, as they are, in a layout: its own when it can carry them, else a statement."""
    parts = [part.split() for part in re.split(r"\s+/\s+", text.strip())]
    halves = kind in ("contrast", "before_after")  # one side / the other side
    words = [word for part in parts for word in part] if halves else text.split()
    if halves and len(parts) == 2:
        return {"format": kind, "words": [" ".join(part) for part in parts], "exact": True}
    if halves and len(words) == 2:
        return {"format": kind, "words": words, "exact": True}
    if kind == "number" and (at := next((i for i, word in enumerate(words) if any(c.isdigit() for c in word)), None)) is not None:
        if len(words) <= 7:
            before, after = " ".join(words[:at]), " ".join(words[at + 1 :])
            return {
                "format": kind,
                "words": words,
                "figure": words[at],
                "unit": "",
                "before": before,
                "after": after,
                "exact": True,
            }
    if kind in ("callout", "object", "detail", "episode", "chart") and len(words) <= {"callout": 3}.get(kind, 5):
        return {"format": kind, "words": words, "exact": True}
    return {"format": "statement", "words": words, "exact": True}


def remake(
    shop: Workshop, card: dict, change: dict, ideas: list[dict], shown: list[dict] | None = None
) -> tuple[Card | None, list[str]]:
    """One thumbnail again. ``card``: its ``idea`` and ``design`` as they were kept. ``change``: ``text``, ``format``, ``idea``
    (an id of ``ideas``) or ``shot`` (a frame). ``shown``: the ideas of the other thumbnails, which it must not repeat. Returns the card, and why something could not be done."""
    said: list[str] = []
    idea, design = dict(card["idea"]), dict(card["design"])
    keep = {
        name: design[name]
        for name in ("side", "share", "type", "ground", "over", "depth", "paper")
        if design.get(name) is not None
    }
    frame = change.get("shot")
    if change.get("idea"):
        found = next((row for row in ideas if row["id"] == change["idea"]), None)
        if found is None:
            said.append("this idea is not one of this video")
        else:
            idea, keep = dict(found), {"side": design.get("side") or "left"}
    if (kind := change.get("format")) and kind != idea["format"]:
        found = _as_format(idea, kind, ideas, shop.material, shown or [])
        if found is None:
            fits = supported(shop.material, ideas)[kind]
            why = "the ideas for it are on the other thumbnails" if fits["fits"] else fits["why"]
            said.append(f"this thumbnail cannot have the layout “{BY_ID[kind].name}”: {why}")
        else:
            if (
                kind != "cinematic"
                and not change.get("text")
                and not (found["words"] == idea["words"] or thinking.alike(found, idea))
            ):
                now = f"“{' '.join(found['words'])}”" if found["words"] else "a picture without words"
                said.append(f"its words do not fit the layout “{BY_ID[kind].name}”: it shows another idea, {now}")
            idea, keep = found, {"side": design.get("side") or "left"}
    if change.get("text"):
        typed = words_for(idea["format"], change["text"])
        idea = {
            **{k: idea.get(k) for k in ("id", "at", "second", "pair", "shot", "person", "box", "number", "values")},
            **typed,
            "quote": "",
            "by": "person",
            "promise": f"“{change['text']}”: your own words",
        }
    maker = _Maker(shop, cut=True)
    changed_layout = bool(change.get("idea") or change.get("format"))
    if frame is not None and idea["format"] in ("contrast", "before_after"):
        made = design if not changed_layout else maker(idea, keep)
        if made is None:
            return None, [*said, "no picture of the recording fits this layout"]
        pictures = _one_side(made["pictures"], picture_of(shop, frame, cut=False), idea["format"])
        return _with_pictures(shop, idea, {**keep, "pictures": pictures, "accent": made.get("accent", "auto")}), said
    if frame is not None:
        idea = {key: value for key, value in idea.items() if key not in ("shot", "person", "box")}
        maker.fixed[str(idea.get("id"))] = frame
    elif not changed_layout and idea["format"] in (design["format"], "statement"):  # the pictures it has
        return _with_pictures(shop, idea, {**keep, "pictures": design["pictures"], "accent": design.get("accent", "auto")}), said
    made = maker(idea, keep) or maker(idea, {key: value for key, value in keep.items() if key != "over"})
    if made is None:
        return None, [*said, "no picture of the recording fits this layout"]
    return _best_of(shop, idea, made), said


def _one_side(pictures: list[dict], new: dict, kind: str) -> list[dict]:
    """Two pictures with a person's own frame in the place of the one that is nearer to it in time. What was before stays on
    the left."""
    if new.get("t") is None or any(picture.get("t") is None for picture in pictures[:2]):
        return [new, *pictures[1:]]
    away = [abs(float(picture["t"]) - float(new["t"])) for picture in pictures[:2]]
    out = [new if place == away.index(min(away)) else picture for place, picture in enumerate(pictures[:2])]
    return sorted(out, key=lambda picture: float(picture["t"])) if kind == "before_after" else out


def _with_pictures(shop: Workshop, idea: dict, design: dict) -> Card:
    pictures = design["pictures"]
    if idea["format"] not in ("contrast", "before_after"):
        pictures = pictures[: 2 if pictures[0].get("kind") == "person" else 1]  # a second one is only what is behind a person
    return _best_of(shop, idea, {**design, **_words_of(idea), "format": idea["format"], "pictures": pictures})


def _best_of(shop: Workshop, idea: dict, design: dict) -> Card:
    """The design as it is, or with one repair when that takes a serious fault away. A person's picture and words stay."""
    card = start(idea, design, shop.size, [], _edge)
    if not card.look.serious:
        return card
    for change in (
        {"side": "right" if design.get("side") != "right" else "left"},
        {"share": 0.85 * float(design.get("share") or 1)},
        {"ground": 0.2},
    ):
        other = start(idea, {**design, **change}, shop.size, [], _edge)
        if len(other.look.serious) < len(card.look.serious):
            card = other
        if not card.look.serious:
            break
    return card


def _as_format(idea: dict, kind: str, ideas: list[dict], material: Material, shown: list[dict]) -> dict | None:
    """The same promise in another layout when its words fit there, else the best idea that has this layout and that no other
    thumbnail shows."""
    spec, words = BY_ID[kind], idea["words"]
    same = next((row for row in ideas if row["format"] == kind and thinking.alike(row, idea)), None)
    if same is not None:
        return dict(same)
    single = kind in ("statement", "object", "callout")
    if single and words and spec.words[0] <= len(words) <= spec.words[1] and idea["format"] != "contrast":
        more = {"mark": thinking.strongest(words)} if kind == "statement" else {}
        return {
            **{k: v for k, v in idea.items() if k not in ("figure", "unit", "before", "after", "mark")},
            "format": kind,
            **more,
        }
    if kind == "cinematic":
        return {
            **{k: idea.get(k) for k in ("id", "at", "shot", "person")},
            "format": kind,
            "words": [],
            "quote": "",
            "by": "person",
            "promise": "the picture alone",
        }
    free = (row for row in ideas if row["format"] == kind and not any(thinking.same(row, other) for other in shown))
    found = next((row for row in free if options(material, row)), None)
    return dict(found) if found else None


def layouts_for(material: Material, ideas: list[dict]) -> list[dict]:
    """The layouts that a person can choose in the studio for this recording, each with its name."""
    fits = supported(material, ideas)
    return [
        {"id": spec.id, "name": spec.name, "shows": spec.shows}
        for spec in BY_ID.values()
        if spec.id != "staged"
        and (spec.id == "cinematic" or fits[spec.id]["fits"] and any(idea["format"] == spec.id for idea in ideas))
    ]


def silent(image: Image.Image) -> Look:
    """The look of a picture that is not a design (a staged scene), on the same scale."""
    import numpy as np  # noqa: PLC0415

    drawn = Drawn(image, "", np.zeros((image.height, image.width), np.float32), [], None, None, {})
    return look(drawn)
