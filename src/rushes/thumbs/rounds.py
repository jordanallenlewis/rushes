"""Look at finished thumbnails as a list of videos shows them, name what is wrong, and make them better (#1143).

`look` measures a thumbnail at 168 pixels wide (and its letters at 120) and names its faults in plain words. `improve` goes
round after round: for the faults it finds, it tries the changes that could repair them, or a change that could make a good
picture stronger, and keeps one only when it wins a blind comparison against what was there. A thumbnail that keeps a
serious fault starts again from the next idea. `passes` is the bar: what still has a serious fault is not shown.

The comparison (`prefer`) gets two pictures in a random order and never which one is new. The measurements decide. A model
that can see may add its verdict and its faults, only when the person has allowed pictures to be sent (the same setting as
the judge, ``thumbnails.judge.send_frames``, or the disclosure of the service they chose).

Invariants:
- A change is kept only when it wins, and what a round did is written down. Test: tests/test_thumbs_rounds.py::test_a_change_is_kept_only_when_it_wins
- A thumbnail with a serious fault starts again from another idea, or is not shown. Test: tests/test_thumbs_rounds.py::test_a_thumbnail_that_stays_bad_starts_again_or_is_left_out
- The comparison does not know which picture is the new one. Test: tests/test_thumbs_rounds.py::test_the_comparison_is_blind
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from PIL import Image

from .draw import CORNER, Drawn, draw, feed
from .meaning import turning
from .offer import MOSTLY, difference
from .score import spectral_residual, text_contrast

ROUNDS = 4
TRIES = 4  # changes tried for one thumbnail in one round
SMALL = (640, 360)  # the size a round draws at
BAR = 0.5  # the least a shown thumbnail reaches
MARGIN = 0.012  # a lead smaller than this is no win
LEAST_PX = {168: (8.5, 5.2), 120: (6.0, 3.7)}  # the tallest line and the smallest one, in pixels of that width

# name -> (what a person reads, whether it keeps a thumbnail from being shown)
FAULTS: dict[str, tuple[str, bool]] = {
    "small_words": ("the words are too small to read in a list of videos", True),
    "pale_words": ("the words do not stand out from what is behind them", True),
    "busy_ground": ("what lies behind the words is restless", False),
    "words_on_face": ("the words cover the face", True),
    "words_on_subject": ("the words lie on what the picture is about", False),
    "words_in_corner": ("words stand where the length of the video is shown", True),
    "words_cut": ("the words run off the picture", True),
    "small_subject": ("the subject is small", False),
    "small_face": ("the face is small", False),
    "cut_head": ("the head is cut off", True),
    "nothing_stands_out": ("nothing in the picture draws the eye", False),
    "grey": ("the picture is grey", True),
    "flat": ("the picture has little light and shade", False),
    "too_dark": ("the picture is too dark", True),
    "rough_edge": ("the edge of the cut-out person is not clean", True),
    "looks_the_same": ("it looks like another thumbnail of this video", True),
    "empty": ("a large part of the picture is empty", False),
}
COST = {name: 0.34 if hard else 0.1 for name, (_say, hard) in FAULTS.items()} | {"words_on_subject": 0.18}


@dataclass
class Look:
    """What was seen on a thumbnail."""

    faults: list[str]
    marks: dict[str, float]
    score: float

    @property
    def serious(self) -> list[str]:
        return [name for name in self.faults if FAULTS[name][1]]

    def said(self) -> list[str]:
        return [FAULTS[name][0] for name in self.faults]


@dataclass
class Card:
    """One thumbnail while it is made."""

    idea: dict
    design: dict
    drawn: Drawn
    look: Look
    history: list[dict] = field(default_factory=list)


def _line_heights(drawn: Drawn, width: int) -> list[float]:
    scale = width / drawn.image.width
    return [(box[3] - box[1]) * scale for box in drawn.metrics.get("ink") or []]


def _share(box: tuple[float, float, float, float] | None, size: tuple[int, int]) -> float:
    if box is None:
        return 0.0
    w = min(box[2], size[0]) - max(box[0], 0)
    h = min(box[3], size[1]) - max(box[1], 0)
    return max(0.0, w) * max(0.0, h) / (size[0] * size[1])


OTHER_LAYOUT = 0.3  # two layouts with other words are apart already: less of the picture has to differ


def look(drawn: Drawn, beside: list[Drawn] | None = None, edge: float | None = None) -> Look:
    """What a viewer would find wrong with a thumbnail in a list, ``beside`` the others of the same video. ``edge``: the
    measured halo of a cut-out."""
    width, height = drawn.image.size
    tile = np.asarray(feed(drawn.image, 168))
    big = np.asarray(drawn.image.resize((320, round(320 * height / width)), Image.Resampling.BOX))
    gray = cv2.cvtColor(tile, cv2.COLOR_RGB2GRAY).astype(np.float32)
    lab = cv2.cvtColor(tile.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    screen = "panel" in drawn.metrics or bool(drawn.metrics.get("screens"))
    faults: list[str] = []
    marks: dict[str, float] = {}

    if drawn.lines:
        ink = drawn.metrics["ink"]
        for at, (tall, small) in LEAST_PX.items():
            heights = _line_heights(drawn, at)
            if max(heights) < tall or min(heights) < small:
                faults.append("small_words")
            if at == 168:
                marks["words"] = float(np.clip(max(heights) / 24, 0, 1)) * 0.6 + float(np.clip(min(heights) / 10, 0, 1)) * 0.4
        tiles = [cv2.resize(line, (320, big.shape[0]), interpolation=cv2.INTER_AREA) for line in drawn.lines]
        contrast = min(float(text_contrast(big, line) or 0.0) for line in tiles)
        marks["contrast"] = float(np.clip((contrast - 1.5) / 5, 0, 1))
        if contrast < 3.0:
            faults.append("pale_words")
        ground = _ground(gray, ink, drawn, width)
        marks["calm"] = float(np.clip(1 - ground / 42, 0, 1))
        if ground > 34:
            faults.append("busy_ground")
        if float(drawn.metrics.get("hides") or 0) > 0.24:
            faults.append("words_on_subject")
        if any(x1 > CORNER[0] * width and y1 > CORNER[1] * height for _x0, _y0, x1, y1 in ink):
            faults.append("words_in_corner")
        if any(x0 < 0.02 * width or y0 < 0.02 * height or x1 > 0.985 * width or y1 > 0.98 * height for x0, y0, x1, y1 in ink):
            faults.append("words_cut")
        if drawn.face is not None:
            x0, y0, x1, y1 = (round(v) for v in drawn.face)
            inside = drawn.text[max(0, y0) : max(0, y1), max(0, x0) : max(0, x1)]
            if inside.size and float((inside > 0.4).mean()) > 0.015:
                faults.append("words_on_face")
    else:
        marks["words"] = marks["contrast"] = marks["calm"] = 0.62  # no words: neither good nor bad in itself

    if drawn.face is not None:
        tall = (drawn.face[3] - drawn.face[1]) / height
        marks["subject"] = float(np.clip(1 - abs(tall - 0.52) / 0.42, 0, 1))
        if tall < 0.27:
            faults.append("small_face")
        if drawn.face[1] < -0.02 * height or drawn.face[0] < -0.03 * width or drawn.face[2] > 1.03 * width:
            faults.append("cut_head")
    else:
        area = _share(drawn.subject, (width, height)) if not screen else 0.32
        marks["subject"] = float(np.clip(area / 0.34, 0, 1)) * (1 - 0.35 * float(np.clip((area - 0.62) / 0.3, 0, 1)))
        if area < 0.09:
            faults.append("small_subject")

    found = spectral_residual(big)
    focus = np.zeros(big.shape[:2], np.float32)
    for box in [
        drawn.subject,
        drawn.face,
        *(drawn.metrics.get("ink") or []),
        drawn.metrics.get("panel"),
        *(drawn.metrics.get("halves") or []),
    ]:
        if box:
            x0, y0, x1, y1 = (round(v * 320 / width) for v in box)
            focus[max(0, y0) : max(0, y1), max(0, x0) : max(0, x1)] = 1
    marks["focal"] = float(np.clip(float((found * focus).sum() / max(float(found.sum()), 1e-6)) / 0.75, 0, 1))
    if marks["focal"] < 0.4:
        faults.append("nothing_stands_out")

    # the picture without its letters: white words on a dull frame do not make it bright
    bare = cv2.resize(drawn.text, (tile.shape[1], tile.shape[0]), interpolation=cv2.INTER_AREA) < 0.1
    seen = lab[bare] if bare.any() else lab.reshape(-1, 3)
    low, high = (float(v) for v in np.percentile(seen[:, 0], (5, 95)))
    marks["light"] = float(np.clip((high - low) / 68, 0, 1))
    if high - low < 34:
        faults.append("flat")
    if not screen and (high < 42 or float(np.median(seen[:, 0])) < 7 and high < 60):
        faults.append("too_dark")
    colour = float(np.percentile(np.hypot(seen[:, 1], seen[:, 2]), 90))
    marks["colour"] = float(np.clip(colour / 46, 0, 1))
    if (
        colour < 11 and high - low < 60 and not screen and drawn.face is None
    ):  # strong light and shade carry a picture without colour
        faults.append("grey")
    even = cv2.blur(np.abs(cv2.Laplacian(gray, cv2.CV_32F)), (15, 15)) < 1.2
    # how much of the picture the words needed turned down: a strong photo stays a strong photo
    marks["untouched"] = 1.0 - (float(drawn.metrics.get("ground_amount") or 0) if drawn.metrics.get("ground") == "dark" else 0.0)
    marks["filled"] = float(np.clip(1.35 - float(even.mean()), 0, 1))
    if float(even.mean()) > 0.72 and not drawn.lines:
        faults.append("empty")

    if edge is not None and edge > 3.0:
        faults.append("rough_edge")
    if beside:
        found_apart = [(difference(drawn.image, other.image), other) for other in beside]
        marks["own"] = float(np.clip(min(value for value, _other in found_apart) / 0.8, 0, 1))
        if any(value < _must_differ(drawn, other) for value, other in found_apart):
            faults.append("looks_the_same")
    weights = {
        "words": 0.2,
        "contrast": 0.13,
        "calm": 0.08,
        "subject": 0.17,
        "focal": 0.12,
        "light": 0.12,
        "colour": 0.11,
        "filled": 0.07,
        "untouched": 0.12,
    }
    total = sum(weights[name] * marks[name] for name in weights) / sum(weights.values())
    faults = list(dict.fromkeys(faults))
    return Look(
        faults, {name: round(value, 3) for name, value in marks.items()}, round(total - sum(COST[name] for name in faults), 4)
    )


def _must_differ(one: Drawn, other: Drawn) -> float:
    """How much of two thumbnails must differ. Two without words are only told apart by their picture."""
    same = one.metrics.get("format") == other.metrics.get("format") or not one.lines or not other.lines
    return MOSTLY if same else OTHER_LAYOUT


def _ground(gray: np.ndarray, ink: list[list[float]], drawn: Drawn, width: int) -> float:
    """How restless the picture is right around the letters (0 to 255): the spread without the letters themselves."""
    scale = 168 / width
    text = cv2.resize(drawn.text, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_AREA)
    near = np.zeros(gray.shape, bool)
    for x0, y0, x1, y1 in ink:
        near[max(0, round(y0 * scale) - 2) : round(y1 * scale) + 2, max(0, round(x0 * scale) - 2) : round(x1 * scale) + 2] = True
    around = near & (cv2.dilate(text, np.ones((3, 3), np.uint8)) < 0.05)
    return float(gray[around].std()) if around.sum() > 20 else 0.0


def repairs(card: Card) -> list[tuple[str, dict]]:
    """Changes that could help: ``(why, what changes in the design)``. First those for the faults that were seen, then what
    could make a good picture stronger."""
    design, faults = card.design, card.look.faults
    share, words = float(design.get("share") or 1.0), float(design.get("type") or 1.0)
    side = design.get("side") or "left"
    other = "right" if side == "left" else "left"
    out: list[tuple[str, dict]] = []

    def add(why: str, **change: Any) -> None:
        if all(change != seen for _why, seen in out) and any(design.get(name) != value for name, value in change.items()):
            out.append((why, change))

    for name in faults:
        if name == "small_words":
            if design.get("after") and design.get("before") and not any(map(turning, str(design["before"]).split())):
                add(name, before="")
            add(name, share=round(share * 0.88, 3))
            add(name, side=other)
            add(name, type=round(words * 1.15, 3))
        elif name in ("pale_words", "busy_ground"):
            add(name, ground=round(float(design.get("ground") or 0) + 0.18, 2))
            add(name, side=other)
        elif name == "words_on_subject":
            add(name, side=other)
            add(name, share=round(share * 0.8, 3))
            add(name, picture=int(design.get("picture") or 0) + 1)
        elif name == "words_on_face":
            add(name, side=other)
            add(name, share=round(share * 0.85, 3))
        elif name in ("words_in_corner", "words_cut"):
            add(name, type=round(words * 0.86, 3))
        elif name in ("small_subject", "small_face", "nothing_stands_out", "empty"):
            add(name, share=round(share * 1.22, 3))
        elif name == "cut_head":
            add(name, share=round(share * 0.84, 3))
        elif name == "rough_edge":
            add(name, over=False)
            add(name, plain=True)
        elif name in ("too_dark", "flat", "grey"):
            add(name, picture=int(design.get("picture") or 0) + 1)
        elif name == "looks_the_same":
            if any(picture.get("kind") == "screen" for picture in design["pictures"][:1]):
                add(name, paper="colour")
            add(name, side=other)
            add(name, picture=int(design.get("picture") or 0) + 1)
    if not card.look.serious:
        better = "to make it stronger"
        if design["format"] not in ("contrast", "before_after"):
            add(better, side=other)
        add(better, share=round(share * 1.14, 3))
        add(better, share=round(share * 0.88, 3))
        if design.get("words"):
            add(better, type=round(words * 1.12, 3))
        if len(design["pictures"]) > 1 and design["pictures"][0].get("cutout") and not design.get("over"):
            add(better, over=True)
        add(better, picture=int(design.get("picture") or 0) + 1)
    return out


def prefer(one: Look, other: Look, rng: random.Random, eyes: Callable[[bool], str | None] | None = None) -> bool:
    """Whether ``one`` wins against ``other``. They are compared as A and B in a random order; ``eyes(swapped)`` is a model
    that sees both and answers "A", "B" or nothing. It never lets a picture with a serious fault win over one without."""
    swapped = rng.random() < 0.5
    a, b = (other, one) if swapped else (one, other)
    lead = a.score - b.score
    winner = "A" if lead > MARGIN else "B" if lead < -MARGIN else None
    if bool(a.serious) != bool(b.serious):
        winner = "B" if a.serious else "A"
    elif eyes is not None and (said := eyes(swapped)) in ("A", "B"):
        winner = said
    if winner is None:
        return False  # what is there stays
    return (winner == "A") != swapped


def passes(seen: Look) -> bool:
    return not seen.serious and seen.score >= BAR


Make = Callable[[dict, dict], dict | None]  # (idea, design) -> the design with its pictures, None when there is none


def start(
    idea: dict, design: dict, size: tuple[int, int], beside: list[Drawn], edge: Callable[[dict, Drawn], float | None]
) -> Card:
    drawn = draw(design, size)
    return Card(idea, design, drawn, look(drawn, beside, edge(design, drawn)))


def improve(
    cards: list[Card],
    waiting: list[dict],
    make: Make,
    *,
    size: tuple[int, int] = SMALL,
    rounds: int = ROUNDS,
    seed: int = 0,
    edge: Callable[[dict, Drawn], float | None] = lambda _design, _drawn: None,
    eyes: Callable[[Card, Card, bool], str | None] | None = None,
    seen_faults: Callable[[list[Card]], list[list[str]]] | None = None,
    stop: Callable[[], bool] = lambda: False,
    fits: Callable[[dict, list[Card]], bool] = lambda _idea, _others: True,
) -> list[dict]:
    """Make every card better in place, round after round, and say what was done. ``waiting``: ideas to start again from.
    ``make`` gives a design its pictures. ``seen_faults``: faults a model names. ``stop``: when the time is up."""
    rng = random.Random(seed)
    log: list[dict] = []
    settled: set[int] = set()
    for number in range(1, rounds + 1):
        if len(settled) == len(cards) or stop():
            break
        if seen_faults is not None:
            for card, names in zip(cards, seen_faults(cards), strict=True):
                more = [name for name in names if name in FAULTS and name not in card.look.faults and not FAULTS[name][1]]
                card.look = Look(
                    [*card.look.faults, *more], card.look.marks, round(card.look.score - sum(COST[n] for n in more), 4)
                )
        for place, card in enumerate(cards):
            if place in settled or stop():
                continue
            others = [other for index, other in enumerate(cards) if index != place]
            beside = [other.drawn for other in others]
            card.look = _again(card, beside, edge)
            before = card
            row: dict[str, Any] = {
                "round": number,
                "candidate": place + 1,
                "faults": card.look.said(),
                "score": card.look.score,
                "tried": [],
            }
            for why, change in repairs(card)[:TRIES]:
                design = make(card.idea, {**before.design, **change})
                if design is None:
                    continue
                trial = start(card.idea, design, size, beside, edge)
                see = None if eyes is None else (lambda swapped, new=trial, old=card: eyes(new, old, swapped))
                won = prefer(trial.look, card.look, rng, see)
                said = FAULTS[why][0] if why in FAULTS else why
                row["tried"].append({"for": said, "change": change, "score": trial.look.score, "won": won})
                if won:
                    card = trial
            nothing_helped = not any(try_["won"] for try_ in row["tried"])
            if card.look.serious and number >= 2 or nothing_helped and (not passes(card.look) or card.look.faults):
                sound = passes(card.look)  # then only an idea without any fault may take its place
                fresh = _restart(cards, place, waiting, make, size, beside, edge, fits, rng, flawless=sound)
                if fresh is not None:
                    row["started_again"] = {
                        "because": card.look.said() or ["it is weaker than the bar"],
                        "idea": fresh.idea["id"],
                    }
                    card = fresh
            if card is before:
                settled.add(place)  # the same again would end the same, until another thumbnail changes
            else:
                settled = {index for index in settled if passes(cards[index].look)}
            row["score_after"] = card.look.score
            card.history = [*before.history, row]
            cards[place] = card
            log.append(row)
    for place, card in enumerate(cards):  # the others changed since
        card.look = _again(card, [other.drawn for index, other in enumerate(cards) if index != place], edge)
    return log


def _again(card: Card, beside: list[Drawn], edge: Callable[[dict, Drawn], float | None]) -> Look:
    """The look of a card beside the others as they are now; what only a model saw stays."""
    now = look(card.drawn, beside, edge(card.design, card.drawn))
    kept = [name for name in card.look.faults if name not in now.faults and name in ("flat", "nothing_stands_out", "busy_ground")]
    return Look([*now.faults, *kept], now.marks, round(now.score - sum(COST[name] for name in kept), 4)) if kept else now


def _flawless(card, ideas, waiting, make, size, beside, edge, rng) -> Card | None:  # noqa: ANN001
    """The first of ``ideas`` that shows no fault at all and wins against ``card``."""
    for idea in ideas:
        design = make(idea, {"format": idea["format"]})
        if design is None:
            continue
        fresh = start(idea, design, size, beside, edge)
        if not fresh.look.faults and prefer(fresh.look, card.look, rng):
            waiting.remove(idea)
            return fresh
    return None


def _restart(cards, place, waiting, make, size, beside, edge, fits, rng, *, flawless=False) -> Card | None:  # noqa: ANN001
    """The first waiting idea that beats what is there. The ones that were tried are gone."""
    others = [card for index, card in enumerate(cards) if index != place]
    if flawless:  # looked at without using them up: they may be needed for a worse thumbnail
        return _flawless(
            cards[place], [idea for idea in waiting if fits(idea, others)][:3], waiting, make, size, beside, edge, rng
        )
    for tried in range(len(waiting)):
        if tried >= 5:
            break
        at = next((k for k, idea in enumerate(waiting) if fits(idea, others)), None)
        if at is None:
            return None
        idea = waiting.pop(at)
        design = make(idea, {"format": idea["format"]})
        if design is None:
            continue
        fresh = start(idea, design, size, beside, edge)
        if prefer(fresh.look, cards[place].look, rng):
            return fresh
    return None
