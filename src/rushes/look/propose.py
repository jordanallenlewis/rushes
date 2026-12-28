"""From a reading (`rushes.look.read`) to a profile: one row per thing a viewer would name, with its settings.

A row says in plain words what was seen, when, and how sure that is. What is under ``SURE`` is a question: it carries what
it looks like (``guess``) and stays out of the profile until the person answers. ``cannot`` lists what the video does and
Rushes has no setting for, with what happens instead; ``not_read`` what this version does not look at.

Invariants:
- An unsure value is never written unless the person chose it. Test: tests/test_look_propose.py::test_an_unsure_value_is_asked_and_not_written
- The shared profile names no video. Test: tests/test_look_propose.py::test_the_profile_can_be_shared_and_names_no_video
- A base given as a file works from any folder. Test: tests/test_look_propose.py::test_a_relative_base_still_works_from_another_folder
- Every choice of every row is a valid setting. Test: tests/test_look_propose.py::test_every_choice_validates
"""

from __future__ import annotations

import colorsys
import functools
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import fonts, profiles
from ..contract import RushesError
from ..profile_edit import toml_value
from . import letters as L
from .read import SURE, rgb_of

COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
SHAPES = {"wide": (16 / 9, 1920, 1080, "Wide, 16:9"), "upright": (9 / 16, 1080, 1920, "Upright, 9:16"),
          "square": (1.0, 1080, 1080, "Square"), "tall": (4 / 5, 1080, 1350, "Upright, 4:5")}  # fmt: skip
# what a caption can be set in: the family, bold or not, the pair for large words that belongs to it, and its name
FACES = {
    "plain": ("Inter", False, "clean", "Plain letters: Inter"),
    "bold": ("Inter", True, "clean", "Bold letters: Inter Bold"),
    "narrow": ("Anton", False, "poster", "Heavy, narrow letters: Anton"),
    "serif": ("Instrument Serif", False, "editorial", "Letters with serifs: Instrument Serif"),
    "heavy-serif": ("Abril Fatface", False, "editorial", "Heavy letters with serifs: Abril Fatface"),
}
PAIRS = {
    "editorial": ("Instrument Serif", False, "Serifs, the big word in italics: Instrument Serif"),
    "contrast": ("Inter", False, "Plain letters, the big word in serif italics: Inter and Instrument Serif"),
    "clean": ("Inter", False, "Plain letters, the big word bold: Inter"),
    "poster": ("Inter", False, "Plain letters, the big word heavy and narrow: Inter and Anton"),
}
NOT_READ = ["Who is in the picture, how large and on which side"]
ORDER = "Which parts come in which order (only told for a video of up to 2 minutes)"
WHOLE = (
    "graphics.type",
    "transitions.broll_in",
    "transitions.broll_out",
    "transitions.layout",
)  # settings of several values: written as one, so what the base profile has there comes along
SOFT = {"dissolve": "One picture melts into the next", "dip": "The picture goes dark and comes back"}


def _file(family: str, bold: bool) -> Path:
    return fonts.BUNDLED.get(family.casefold()) or (fonts.BOLD if bold else fonts.REGULAR)


@functools.lru_cache(maxsize=16)
def tall(font: Path, upper: bool) -> float:
    """What the reader measures as the height of this font's letters, per em."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415

    f, got = ImageFont.truetype(str(font), 64), []
    for text in L.SAMPLE:
        im = Image.new("RGB", (1400, 400), (20, 20, 20))
        ImageDraw.Draw(im).text((40, 240), text.upper() if upper else text, font=f, fill=(240, 240, 240), anchor="ls")
        got += [r.cap / 64 for r in L.rows(np.asarray(im)) if len(r.letters) >= 8]
    return float(np.median(got))


def caption_size(height: float, face: str, upper: bool) -> float:
    """``captions.size`` for letters of ``height`` (share of the picture): libass counts a font's whole cell."""
    font = _file(*FACES[face][:2])
    return round(min(0.2, max(0.02, height / tall(font, upper) * fonts.cell(font))), 4)


