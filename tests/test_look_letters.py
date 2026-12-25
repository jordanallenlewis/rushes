"""What letters look like, read by their shape: a number for how often it is right (#1049)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from rushes.look import letters as L
from rushes.look.read import BOLD_FROM, SERIF_UNDER

from . import look_clips as C

ABRIL = C.FONTS / "AbrilFatface-Regular.ttf"
# (font, serif, bold)
OURS = [(C.SANS, False, False), (C.SANS_BOLD, False, True), (C.SERIF, True, False), (C.ITALIC, True, False), (C.POSTER, False, True), (ABRIL, True, True)]  # fmt: skip
SYSTEM = [
    ("dejavu/DejaVuSans.ttf", False, False), ("dejavu/DejaVuSans-Bold.ttf", False, True), ("dejavu/DejaVuSerif.ttf", True, False),
    ("dejavu/DejaVuSerif-Bold.ttf", True, True), ("liberation/LiberationSans-Regular.ttf", False, False), ("liberation/LiberationSans-Bold.ttf", False, True),
    ("liberation/LiberationSerif-Regular.ttf", True, False), ("liberation/LiberationSerif-Bold.ttf", True, True),
    ("crosextra/Carlito-Regular.ttf", False, False), ("crosextra/Caladea-Bold.ttf", True, True),
]  # fmt: skip


def _picture(
    font: Path, px: int, ink=(240, 240, 240), ground=(30, 34, 40), text: str = "before the storm came down"
) -> np.ndarray:
    f = ImageFont.truetype(str(font), px)
    im = Image.new("RGB", (int(f.getlength(text)) + 4 * px, max(360, 6 * px)), ground)
    ImageDraw.Draw(im).text((2 * px, 3 * px), text, font=f, fill=ink, anchor="ls")
    return np.asarray(im)


def _right(font: Path, serif: bool, bold: bool) -> tuple[bool, bool]:
    s = L.shape_of(str(font))
    line = SERIF_UNDER + (0.065 if s.slant >= 6 else 0)
    return (s.thin < line) == serif, (s.pen >= BOLD_FROM) == bold


@pytest.mark.parametrize("font,serif,bold", OURS, ids=lambda v: v.stem if isinstance(v, Path) else str(v))
def test_serif_and_weight_of_our_own_faces(font, serif, bold):
    assert _right(font, serif, bold) == (True, True)


def test_serif_and_weight_of_faces_rushes_does_not_know():
    there = [(p, s, b) for n, s, b in SYSTEM if (p := Path("/usr/share/fonts/truetype") / n).is_file()]
    if len(there) < 4:
        pytest.skip("no other fonts on this computer")
    got = [_right(*x) for x in there]
    assert sum(a and b for a, b in got) / len(got) >= 0.9, list(zip([p.name for p, *_ in there], got))


def test_the_size_of_the_text_does_not_change_its_face():
    import cv2

    for font in (C.SANS, C.SERIF):
        got = []
        for px in (40, 80, 120):
            pic = _picture(font, px)
            (row,) = [r for r in L.rows(pic) if len(r.letters) >= 10]
            got.append(L.shape(cv2.cvtColor(pic, cv2.COLOR_RGB2GRAY), row))
        assert max(g.pen for g in got) - min(g.pen for g in got) <= 0.04
        assert max(g.thin for g in got) - min(g.thin for g in got) <= 0.2


def test_the_row_is_the_letters_and_not_the_gaps_or_the_outline():
    light = _picture(C.POSTER, 80, text="BEFORE THE STORM")
    dark = _picture(C.SANS_BOLD, 60, ink=(20, 20, 20), ground=(235, 230, 220))
    assert [r.light for r in L.rows(light)] == [True] and [r.light for r in L.rows(dark)] == [False]
    f = ImageFont.truetype(str(C.POSTER), 80)
    im = Image.new("RGB", (900, 400), (120, 120, 130))
    ImageDraw.Draw(im).text(
        (100, 240), "BEFORE THE STORM", font=f, fill=(255, 255, 255), anchor="ls", stroke_width=6, stroke_fill=(5, 5, 5)
    )
    (row,) = L.rows(np.asarray(im))
    assert row.light and min(np.median([c.rgb for c in row.letters], axis=0)) > 240


def test_a_picture_without_text_has_no_rows():
    assert not L.rows(C._footage(960, 540, 1)[:540, :960])
