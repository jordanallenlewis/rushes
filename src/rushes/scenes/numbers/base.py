"""The page a data picture is drawn on (#1098): its colours, its large calm type, and where a text finds room.

Everything here makes nodes of a score (`rushes.scenes.play`), in units of a 1920 (upright: 1080) wide frame. The title,
the note, the source and the first values stand from the first frame on. The rest comes in while the words are said, for as
long as they are (`When.arrive`), and something keeps moving a little until the last of them (`Page.wave`, `Page.ring`).

Invariants:
- The first frame has values on it, and the last value comes with the last words. Test: tests/test_numbers_pace.py::test_the_first_frame_has_values
  Test: tests/test_numbers_pace.py::test_the_drawing_takes_as_long_as_the_words
- Something moves in every second while somebody speaks. Test: tests/test_numbers_pace.py::test_it_never_stands_still
- Text is readable on every ground it can stand on, and a mark can be told from the paper, whatever the profile's
  colours. Test: tests/test_numbers_build.py::test_colours_are_readable_in_every_profile
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .. import shapes as S
from ..build import OPEN, box, disc
from ..style import Style, _mix, palette
from .doc import PLACES, Series, unit_of

Box = tuple[float, float, float, float]
TITLE, NOTE, SOURCE, VALUE, NAME, AXIS = 72.0, 36.0, 30.0, 108.0, 38.0, 34.0
SMALLEST = 30.0  # of all text
LEAD = 1.12  # of a title's size, from line to line
WRITE_S, SETTLE_S = 0.40, 0.70
LEAST_S = 0.9  # rows that come in take at least this long
OPENING = 0.15  # the share of the rows that is there on the first frame
END_S = 2.4  # with nothing pointed out, the last number comes this long before the end: time to read it
MARK_CONTRAST, TEXT_CONTRAST = 3.0, 4.6
SHADOW = 0.45  # how much of a made scene's shadow (`Look.depth`) lies under what is drawn here
MINUS = "\u2212"


# ------------------------------------------------------------------------------------------------------------ colours
def light(c: str) -> float:
    v = [int(c[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    x, y = sorted((light(a), light(b)))
    return (y + 0.05) / (x + 0.05)


def _hue(c: str) -> float:
    import colorsys  # noqa: PLC0415

    return colorsys.rgb_to_hsv(*(int(c[i : i + 2], 16) / 255 for i in (1, 3, 5)))[0]


def _told(c: str, paper: str, minimum: float = MARK_CONTRAST) -> str:
    """The colour, darker (on a dark paper: lighter) until it can be told from the paper."""
    import colorsys  # noqa: PLC0415

    end = "#000000" if light(paper) > 0.18 else "#ffffff"
    if contrast(c, paper) < minimum and end == "#000000" and 0.085 < _hue(c) < 0.19:
        # a yellow that is made darker turns to mud: an amber of the same strength does not
        _, sat, val = colorsys.rgb_to_hsv(*(int(c[i : i + 2], 16) / 255 for i in (1, 3, 5)))
        c = "#" + "".join(f"{round(255 * v):02x}" for v in colorsys.hsv_to_rgb(0.072, min(1.0, 1.25 * sat), val))
    return next((m for k in range(0, 21) if contrast(m := _mix(c, end, k / 20), paper) >= minimum), end)


def _quiet(ink: str, paper: str, grounds: Sequence[str]) -> str:
    """The ink as pale as it may be on every ground."""
    return next(
        (m for k in range(12, -1, -1) if min(contrast(m := _mix(ink, paper, k / 20), g) for g in grounds) >= TEXT_CONTRAST), ink
    )


def _look(style: Style) -> Any:
    """What the made scenes of the style are of, or None (icons)."""
    from ..tableau.look import LOOKS  # noqa: PLC0415

    return LOOKS.get(style.made)


def chart_palette(brand: dict, accent: str) -> dict[str, str]:
    """The video's card colour, or a ground for its caption colour. A chart fills the frame, so ignore transparency."""
    ink = brand.get("text_color") or "#f4f8ff"
    paper = (brand.get("card_color") or brand.get("outline_color") or ("#03070d" if light(ink) > 0.18 else "#f4f8ff"))[:7]
    dark = light(paper) < 0.18
    if contrast(ink, paper) < TEXT_CONTRAST:
        ink = "#ffffff" if dark else "#000000"
    p = palette(paper, ink, accent or brand.get("accent_color") or ("#a3ceff" if dark else "#2365a7"))
    if dark:
        p["cap"] = "#ffffff"
    return p