class _Rows:
    def __init__(self, values: dict[str, dict]):
        self.v, self.rows = values, []

    def get(self, name: str, default: Any = None) -> Any:
        return self.v[name]["value"] if name in self.v else default

    def sure(self, *names: str) -> float:
        return min((self.v[n]["sure"] for n in names if n in self.v), default=0.0)

    def add(  # noqa: PLR0913
        self, id: str, part: str, title: str, says: str, source: list[str], pick: str, choices: list[dict], **more: Any
    ) -> None:
        sure = more.pop("sure", None)
        sure = self.sure(*source) if sure is None else sure
        first = self.v.get(source[0], {})
        row = {
            "id": id,
            "part": part,
            "title": title,
            "says": f"Perhaps: {says[0].lower()}{says[1:]}" if sure < SURE else says,
            "sure": round(sure, 2),
            "ask": sure < SURE,
            "at": first.get("at", []),
            "seen": first.get("seen", ""),
            "guess": pick,
            "pick": None if sure < SURE else pick,
            "choices": choices,
        }
        self.rows.append(row | more)


def _c(id: str, label: str, **keys: Any) -> dict:
    return {"id": id, "label": label, "keys": {k.replace("__", "."): v for k, v in keys.items()}}


def named(h: str) -> str:
    """A colour in plain words with its code: "light blue (#7cddfb)"."""
    hue, light, full = colorsys.rgb_to_hls(*(v / 255 for v in rgb_of(h)))
    if light > 0.94:
        return f"white ({h})"
    if light < 0.09:
        return f"black ({h})"
    spread = max(rgb_of(h)) - min(rgb_of(h))
    if full < 0.12 or spread < 22:
        return f"{'light ' if light > 0.75 else 'dark ' if light < 0.3 else ''}grey ({h})"
    if light < 0.42 and 20 <= hue * 360 < 80:
        return f"{'brown' if hue * 360 < 48 else 'olive'} ({h})"
    if light > 0.7 and (hue * 360 < 14 or hue * 360 >= 330):
        return f"pink ({h})"
    names = (
        (14, "red"),
        (42, "orange"),
        (68, "yellow"),
        (165, "green"),
        (195, "turquoise"),
        (255, "blue"),
        (290, "purple"),
        (345, "pink"),
        (361, "red"),
    )
    name = next(n for top, n in names if hue * 360 < top)
    return f"{'light ' if light > 0.7 else 'dark ' if light < 0.25 else ''}{name} ({h})"


def _luma(h: str) -> float:
    r, g, b = rgb_of(h)
    return 0.299 * r + 0.587 * g + 0.114 * b


def propose(reading: dict) -> dict:
    """``{rows, cannot, not_read, summary}`` for a reading."""
    r = _Rows(reading["values"])
    kind = r.get("text.kind", "none")
    cannot: list[dict] = []
    _words(r, kind)
    if kind != "none":
        _letters(r, kind, cannot)
        _colours(r, kind, cannot)
        _coming_in(r, kind, cannot)
    _picture(r, reading, cannot)
    _sound(r)
    doc = {"rows": r.rows, "cannot": cannot, "not_read": NOT_READ + ([] if "order.parts" in r.v else [ORDER])}
    return doc | {"summary": summary(doc)}


def _not(cannot: list[dict], what: str, instead: str, sure: float = 1.0, part: str | None = None) -> None:
    what = what if sure >= SURE else f"Perhaps: {what[0].lower()}{what[1:]}"
    cannot.append({"part": part, "what": what, "instead": instead})


def _words(r: _Rows, kind: str) -> None:
    cover = r.get("text.cover", 0.0)
    pick = "none" if kind == "none" else "captions" if kind == "captions" else "all" if cover >= 0.5 else "key"
    says = {
        "none": "No words are on screen.",
        "captions": "The words stand on one line, as captions.",
        "all": "The spoken words are set large, in changing places.",
        "key": "Some sentences are set large, in changing places.",
    }[pick]
    why = r.v.get("text.kind", {}).get("seen", "")
    if pick == "none" and r.sure("text.kind") < SURE and why not in ("", "no text was found"):
        says = f"No words are on screen, but {why}."
    off = {"graphics__type__where": "off"}
    on = {"captions__mode": "running", "captions__burn": True}
    r.add("words", "Words", "How words are shown", says, ["text.kind"], pick, [
        _c("captions", "Captions on one line", **on, **off),
        _c("all", "Large words, every sentence", **on, graphics__type__where="all"),
        _c("key", "Large words, the main sentences", **on, graphics__type__where="key"),
        _c("none", "No words on screen", captions__burn=False, **off),
    ])  # fmt: skip


