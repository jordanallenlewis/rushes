"""Every layout drawn from real pixels (rushes.thumbs.draw): one subject, words that read in a list, nothing in the way."""

import numpy as np
import pytest
from PIL import Image

from rushes.thumbs import draw as drawing
from rushes.thumbs.draw import CORNER, draw, feed, subject_box
from rushes.thumbs.formats import NAMES
from rushes.thumbs.rounds import LEAST_PX, look
from rushes.thumbs.score import text_contrast

from .thumb_scenes import PERSON_FACE, H, W, boat, desktop, machine, mountains, person

SIZE = (640, 360)


@pytest.fixture(scope="module")
def pictures(tmp_path_factory):  # noqa: ANN001, ANN201
    """A person, two things and a screen as files, as a design names them."""
    folder = tmp_path_factory.mktemp("pictures")
    out = {}
    for name, image in {"boat": boat(), "machine": machine(), "mountains": mountains(), "person": person()}.items():
        image.save(folder / f"{name}.png")
        out[name] = {"path": str(folder / f"{name}.png"), "kind": "thing", "focus": list(subject_box(np.asarray(image)))}
    x, y, w, h = PERSON_FACE
    face = [x / W, y / H, w / W, h / H]
    out["person"] |= {"kind": "person", "face": face, "focus": face}
    screen, lines = desktop()
    screen.save(folder / "screen.png")
    box = lines[-1][2]
    out["screen"] = {
        "path": str(folder / "screen.png"),
        "kind": "screen",
        "focus": [box[0] / 1920, box[1] / 1080, (box[2] - box[0]) / 1920, (box[3] - box[1]) / 1080],
    }
    return out


def designs(p: dict) -> dict[str, dict]:
    return {
        "number": {"figure": "250", "unit": "miles", "after": "above the ground", "words": ["250"], "pictures": [p["person"]]},
        "contrast": {"words": ["calm", "storm"], "pictures": [p["boat"], p["machine"]]},
        "before_after": {"words": ["Before", "After"], "pictures": [p["boat"], p["mountains"]]},
        "detail": {"words": ["read", "this", "line"], "pictures": [p["screen"]]},
        "callout": {"words": ["9", "parts"], "pictures": [p["machine"]]},
        "statement": {"words": ["Boats", "never", "sleep"], "mark": 1, "pictures": [p["person"]]},
        "chart": {"words": ["It", "went", "down"], "values": [9, 7, 8, 3, 2], "pictures": [p["person"]]},
        "cinematic": {"words": [], "pictures": [p["mountains"]]},
        "episode": {"words": ["Boats", "sleep"], "number": "12", "pictures": [p["machine"]]},
        "object": {"words": ["never", "sink"], "pictures": [p["boat"]]},
    }


LAYOUTS = [name for name in NAMES if name != "staged"]


@pytest.mark.parametrize("kind", LAYOUTS)
@pytest.mark.parametrize("side", ["left", "right"])
def test_words_read_at_168_and_120_pixels(pictures, kind, side):
    drawn = draw({"format": kind, "side": side, **designs(pictures)[kind]}, SIZE)
    assert drawn.image.size == SIZE
    if not drawn.lines:
        assert kind == "cinematic"
        return
    heights = [box[3] - box[1] for box in drawn.metrics["ink"]]
    for width, tall, small in ((168, 9.8, 7.0), (120, 7.0, 5.0)):  # written here, so that nobody lowers the bar unseen
        assert LEAST_PX[width] >= (tall, small)
        assert max(heights) * width / SIZE[0] >= tall and min(heights) * width / SIZE[0] >= small, (width, heights)
    import cv2

    for width, least in ((168, 2.5), (120, 2.2)):
        tile = np.asarray(feed(drawn.image, width))
        for line in drawn.lines:
            mask = cv2.resize(line, (tile.shape[1], tile.shape[0]), interpolation=cv2.INTER_AREA)
            assert (text_contrast(tile, mask) or 0) >= least, width


@pytest.mark.parametrize("kind", LAYOUTS)
@pytest.mark.parametrize("side", ["left", "right"])
def test_words_keep_off_the_face_and_the_length_corner(pictures, kind, side):
    drawn = draw({"format": kind, "side": side, **designs(pictures)[kind]}, SIZE)
    faults = look(drawn).faults
    assert not {"words_on_face", "words_in_corner", "words_cut"} & set(faults), faults
    corner = drawn.text[round(CORNER[1] * SIZE[1]) :, round(CORNER[0] * SIZE[0]) :]
    assert (corner > 0.4).mean() < 0.01


