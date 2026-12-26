"""A person in a designed thumbnail: the real face, clean edges, and part of the picture they stand in."""

import cv2
import numpy as np
import pytest
from PIL import Image

from rushes.thumbs import draw as drawing
from rushes.thumbs.draw import draw, grain_of
from rushes.thumbs.rounds import look

from .thumb_scenes import PERSON_FACE, H, W, mountains, person

SIZE = (960, 540)
FACE = [PERSON_FACE[0] / W, PERSON_FACE[1] / H, PERSON_FACE[2] / W, PERSON_FACE[3] / H]


def _cover() -> np.ndarray:
    """The person of `thumb_scenes.person` as a soft mask."""
    from PIL import ImageDraw, ImageFilter

    mask = Image.new("L", (W, H), 0)
    paint = ImageDraw.Draw(mask)
    paint.rounded_rectangle([155, 350, 485, 640], 70, fill=255)
    paint.ellipse([225, 70, 415, 235], fill=255)
    paint.ellipse([240, 105, 400, 320], fill=255)
    paint.rectangle([270, 290, 370, 380], fill=255)
    return np.asarray(mask.filter(ImageFilter.GaussianBlur(1.5)))


@pytest.fixture(scope="module")
def shot(tmp_path_factory):  # noqa: ANN001, ANN201
    folder = tmp_path_factory.mktemp("person")
    frame = np.asarray(person())
    Image.fromarray(frame).save(folder / "p.png")
    Image.fromarray(np.dstack([frame, _cover()])).save(folder / "cut.png")
    mountains().save(folder / "m.png")
    return {
        "person": {
            "path": str(folder / "p.png"),
            "cutout": str(folder / "cut.png"),
            "kind": "person",
            "face": FACE,
            "focus": FACE,
        },
        "behind": {"path": str(folder / "m.png"), "kind": "thing", "focus": [0.3, 0.3, 0.4, 0.4]},
    }


def _design(shot: dict, **more) -> dict:  # noqa: ANN003
    return {
        "format": "statement",
        "words": ["Rain", "never", "stops"],
        "mark": 1,
        "pictures": [shot["person"], shot["behind"]],
        "side": "left",
        **more,
    }


def _face_of(drawn) -> np.ndarray:  # noqa: ANN001
    x0, y0, x1, y1 = (round(v) for v in drawn.face)
    return cv2.resize(np.asarray(drawn.image)[max(0, y0) : y1, max(0, x0) : x1], (120, 160), interpolation=cv2.INTER_AREA).astype(
        np.float32
    )


@pytest.mark.parametrize("over", [False, True])
@pytest.mark.parametrize("side", ["left", "right"])
def test_the_face_stays_the_real_one(shot, over, side):
    """Cut, scaled and graded only: every line of the face lies where it was."""
    x, y, w, h = PERSON_FACE
    source = cv2.resize(np.asarray(person())[y : y + h, x : x + w], (120, 160), interpolation=cv2.INTER_AREA).astype(np.float32)
    drawn = draw(_design(shot, over=over, side=side), SIZE)
    made = _face_of(drawn)
    inside = np.s_[20:140, 20:100]
    grays = [
        cv2.GaussianBlur(cv2.cvtColor(np.uint8(np.clip(v, 0, 255)), cv2.COLOR_RGB2GRAY), (0, 0), 1.5)[inside].astype(float)
        for v in (source, made)
    ]
    assert np.corrcoef(grays[0].ravel(), grays[1].ravel())[0, 1] > 0.96
    x0, y0, x1, y1 = drawn.face
    assert abs((x1 - x0) / (y1 - y0) - w / h) < 0.02, "never stretched"
    tint = np.abs(made[inside].mean(axis=(0, 1)) - source[inside].mean(axis=(0, 1)))
    assert tint.max() < 40


def test_a_person_before_another_picture_takes_its_light_and_grain(shot, monkeypatch):
    drawn = draw(_design(shot, over=True), SIZE)
    assert drawn.metrics["over"] and drawn.metrics["light"] and drawn.metrics["edge_halo"] <= 3.0
    assert "rough_edge" not in look(drawn, edge=drawn.metrics["edge_halo"]).faults
    sky = np.s_[430:530, 10:120]
    grained = grain_of(np.asarray(drawn.image, np.float32)[sky] / 255)
    monkeypatch.setattr(drawing, "add_grain", lambda rgb, *_a: rgb)
    smooth = grain_of(np.asarray(draw(_design(shot, over=True), SIZE).image, np.float32)[sky] / 255)
    assert grained > 1.8 * smooth, "the soft background has grain again"


def test_a_person_throws_a_shadow_on_the_picture_behind(shot, monkeypatch):
    with_shadow = np.asarray(draw({**_design(shot, over=True), "words": ["Rain"]}, SIZE).image.convert("L"), np.float32)
    monkeypatch.setattr(drawing, "SHADOW", 0.0)
    without = np.asarray(draw({**_design(shot, over=True), "words": ["Rain"]}, SIZE).image.convert("L"), np.float32)
    assert (without - with_shadow).max() > 8 and (without - with_shadow)[:, :200].mean() < 2, "dark beside the person only"


