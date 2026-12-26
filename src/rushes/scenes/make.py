"""From the words of a video to checked scores (#1048): what the ``scenes`` stage and the storyboard have in common.

Invariants:
- A scene that breaks a rule raises, with the rule in words. Test: tests/test_scenes_make.py::test_a_rule_that_is_broken_is_named
- A scene opens and ends on a picture. Test: tests/test_scenes_make.py::test_a_scene_never_opens_or_ends_on_an_empty_stage
- The storyboard and the render get the same score for the same words. Test: tests/test_scenes_make.py::test_same_words_same_score
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from . import build, check, plan
from . import doc as D
from . import say as Y
from .style import FACES, FONTS, Style, palette

BY_HAND = "by hand"
ACCENT = "#e3b341"
AHEAD_S = 0.3  # the first picture is this far on when the scene opens on its word
AIR = 0.035  # of the height, between the drawing and the captions' strip


class Refused(Exception):
    pass


@dataclass
class Made:
    f0: int
    f1: int
    doc: dict
    score: dict
    writer: dict
    text_px: float  # the smallest text, in a 1080 lines high (upright: 1080 wide) frame


def style_of(cfg: dict, accent: str = "") -> Style:
    """The look of the profile's ``[scenes]``; the accent is the brand's unless the profile sets its own."""
    small, big = FACES[str(cfg.get("fonts") or "clean")]
    colours = palette(
        str(cfg.get("paper") or "#f4efe4"), str(cfg.get("ink") or "#1b1813"), str(cfg.get("accent") or accent or ACCENT)
    )
    return Style(palette=colours, small=str(FONTS / small), big=str(FONTS / big))


def plans(
    words: Sequence[Y.Word], took: Sequence[float], rows: Sequence[dict], busy: Sequence[tuple[float, float]], on: bool, most: int, apart: float,
    lines: Sequence[plan.Scene] = (),
) -> tuple[list[plan.Scene], list[dict]]:  # fmt: skip
    """The scenes to make in time order, and the ones left out with the reason. ``rows``: the hand's ``scenes`` of
    edits.json; one with a ``scene`` is drawn as written, one with ``hide`` keeps the rules' scene there away. ``lines``:
    the drawings of a script (``rushes.storyboard.scripted``), each where the hand has none of its own."""
    mine: list[plan.Scene] = []
    left: list[dict] = []
    for r in rows:
        if "scene" not in r:
            continue
        k = min(range(len(words)), key=lambda i: abs(took[i] - float(r["t"])), default=None)
        if k is None or abs(took[k] - float(r["t"])) > 0.25:
            left.append({"t": r["t"], "text": "", "why": "the word it starts on is not in the video any more"})
            continue
        j = min(len(words), k + int(r["words"])) - 1
        part = words[k : j + 1]
        if wrong := D.problems(r["scene"], part):
            left.append({"t": r["t"], "text": " ".join(w.text for w in part)[:200], "why": "; ".join(wrong)[:400]})
            continue
        mine.append(plan.scene_of(r["scene"], words, k, j, BY_HAND))
    hidden = [float(r["t"]) for r in rows if r.get("hide")]
    away = lambda s: any(took[s.i0] - 0.25 <= t <= took[s.i1] + 0.25 for t in hidden)  # noqa: E731
    free = [s for s in lines if not away(s) and not any(s.t0 < o.t1 and o.t0 < s.t1 for o in mine)]
    out = [*mine, *free]
    if on and most > len(mine):
        taken = [*busy, *((s.t0 - apart, s.t1 + apart) for s in mine)]
        got = plan.choose(words, most=most - len(mine), apart=apart, busy=taken)
        out += [s for s in got if not away(s)]
    return sorted(out, key=lambda s: s.t0), left


def make(
    s: plan.Scene, words: Sequence[Y.Word], fps: float, total: float, style: Style, size: tuple[int, int],
    floor: float | None = None, text_px: float = 30.0, cfg: dict[str, Any] | None = None,
) -> Made:  # fmt: skip
    """The checked score of one scene. ``floor``: the captions' strip begins there (a share of the height); ``cfg``: the
    model to ask for a better document."""
    part = words[s.i0 : s.i1 + 1]
    if cfg is not None and s.why != BY_HAND:
        from . import write  # noqa: PLC0415

        doc, writer = write.scene(cfg, part, s.doc)
        if writer["by"] == "model":
            try:
                return _made(plan.scene_of(doc, words, s.i0, s.i1, s.why), part, fps, total, style, size, floor, text_px, writer)
            except Exception as e:  # noqa: BLE001 - the rules' scene stands in
                writer = {"by": "rules", "why": f"the model's scene was not used: {str(e)[:200]}"}
    else:
        writer = {"by": "hand" if s.why == BY_HAND else "rules", "why": s.why}
    return _made(s, part, fps, total, style, size, floor, text_px, writer)


def _made(
    s: plan.Scene, part: Sequence[Y.Word], fps: float, total: float, style: Style, size: tuple[int, int], floor: float | None,
    text_px: float, writer: dict,
) -> Made:  # fmt: skip
    f0, f1 = round(s.t0 * fps), round(min(s.t1, total) * fps)
    if f1 - f0 < fps:
        raise Refused("it is shorter than a second")
    on = [min(f1 - f0 - 1, max(0, round(w.t0 * fps) - f0)) for w in part]
    on[D.opens(s.doc, part)] = -max(1, round(AHEAD_S * fps))
    off = [min(f1 - f0, max(1, round(w.t1 * fps) - f0)) for w in part]
    doc = D.resolve(s.doc, part)
    tall = size[1] > size[0]
    w = 1080.0 if tall else 1920.0
    h = w * size[1] / size[0]
    mx, my = (0.075 * w, 0.07 * h) if tall else (0.06 * w, 0.08 * h)
    foot = h - my if floor is None else min(h - my, (floor - AIR) * h)
    score = build.build(doc, build.Say(on, off, [w.text for w in part]), f1 - f0, fps, style, size, (mx, my, w - mx, foot))
    if wrong := check.problems(score, doc, on, text_px):
        raise Refused("; ".join(wrong)[:400])
    return Made(f0, f1, s.doc, score, writer, check.smallest(score))