def _letters(r: _Rows, kind: str, cannot: list[dict]) -> None:
    serif, bold, narrow = r.get("text.serif", False), r.get("text.bold", False), r.get("text.narrow", False)
    face = (
        "heavy-serif"
        if serif and r.get("text.pen", 0) >= 0.2
        else "serif"
        if serif
        else "narrow"
        if narrow
        else "bold"
        if bold
        else "plain"
    )
    if kind == "large":
        big = "text.big.serif" in r.v
        pick = (
            "editorial"
            if serif
            else "contrast"
            if big and r.get("text.big.serif")
            else "poster"
            if big and r.get("text.big.narrow")
            else "clean"
        )
        deciding = (
            ["text.serif"]
            if serif or not big
            else ["text.serif", "text.big.serif"]
            if not r.get("text.big.narrow")
            else ["text.serif", "text.big.narrow"]
        )
        r.add("letters", "Words", "Letters", f"{PAIRS[pick][2].split(':')[0]}.", deciding, pick, [
            _c(k, label, graphics__type__fonts=k, brand_values__font=family, captions__bold=heavy) for k, (family, heavy, label) in PAIRS.items()
        ])  # fmt: skip
        font = _file(PAIRS[pick][0], PAIRS[pick][1])
        like = r.get("text.size", 0.055) / (tall(font, False) * 0.9 * 0.1)
        size = round(min(1.6, max(1.0, like)), 2)
        if like < 0.92:
            instead = "They are set a little larger, so that every word can be read."
            cannot.append({"part": "size", "what": "Large words this small", "instead": instead})
        r.add("size", "Words", "Size of the letters", f"Small words are {100 * r.get('text.size', 0):.1f} % of the picture's height.", ["text.size"], "same", [
            _c("same", "As in the video", graphics__type__size=size),
            _c("smaller", "Smaller", graphics__type__size=round(size * 0.85, 2)),
            _c("larger", "Larger", graphics__type__size=round(min(1.6, size * 1.2), 2)),
        ])  # fmt: skip
        side = r.get("text.side", "both")
        side = {"left": "left", "right": "right"}.get(side, "auto")
        r.add("place", "Words", "Where they stand", {"left": "On the left.", "right": "On the right.", "auto": "On both sides by turns."}[side], ["text.side"], side, [
            _c("auto", "The free side", graphics__type__side="auto"), _c("left", "Left", graphics__type__side="left"), _c("right", "Right", graphics__type__side="right"),
        ])  # fmt: skip
        if r.get("text.upper") and r.sure("text.upper") >= SURE:
            cannot.append(
                {"part": "case", "what": "Large words in capitals", "instead": "Large words keep the letters as spoken."}
            )
        return
    upper = bool(r.get("text.upper", False))
    decide = ["text.serif"] if serif else ["text.serif", "text.narrow"] if narrow else ["text.serif", "text.bold"]
    r.add("letters", "Words", "Letters", f"{FACES[face][3].split(':')[0]}.", decide, face, [
        _c(k, label, brand_values__font=family, captions__bold=heavy, graphics__type__fonts=pair) for k, (family, heavy, pair, label) in FACES.items()
    ])  # fmt: skip
    r.add("case", "Words", "Capitals", "Everything is in capitals." if upper else "Capitals only where a sentence has them.", ["text.upper"], "upper" if upper else "as_spoken", [
        _c("as_spoken", "As spoken", captions__case="as_spoken"), _c("upper", "ALL CAPITALS", captions__case="upper"), _c("lower", "all small", captions__case="lower"),
    ])  # fmt: skip
    size = caption_size(r.get("text.size", 0.047), face, upper)
    r.add("size", "Words", "Size of the letters", f"They are {100 * r.get('text.size', 0):.1f} % of the picture's height.", ["text.size"], "same", [
        _c("same", "As in the video", captions__size=size),
        _c("smaller", "Smaller", captions__size=round(max(0.02, size * 0.8), 4)),
        _c("larger", "Larger", captions__size=round(min(0.2, size * 1.2), 4)),
    ])  # fmt: skip
    if r.get("text.italic"):
        _not(cannot, "Letters that lean", "The letters stand upright.", r.sure("text.italic"))
    y = round(min(0.97, max(0.1, r.get("text.y", 0.88))), 3)
    where = "At the bottom." if y > 0.8 else "In the lower half." if y > 0.58 else "In the middle." if y > 0.38 else "At the top."
    r.add("place", "Words", "Where they stand", where, ["text.y"], "same", [
        _c("same", f"As in the video, {round(100 * y)} % down", captions__position=y),
        _c("bottom", "Bottom", captions__position=0.9), _c("middle", "Middle", captions__position=0.55), _c("top", "Top", captions__position=0.16),
    ])  # fmt: skip
    one, two = bool(r.get("text.single")), r.get("text.lines", 1) >= 2
    chars = min(60, max(10, r.get("text.chars", 32)))
    pick = "word" if one else "two" if two else "one"
    # how long a line may get is only set where the letters could be counted
    long = {"captions__max_chars": chars} if "text.chars" not in r.v or r.sure("text.chars") >= SURE else {}
    r.add("amount", "Words", "How much at once", {"word": "One word at a time.", "two": "Two lines at a time.", "one": f"One line of up to {chars} letters." if long else "One line at a time."}[pick],
          ["text.single", "text.lines"], pick, [
        _c("one", "One line", captions__show="cue", captions__lines=1, **long),
        _c("two", "Two lines", captions__show="cue", captions__lines=2, **long),
        _c("word", "One word", captions__show="word", captions__lines=1),
    ])  # fmt: skip
    if r.get("text.side", "middle") != "middle":
        cannot.append({"part": None, "what": "Captions beside the middle", "instead": "Captions stay in the middle of the line."})


