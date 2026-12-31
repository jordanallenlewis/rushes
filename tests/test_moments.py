"""The moments a review looks at: over the whole length, where faults happen, and honest about what was not seen."""

import base64
from io import BytesIO

import numpy as np
import pytest

from rushes import draft_review, moments
from rushes.util import run

from .conftest import has_ffmpeg

LONG = 420.0  # seven minutes
CUTS = [round(k * 7.3, 3) for k in range(1, 57)]
SPANS = [{"id": f"card-{k}", "kind": "graphic", "t0": 12.0 + 31 * k, "t1": 16.0 + 31 * k} for k in range(13)]
CAPTIONS = [{"t0": k * 3.0, "t1": k * 3.0 + 2.6, "text": "some spoken words"} for k in range(139)]


def picked(**more):
    given = {"duration": LONG, "cuts": CUTS, "spans": SPANS, "captions": CAPTIONS} | more
    return moments.pick(given.pop("duration"), given.pop("cuts"), given.pop("spans"), given.pop("captions"), **given)


def inside(got, t0, t1):
    return [m for m in got["moments"] if t0 <= m["t"] <= t1]


def test_the_same_video_gives_the_same_moments():
    turned = picked(cuts=CUTS[::-1], spans=SPANS[::-1], captions=CAPTIONS[::-1])
    assert picked() == picked() == turned
    assert len(picked()["moments"]) == moments.limit(LONG)


@pytest.mark.parametrize(
    ("what", "more", "t0", "t1"),
    [
        ("a card over a caption", {"spans": [*SPANS, {"id": "late", "kind": "graphic", "t0": 401.0, "t1": 402.0}]}, 401.0, 402.0),
        ("a flash", {"measured": [{"t": 388.2, "t1": 388.3, "what": "the picture flashes"}]}, 388.2, 388.3),
        (
            "a caption nobody can read",
            {"captions": [*CAPTIONS, {"t0": 373.0, "t1": 373.4, "text": "far too much " * 4}]},
            373.0,
            373.4,
        ),
        ("a shot with a cropped face", {}, 356.0, 370.0),
    ],
)
def test_a_fault_late_in_a_long_video_is_looked_at(what, more, t0, t1):
    assert inside(picked(**more), t0, t1), what


def test_the_whole_length_is_covered():
    got = picked()
    times = [0.0, *(m["t"] for m in got["moments"]), LONG]
    assert max(b - a for a, b in zip(times, times[1:])) < 4 * LONG / len(got["moments"])
    assert got["moments"][0]["t"] < 1 and got["moments"][-1]["t"] > LONG - 1
    assert len([m for m in got["moments"] if "cut" in m["why"] and m["t"] > LONG / 2]) >= 2  # not only the first four
    assert all(any(s["t0"] <= m["t"] <= s["t1"] for m in got["moments"]) for s in SPANS)


def test_what_found_no_room_is_named():
    many = [{"id": k, "kind": "graphic", "t0": 5.0 + 4 * k, "t1": 7.0 + 4 * k} for k in range(100)]
    got = picked(spans=many)
    assert len(got["moments"]) <= moments.limit(LONG) and len(got["strips"]) <= moments.STRIPS
    for s in many:
        named = [*got["moments"], *got["left_out"]]
        assert any(s["t0"] <= m["t"] <= s["t1"] for m in named), s


def test_strips_show_each_kind_of_motion():
    got = picked(moves=[50.0, 390.0], measured=[{"t": 388.2, "t1": 388.3, "what": "the picture flashes"}])
    said = " ".join(s["why"] for s in got["strips"])
    assert all(w in said for w in ("flashes", "appears", "a cut", "the camera moves"))


@pytest.mark.parametrize("duration", [0.2, 1.0, 5.0])
def test_a_very_short_video(duration):
    got = moments.pick(duration, [], [], [])
    assert got["moments"] and all(0 <= m["t"] < duration for m in got["moments"])


def test_seconds_that_were_not_seen_are_named():
    got = moments.seconds([(0.5, 0.5), (3.0, 4.2)], 7.0)
    assert got == {"seen": [[0, 1], [3, 5]], "unseen": [[1, 3], [5, 7]], "of": 7.0}


def test_a_flash_is_no_cut():
    calm, other = np.full((1, 4), 90, np.uint8), np.full((1, 4), 230, np.uint8)
    flash = np.concatenate([calm] * 30 + [other] * 3 + [calm] * 30)
    assert moments.faults(flash, 30.0) == [{"t": 1.0, "t1": 1.1, "what": "the picture flashes"}]
    assert moments.faults(np.concatenate([calm] * 30 + [other] * 30), 30.0) == []
    black = np.concatenate([calm] * 30 + [calm * 0] * 30)
    assert [m["what"] for m in moments.faults(black, 30.0)] == ["the picture is black"]


@pytest.fixture
def video(tmp_path):
    """A minute and a half, 1280 wide, with a white flash of three frames at 80 s."""
    path = tmp_path / "long.mp4"
    flash = "drawbox=color=white:t=fill:enable='between(t,80,80.11)'"
    source = f"testsrc2=s=1280x720:r=25:d=90,eq=brightness=-0.2:saturation=0.4,{flash}"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "libx264", "-preset", "ultrafast", path])
    return path


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_pictures_are_large_enough_and_there_is_a_phone_view(video):
    from PIL import Image

    data, images = draft_review.evidence({"frames": True}, video, 90, [30.0], CAPTIONS[:29], {}, 0.0, {"fps": 25})
    assert len(images) == len(data["pictures"]) == len(data["times"])
    wide = {p["view"]: Image.open(BytesIO(base64.b64decode(i))).size for p, i in zip(data["pictures"], images)}
    assert wide["full"] == (960, 540) and wide["phone"][0] == 390 and wide["strip"][0] == 4 * 480
    assert any("flashes" in p["why"] and 79.9 < p["time"] < 80.2 for p in data["pictures"])


def test_only_what_was_answered_counts_as_seen(monkeypatch):
    monkeypatch.setattr(draft_review.roles, "with_eyes", lambda cfg: cfg)
    pictures = [{"time": float(t), "why": "x", "view": "full"} for t in range(12)]
    data = {"times": [p["time"] for p in pictures], "pictures": pictures, "cuts": [], "captions": [], "sound": {}}
    asked = []

    def assess(cfg, duration, part, images, deadline):
        asked.append(part["times"])
        return None if len(asked) == 2 else [{"kind": "picture", "time": 1.0, "reason": "dull"}]

    monkeypatch.setattr(draft_review, "assess", assess)
    found, look = draft_review.look({}, 12.0, data, ["i"] * 12)
    assert len(asked) == 2 and max(map(len, asked)) == draft_review.GROUP
    assert look["seen"] == [[0, 6]] and look["unseen"] == [[6, 12]] and look["pictures"] == 6 and len(found) == 1


def test_without_pictures_nothing_was_looked_at(monkeypatch):
    monkeypatch.setattr(draft_review, "assess", lambda *a: [{"kind": "caption", "time": 1.0, "reason": "a typo"}])
    data, images = draft_review.evidence({}, "none.mp4", 9.0, [], [], {}, 0.0)
    found, look = draft_review.look({}, 9.0, data, images)
    assert found and not images and look["seen"] == [] and look["unseen"] == [[0, 9]]