def colours(style: Style) -> dict[str, str]:
    """The profile's paper, ink and accent, and what follows from them: ``mark`` (what is talked about), ``cool`` (below,
    or before), ``rest`` (what steps back), ``quiet`` (small text), ``figure`` (large values), ``hair`` (thin lines), ``land``
    and ``sea``. Where the made scenes are of a material, its colours take their place, and the profile's own accent stays."""
    if (look := _look(style)) is not None:
        return _of_look(look, style.own)
    p = dict(style.palette)
    paper, ink = p["paper"], p["ink"]
    cool = "#2f6f9f" if not 0.45 < _hue(p["accent"]) < 0.75 else "#c25b2e"
    p |= {
        "mark": _told(p["accent"], paper, TEXT_CONTRAST if "cap" in p else MARK_CONTRAST),
        "cool": _told(cool, paper),
        "hair": _mix(paper, ink, 0.38),
        "rest": _mix(paper, ink, 0.24),
    }
    p |= {"land": _mix(paper, ink, 0.17), "sea": _mix(paper, p["cool"], 0.13)}
    p["quiet"] = _quiet(ink, paper, (paper, p["land"], p["sea"]))
    p["figure"] = ink
    return p


def _of_look(look: Any, own: str) -> dict[str, str]:
    """The paper, the sheets and the inks of a made scene, for numbers."""
    paper, ink, accent = look.sky[0], look.label, own or look.sheets[1]
    # beside a green of the profile's own a blue is the second colour, and beside a blue the red
    cool = look.cool if not own or not 0.2 < _hue(accent) < 0.75 else "#2f6f9f" if _hue(accent) < 0.42 else look.sheets[1]
    p = palette(paper, ink, accent) | {
        "mark": _told(accent, paper),
        "cool": _told(cool, paper),
        "hair": _mix(paper, ink, 0.45),
        "rest": _mix(paper, ink, 0.34),
        "land": look.land[1],
        "sea": look.sea[2],
        "shade": shaded(look, paper),
    }
    grounds = (paper, p["land"], p["sea"], p["shade"])
    p["quiet"] = _quiet(ink, paper, grounds)
    p["figure"] = look.number if min(contrast(look.number, p[g]) for g in ("paper", "shade")) >= TEXT_CONTRAST else ink
    return p


def shaded(look: Any, paper: str) -> str:
    """The paper where a shadow is darkest: text is read there as well."""
    return _mix(paper, look.shadow, SHADOW * look.depth)


# --------------------------------------------------------------------------------------------------------------- time
@dataclass
class When:
    """The frames things happen on, from the words."""

    frames: int
    fps: float
    start: float
    marks: list[float] = field(default_factory=list)
    end: float = 0.0  # the last word starts

    def fr(self, seconds: float) -> float:
        return max(1.0, round(seconds * self.fps))

    def last(self) -> float:
        """When the last number may come: with the last word, and early enough to be read."""
        return min(self.end, self.frames - self.fr(END_S))

    def arrive(self, n: int, marks: Sequence[int]) -> tuple[np.ndarray, list[tuple[float, float]]]:
        """The frame each of ``n`` rows has come on, and the stretches in which rows come. The first ones are there from the
        start (-1). ``marks``: the row that has to be there before each of the moments; the others share the words that are left."""
        there = max(1, round(OPENING * n))
        at = np.full(n, -1.0)
        stops = [(k, f) for k, f in zip(marks, self.marks)]
        after = (self.marks[-1] if stops else self.start) + self.fr(SETTLE_S)
        # what is left after the last moment needs time of its own, and enough rows to be worth it
        most = max((k for k, _ in stops), default=-1)
        if stops and (n - 1 - most < 0.1 * n or self.last() - after < self.fr(2.5 * LEAST_S)):
            soon = next((i for i, (k, _) in enumerate(stops) if k == most), 0)
            stops = [(n - 1 if i >= soon else k, f) for i, (k, f) in enumerate(stops)]
        begin, spans = self.start, []
        for k, f in stops:
            if k < there:
                begin = max(begin, f + self.fr(SETTLE_S))
                continue
            until = f - self.fr(0.25)
            if until - begin < self.fr(LEAST_S):
                raise ValueError("what is pointed out comes too soon after the numbers begin. Start them on an earlier word")
            at[there : k + 1] = paced(k + 2 - there, begin, until)[1:]
            spans.append((begin, until))
            there, begin = k + 1, f + self.fr(SETTLE_S)
        if there < n:
            until = max(self.last(), begin + self.fr(LEAST_S))
            at[there:] = paced(n + 1 - there, begin, until)[1:]
            spans.append((begin, until))
        return at, spans


