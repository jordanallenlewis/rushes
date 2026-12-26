"""The on-screen credit line (``graphics.credit``): footage used under attribution terms carries its credit whenever
it is on screen.

``when = "with_source"`` shows the line over the B-roll spans of every insert tagged ``credit = true`` in
``broll.inserts`` and, with ``main = true``, whenever the main source (the A-roll) is on screen (every moment but a
``screen`` span that hides the camera); ``when = "always"`` shows it for the whole video. The graphics stage draws the
line once (`draw`) and registers one still overlay per interval; qa's ``credit_shown`` gate recomputes the credited
intervals (`needed`) from work/broll.json and fails on any that no credit overlay covers (`uncovered`).

With ``found = true`` a picture from a public library (``rushes.footage``) whose terms ask for credit shows a line of its
own, made from its source (`found`) and written on as many rows as the frame needs (`wrap`). Its overlay says which picture
it credits (``credit``), and qa asks for exactly that line over exactly that picture (`unfound`). The credit in the
description needs no setting (stages.package).
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .fonts import REGULAR, covering_font

KIND = "credit"  # the overlay kind
SIZE_PX = 30  # default font size at 1080 lines: the floor of qa's overlay_text_size gate (qa.min_text_px)
Z = 30  # above the cards (20) and the chapter label (25); captions are burned last, over everything
FONT = REGULAR
PLACES = ("top", "bottom")
WHENS = ("always", "with_source")
DEFAULTS = {"text": "", "place": "bottom", "size": SIZE_PX, "when": "with_source", "main": False, "found": False}

Interval = tuple[float, float, tuple[str, ...]]  # out0, out1, the credited sources shown (insert names, "main")


def config(raw: dict | None) -> dict:
    """``graphics.credit`` with its defaults filled in."""
    c = {**DEFAULTS, **(raw or {})}
    c["text"] = " ".join(str(c["text"] or "").split())
    return c


def _subtract(a: float, b: float, holes: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    parts = [(a, b)]
    for h0, h1 in sorted(holes):
        nxt = []
        for x0, x1 in parts:
            if h1 <= x0 or x1 <= h0:
                nxt.append((x0, x1))
            else:
                nxt += [(x0, min(x1, h0)), (max(x0, h1), x1)]
        parts = [(x0, x1) for x0, x1 in nxt if x1 - x0 > 1e-9]
    return parts


def merge(parts: Iterable[Interval], gap: float = 0.0) -> list[Interval]:
    """Intervals that overlap or lie at most ``gap`` apart joined into one (their sources united, in order)."""
    out: list[Interval] = []
    for a, b, src in sorted(parts):
        if out and a <= out[-1][1] + gap:
            p = out[-1]
            out[-1] = (p[0], max(p[1], b), p[2] + tuple(s for s in src if s not in p[2]))
        else:
            out.append((a, b, tuple(src)))
    return out


def needed(spans: list[dict], inserts: dict, runtime: float, main: bool, gap: float = 0.0) -> list[Interval]:
    """Output-time intervals where credited footage is on screen: the spans (work/broll.json) of an insert whose
    settings carry ``credit``, and, when the ``main`` source is credited, the whole edit but the ``screen`` spans (B-roll
    alone, the camera hidden)."""
    parts: list[Interval] = [
        (float(sp["out0"]), float(sp["out1"]), (str(sp["insert"]),))
        for sp in spans
        if (inserts.get(str(sp.get("insert"))) or {}).get("credit")
    ]
    if main and runtime > 0:
        hidden = [(float(sp["out0"]), float(sp["out1"])) for sp in spans if sp.get("layout") == "screen"]
        parts += [(a, b, ("main",)) for a, b in _subtract(0.0, float(runtime), hidden)]
    return merge(parts, gap)


def line_of(insert: str, sources: dict, within: dict | None = None) -> str:
    """The line for one insert, from the ``sources`` and ``within`` of work/broll.json: the maker and the terms of every
    picture in it that asks for credit (a reel shows several), "" where none does."""
    from .footage import owed  # noqa: PLC0415

    shown = owed.of_insert({"sources": sources, "within": within}, insert)
    return "; ".join(dict.fromkeys(owed.S.short(d) for d in owed.S.owing(shown)))


def found(spans: list[dict], sources: dict, within: dict | None = None) -> list[tuple[float, float, str, str]]:
    """``(out0, out1, insert, line)`` for each span of a picture from a public library whose terms ask for credit
    (``graphics.credit.found``): the line names its own maker and terms."""
    return [
        (float(sp["out0"]), float(sp["out1"]), name, text)
        for sp in spans
        if (text := line_of(name := str(sp.get("insert")), sources, within))
    ]


def uncovered(need: list[Interval], shown: Iterable[tuple[float, float]], tol: float) -> list[dict]:
    """The parts of ``need`` longer than ``tol`` seconds that no ``shown`` interval covers."""
    shown = list(shown)
    out = []
    for a, b, src in need:
        for x0, x1 in _subtract(a, b, shown):
            if x1 - x0 > tol:
                out.append({"t0": round(x0, 3), "t1": round(x1, 3), "sources": list(src)})
    return out


def unfound(spans: list[dict], sources: dict, overlays: list[dict], tol: float, within: dict | None = None) -> list[dict]:
    """The parts of each found picture's time that its own line does not cover: another line, or the profile's text, does
    not count for it."""
    out = []
    for a, b, name, text in found(spans, sources, within):
        own = [
            (float(o["out0"]), float(o["out1"]))
            for o in overlays
            if o.get("kind") == KIND and o.get("credit") == {"insert": name, "text": text}
        ]
        out += uncovered([(a, b, (name,))], own, tol)
    return out


def wrap(text: str, px: int, width: int) -> str:
    """``text`` on as many rows as it needs to be at most ``width`` px wide on its plate at font size ``px``."""
    rows: list[str] = []
    for word in text.split():
        if rows and measure(f"{rows[-1]} {word}", px)[0] <= width:
            rows[-1] += f" {word}"
            continue
        while len(word) > 1 and measure(word, px)[0] > width:  # one long word: an address, a name without spaces
            n = next(k for k in range(len(word) - 1, 0, -1) if k == 1 or measure(word[:k], px)[0] <= width)
            rows.append(word[:n])
            word = word[n:]
        rows.append(word)
    return "\n".join(rows)


def text_size(size: float, height: int) -> int:
    """The font size in output pixels of ``size`` (px at 1080 lines) for a master ``height`` lines tall."""
    return max(8, round(float(size) * height / 1080))


def measure(text: str, px: int) -> tuple[int, int]:
    """Width and height in pixels of the drawn line (text on its plate) at font size ``px``."""
    font = ImageFont.truetype(str(covering_font(FONT, " ".join(text.split()))), px)
    box = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), text, font=font, spacing=round(px * 0.25))
    pad_x, pad_y = round(px * 0.5), round(px * 0.3)
    return box[2] - box[0] + 2 * pad_x, box[3] - box[1] + 2 * pad_y


def draw(text: str, px: int, dst: Path) -> tuple[int, int]:
    """Draw ``text`` at font size ``px`` in near-white on a translucent dark plate (legible over any footage) to the
    RGBA png ``dst``. Returns its size in pixels."""
    font = ImageFont.truetype(str(covering_font(FONT, " ".join(text.split()))), px)
    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    box = d.textbbox((0, 0), text, font=font, spacing=round(px * 0.25))
    w, h = measure(text, px)
    pad_x, pad_y = round(px * 0.5), round(px * 0.3)
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    g = ImageDraw.Draw(im)
    g.rounded_rectangle((0, 0, w - 1, h - 1), radius=max(2, round(px * 0.25)), fill=(12, 15, 20, 178))
    g.text((pad_x - box[0], pad_y - box[1]), text, font=font, fill=(245, 245, 245, 255), spacing=round(px * 0.25))
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst)
    return w, h
