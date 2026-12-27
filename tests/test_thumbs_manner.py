"""The settings a set of example thumbnails can teach: each one shows in the picture, and none changes what is not set."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.thumbs import manner as M
from rushes.thumbs.band import contrast_ratio
from rushes.thumbs.poster import render_poster

from .thumb_sets import scene

WORDS = ["PAPER", "BOATS"]


def _frame() -> np.ndarray:
    return scene(7, (120, 110, 90), (70, 90, 120))


def _made(position: str = "auto", words=None, faces=None, crop="frame", accent="auto", **manner):  # noqa: ANN001, ANN003
    return render_poster(
        _frame(), (1280, 720), words if words is not None else WORDS, set(), position=position, faces=faces, crop=crop,
        accent=accent, ocr=False, manner=M.Manner(**manner),
    )  # fmt: skip


def _px(result) -> np.ndarray:  # noqa: ANN001
    return np.asarray(result.image, np.int16)


# posters of `_ruled`, 32 x 18 in grey, as the code made them before there was a manner (commit 159e07b17)
BEFORE = json.loads((Path(__file__).parent / "fixtures" / "poster_before_manner.json").read_text())
CASES = {
    "bold": {"accent_index": {1}},
    "outline": {"accent_index": {1}, "look": "outline", "accent": "#ff7814"},
    "thin": {"accent_index": set(), "look": "thin", "position": "top"},
    "beside": {"accent_index": {0}, "position": "side", "faces": [[420.0, 60.0, 120.0, 160.0]], "number": "3"},
}


def _ruled() -> np.ndarray:
    yy, xx = np.mgrid[0:360, 0:640]
    return np.dstack([xx * 200 // 640 + 20, yy * 180 // 360 + 40, (xx // 40 + yy // 40) % 2 * 60 + 70]).astype(np.uint8)


def _off(case: str, **more) -> float:  # noqa: ANN003
    made = render_poster(_ruled(), (1280, 720), WORDS, ocr=False, **CASES[case], **more).image
    small = np.asarray(made.convert("L").resize((32, 18), Image.Resampling.BOX), np.int16)
    return float(np.abs(small - np.array(BEFORE[case], np.int16)).max())


@pytest.mark.parametrize("case", list(CASES))
def test_nothing_set_changes_no_pixel(case):
    assert _off(case) <= 3  # another version of the font library may move an edge by a hair
    assert M.Manner.of({}) == M.Manner() and np.array_equal(M.toned(_frame(), M.Manner()), _frame())


def test_the_stored_posters_notice_every_setting():
    for change in ({"behind": "stroke"}, {"behind": "box"}, {"text_color": "#ffe000"}, {"letters": 0.12}, {"light": "dark"}):
        assert _off("bold", manner=M.Manner(**change)) > 10, change


@pytest.mark.parametrize("change", [
    {"text_color": "#ffe000"}, {"letters": 0.12}, {"behind": "stroke"}, {"behind": "box"}, {"light": "dark"},
    {"light": "bright"}, {"colours": "muted"}, {"colours": "vivid"}, {"warmth": "cool"}, {"warmth": "warm"},
])  # fmt: skip
def test_every_setting_shows(change):
    before, after = _made(), _made(**change)
    assert (np.abs(_px(before) - _px(after)).max(axis=2) > 3).mean() > 0.01
    assert all(after.gates.values()), after.gates


def test_the_picture_goes_where_the_level_says():
    frame = _frame()
    light, full, warm = M.measured(frame)
    got = lambda **k: M.measured(M.toned(frame, M.Manner(**k)))  # noqa: E731
    assert got(light="dark")[0] < min(light, M.LIGHT["dark"][0]) and got(light="bright")[0] > max(light, M.LIGHT["bright"][0])
    assert got(colours="muted")[1] < full < got(colours="vivid")[1]
    assert got(warmth="cool")[2] < warm < got(warmth="warm")[2]


@pytest.mark.parametrize("corner", M.CORNERS)
def test_words_stand_in_their_corner(corner):
    plain, made = _made(words=[]), _made(corner, behind="stroke", letters=0.14)
    ys, xs = np.nonzero(np.abs(_px(made) - _px(plain)).max(axis=2) > 90)
    level, side = corner.split("-")
    assert made.metrics["corner"] == corner and made.metrics["position"] == side
    assert (xs.max() < 700) if side == "left" else (xs.min() > 580)
    assert (ys.mean() < 300) if level == "top" else (ys.mean() > 420)


@pytest.mark.parametrize("behind", ["shade", "stroke", "box"])
@pytest.mark.parametrize("colour", ["#101010", "#808080", "#ffffff", "#c00020", "#ffe000"])
def test_words_can_be_read_in_any_colour(behind, colour):
    made = _made(text_color=colour, behind=behind, accent="#30a060")
    assert made.gates["text_contrast"], made.metrics
    assert contrast_ratio(M.readable((128, 128, 128), (128, 128, 128), 4.5), (128, 128, 128)) >= 4.5


def test_a_close_view_puts_the_person_away_from_the_words():
    face = [[560.0, 240.0, 120.0, 150.0]]
    for side, opposite in (("left", "right"), ("right", "left")):
        x0, y0, w, h = _made(side, faces=face, crop="face").metrics["crop"]
        middle = (face[0][0] + 60 - x0) / w
        assert h < 720 * 0.6 and (middle > 0.55 if opposite == "right" else middle < 0.45)
        assert y0 <= face[0][1] and y0 + h >= face[0][1] + face[0][3]  # the whole head
    assert _made(crop="face").metrics["crop"] == _made().metrics["crop"]  # nobody there: the whole frame


def test_words_as_the_title_writes_them():
    assert M.as_written(["NASA", "AND", "THE", "TIDE"], ["The NASA story"]) == ["NASA", "and", "The", "tide"]
    assert M.as_written(["PAPER", "BOATS"], ["HOW TO FOLD PAPER BOATS"]) == ["Paper", "boats"]
    for apostrophe in "’'":  # signs inside a word belong to it, those round it do not
        assert M.as_written([f"DON{apostrophe}T", "PANIC"], ["Please don’t Panic!"]) == ["Don’t", "Panic"]
        assert M.as_written([f"“DON{apostrophe}T”", "PANIC!"], ["Please don't Panic"]) == ["“Don't”", "Panic!"]
    assert M.as_written(["20%", "OF", "C++"], ["Save 20% of C++"]) == ["20%", "of", "C++"]
    assert _made(words=["Paper", "boats"], case="as_written").brief["text"]["words"] == ["Paper", "boats"]
    assert _made(words=["Paper", "boats"]).brief["text"]["words"] == ["PAPER", "BOATS"]


def test_hollow_words_are_solid_on_a_box():
    """In the look "outline" accent words are hollow and drawn in the accent colour, which on a box is the box."""
    box = render_poster(
        _frame(), (1280, 720), WORDS, {1}, look="outline", accent="#101010", ocr=False, manner=M.Manner(behind="box")
    )
    x = np.asarray(box.image, np.int16)[:, 640:]  # the right word is the accent word
    assert (x.min(axis=2) > 230).sum() > 5000


def test_nobody_stands_aside_for_words_that_do_not_come():
    face = [[560.0, 240.0, 120.0, 150.0]]
    assert (
        _made("right", words=[], faces=face, crop="face").metrics["crop"]
        == _made("auto", words=[], faces=face, crop="face").metrics["crop"]
    )


def test_the_other_side_of_a_place():
    assert [M.across(p) for p in ("top-left", "bottom-right", "left", "top", "auto", "")] == [
        "top-right",
        "bottom-left",
        "right",
        "",
        "",
        "",
    ]


def test_a_face_beside_the_corner_words_is_clear_of_them():
    """The gate looks at the words, not at the whole half they stand in."""
    free, under = [[500.0, 420.0, 100.0, 200.0]], [[60.0, 500.0, 100.0, 180.0]]
    for faces, clear in ((free, True), (under, False)):
        made = _made("bottom-left", faces=faces, behind="stroke", letters=0.16)
        assert made.gates["clear_of_faces"] is clear, made.metrics


def test_the_shade_of_a_corner_stays_in_its_corner():
    plain, made = _px(_made(words=[])).mean(axis=2), _px(_made("top-right", letters=0.14)).mean(axis=2)
    dark = plain - made
    assert dark[:60, 1220:].mean() > 25 and abs(dark[500:, :]).mean() < 4 and abs(dark[:, :300]).mean() < 4
