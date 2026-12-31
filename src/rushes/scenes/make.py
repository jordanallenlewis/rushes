"""From the words of a video to checked scores (#1048): what the ``scenes`` stage and the storyboard have in common.

Invariants:
- Consecutive pictures share the time available to read them. Test: tests/test_numbers_storyboard.py::test_two_charts_that_fit_can_be_saved_together
- A scene that breaks a rule raises, with the rule in words. Test: tests/test_scenes_make.py::test_a_rule_that_is_broken_is_named
- A scene opens and ends on a picture. Test: tests/test_scenes_make.py::test_a_scene_never_opens_or_ends_on_an_empty_stage
- The storyboard and the render get the same score for the same words. Test: tests/test_scenes_make.py::test_same_words_same_score
- A table follows the video's colours and type unless its scenes have a look of their own. Test: tests/test_numbers_preview.py::test_numbers_follow_the_video
- Lit bars fill the space above the captions in the preview and film. Test: tests/test_numbers_preview.py::test_bars_fill_the_available_height
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import build, check, numbers, plan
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


def chart_brand(profile: Any) -> dict | None:
    """Without a chosen scene material, a table uses the same colours and face as the video's cards and captions.
    Enabling drawn scenes alone does not select the base profile's paper material for tables."""
    source = getattr(profile, "source", {})
    material = profile.get("scenes.style")
    if material not in (None, "paper"):
        return None
    # A standalone profile without inheritance metadata may also supply a material for its active scenes.
    origin = source.get("scenes.style")
    if (origin and Path(origin).name != "base.toml") or (not origin and material and profile.get("scenes.enabled")):
        return None
    keys = ("text_color", "outline_color", "card_color", "accent_color", "font", "font_dir")
    brand = {k: profile.get(f"brand_values.{k}") for k in keys}
    for key, colour in (("scenes.paper", "card_color"), ("scenes.ink", "text_color")):
        if Path(source.get(key, "base.toml")).name != "base.toml":
            brand[colour] = profile.get(key)
    return brand


def style_of(cfg: dict, accent: str = "", chart: dict | None = None) -> Style:
    """The look of the profile's ``[scenes]``; the accent is the brand's unless the profile sets its own."""
    small, big = FACES[str(cfg.get("fonts") or "clean")]
    own, made = str(cfg.get("accent") or accent or ""), str(cfg.get("style") or "")
    if chart is not None:
        from ..captions_place import font_file  # noqa: PLC0415

        colours = numbers.base.chart_palette(chart, own)
        family, folder = chart.get("font"), chart.get("font_dir") or ""
        face = font_file(family, True, folder) if family and cfg.get("fonts") != "poster" else None
        return Style(colours, str(FONTS / small), str(FONTS / big), display=face or "")
    colours = palette(str(cfg.get("paper") or "#f4efe4"), str(cfg.get("ink") or "#1b1813"), own or ACCENT)
    return Style(colours, str(FONTS / small), str(FONTS / big), made="" if made == "icons" else made, own=own)