def _colours(r: _Rows, kind: str, cannot: list[dict]) -> None:
    ink = str(r.get("colour.ink", "#ffffff"))
    ground = str(r.get("colour.ground") or r.get("colour.paper") or "#101010")
    says = f"The words are {named(ink)}."
    dark_words = _luma(ink) < 105
    both = ["brand_values.text_color", "graphics.type.colour"]
    if kind == "large" and dark_words:
        paper = ground if _luma(ground) >= 150 else "#f7f5f0"
        cannot.append(
            {
                "part": "ink",
                "what": "Dark words on a light ground",
                "instead": f"Large words stand on a dark shade, so they take the ground's colour, {paper}.",
            }
        )
        says, ink = (
            f"The words are {named(ink)} on {named(ground)}. Rushes sets large words light on dark, so they become {named(paper)}.",
            paper,
        )
    r.add("ink", "Colours", "Colour of the words", says, ["colour.ink"], "same", [
        _c("same", ink, brand_values__text_color=ink, graphics__type__colour=ink), _c("white", "White", brand_values__text_color="#ffffff", graphics__type__colour="#ffffff"),
    ], custom="colour", sets=both)  # fmt: skip
    accent, job = str(r.get("colour.accent") or ""), r.get("colour.job", "none")
    if job in ("pill", "marker"):
        what = "the word being said" if job == "pill" else "single words"
        pick, says = "spoken" if job == "pill" else "keywords", f"A box in {named(accent)} lies behind {what}."
        if kind != "large":
            _not(cannot, f"A box behind {what}", "The word itself takes that colour.", r.sure("colour.accent", "colour.job"))
    elif accent:
        pick, says = (
            ("spoken", f"The word being said turns {named(accent)}.")
            if job == "spoken"
            else ("keywords", f"Single words are {named(accent)}.")
        )
    else:
        pick, says = "none", "Every word has one colour."
    shade = accent or "#ffd34d"
    if kind == "large" and accent:
        cannot.append(
            {
                "part": "accent",
                "what": f"A second colour ({accent}) for the big word",
                "instead": "Large words have one colour. The second one goes to cards and captions.",
            }
        )
    r.add("accent", "Colours", "Second colour", says, ["colour.accent", "colour.job"], pick, [
        _c("spoken", "For the word being said", captions__highlight="spoken", brand_values__accent_color=shade),
        _c("keywords", "For numbers", captions__highlight="keywords", captions__accent_numbers=True, brand_values__accent_color=shade),
        _c("none", "None", captions__highlight="none"),
    ], colour=shade, custom="accent", sets=["brand_values.accent_color"])  # fmt: skip
    if kind == "large":
        depth = 0.95 if _luma(ground) < 60 else 0.85
        r.add("shade", "Colours", "Shade behind large words", f"Behind the words it is {named(ground)}.", ["colour.ground"], "deep" if depth > 0.9 else "soft", [
            _c("deep", "Deep", graphics__type__dark=0.95), _c("soft", "Some of the room stays visible", graphics__type__dark=0.85),
        ])  # fmt: skip
        return
    box, line = r.get("text.box", 0.0), r.get("text.outline", 0.0)
    pick = "box" if box else "line" if line else "bare"
    # libass counts the outline in shares of the font size, the reader in shares of a letter's height
    width = round(min(0.3, max(0.01, line * 0.6)), 3) if line else 0.05
    seen = str(r.get("text.edge_colour", ""))
    coloured = bool(seen) and max(rgb_of(seen)) >= 70
    edge = seen if coloured else "#101010" if not dark_words else "#f4f4f4"
    plate = str(r.get("text.plate", ""))
    lies = f"A box of {named(plate)} lies behind the words." if plate else "A dark box lies behind the words."
    r.add("edge", "Colours", "Edge of the letters", {"box": lies, "line": f"The letters have an outline in {named(seen)}." if coloured else "The letters have a dark outline.", "bare": "The letters have no outline and no box."}[pick],
          ["text.box"] if box else ["text.outline", "text.box"], pick, [
        _c("line", "Outline", captions__outline=width, captions__box=0.0, brand_values__outline_color=edge),
        _c("box", "Box", captions__box=round(min(1.0, box or 0.7), 2), captions__outline=0.0, brand_values__outline_color=plate or edge),
        _c("bare", "Neither", captions__outline=0.0, captions__box=0.0, captions__shadow=0.0),
    ])  # fmt: skip


