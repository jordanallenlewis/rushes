"""Which thumbnails are worth offering (rushes.thumbs.offer)."""

import io

import numpy as np
import pytest
from PIL import Image, ImageEnhance

from rushes.thumbs import offer, pick, pictures
from rushes.thumbs.poster import render_poster

from . import thumb_scenes as scenes

SUBJECTS = {"boat": scenes.boat, "machine": scenes.machine, "mountains": scenes.mountains, "person": scenes.person}


def _strength(image: Image.Image, faces: list | None = None) -> dict:
    rgb = np.asarray(image)
    return offer.measure(rgb, (0, 0, image.width, image.height), "wide", faces or [], pick.quality)


@pytest.mark.parametrize("name", SUBJECTS)
@pytest.mark.parametrize("how", ["dark", "blurred", "fog"])
def test_a_picture_with_a_serious_fault_is_weak_beside_a_good_one(name, how):
    good = _strength(scenes.boat() if name != "boat" else scenes.machine())
    clean, spoiled = _strength(SUBJECTS[name]()), _strength(scenes.faint(SUBJECTS[name](), how))
    assert offer.weak_rows([good, clean, spoiled]) == [False, False, True], (clean["strength"], spoiled["strength"])


def test_all_strong_or_all_weak_pictures_all_stay():
    assert not any(offer.weak_rows([_strength(draw()) for draw in SUBJECTS.values()]))
    assert not any(offer.weak([0.9, 0.3, 0.25], [False] * 3)), "good in itself, whatever stands beside it"
    assert not any(offer.weak([0.05, 0.04, 0.035], [False] * 3)), "weak alike: none is far behind"
    assert not any(offer.weak([0.16, 0.05, 0.04], [False] * 3)), "the best is weak too: its lead says little"
    assert offer.weak([], []) == [] and offer.weak([0.01], [False]) == [False], "one picture is the best picture"


def test_the_best_and_the_persons_own_choice_are_never_weak():
    assert offer.weak([0.7, 0.01], [False, True]) == [False, False]
    assert offer.weak([0.7, 0.01], [False, False]) == [False, True]
    assert offer.weak([None, 0.7], [False, False]) == [False, False], "not measured says nothing"
    for strengths in np.random.default_rng(0).uniform(0, 1, (200, 4)):
        for limit in (offer.picture_limit, offer.design_limit):
            assert not offer.weak(list(strengths), [False] * 4, limit=limit)[int(np.argmax(strengths))]


def test_the_limit_moves_smoothly_and_a_picture_on_it_stays():
    bests = np.linspace(0, 1, 201)
    for limit, step in ((offer.picture_limit, 1.0), (offer.design_limit, 1.0)):
        values = np.array([limit(best) for best in bests])
        assert np.all(np.diff(values) >= -1e-9) and np.diff(values).max() <= step * (bests[1] - bests[0]) + 1e-9
    for best in (0.25, 0.3, 0.8):
        limit = offer.picture_limit(best)
        assert offer.weak([best, limit], [False] * 2) == [False, False]
        assert offer.weak([best, limit * 0.99], [False] * 2) == [False, True]


def test_small_changes_do_not_move_a_clear_picture_across_the_limit():
    for draw in SUBJECTS.values():
        image = draw()
        packed = io.BytesIO()
        image.save(packed, "JPEG", quality=70)
        changed = [Image.open(packed).convert("RGB"), *(ImageEnhance.Brightness(image).enhance(x) for x in (0.97, 1.03))]
        assert not any(offer.weak_rows([_strength(x) for x in (image, *changed)]))


def test_a_face_does_not_make_the_other_pictures_weak():
    view = {"strength": 0.19, "scene": 0.19}
    portrait = {"strength": 0.6, "scene": 0.35}
    assert offer.weak_rows([portrait, view]) == [False, False]
    assert offer.weak_rows([{"strength": 0.6, "scene": 0.6}, view]) == [False, True]
    shown = _strength(scenes.person(), [scenes.PERSON_FACE])
    assert shown["strength"] > shown["scene"] > 0


def test_a_white_screen_is_not_overexposed():
    page = Image.new("RGB", (640, 360), (250, 250, 250))
    page.paste((40, 90, 220), (120, 90, 420, 270))
    rgb = np.asarray(page)
    camera, screen = (pictures.picture(rgb, pick.quality(rgb), "auto", screen=on)[0]["exposure"] for on in (False, True))
    assert screen > 0.9 > camera


def _poster(image: Image.Image, place: str = "bottom", box=None) -> Image.Image:  # noqa: ANN001
    return render_poster(np.asarray(image), (1280, 720), ["HOW", "IT", "WORKS"], {2}, position=place, box=box, ocr=False).image


def test_another_view_must_look_really_different():
    boat = scenes.boat()
    first = _poster(boat)
    packed = io.BytesIO()
    first.save(packed, "JPEG", quality=60)
    assert offer.difference(first, Image.open(packed)) < 0.02
    slightly = (24, 14, 912, 513)
    assert offer.difference(first, _poster(boat, box=slightly)) < offer.MOSTLY, "a little closer is the same thumbnail"
    assert offer.difference(first, _poster(boat, "top", (240, 60, 576, 324))) > offer.MOSTLY
    assert offer.difference(first, _poster(scenes.mountains())) > offer.MOSTLY


def test_other_views_keep_a_face_whole():
    rgb = np.asarray(scenes.person())
    x, y, w, h = scenes.PERSON_FACE
    views = offer.other_views(rgb, (0, 0, 960, 540), (0, 0, 960, 540), [scenes.PERSON_FACE])
    assert len({box for box, _place in views}) > 1
    for (left, top, wide, tall), _place in views:
        assert left <= x and top <= y and left + wide >= x + w and top + tall >= y + h


def test_the_result_in_plain_words():
    assert offer.made(2, 3, offer.too_weak(1)) == "2 thumbnails: the other picture was too weak"
    assert offer.made(1, 3, offer.too_weak(2)) == "1 thumbnail: the other pictures were too weak"
    assert offer.made(3, 3, "anything") == ""


@pytest.mark.parametrize(("how", "said"), [("dark", "badly lit"), ("blurred", "blurred")])
def test_the_main_fault_is_named(how, said):
    assert offer.fault(_strength(scenes.faint(scenes.machine(), how))) == said


def test_a_screen_is_never_called_blurred():
    assert "screen" in offer.fault({"screen": True, "motion_clarity": 0.2})
