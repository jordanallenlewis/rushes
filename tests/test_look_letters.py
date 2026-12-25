"""What letters look like, read by their shape: a number for how often it is right (#1049)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from rushes.look import letters as L
from rushes.look.read import BOLD_FROM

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
    return (s.serif > 0) == serif, (s.pen >= BOLD_FROM) == bold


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


def _outlined(ground: str, ink: str = "#ffffff", accent: str = "#ffd400", box: bool = False) -> np.ndarray:
    """White words, one in a second colour, each letter with a dark edge: the caption most videos have."""
    f = ImageFont.truetype(str(C.SANS_BOLD), 60)
    im = Image.new("RGB", (1100, 400), C.rgb(ground))
    d, x = ImageDraw.Draw(im), 80.0
    if box:
        d.rectangle((50, 165, 80 + f.getlength("nobody had moved the boats") + 60, 265), fill=(0, 0, 0))
    for word in "nobody had moved the boats".split():
        edge = {} if box else {"stroke_width": 5, "stroke_fill": (10, 10, 10)}
        d.text((x, 240), word, font=f, fill=C.rgb(accent if word == "moved" else ink), anchor="ls", **edge)
        x += f.getlength(word + " ")
    return np.asarray(im)


@pytest.mark.parametrize("ground", ["#3c3c3c", "#606060", "#808080", "#a0a0a0", "#c0c0c0", "#6a8caf", "#cfa27a"])
def test_the_ground_shut_in_by_an_outline_is_no_letter(ground):
    """#1049, MUST 1: patches of the ground inside and between outlined letters were taken for ink."""
    (row,) = [r for r in L.rows(_outlined(ground)) if r.light]
    far = [min(np.abs(np.subtract(c.rgb, C.rgb(k))).max() for k in ("#ffffff", "#ffd400")) for c in row.letters]
    assert max(far) < 30, sorted(round(x) for x in far)
    assert 20 <= len(row.letters) <= 23


@pytest.mark.parametrize("ground", ["#ffffff", "#f4f4f4"])
def test_letters_in_a_box_as_light_as_the_picture_around_it_stay(ground):
    (row,) = [r for r in L.rows(_outlined(ground, box=True)) if r.light]
    assert sum(min(c.rgb) > 200 for c in row.letters) >= 15


def test_white_words_over_a_sky_that_is_white_in_places():
    f, sky = ImageFont.truetype(str(C.SERIF), 64), Image.new("RGB", (1100, 400), "#fbfdff")
    d = ImageDraw.Draw(sky)
    for x in range(150, 1100, 260):
        d.rectangle((x, 0, x + 120, 400), fill="#78b4e0")
    d.text((60, 240), "nobody had moved the boats", font=f, fill="#ffffff", anchor="ls", stroke_width=5, stroke_fill="#0a0a0a")
    best = max(L.rows(np.asarray(sky)), key=L.worth)
    assert best.light and len(best.letters) >= 19 and min(np.median([c.rgb for c in best.letters], axis=0)) > 245


def test_the_gaps_in_figures_do_not_push_them_out():
    """Bare light figures on a soft ground: now and then the ground in and between them won, and was then dropped itself."""
    ground = C._footage(960, 540, 1)[:540, :960]
    for text in ("00:01:18", "00:02:07", "00:03:00", "00:00:24"):
        im = Image.fromarray(ground.copy())
        ImageDraw.Draw(im).text((29, 16), text, font=ImageFont.truetype(str(C.SANS), 24), fill=(235, 235, 235))
        got = [r for r in L.rows(np.asarray(im)) if r.base < 60 and r.x0 < 60]
        assert [(r.light, len(r.letters)) for r in got] == [(True, 6)], text


def test_a_blur_does_not_make_the_letters_larger():
    import cv2

    for font in (C.SANS_BOLD, C.SERIF):
        f = ImageFont.truetype(str(font), 60)
        true = f.getbbox("H", anchor="ls")
        pic = _picture(font, 60, text="Hardly Half The Lights Held")
        for blur in (0.0, 2.0, 3.5):
            soft = cv2.GaussianBlur(pic, (0, 0), blur) if blur else pic
            row = max(L.rows(soft), key=L.worth)
            assert abs(L.height(soft, row) / (true[3] - true[1]) - 1) < 0.08, (font.stem, blur)
    edged = _outlined("#c0c0c0")
    true = ImageFont.truetype(str(C.SANS_BOLD), 60).getbbox("d", anchor="ls")
    assert abs(L.height(edged, max(L.rows(edged), key=L.worth)) / (true[3] - true[1]) - 1) < 0.08


def test_a_poster_face_has_no_serifs_however_thin_its_level_strokes():
    """Heavy narrow letters on a grey ground were "letters with serifs", 100 % sure."""
    poster = L.Shape(pen=0.2, thin=0.31, feet=0.9, wide=0.5, slant=0, small=0.87)
    assert poster.serif < 0 and L.Shape(pen=0.25, thin=0.19, feet=1.3, wide=0.67, slant=0, small=0.7).serif > 0.1
