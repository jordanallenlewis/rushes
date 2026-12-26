"""Plain things a side has more or less of, and that say nothing about which one is better.

A judge that only goes by one of them (the brighter one, the longer one, the one with more cuts) can agree with itself,
find many of the spoiled copies and still know nothing about taste. So the known pairs are measured: for every plain thing
in which the real pairs differ there have to be pairs whose spoiled side has clearly more of it, and pairs whose spoiled
side has clearly less. Who goes by it alone prefers a spoiled side there. ``unproven`` names what is left open. And there are
pairs in which both sides have the same of everything here, and one of them is nonsense: whatever rule somebody makes of
these numbers, also "neither much nor little of it", it finds nothing there.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .views import JOINS, Side, Storyboard, _no_picture

ALIKE = 6  # known pairs whose sides are the same in every plain thing; more than half have to be found
TRAPS = 2  # known pairs for each plain thing and direction, where there can be that many


@dataclass(frozen=True)
class Thing:
    more: str  # what a side with more of it is
    less: str
    clear: float  # a difference that everybody notices: this much
    share: float = 0.0  # and this share of the larger one
    seen: bool = False  # only somebody who sees the pictures knows it


THINGS = {
    "light": Thing("brighter", "darker", 0.07, seen=True),
    "lights": Thing("higher in its lights", "duller in its lights", 0.05, seen=True),
    "shadows": Thing("milky in its shadows", "deeper in its shadows", 0.04, seen=True),
    "contrast": Thing("harder in contrast", "softer in contrast", 0.04, seen=True),
    "colour": Thing("more colourful", "paler", 0.05, seen=True),
    "red": Thing("redder", "less red", 0.02, seen=True),
    "green": Thing("greener", "less green", 0.02, seen=True),
    "blue": Thing("bluer", "less blue", 0.02, seen=True),
    "detail": Thing("fuller of detail", "emptier", 0.008, 0.2, seen=True),
    "light above": Thing("lighter at the top", "lighter at the bottom", 0.06, seen=True),
    "light left": Thing("lighter at the left", "lighter at the right", 0.05, seen=True),
    "detail above": Thing("fuller of detail at the top", "fuller of detail at the bottom", 0.012, seen=True),
    "detail left": Thing("fuller of detail at the left", "fuller of detail at the right", 0.01, seen=True),
    "pictures": Thing("larger as a set", "smaller as a set", 1),
    "seconds": Thing("longer", "shorter", 2, 0.12),
    "parts": Thing("cut more often", "cut less often", 1, 0.12),
    "words": Thing("fuller of words", "shorter in words", 3, 0.12),
    "pace": Thing("faster", "slower", 0.3, 0.2),
    "part seconds": Thing("made of longer parts", "made of shorter parts", 0.5, 0.2),
    "part words": Thing("made of longer lines", "made of shorter lines", 1, 0.2),
    "screen words": Thing("fuller of words on the screen", "emptier of words on the screen", 2, 0.2),
    "effects": Thing("fuller of effects", "plainer in effects", 1, 0.2),
    "views": Thing("shown in more different pictures", "shown in fewer different pictures", 1, 0.12),
}


def _of_pictures(pictures: Iterable[Image.Image]) -> dict[str, float]:
    rows = []
    for im in pictures:
        small = np.asarray(im.convert("RGB").resize((320, 180), Image.Resampling.BOX), float) / 255
        light = small @ (0.299, 0.587, 0.114)
        means = small.mean((0, 1))
        detail = np.zeros_like(light)
        detail[1:] += np.abs(np.diff(light, axis=0))
        detail[:, 1:] += np.abs(np.diff(light, axis=1))
        rows.append([
            light.mean(), *np.percentile(light, (98, 2)), light.std(), (small.max(2) - small.min(2)).mean(), *(means / max(means.sum(), 0.03)),
            detail.mean(), *(x for of in (light, detail) for x in (of[:90].mean() - of[90:].mean(), of[:, :160].mean() - of[:, 160:].mean())),
        ])  # fmt: skip
    names = (
        "light",
        "lights",
        "shadows",
        "contrast",
        "colour",
        "red",
        "green",
        "blue",
        "detail",
        "light above",
        "light left",
        "detail above",
        "detail left",
    )
    return dict(zip(names, np.mean(rows, axis=0).tolist(), strict=True))


def measure(side: Side) -> dict[str, float]:
    """How much of every plain thing a side has."""
    if not isinstance(side, Storyboard):
        return _of_pictures(side.pictures) | {"pictures": len(side.pictures)}
    parts, seconds = len(side.parts), sum(p.seconds for p in side.parts)
    words = sum(len(p.heard.split()) for p in side.parts)
    pictures = [pic for p in side.parts for pic in p.pictures]
    drawn = {id(pic): pic or _no_picture() for pic in pictures}  # a picture shown twice is measured once
    one = {k: _of_pictures([im]) for k, im in drawn.items()}
    shown = [one[id(pic)] for pic in pictures]
    return {k: sum(row[k] for row in shown) / len(shown) for k in shown[0]} | {
        "seconds": seconds,
        "parts": parts,
        "words": words,
        "pace": words / max(seconds, 0.1),
        "part seconds": seconds / parts,
        "part words": words / parts,
        "screen words": sum(len(p.words.split()) for p in side.parts),
        "effects": sum((p.join in JOINS.values()) + ("the picture moves in" in p.seen) for p in side.parts),
        "views": len({p.seen for p in side.parts}),
    }


def differ(a: dict[str, float], b: dict[str, float], how_clear: float = 1.0) -> list[str]:
    """What ``a`` clearly has more of (``+light``) or less of (``-light``) than ``b``."""
    out = []
    for name, thing in THINGS.items():
        if name in a and name in b:
            least = how_clear * max(thing.clear, thing.share * max(abs(a[name]), abs(b[name])))
            if abs(a[name] - b[name]) >= least:
                out.append(("+" if a[name] > b[name] else "-") + name)
    return out


PLACES = {"light above", "light left", "detail above", "detail left"}


def alike(a: dict[str, float], b: dict[str, float]) -> bool:
    """Both sides have the same of every plain thing. What lies where in a picture does not count here: it is another place
    in every picture that is turned, so that needs known pairs in both directions. A small difference is enough here."""
    return not {d[1:] for d in differ(a, b, 0.25)} - PLACES


def told(sign: str) -> str:
    thing = THINGS[sign[1:]]
    return thing.more if sign[0] == "+" else thing.less


def of_all_winners(pairs: list[dict]) -> list[str]:
    """What every winner has more of, or less of, than the side it won against; nothing when only a few were decided."""
    won = [p for p in pairs if not p.get("known") and p.get("outcome") in ("new", "old") and "differ" in p]
    flip = {"+": "-", "-": "+"}
    rows = [{s if p["outcome"] == "new" else flip[s[0]] + s[1:] for s in p["differ"]} for p in won]
    return sorted(set.intersection(*rows)) if len(rows) >= 5 else []


def needed(pairs: list[dict]) -> set[str]:
    """Everything a judge could go by in the real pairs, in both directions. A small difference is enough here."""
    return {s + d[1:] for p in pairs if not p.get("known") and not p.get("settled") for d in p.get("differ", ()) for s in "+-"}


def unproven(pairs: list[dict], pictures: bool = True) -> list[str]:
    """The plain things the judge may still go by: in no known pair did it find the worse side although that one had more
    of it. ``pictures``: whether it was shown them; what it cannot see, it cannot go by. A thing that no spoiled copy can
    have more of is left to the pairs in which both sides have the same of everything, when there are any."""
    known = [p for p in pairs if p["expect"] == "new"]
    found = {t for p in known if p.get("outcome") == "new" for t in p.get("traps", ())}
    open_ = needed(pairs) - found
    if any(p.get("alike") for p in known):
        open_ &= {t for p in known for t in p.get("traps", ())} | {s + name for name in PLACES for s in "+-"}
    return sorted(s for s in open_ if pictures or not THINGS[s[1:]].seen)