def _coming_in(r: _Rows, kind: str, cannot: list[dict]) -> None:
    how = r.get("text.entrance", "none")
    says = {
        "none": "They are there at once.", "fade": "They fade in.", "pop": "They grow into place.", "rise": "They rise into place.", "words": "They come word by word.",
    }[how]  # fmt: skip
    if kind == "large":
        r.add("entrance", "Words", "How they come in", says, ["text.entrance"], "words" if how == "words" else "line", [
            _c("words", "Word by word", graphics__type__entrance="words"), _c("line", "The whole block sharpens", graphics__type__entrance="line"),
        ])  # fmt: skip
        if how in ("none", "pop", "rise"):
            what = "Large words that are there at once" if how == "none" else "Large words that move into place"
            cannot.append({"part": "entrance", "what": what, "instead": "Large words sharpen where they stand."})
        return
    if how == "words":
        _not(
            cannot,
            "Captions that build up word by word",
            "A caption shows its whole line at once.",
            r.sure("text.entrance"),
            "entrance",
        )
    r.add("entrance", "Words", "How they come in", says, ["text.entrance"], "none" if how == "words" else how, [
        _c("none", "At once", captions__animate="none"), _c("fade", "Fade in", captions__animate="fade"),
        _c("pop", "Grow", captions__animate="pop"), _c("rise", "Rise", captions__animate="rise"),
    ])  # fmt: skip


