"""Made scenes (#1048): the pictures of a scene are made by an image service in one material, cut out, and stand on one
long stage that a camera travels along. The same document and the same words as the drawn scenes; what cannot be made this
way is drawn with icons, the whole scene, never a mix (`pictures.NoPictures` says why).

`make` puts a scene together from pictures that are there; `pictures.make` gets them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from .. import doc as D
from .. import say as Y
from ..make import AHEAD_S
from . import check, direct, film, letters, pictures, route, vehicles
from .look import LOOKS, Look
from .pictures import DoesNotFit, NoPictures, OnlyDrawn

FEWEST_S = 1.0
TRIES = ((0.0, 0.0), (0.25, 0.0), (0.0, 500.0), (0.45, 300.0))  # the camera sooner, the places further apart

__all__ = ["LOOKS", "Made", "NoPictures", "make", "wanted"]


@dataclass
class Made:
    f0: int
    f1: int
    film: film.Film  # or its map, `route.Film`
    facts: list[dict]
    text_px: float  # the smallest text, in a frame 1080 high


def wanted(doc: dict, part: Sequence[Y.Word], size: tuple[int, int], look: Look) -> list[pictures.Need]:
    """The pictures of the scene; `NoPictures` before any is made when it cannot be played in ``look``."""
    if not look.maps and any(s["do"] == "map" for s in doc["steps"]):
        raise OnlyDrawn(f'maps are not made in the style "{look.name}" yet')
    return pictures.needs(doc, D.resolve(doc, part), part, size)


def make(
    doc: dict, part: Sequence[Y.Word], t1: float, last: float, fps: float, look: Look, size: tuple[int, int],
    root: Path, needs: Sequence[pictures.Need], got: Sequence[pictures.Picture], floor: float | None = None, text_px: float = 30.0,
) -> Made:  # fmt: skip
    """The checked scene for ``part`` that would end at ``t1`` (seconds); it may go on to ``last`` to come to its end."""
    steps = doc["steps"]
    first = D.opens(doc, part)
    f0 = round(part[first].t0 * fps)
    f1 = round(min(last, max(t1, part[steps[-1]["word"]].t0 + direct.TAIL_S)) * fps)
    if f1 - f0 < FEWEST_S * fps:
        raise pictures.OnlyDrawn("it is shorter than a second")
    on = [min(f1 - f0 - 1, max(0, round(w.t0 * fps) - f0)) for w in part]
    on[first] = -max(1, round(AHEAD_S * fps))
    cuts, art = pictures.load(root, needs, got, look)
    share = floor if floor is not None else 0.80 if size[1] > size[0] else 0.98
    win = direct.window(size, share)
    resolved, texts, low = D.resolve(doc, part), [w.text for w in part], win.y + win.h * share  # on the stage
    if any(s["do"] == "map" for s in resolved["steps"]):
        painter, facts, smallest = _trip(resolved, on, texts, f1 - f0, fps, look, size, needs, cuts, art, text_px, win, low)
        return Made(f0, f1, painter, facts, smallest)
    first_wrong: list[str] = []
    for early, apart in TRIES:
        stage = direct.Director(
            resolved, on, texts, f1 - f0, fps, art, lambda t, z, role: letters.measure(t, z, look, role), early, apart, win
        ).run()
        cuts |= {n: vehicles.column(look, *c[:3], size[0] / win.w * c[3], c[4]) for n, c in stage.columns.items()}
        if not (wrong := check.problems(stage, cuts, on, text_px, low)):
            break
        first_wrong = first_wrong or wrong
    else:
        raise pictures.OnlyDrawn("; ".join(first_wrong)[:300])
    smallest = min((w.size for w in stage.words), default=1080.0)
    return Made(f0, f1, film.Film(stage, cuts, look, size), stage.facts, smallest)


def _trip(
    doc: dict, on: list[int], texts: list[str], frames: int, fps: float, look: Look, size: tuple[int, int],
    needs: Sequence[pictures.Need], cuts: dict, art: direct.Art, text_px: float, win: direct.Window, low: float,
) -> tuple[route.Film, list[dict], float]:  # fmt: skip
    """A scene that ends on a map: the last thing on the stage goes the way."""
    k = next(i for i, s in enumerate(doc["steps"]) if s["do"] == "map")
    before = doc["steps"][:k]
    stage = rider = start = None
    if before:
        n = next(n for n in needs if n.id == before[-1]["of"])
        by = "water" if vehicles.floats(n.icon) else "air" if vehicles.flies(n.icon) else "land"
        begin = {**doc, "steps": before, "then": "map", "by": by}
        stage = direct.Director(
            begin, on, texts, frames, fps, art, lambda t, z, role: letters.measure(t, z, look, role), window=win
        ).run()
        if wrong := check.problems(stage, cuts, on, text_px, low):
            raise DoesNotFit("; ".join(wrong)[:300])
        if n.many:
            raise OnlyDrawn("a crowd cannot go over a map yet")
        rider = (n.id, n.icon, art.aspect[n.id])
        leaves = max(0.0, on[doc["steps"][k]["word"]] - route.LEAD_S * fps)
        th = next(t for t in stage.things if t.art == n.id)
        p, cam = th.pose(leaves + 0.6 * fps), stage.camera(leaves)
        assert p is not None
        x, y, near = direct.seen(p.x, p.y, cam)
        start = (float(x) - win.x, direct.FOOT - win.y, float(p.h * near))
    why = ""
    for wider in route.TRIES:
        try:
            trip = route.Planner(doc["steps"][k:], on, frames, fps, (win.w, win.h), look, rider, start, low - win.y, wider).trip
            break
        except route.NoWay as e:
            why = why or str(e)
    else:
        raise DoesNotFit(why)
    if stage is not None and rider is not None and trip.rider and trip.side < 0:  # it looks where it will go
        if trip.solid is not None:
            cuts[rider[0]] = vehicles.draw(rider[1], look, -1)
        else:
            th, stands = next((t, t.pose) for t in stage.things if t.art == rider[0])
            th.pose = lambda f: replace(p, sx=-p.sx) if (p := stands(f)) else None
    if stage is not None and rider is not None and trip.rider:  # it is under way from the first picture on
        th, there = next((t, t.pose) for t in stage.things if t.art == rider[0])
        until, side = trip.rises[0], trip.side
        th.pose = lambda f: (
            replace(p, x=p.x - side * route.COMES * (1 - min(1.0, (f + 6) / (until + 6))) ** 1.6) if (p := there(f)) else None
        )
    trip.facts = [*(stage.facts if stage else []), *trip.facts]
    begins = film.Film(stage, cuts, look, size) if stage else None
    smallest = min([route.NAME, *(w.size for w in trip.said)])
    return route.Film(trip, begins, cuts, look, size), trip.facts, smallest