def test_the_surroundings_go_soft_and_the_person_stays_sharp(shot):
    plain = draw(_design({**shot, "person": {k: v for k, v in shot["person"].items() if k != "cutout"}}), SIZE)
    cut = draw(_design(shot), SIZE)
    assert drawing.sharp_of(_face_of(cut) / 255) > 0.7 * drawing.sharp_of(_face_of(plain) / 255)


def test_a_wall_goes_on_past_the_frame_without_a_second_person(tmp_path):
    """A speaker in the middle moves aside: the frame is mirrored behind them, and their mirror image never shows."""
    rgb = np.full((360, 640, 3), 120, np.uint8)
    rgb[:, :] = np.linspace(90, 150, 640)[None, :, None]
    cover = np.zeros((360, 640), np.float32)
    rgb[60:360, 40:240], cover[60:360, 40:240] = (220, 30, 30), 1.0
    wide, own, view = drawing._run_on(rgb, cover, (-200.0, 0.0, 500.0, 281.0))
    assert view[0] == 0 and wide.shape[1] == 840 and own[:, :200].max() == 0
    ghost = wide[60:300, 0:160].astype(int)
    assert (ghost[..., 0] - ghost[..., 1]).max() < 60, "no red person in the mirrored part"


def test_a_person_cut_off_at_the_edge_never_floats(shot):
    cover = np.zeros((100, 200), np.float32)
    cover[30:, :90] = 1
    assert drawing._reach(cover) == (0.0, drawing.RUN_ON)


def test_a_cut_head_and_a_rough_edge_are_serious(shot):
    drawn = draw(_design(shot), SIZE)
    assert "rough_edge" in look(drawn, edge=9.0).serious
    drawn.face = (100.0, -80.0, 300.0, 200.0)
    assert "cut_head" in look(drawn).serious


def test_what_stands_before_a_plain_wall_is_not_shown_twice():
    """A cable beside the person stays where it is, and the wall that goes on past the frame does not repeat it."""
    frame = np.full((720, 1280, 3), 235, np.uint8)
    frame[300:720, 1200:1208] = 60
    cover = np.zeros((720, 1280), np.float32)
    wide, _own, _view = drawing._run_on(frame, cover, (400.0, 0.0, 1280.0, 720.0))
    assert wide.shape[1] == 1680 and np.array_equal(wide[:, :1280], frame), "the frame itself is untouched"
    assert int(wide[:, 1300:].min()) > 200, "no second cable"
    room = np.random.default_rng(1).integers(0, 255, (90, 160, 3), np.uint8).repeat(8, 0).repeat(8, 1)
    wide, _own, _view = drawing._run_on(room, cover, (400.0, 0.0, 1280.0, 720.0))
    assert np.array_equal(wide[:, 1280:1290], room[:, ::-1][:, :10]), "a room with things in it goes on as it is"


def test_a_person_takes_the_colour_of_the_light_behind_them(shot, monkeypatch):
    """Before a cold and before a warm picture the same clothes look colder and warmer; without the match they do not move."""

    def clothes(colour: tuple[int, int, int]) -> np.ndarray:
        path = shot["person"]["path"] + f"-{colour[0]}.png"
        Image.fromarray(np.full((H, W, 3), colour, np.uint8)).save(path)
        design = _design(shot, over=True)
        design["pictures"] = [design["pictures"][0], {"path": path, "kind": "thing", "focus": [0.2, 0.2, 0.5, 0.5]}]
        drawn = draw({**design, "ground": 0.0}, SIZE)
        x0, _y0, x1, y1 = (round(v) for v in drawn.face)
        low = min(SIZE[1] - 1, round(y1 + 0.6 * (y1 - _y0)))
        return np.asarray(drawn.image, np.float32)[low - 20 : low, x0:x1].mean(axis=(0, 1))

    def apart() -> float:
        warm, cold = clothes((190, 120, 60)), clothes((60, 110, 190))
        return float((warm[0] - warm[2]) - (cold[0] - cold[2]))

    matched = apart()
    monkeypatch.setattr(drawing, "match_light", lambda rgb, *_a, **_k: (rgb, {"off": True}))
    assert matched > apart() + 4


def test_the_edge_of_a_person_is_cleaned(shot, monkeypatch):
    """The colour of the wall they were filmed before does not stay as a rim around them."""
    seen = []
    real = drawing.clean_edges
    monkeypatch.setattr(drawing, "clean_edges", lambda *a, **k: seen.append(1) or real(*a, **k))
    cleaned = np.asarray(draw(_design(shot, over=True), SIZE).image, np.float32)
    monkeypatch.setattr(drawing, "clean_edges", lambda rgb, alpha, _face: (rgb, alpha))
    raw = np.asarray(draw(_design(shot, over=True), SIZE).image, np.float32)
    assert seen and np.abs(cleaned - raw).max() > 12
