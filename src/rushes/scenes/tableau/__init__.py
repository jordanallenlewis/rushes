"""Made scenes (#1048): the pictures of a scene are made by an image service in one material, cut out, and stand on one
long stage that a camera travels along. The same document and the same words as the drawn scenes; what cannot be made this
way is drawn with icons, the whole scene, never a mix (`pictures.NoPictures` says why).

`make` puts a scene together from pictures that are there; `pictures.make` gets them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .. import doc as D
from .. import say as Y
from . import check, direct, film, letters, pictures
from .look import LOOKS, Look
from .pictures import NoPictures

AHEAD_S = 0.3  # the first picture has unfolded when the scene begins
FEWEST_S = 1.0
TRIES = ((0.0, 0.0), (0.25, 0.0), (0.0, 500.0), (0.45, 300.0))  # the camera sooner, the places further apart

__all__ = ["LOOKS", "Made", "NoPictures", "make", "wanted"]


@dataclass
class Made:
    f0: int
    f1: int
    film: film.Film
    facts: list[dict]
    text_px: float  # the smallest text, in a frame 1080 high


def wanted(doc: dict, part: Sequence[Y.Word], size: tuple[int, int]) -> list[pictures.Need]:
    return pictures.needs(doc, D.resolve(doc, part), part, size)


def make(
    doc: dict, part: Sequence[Y.Word], t1: float, last: float, fps: float, look: Look, size: tuple[int, int],
    root: Path, needs: Sequence[pictures.Need], got: Sequence[pictures.Picture], floor: float | None = None, text_px: float = 30.0,
) -> Made:  # fmt: skip
    """The checked scene for ``part`` that would end at ``t1`` (seconds); it may go on to ``last`` to come to its end."""
    steps = doc["steps"]
    first = steps[0]["word"]
    f0 = round(part[first].t0 * fps)
    f1 = round(min(last, max(t1, part[steps[-1]["word"]].t0 + direct.TAIL_S)) * fps)
    if f1 - f0 < FEWEST_S * fps:
        raise NoPictures("it is shorter than a second")
    on = [min(f1 - f0 - 1, max(0, round(w.t0 * fps) - f0)) for w in part]
    on[first] = -max(1, round(AHEAD_S * fps))
    cuts, art = pictures.load(root, needs, got, look)
    resolved, texts, low = D.resolve(doc, part), [w.text for w in part], 1080.0 * (floor if floor is not None else 0.98)
    first_wrong: list[str] = []
    for early, apart in TRIES:
        stage = direct.Director(
            resolved, on, texts, f1 - f0, fps, art, lambda t, z, role: letters.measure(t, z, look), early, apart
        ).run()
        if not (wrong := check.problems(stage, cuts, on, text_px, low)):
            break
        first_wrong = first_wrong or wrong
    else:
        raise NoPictures("; ".join(first_wrong)[:300])
    smallest = min((w.size for w in stage.words), default=1080.0)
    return Made(f0, f1, film.Film(stage, cuts, look, size), stage.facts, smallest)
