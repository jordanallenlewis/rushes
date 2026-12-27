"""The materials a made scene can be of: one sentence for the pictures, and what the stage and the words are made of."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from ..style import FONTS, Style


@dataclass(frozen=True)
class Look:
    name: str
    says: str  # the sentence that ends every picture's prompt
    face: str  # one display face for numbers and words
    number: str
    label: str
    sky: tuple[str, str]  # above and at the horizon
    hills: tuple[str, ...]  # far to near
    ground: tuple[str, str]  # at the horizon and at the front
    cloud: str
    sun: str
    inside: str  # what shows where something breaks open
    maps: bool = field(default=False, kw_only=True)  # maps are made in it; else a scene with a map is drawn with icons
    land: tuple[str, ...]  # a map's land, from the coast up to the snow
    sea: tuple[str, str, str]  # its water, from far out to the shore
    way: str  # the way that was travelled
    sheets: tuple[str, ...]  # what a drawn vehicle is cut from (`vehicles`): main, red, warm, light, glass, dark
    cool: str  # the second colour of a picture of numbers: also told from the red by who cannot tell red from green
    mark: str = ""  # what a chart is about (its newest column, the row that is pointed out); "": the red sheet
    back: str = ""  # the sheet behind a cut letter
    pen: bool = False  # drawn with a pen: contours and hatching
    shadow: str = "#2a1608"
    depth: float = 0.42  # how dark a shadow is
    line: str = "#3a2412"
    more: dict[str, str] = field(default_factory=dict)


PAPER = Look(
    name="paper",
    maps=True,
    says=(
        "Handmade layered cut-paper illustration: many stacked sheets of thick coloured paper with visible fibres and crisp "
        "hand-cut edges, each layer lifted a little so soft real shadows fall between them, warm light from the upper left, "
        "photographed in a studio. Colours: deep forest green, warm red, terracotta, cream, dark brown."
    ),
    face=str(FONTS / "ChauPhilomeneOne-Regular.ttf"),
    number="#1f4a33",
    label="#4a2a1a",
    sky=("#f1dfc0", "#f8ecd6"),
    hills=("#dba377", "#c96f4b", "#a9463d", "#38492f"),
    ground=("#e8c795", "#d9ae72"),
    cloud="#fdf1da",
    sun="#eebf6d",
    inside="#edcc99",
    land=("#ecd3a2", "#dfb67c", "#cd8e5b", "#aa5a40", "#f8ecd6"),
    sea=("#5f938c", "#7fada1", "#a6c8b6"),
    way="#b3302c",
    sheets=("#2f5a41", "#b23a30", "#c96f4b", "#f6e8cc", "#3d5f5b", "#43281a"),
    cool="#2f7f78",
    back="#f7ead2",
)
INK = Look(
    name="ink",
    says=(
        "Finely shaded ink and gouache drawing in the manner of a classic natural-history plate: confident dark sepia ink "
        "contours, dense cross-hatching and stippling for form, translucent gouache colour with rich highlights, light from "
        "the upper left. Colours: deep green, crimson, umber, ochre, warm white."
    ),
    face=str(FONTS / "AbrilFatface-Regular.ttf"),
    number="#96222a",
    label="#3a2412",
    sky=("#f3e6c4", "#fbf3dc"),
    hills=("#dccfa6", "#c9b684", "#aea36c", "#7f8a55"),
    ground=("#efd595", "#e2bd70"),
    cloud="#fdf8e8",
    sun="#f0cd86",
    inside="#efd9ad",
    land=("#f0dfb0", "#e6cd95", "#d8b679", "#c49a62", "#fbf3dc"),
    sea=("#d3dfd2", "#c3d4ca", "#a5c1bb"),
    way="#a3202a",
    sheets=("#5d7a58", "#a83a3c", "#c79a58", "#f7ecd2", "#93aeb0", "#5b4030"),
    cool="#4f7f84",
    pen=True,
    depth=0.40,
)
LOOKS = {"paper": PAPER, "ink": INK}


def look_of(style: Style) -> Look | None:
    """The material of a style's made scenes, None for icons. What a chart is about has the colour it has in a picture of
    numbers (`rushes.scenes.numbers`): the accent of the profile when it names one."""
    from ..numbers.base import colours  # noqa: PLC0415 - that one looks its colours up here

    look = LOOKS.get(style.made)
    return look and replace(look, mark=colours(style)["mark"])


def rgb(c: str) -> np.ndarray:
    return np.array([int(c[i : i + 2], 16) for i in (1, 3, 5)], np.float32) / 255