def paced(n: int, f0: float, f1: float) -> np.ndarray:
    """``n`` moments from ``f0`` to ``f1`` that set off and arrive gently."""
    u = np.linspace(0, 1, n) if n > 1 else np.zeros(1)
    return f0 + (f1 - f0) * (0.45 * u + 0.55 * (3 * u**2 - 2 * u**3))


# ----------------------------------------------------------------------------------------------------------- the page
class Page:
    def __init__(self, doc: dict, s: Series, when: When, style: Style, size: tuple[int, int], area: Box):
        self.doc, self.s, self.when, self.style = doc, s, when, style
        self.tall = size[1] > size[0]
        self.w = 1080.0 if self.tall else 1920.0
        self.h = round(self.w * size[1] / size[0], 3)
        self.area = area
        self.nodes: list[dict] = []
        self.shapes: dict[str, Any] = {}
        self.palette = colours(style)
        if (
            doc["kind"] in PLACES
            and min(contrast(self.palette["figure"], self.palette[g]) for g in ("land", "sea")) < TEXT_CONTRAST
        ):
            self.palette["figure"] = self.palette["ink"]  # a value can stand on the land
        self.faces = self._faces()
        self.texts: list[Box] = []  # where text stands
        self.drawn: list[dict] = []  # which node stands for which cell: read by the check
        self.facts: list[dict] = []
        self.scale: dict[str, float] = {}
        self.source = ""
        self.spans: list[tuple[float, float]] = []  # when rows come in
        self._n = 0

    def id(self, name: str) -> str:
        self._n += 1
        return f"{name}-{self._n}"

    def add(self, node: dict) -> dict:
        node.setdefault("on", [0, self.when.frames])
        self.nodes.append(node)
        return node

    # -- text
    def wide(self, text: str, size: float, bold: bool = False) -> float:
        lead, rest = self._sign(text, bold)
        return (lead + (S.advances(self.face(bold), rest, self.tracking(bold))[-1] if rest else 0.0)) * size

    def _sign(self, text: str, bold: bool) -> tuple[float, str]:
        """The width of the sign before a value, and what follows it. In a display face a minus is a hairline, or looks like
        another sign: there it is the plain face's, as in a made scene."""
        if self.face(bold) in (self.style.small, self.style.big) or text[:1] not in ("+", MINUS):
            return 0.0, text
        return S.advance(self.style.big, text[0]) + self.tracking(bold), text[1:]

    def outline(self, text: str, bold: bool) -> tuple[S.Polys, float]:
        """A line of text as outlines (its left edge and baseline at 0, em 1), and its width."""
        lead, rest = self._sign(text, bold)
        polys, em = S.text(self.face(bold), rest, self.tracking(bold))
        if lead:
            polys = [[round(v + (0 if k % 2 else lead), 4) for k, v in enumerate(p)] for p in polys]
            polys = [*S.glyph(self.style.big, text[0]), *polys]
        return polys, em + lead

    def _faces(self) -> tuple[str, str]:
        """The faces of small and of large text. A display face of the made scenes that lacks one letter of the page leaves
        all of it to the plain one: two faces in one title look like a mistake."""
        plain = self.style.small, self.style.big
        look = _look(self.style)
        face = look.face if look else self.style.display
        if not face or face == self.style.big:
            return plain
        d, s = self.doc, self.s
        marked = [*d.get("marks", []), *d.get("groups", [])]
        said = [d["title"], d.get("note", ""), d["source"], *(m.get("label", "") for m in marked), *s.names, *s.y]
        said += [s.table.text(s.rows[m["k"]], d["name"]) for m in s.marks if d.get("name")]
        said += [f[k] for c in s.y for f in (self.format(c),) for k in ("before", "after")]
        letters = "".join(dict.fromkeys("".join(said) + "0123456789.,+" + MINUS))
        if missing(face, letters):
            return plain
        return (face if look else self.style.small), face

    def face(self, bold: bool) -> str:
        return self.faces[bold]

    def tracking(self, bold: bool) -> float:
        if self.faces[bold] not in (self.style.small, self.style.big):
            return 0.012  # as in a made scene
        return -0.022 if bold else -0.012

    def letters(self, text: str, bold: bool) -> None:
        """A text the face has no letters for would be a row of boxes: it is refused."""
        if odd := missing(self.face(bold), text):
            raise ValueError(f"the letters of this taste have no {odd!r} ({text!r}). Write it in other letters")

    def text(
        self, text: str, size: float, x: float, y: float, role: str = "ink", bold: bool = False, f: float = 0.0, align: float = 0.0,
        turned: bool = False,
    ) -> dict:  # fmt: skip
        """One line with its baseline at ``y``; ``align`` 0 starts it at ``x``, 1 ends it there. From frame ``f`` on it
        is uncovered from left to right. ``turned``: it reads upwards and ends at ``y``, with its middle on ``x``."""
        self.letters(text, bold)
        polys, em = self.outline(text, bold)
        id_ = self.id("text")
        if turned:
            half = 0.35
            polys = [[round(v, 4) for a, b in zip(p[::2], p[1::2]) for v in (b + half, em - a)] for p in polys]
            self.shapes[id_] = [[role, polys]]
            self.texts.append((x - 0.6 * size, y, x + 0.6 * size, y + em * size))
            return self.add({
                "id": id_, "kind": "shape", "shape": id_, "_text": text, "_role": role,
                "x": [[0, round(x, 2), "lin"]], "y": [[0, round(y, 2), "lin"]], "s": [[0, round(size, 2), "lin"]],
            })  # fmt: skip
        self.shapes[id_] = [[role, polys]]
        left = x - em * size * align
        node = {
            "id": id_, "kind": "shape", "shape": id_, "on": [int(max(0, f)), self.when.frames], "_text": text, "_role": role,
            "x": [[0, round(left, 2), "lin"]], "y": [[0, round(y, 2), "lin"]], "s": [[0, round(size, 2), "lin"]],
        }  # fmt: skip
        if f > 0:
            self.uncover(node, f, em)
        self.texts.append((left, y - 0.80 * size, left + em * size, y + 0.24 * size))
        return self.add(node)

    def uncover(self, node: dict, f: float, em: float) -> None:
        f, d = float(round(f)), self.when.fr(WRITE_S)
        node["cover"] = [
            [[0, -OPEN, "lin"]],
            [[f, -0.06, "lin"], [f + d, round(em + 0.08, 3), "io"], [f + d + 1, OPEN, "hold"]],
            -1.3,
            0.5,
        ]

    def number(self, track: list, fmt: dict, size: float, x: float, y: float, values: Sequence[float], f: float = 0.0) -> dict:
        """A number that starts at ``x`` and steps from value to value: ``values`` are all it stands on. It never runs, so its
        figures stand as in a text, not on one width."""
        from ..play import digits  # noqa: PLC0415

        for v in values:
            self.shown(v, fmt)
        letters, tracking = {}, self.style.tracking if self.face(True) == self.style.big else 0.012
        for ch in sorted({c for v in values for c in digits({"format": fmt}, v)}):
            face = self.style.big if ch in ("+", MINUS) else self.face(True)
            name, wide = f"glyph-{ord(ch)}", S.advance(face, ch)
            self.shapes.setdefault(name, [["figure", S.glyph(face, ch) if ch.strip() else []]])
            letters[ch] = [name if ch.strip() else "", round(wide, 4), 0.0]
        node = {
            "id": self.id("number"), "kind": "number", "format": fmt, "letters": letters, "tracking": tracking, "align": 0.0,
            "_role": "figure", "value": track, "on": [int(max(0, f)), self.when.frames],
            "x": [[0, round(x, 2), "lin"]], "y": [[0, round(y, 2), "lin"]], "s": [[0, round(size, 2), "lin"]],
        }  # fmt: skip
        em = max(sum(letters[c][1] + tracking for c in digits({"format": fmt}, v)) for v in values)
        if f > 0:
            self.uncover(node, f, em)
        self.texts.append((x, y - 0.80 * size, x + em * size, y + 0.24 * size))
        return self.add(node)

    def wrap(self, text: str, size: float, room: float, bold: bool = False) -> list[str]:
        """The text in as few lines as fit ``room``, about equally long."""
        words = text.split()
        if max(self.wide(w, size, bold) for w in words) > room:
            raise ValueError(f"{max(words, key=len)!r} is too long for the picture")

        def lines(most: float) -> list[str]:
            out = [words[0]]
            for w in words[1:]:
                more = f"{out[-1]} {w}"
                if self.wide(more, size, bold) <= most:
                    out[-1] = more
                else:
                    out.append(w)
            return out

        best = lines(room)
        for k in range(19, 5, -1):
            if max(self.wide(w, size, bold) for w in words) > room * k / 20 or len(got := lines(room * k / 20)) > len(best):
                break
            best = got
        return best

    def ticker(self, names: list[str], frames: Sequence[float], size: float, x: float, y: float, f: float) -> dict[str, Any]:
        """The name of the row that is reached (a year, a day): ``names[k]`` from ``frames[k]`` on."""
        if all(n.isdigit() and str(int(n)) == n for n in names):
            fmt = {"before": "", "after": "", "decimals": 0, "group": False}
            return self.number([[a, int(n), "hold"] for a, n in zip(frames, names)], fmt, size, x, y, [int(n) for n in names], f)
        runs: list[tuple[str, float]] = []
        for n, a in zip(names, frames):
            if not runs or runs[-1][0] != n:
                runs.append((n, a))
        box, before = (x, y - 0.80 * size, x + max(self.wide(n, size, True) for n, _ in runs), y + 0.24 * size), len(self.texts)
        node: dict[str, Any] = {}
        for k, (n, a) in enumerate(runs):
            node = self.text(n, size, x, y, bold=True, f=f if k == 0 else 0.0)
            node["on"] = [int(a), int(runs[k + 1][1]) if k + 1 < len(runs) else self.when.frames]
        self.texts[before:] = [box]
        return node

    def head(self, room: float) -> Box:
        """The title, the note under it and the source at the foot; the box of the first two."""
        x0, y0, _, y1 = self.area
        size, note = TITLE * (0.95 if self.tall else 1.0), NOTE
        rows = self.wrap(self.doc["title"], size, room, True)
        while len(rows) > (4 if self.tall or room < 0.5 * self.w else 2) and size > 56:
            size -= 6
            rows = self.wrap(self.doc["title"], size, room, True)
        y, right = y0 + 0.74 * size, x0
        for k, row in enumerate(rows):
            self.text(row, size, x0, y + k * LEAD * size, bold=True)
            right = max(right, x0 + self.wide(row, size, True))
        y += (len(rows) - 1) * LEAD * size
        for k, row in enumerate(self.wrap(self.doc["note"], note, room) if self.doc.get("note") else []):
            y += 1.72 * note if k == 0 else 1.3 * note
            self.text(row, note, x0, y, "quiet")
            right = max(right, x0 + self.wide(row, note))
        said = f"Source: {self.doc['source']}"
        small = min(SOURCE, SOURCE * (self.area[2] - x0) / self.wide(said, SOURCE))
        self.source = self.text(said, small, x0, y1 - 0.24 * SOURCE, "quiet")["id"]
        return x0, y0, right, y + 0.3 * note

    @property
    def foot(self) -> float:
        """The lowest line a picture may reach: above the source."""
        return self.area[3] - 2.0 * SOURCE

    # -- values
    def format(self, column: str = "") -> dict:
        """How a value of the column is written: with a sign when there are values on both sides of zero."""
        have = [v for k in range(len(self.s.rows)) if (v := self.s.value(k, column)) is not None]
        col = self.s.table.column(column or self.s.y[0])
        given = unit_of(self.doc, column or self.s.y[0], self.s.y) if self.s.y else self.doc.get("unit")
        before, after = (col.before, col.unit) if given is None else ("", given)  # else as the file writes it
        return {
            "before": before, "after": after, "decimals": self.s.decimals(column),
            "group": max(map(abs, have)) >= 10_000,  # 2007 can be a year
            "sign": min(have) < 0 < max(have),
        }  # fmt: skip

    def write(self, value: float, column: str = "") -> str:
        from ..play import digits  # noqa: PLC0415

        fmt = self.format(column)
        self.shown(value, fmt)
        return digits({"format": fmt}, value)

    @staticmethod
    def shown(value: float, fmt: dict) -> None:
        """A value is never written as a zero it is not."""
        from ..play import rounded  # noqa: PLC0415

        if value and not rounded(value, fmt["decimals"]):
            raise ValueError(
                f"{value:g} would read as 0 with {fmt['decimals']} decimals. Allow more, or give it in a smaller unit"
            )

    # -- where a text finds room
    def callout(
        self, value: str, name: str, tip: tuple[float, float], within: Box, taken: list[Box], f: float, size: float = VALUE
    ) -> list[dict]:
        """A large value with its name under it, as near to ``tip`` as it covers nothing in ``taken``, and a thin line to
        it where it has to stand further off."""
        big = size * (0.86 if self.tall else 1.0)
        x0, y0, x1, y1 = within
        blocks = (
            np.array([*taken, *((a - 16, b - 26, c + 16, d + 26) for a, b, c, d in self.texts)]) if taken or self.texts else None
        )
        best: tuple[float, float, float] | None = None
        rows, wide, high = [name], 0.0, 0.0
        for share in (0.26, 0.42) if self.tall else (0.26,):  # the name on two short lines or on a long one: what lies nearer
            lines = self.wrap(name, NAME, max(9 * NAME, self.wide(value, big, True), share * self.w))
            w = max(self.wide(value, big, True), *(self.wide(r, NAME) for r in lines))
            h = 0.74 * big + 1.45 * NAME + 1.25 * NAME * (len(lines) - 1) + 0.24 * NAME
            for left in np.linspace(x0, x1 - w, 60) if x1 - w > x0 else [x0]:
                for top in np.linspace(y0, y1 - h, 40) if y1 - h > y0 else [y0]:
                    a, b, c, d = left - 18, top - 14, left + w + 18, top + h + 14
                    if (
                        blocks is not None
                        and ((blocks[:, 0] < c) & (a < blocks[:, 2]) & (blocks[:, 1] < d) & (b < blocks[:, 3])).any()
                    ):
                        continue
                    aside = max(a - tip[0], tip[0] - c, 0.0)
                    level = abs(top + 0.37 * big - tip[1])  # the middle of its figures beside the tip
                    cost = 3.0 * aside + level + 0.6 * abs(left + w / 2 - tip[0])
                    if best is None or cost < best[0]:
                        best, rows, wide, high = (cost, float(left), float(top)), lines, w, h
        if best is None:
            raise ValueError(f"there is no room for {value!r} in the picture. Show fewer rows, or point out less")
        _, left, top = best
        before = len(self.texts)
        made = [self.text(value, big, left, top + 0.74 * big, "figure", bold=True, f=f)]
        for k, r in enumerate(rows):
            made.append(
                self.text(r, NAME, left, top + 0.74 * big + 1.45 * NAME + 1.25 * NAME * k, "ink", f=f + self.when.fr(0.12))
            )
        self.texts[before:] = [(left, top, left + wide, top + high)]
        end = left + wide + 22 if tip[0] > left + wide else left - 22 if tip[0] < left else None
        if end is not None and abs(end - tip[0]) > 40 and top + 4 < tip[1] < top + high - 4:
            row = (min(end, tip[0]) + 1, tip[1] - 3, max(end, tip[0]) - 14, tip[1] + 3)
            if (
                blocks is None
                or not (
                    (blocks[:, 0] < row[2]) & (row[0] < blocks[:, 2]) & (blocks[:, 1] < row[3]) & (row[1] < blocks[:, 3])
                ).any()
            ):
                self.hair([end, tip[1], tip[0] + (10 if tip[0] < end else -10), tip[1]], f, 0.35)
        return made

    def hair(self, points: list[float], f: float = -1.0, d: float = 0.6, colour: str = "hair", width: float = 3.0) -> dict:
        """A thin line, there from the start (``f`` < 0) or drawn from frame ``f`` on."""
        b = [[0, 1.0, "lin"]] if f < 0 else [[f, 0.0, "lin"], [f + self.when.fr(d), 1.0, "out"]]
        return self.add(
            {
                "id": self.id("line"), "kind": "line", "points": [round(v, 2) for v in points], "width": width, "colour": colour,
                "a": [[0, 0.0, "lin"]], "b": b, "on": [int(max(0, f)), self.when.frames],
            }
        )  # fmt: skip

    # -- what keeps moving a little while somebody speaks
    def quiet(self) -> list[tuple[float, float]]:
        """The stretches in which no row comes in."""
        out, at = [], 0.0
        for a, b in [*self.spans, (float(self.when.frames), 0.0)]:
            if a - at > self.when.fr(0.5):
                out.append((at, a))
            at = max(at, b)
        return out

    def ring(self, x: float, y: float, f: float, until: float | None = None, size: float = 30.0) -> dict:
        """A thin ring that breathes round a point: here is what this is about."""
        until = float(self.when.frames) if until is None else until
        self.shapes.setdefault("ring", [["mark", [disc(28), [0.86 * v for v in disc(28)]]]])
        half = max(self.when.fr(0.9), 1.0)
        n = max(1, math.ceil((until - f) / half))
        s: list[Any] = [[f + k * half, round(size * (2.1 if k % 2 else 1.25), 2), "io"] for k in range(n + 1)]
        if f > 0:
            s = [[f, 0.0, "lin"], *([a + self.when.fr(0.4), b, e] for a, b, e in s)]
        return self.add({
            "id": self.id("ring"), "kind": "shape", "shape": "ring", "on": [int(f), int(until)], "_alive": True,
            "x": [[0, round(x, 2), "lin"]], "y": [[0, round(y, 2), "lin"]], "s": s,
        })  # fmt: skip

    def stands_for(self, node: dict, how: str, k: int, column: str = "", **more: Any) -> None:
        """Say which cell a node shows: the check reads the file again and measures the node."""
        self.drawn.append({"node": node["id"], "how": how, "row": self.s.rows[k], "column": column or self.s.y[0], **more})

    def happens(self, do: str, f: float) -> None:
        self.facts.append({"word": 0, "f": int(f), "do": do, "of": self.doc["kind"]})

    def score(self) -> dict:
        n = self.when.frames
        return {
            "w": self.w, "h": self.h, "fps": self.when.fps, "frames": n, "palette": self.palette,
            "camera": {"x": [[0, 0.0, "lin"]], "y": [[0, 0.0, "lin"]], "z": [[0, 1.0, "lin"], [n, 1.0 + 0.3 * self.style.push, "lin"]]},
            "shapes": self.shapes, "nodes": self.nodes, "facts": self.facts, "area": list(self.area), "map": None,
            "_drawn": self.drawn, "_scale": self.scale, "_source": self.source, **({"look": self.style.made} if _look(self.style) else {}),
        }  # fmt: skip