@pytest.mark.parametrize("kind", LAYOUTS)
def test_a_design_draws_the_same_picture_again(pictures, kind):
    design = {"format": kind, "side": "left", **designs(pictures)[kind]}
    before = repr(design)
    one, other = draw(design, (320, 180)).image, draw(design, (320, 180)).image
    assert one.tobytes() == other.tobytes()
    assert repr(design) == before, "drawing changes no design"


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (720, 1280), (1080, 1080), (320, 180)])
def test_every_shape_and_size_can_be_drawn(pictures, size):
    for kind in LAYOUTS:
        drawn = draw({"format": kind, "side": "left", **designs(pictures)[kind]}, size)
        assert drawn.image.size == size and np.asarray(drawn.image).std() > 5, kind


def test_the_focal_subject_is_large_and_stands_away_from_the_words(pictures):
    for side in ("left", "right"):
        drawn = draw(
            {"format": "statement", "words": ["Boats", "never", "sleep"], "side": side, "pictures": [pictures["person"]]}, SIZE
        )
        x0, y0, x1, y1 = drawn.face
        assert (y1 - y0) / SIZE[1] >= 0.4
        text = np.nonzero((drawn.text > 0.4).any(axis=0))[0]
        assert text.max() < x0 if drawn.metrics.get("side", side) == "left" else text.min() > x1


def test_a_grey_and_flat_picture_gets_light_and_colour_and_a_good_one_stays():
    good = np.asarray(boat(), np.float32) / 255
    good = np.clip((good - np.percentile(good, 1)) / (np.percentile(good, 99) - np.percentile(good, 1)), 0, 1)  # its full range
    dull = 0.45 + (good - good.mean(axis=2, keepdims=True)) * 0.35 + (good.mean(axis=2, keepdims=True) - 0.5) * 0.45
    spread = lambda rgb: np.percentile(rgb, 98) - np.percentile(rgb, 2)  # noqa: E731
    assert spread(drawing.tone(dull)) > 1.2 * spread(dull)
    assert np.abs(drawing.tone(good) - good).mean() < 0.06
    assert drawing.tone(good, screen=True) is good


def test_ice_is_never_orange(pictures):
    drawn = draw({"format": "contrast", "words": ["burns", "frozen"], "pictures": [pictures["machine"], pictures["boat"]]}, SIZE)
    r, _g, b = (int(drawn.metrics["accent"][k : k + 2], 16) for k in (1, 3, 5))
    assert b > r


def test_broken_or_odd_frames_do_not_stop_a_drawing(tmp_path):
    for name, size in {"tall": (90, 400), "wide": (900, 60), "tiny": (16, 9)}.items():
        path = tmp_path / f"{name}.png"
        Image.fromarray(np.random.default_rng(0).integers(0, 255, (size[1], size[0], 3), np.uint8)).save(path)
        for kind in ("cinematic", "number", "object"):
            design = {"format": kind, "words": ["9"], "figure": "9", "pictures": [{"path": str(path), "kind": "thing"}]}
            assert draw(design, (320, 180)).image.size == (320, 180)


@pytest.mark.parametrize("kind", ["number", "statement", "callout", "object"])
@pytest.mark.parametrize("name", ["machine", "person"])
def test_words_on_an_upright_picture_use_its_width(pictures, kind, name):
    """A narrow picture has no room beside its subject: the words go across, above or below it, and never on a face."""
    design = {**designs(pictures)[kind], "format": kind, "pictures": [pictures[name]], "side": "right"}
    drawn = draw(design, (540, 960))
    left, right = min(box[0] for box in drawn.metrics["ink"]), max(box[2] for box in drawn.metrics["ink"])
    assert (left < 0.35 * 540 or kind == "callout") and right <= 0.98 * 540, "a sticker is centred"
    assert name == "person" or right - left > 0.4 * 540, "large"
    assert "words_on_face" not in look(drawn).faults


def test_a_face_that_fills_an_upright_picture_never_breaks_it(pictures):
    whole = [0.3, 0.02, 0.4, 0.95]
    design = {**designs(pictures)["number"], "format": "number", "before": "It lifts"}
    design["pictures"] = [{**pictures["person"], "face": whole, "focus": whole}]
    assert draw(design, (540, 960)).lines