def _picture(r: _Rows, reading: dict, cannot: list[dict]) -> None:
    aspect = r.get("frame.shape", 16 / 9)
    pick = min(SHAPES, key=lambda k: abs(SHAPES[k][0] - aspect))
    near = abs(SHAPES[pick][0] - aspect) / aspect
    says = f"{SHAPES[pick][3]}." if near < 0.03 else f"{reading['size'][0]} x {reading['size'][1]}, closest to {SHAPES[pick][3]}."
    r.add("shape", "Picture", "Shape of the picture", says, ["frame.shape"], pick, [
        _c(k, label, render__width=w, render__height=h) for k, (_, w, h, label) in SHAPES.items()
    ])  # fmt: skip
    where = r.get("frame.where", "")
    if r.get("frame.bars"):
        _not(
            cannot,
            f"Black bars {where or 'at the edges'}, {round(100 * r.get('frame.bars'))} % on each side",
            "The picture fills the frame.",
            r.sure("frame.bars"),
        )
    if r.get("frame.border"):
        _not(
            cannot,
            f"A frame of {named(r.get('frame.border'))} {where or 'round the picture'}",
            "The picture fills the frame.",
            r.sure("frame.border"),
        )
    if r.get("frame.split"):
        _not(cannot, "Two pictures " + r.get("frame.split"), "One picture fills the frame at a time.", r.sure("frame.split"))
    parts = r.get("order.parts", [])
    if len(parts) > 1:
        said = ", then ".join(f"{p['kind']} for {round(p['to'] - p['from'])} s" for p in parts[:6]) + (
            " and so on" if len(parts) > 6 else ""
        )
        _not(
            cannot, f"Filmed and drawn parts in this order: {said}", "Your recording keeps its own order.", r.sure("order.parts")
        )
    drawn = r.get("picture.drawn", 0.0)
    moves = r.get("rhythm.zooms_per_min", 0.0) + r.get("rhythm.pushes_per_min", 0.0)
    pick = "off" if moves < 0.7 else "subtle" if moves <= 6 else "energetic"
    step = r.get("camera.step", 1.0)  # a hard step closer at a cut, as a second camera would show it
    near = {"moves__close_up": round(min(1.35, max(1.15, step)), 2)} if step >= 1.1 else {}
    said = f"It goes closer or further about {round(moves)} times a minute" + (
        f", at cuts by {round(100 * (step - 1))} %." if near else "."
    )
    r.add("camera", "Picture", "Camera moves", "The camera keeps its distance." if pick == "off" else said,
          ["rhythm.zooms_per_min", "rhythm.pushes_per_min"], pick, [
        _c("off", "None", moves__style="off", moves__close_up=1.0), _c("subtle", "A few, soft", moves__style="subtle", **near), _c("energetic", "Many", moves__style="energetic", **near),
    ], sure=min(r.sure("rhythm.zooms_per_min", "rhythm.pushes_per_min"), 0.6 if drawn > 0.5 else 1.0))  # fmt: skip
    how, lasts = r.get("change.kind", "cut"), round(min(1.5, max(0.1, r.get("change.seconds", 0.4))), 2)
    if "change.kind" in r.v and r.get("rhythm.cuts_per_min", 0.0):
        both = lambda style: {
            f"transitions__broll_{side}__{k}": v for side in ("in", "out") for k, v in (("style", style), ("duration_s", lasts))
        }  # noqa: E731
        r.add("changes", "Picture", "From one picture to the next", "The picture changes at once." if how == "cut" else f"{SOFT[how]}, in {lasts:g} s.", ["change.kind"], how, [
            _c("cut", "At once", transitions__broll_in__style="none", transitions__broll_out__style="none", transitions__layout__style="none"),
            _c("dissolve", "Melt into each other", **both("dissolve"), transitions__layout__style="dissolve", transitions__layout__duration_s=lasts),
            _c("dip", "Through black", **both("dip")),
        ])  # fmt: skip
    paper = r.get("colour.paper")
    if paper and drawn >= 0.08:
        r.add("paper", "Colours", "Ground of drawn pictures", f"{round(100 * drawn)} % of the video is drawn on {named(paper)}.", ["colour.paper"], "same", [
            _c("same", paper, scenes__paper=paper, scenes__ink="#1b1813" if _luma(paper) > 128 else "#f4efe4", brand_values__card_color=paper), _c("leave", "Leave as it is"),
        ])  # fmt: skip
    cuts = r.get("rhythm.cuts_per_min", 0.0)
    r.add("pace", "Picture", "Pace", f"The picture changes {cuts:g} times a minute.", ["rhythm.cuts_per_min"], "same", [
        _c("same", "Aim for this", style__targets={k: {"value": round(r.get(f"rhythm.{k}", 0.0), 2)} for k in ("cuts_per_min", "mean_piece_s")}), _c("leave", "Leave as it is"),
    ])  # fmt: skip