def plans(
    words: Sequence[Y.Word], took: Sequence[float], rows: Sequence[dict], busy: Sequence[tuple[float, float]], on: bool, most: int, apart: float,
    take: Path | None = None,
) -> tuple[list[plan.Scene], list[dict]]:  # fmt: skip
    """The scenes to make in time order, and the ones left out with the reason. ``rows``: the hand's ``scenes`` of
    edits.json; one with a ``scene`` is drawn as written, one with ``hide`` keeps the rules' scene there away.
    ``take``: where the tables of its data pictures are."""
    mine: list[plan.Scene] = []
    left: list[dict] = []
    for r in rows:
        if "scene" not in r:
            continue
        if numbers.is_one(r["scene"]):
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
    # data pictures know their words by time, and may stand a little longer than these to be read
    pictures = [(r, *numbers.place(r, words, took, take, BY_HAND, math.inf)) for r in rows if numbers.is_one(r.get("scene"))]
    near = [*(a for a, _ in busy), *(s.t0 for s in mine), *(s.t0 for _, s, _ in pictures if s is not None)]
    for r, got, why in sorted(pictures, key=lambda p: p[1].t0 if p[1] is not None else math.inf):
        if got is not None:
            stop = min((a for a in near if a > got.t0 + 0.1), default=math.inf)
            if words[got.i1].t1 <= stop:
                got.t1 = min(got.t1, stop)
        if got is not None and any(got.t0 < s.t1 and s.t0 < got.t1 for s in mine):
            got, why = None, "another scene is drawn at the same time"
        if got is None:
            text = " ".join(w.text for w, t in zip(words, took) if float(r["t"]) - 0.25 <= t <= float(r.get("until", r["t"])))
            left.append({"t": r["t"], "text": text[:200], "why": why[:400], "entry": r.get("entry", "")})
        else:
            got.entry = r.get("entry", "")
            mine.append(got)
    out = list(mine)
    if on and most > len(mine):
        taken = [*busy, *((s.t0 - apart, s.t1 + apart) for s in mine)]
        got = plan.choose(words, most=most - len(mine), apart=apart, busy=taken)
        hidden = [float(r["t"]) for r in rows if r.get("hide")]
        out += [s for s in got if not any(took[s.i0] - 0.25 <= t <= took[s.i1] + 0.25 for t in hidden)]
    return sorted(out, key=lambda s: s.t0), left


def make(
    s: plan.Scene, words: Sequence[Y.Word], fps: float, total: float, style: Style, size: tuple[int, int],
    floor: float | None = None, text_px: float = 30.0, cfg: dict[str, Any] | None = None, take: Path | None = None,
) -> Made:  # fmt: skip
    """The checked score of one scene. ``floor``: the captions' strip begins there (a share of the height); ``cfg``: the
    model to ask for a better document."""
    part = words[s.i0 : s.i1 + 1]
    if numbers.is_one(s.doc):
        return _numbers(s, part, fps, total, style, size, floor, text_px, take)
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
    score = build.build(doc, build.Say(on, off, [w.text for w in part]), f1 - f0, fps, style, size, area_of(size, floor))
    if wrong := check.problems(score, doc, on, text_px):
        raise Refused("; ".join(wrong)[:400])
    return Made(f0, f1, s.doc, score, writer, check.smallest(score))


def area_of(size: tuple[int, int], floor: float | None, *, lit_bars: bool = False) -> tuple[float, float, float, float]:
    """Where a scene may write, in its own units: inside the margins and above the captions' strip."""
    tall = size[1] > size[0]
    w = 1080.0 if tall else 1920.0
    h = w * size[1] / size[0]
    mx, my = (0.075 * w, 0.07 * h) if tall else (0.06 * w, 0.08 * h)
    # The lit chart has a fixed heading and axis. Give the plot the full height between them,
    # allowing for the camera's 2.4% zoom and the gap below the axis labels.
    my, air = (0.05 * h, 0.015) if lit_bars else (my, AIR)
    return mx, my, w - mx, h - my if floor is None else min(h - my, (floor - air) * h)


def _numbers(
    s: plan.Scene, part: Sequence[Y.Word], fps: float, total: float, style: Style, size: tuple[int, int], floor: float | None,
    text_px: float, take: Path | None,
) -> Made:  # fmt: skip
    f0, f1 = round(s.t0 * fps), round(min(s.t1, total) * fps)
    if f1 - f0 < fps:
        raise Refused("it is shorter than a second")
    try:
        lit_bars = "cap" in style.palette and s.doc["data"].get("kind") == "bars"
        area = area_of(size, floor, lit_bars=lit_bars)
        score = numbers.build(s, part, f0, f1, fps, style, size, area, text_px, take)
    except ValueError as e:
        if type(e) not in (ValueError, numbers.T.BadTable):  # not said by the picture: something broke
            raise
        raise Refused(str(e)[:400]) from None
    return Made(f0, f1, {"data": s.doc["data"]}, score, {"by": "hand", "why": s.why}, check.smallest(score))