def column_shape(x: float, wide: float, zero: float, tip: float) -> tuple[list[float], list[float]]:
    """A bar lying flat on the zero line, and grown to ``tip`` with a soft end: as many points each."""
    r = min(9.0, 0.32 * wide, abs(tip - zero))
    a = np.linspace(0, math.pi / 2, 5)
    side = 1 if tip > zero else -1
    right = [(x + wide / 2 - r + r * math.cos(t), tip - side * (r - r * math.sin(t))) for t in a]
    left = [(x - wide / 2 + r - r * math.cos(t), y) for (_, y), t in zip(reversed(right), reversed(a))]
    ring = [(x + wide / 2, zero), *right, *left, (x - wide / 2, zero)]
    flat = [(px, zero) for px, _ in ring]
    return [round(v, 2) for p in flat for v in p], [round(v, 2) for p in ring for v in p]


@functools.lru_cache(maxsize=4096)
def _drawn(path: str, ch: str) -> bytes:
    from PIL import ImageFont  # noqa: PLC0415

    mask = ImageFont.truetype(path, 48).getmask(ch)
    return bytes(list(mask)) + bytes(str(mask.size), "ascii")


def missing(path: str, text: str) -> str:
    """The first letter of ``text`` the face has no shape for: it would draw the box that stands for none."""
    none = _drawn(path, "\U0010ffff")
    return next((c for c in text if not c.isspace() and _drawn(path, c) == none), "")


Builder = Callable[[Page], None]
__all__ = ["Page", "When", "box", "chart_palette", "colours", "column_shape", "contrast", "paced"]