def _sound(r: _Rows) -> None:
    music, under = r.get("sound.music", False), r.get("sound.under_db")
    level = round(min(40.0, max(12.0, under if under is not None else 24.0)), 1)
    r.add("music", "Sound", "Music", f"Music plays {round(under)} dB under the voice." if music and under is not None else "Music plays under the voice." if music else "No music under the voice.",
          ["sound.music"], "under" if music else "none", [
        _c("under", "Under the voice", sound__music="auto", sound__music_under_db=level), _c("none", "None", sound__music="none"),
    ])  # fmt: skip
    hits, cuts = r.get("sound.hits", False), r.get("rhythm.cuts_per_min", 0.0)
    r.add("hits", "Sound", "Sounds on changes", "A sound strikes when the picture changes." if hits else "Changes of the picture are quiet.", ["sound.hits"], "on" if hits else "off", [
        _c("on", "Yes", sound__sfx="energetic" if cuts > 12 else "subtle", sound__sfx_on=["graphics", "transitions", "moves"], sound__sfx_density="lively"), _c("off", "No", sound__sfx="off"),
    ])  # fmt: skip


def summary(doc: dict) -> str:
    """The look in a few plain sentences, then what is asked."""
    sure = [x for x in doc["rows"] if not x["ask"]]
    order = ("words", "letters", "place", "ink", "accent", "entrance", "music")
    said = [x["says"] for k in order for x in sure if x["id"] == k]
    asks = [x["title"].lower() for x in doc["rows"] if x["ask"]]
    return " ".join(said) + (f" Not sure about: {', '.join(asks)}." if asks else "")


# ------------------------------------------------------------------------------------------------ the person's answers
def chosen(doc: dict, answers: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict], list[str]]:
    """(the settings, the rows the person set themselves, the ids of the questions still open). ``answers``: row id to the
    id of a choice, a colour for a colour row, or ``leave``."""
    answers = dict(answers or {})
    ids = {x["id"] for x in doc["rows"]}
    if bad := sorted(set(answers) - ids):
        raise RushesError("usage", f"unknown answer {bad[0]!r}", fix=f"answer one of: {', '.join(x['id'] for x in doc['rows'])}")
    keys: dict[str, Any] = {}
    own, left = [], []
    for row in doc["rows"]:
        a = answers.get(row["id"], row["pick"])
        if a is None:
            left.append(row["id"])
            continue
        if a == "leave":
            own.append({"id": row["id"], "title": row["title"], "chose": "Leave as it is"})
            continue
        colour = str(a) if row.get("custom") and COLOUR.fullmatch(str(a)) else ""
        base = row["pick"] or row["guess"]
        if colour and row["custom"] == "accent" and base == "none":
            base = "spoken"
        c = next((c for c in row["choices"] if c["id"] == (base if colour else a)), None)
        if c is None:
            raise RushesError(
                "usage",
                f"{row['id']}: {a!r} is not one of its choices",
                fix="choose "
                + ", ".join(
                    [x["id"] for x in row["choices"]] + (["a colour such as #ffcc00"] if row.get("custom") else []) + ["leave"]
                ),
            )
        keys |= c["keys"] | ({k: colour.lower() for k in row["sets"]} if colour else {})
        if a != row["guess"]:
            own.append({"id": row["id"], "title": row["title"], "chose": colour or c["label"]})
    return keys, own, left


def merged(keys: dict[str, Any], base: Callable[[str], Any] | None = None) -> dict[str, Any]:
    """The settings as a profile holds them: those of several values are one there, and keep what ``base`` has beside ours."""
    out: dict[str, Any] = {}
    for k, v in keys.items():
        whole = next((w for w in WHOLE if k.startswith(f"{w}.")), None)
        if whole:
            if whole not in out:
                out[whole] = dict(
                    (base(whole) if base else None)
                    or ({"entrance": "words", "accent": "none"} if whole == "graphics.type" else {})
                )
            out[whole][k[len(whole) + 1 :]] = v
        elif k == "style.targets":
            had = (base(k) if base else None) or {}
            out |= {f"{k}.{m}": {**had.get(m, {}), **t} for m, t in v.items()}
        else:
            out[k] = v
    if "brand_values.font" in out and base and base("brand_values.font_dir"):
        out["brand_values.font_dir"] = ""  # the base's folder is for its own font: these faces come with Rushes
    return out


def value_of(get: Callable[[str], Any], key: str) -> Any:
    """What a profile has for one of our settings, also for one that is part of another."""
    whole = next((w for w in (*WHOLE, "style.targets") if key.startswith(f"{w}.")), None)
    got = get(whole) if whole else get(key)
    if whole:
        got = (got or {}).get(key[len(whole) + 1 :])
    return got


def _inline(v: Any) -> str:
    return "{ " + ", ".join(f"{k} = {_inline(x)}" for k, x in v.items()) + " }" if isinstance(v, dict) else toml_value(v)


def profile_text(  # noqa: PLR0913
    doc: dict, name: str, extends: str, answers: dict[str, Any] | None = None, paths: list[str] | None = None, key: str = ""
) -> tuple[str, dict]:
    """(the profile, what became of the rows). Checked against the schema; holds settings and nothing else."""
    keys, own, left = chosen(doc, answers)
    base = profiles.load(extends, paths)
    flat = merged(keys, base.get)
    if errs := profiles.value_errors(base, {k: v for k, v in flat.items() if not k.startswith("style.targets.")}):
        raise RushesError("usage", "the look does not fit the settings: " + "; ".join(errs[:3]), fix="choose another answer")
    whence = {}
    said = {o["id"] for o in own}
    for row in doc["rows"]:
        for c in row["choices"]:
            for k in c["keys"]:
                k = next((w for w in WHOLE if k.startswith(f"{w}.")), k)
                if k in flat and k not in whence:
                    at = f" at {row['at'][0]:g} s" if row["at"] else ""
                    whence[k] = (
                        "your answer"
                        if row["id"] in said
                        else f"read from a finished video{at}, {round(100 * row['sure'])} % sure"
                    )
    about = "The look of a finished video"
    ref = extends
    if base.path.parent == profiles.BUILTIN:
        ref = f"builtin:{base.name}"
    elif not profiles.is_bare(extends) and not extends.startswith(profiles.HUB):
        ref = str(base.path)
    lines = [
        f"# {name}: the look of a finished video, as settings. Change any line; docs/how-to/copy-a-look.md says how it was read.",
        f"description = {toml_value(about)}",
        f"extends = {toml_value(ref)}",
        f"changelog = {toml_value(['made from the look of a finished video' + (f' ({key})' if key else '')])}",
    ]
    tables: dict[str, list[str]] = {}
    for k, v in sorted(flat.items()):
        table, _, last = k.rpartition(".")
        if k in WHOLE:
            tables.setdefault(k, []).extend(f"{a} = {_inline(b)}" for a, b in v.items())
        else:
            tables.setdefault(table, []).append(f"{last} = {_inline(v)}")
    tables["provenance"] = [f"{json.dumps(k)} = {toml_value(v)}" for k, v in sorted(whence.items())]
    for table, rows in tables.items():
        lines += ["", f"[{table}]", *rows]
    said_of = {}
    for row in doc["rows"]:
        mine = {k for c in row["choices"] for k in c["keys"] if k != "style.targets"} | {k for k in row.get("sets", [])}
        if row["id"] not in said and (now := {k: keys[k] for k in sorted(mine) if k in keys}):
            said_of[row["id"]] = {"title": row["title"], "keys": now}
    return "\n".join(lines) + "\n", {"own": own, "open": left, "keys": flat, "rows": said_of}
