"""Captions in scripts other than Latin, and videos without words: "no words" is only sure where nothing came and went (#1049).

The clips are drawn with fonts of this computer (`look_scripts.SCRIPTS`); a script without one is skipped, with the reason.
"""

from __future__ import annotations

import itertools
import shutil
import tomllib

import cv2
import numpy as np
import pytest

from rushes.look import letters as L
from rushes.look import passing, propose
from rushes.look import read as R

from . import look_scenes, look_set
from . import look_scripts as W

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

# lines and single words, on a flat ground and over footage; of these the reader once said "no words" with 100 %
CLIPS = {
    "lines": {"px": 44, "ground": "#202020", "seconds": 7.2},
    "footage": {"px": 44, "ground": "rocket-stand.webm", "seconds": 7.2},
    "words": {"px": 56, "ground": "#404040", "seconds": 6.0, "word": True},
}


def _clip(script: str, how: str) -> W.Spoken:
    file, why = W.font_of(script)
    if file is None:
        pytest.skip(why)
    return W.Spoken(script, **CLIPS[how])


def _looks(c: W.Spoken):
    """What the reader sees of a clip, without the file in between."""
    k = 540 / min(c.size)
    size = round(c.size[0] * k), round(c.size[1] * k)
    for pic in itertools.islice(W.frames(c), 0, None, round(look_set.FPS / R.STEP_FPS)):
        yield cv2.resize(pic, size, interpolation=cv2.INTER_AREA)


@pytest.mark.parametrize("how", CLIPS)
@pytest.mark.parametrize("script", W.SCRIPTS)
def test_captions_in_other_scripts_are_never_surely_none(script, how):
    """Letters that join make few shapes: Arabic captions were "No words are on screen", 100 % sure, and the profile switched
    the captions of the person's own videos off."""
    doc = R.read(W.make(_clip(script, how)))
    kind = doc["values"]["text.kind"]
    if kind["value"] != "none":
        return
    assert kind["sure"] < R.SURE and kind["at"], kind
    look = propose.propose(doc)
    row = next(r for r in look["rows"] if r["id"] == "words")
    assert row["ask"] and row["pick"] is None and "could be words" in row["says"]
    text, info = propose.profile_text(look, "mine", "talking-head")
    assert "words" in info["open"] and "burn" not in tomllib.loads(text).get("captions", {})


@pytest.mark.parametrize("script", W.SCRIPTS)
def test_what_comes_and_goes_is_seen_without_knowing_the_letters(script):
    """Also where the reader takes these letters for writing today: `passing` stands on its own."""
    row = passing.in_turns(passing.things(_looks(_clip(script, "words"))))
    assert len(row) >= 2 and all(abs(t.foot - 0.86) < 0.04 for t in row)


def test_one_line_alone_is_asked_about():
    """A single sentence in the whole video is lost as surely as many."""

    class Clip(R.Video):
        def each(self, *a, **k):
            yield from (p for n, p in enumerate(_looks(_clip("arabic", "lines"))) if n < 12 or n > 34)

    v = Clip(None, (1280, 720), 25.0, 5.0, False, "")
    at = passing.seen(v, (960, 540))
    assert len(at) == 1 and 0.5 < at[0] < 2


def _drawn(
    tmp_path, spans: list[tuple[float, float]], seconds: float, cuts: bool = False, spots=None, vertical="", px=34, blur=0
):
    """Lines that stand from one time to another; with ``cuts`` the ground is another colour for each."""
    from PIL import Image, ImageDraw, ImageFont

    script = vertical or "arabic"
    file, why = W.font_of(script)
    if file is None:
        pytest.skip(why)
    font, says = ImageFont.truetype(str(file), px), W.SCRIPTS[script][1].split("|")
    grounds = ["#808080" if blur else "#404040", "#28506e", "#6e4632", "#325a37"]
    out = cv2.VideoWriter(str(tmp_path / "a.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 10, (960, 540))
    for n in range(round(seconds * 10)):
        k = next((k for k, (a, b) in enumerate(spans) if a <= n / 10 < b), None)
        im = Image.new("RGB", (960, 540), grounds[(k or 0) % 4] if cuts else grounds[0])
        if k is not None:
            text = says[k].split()[0] if spots else says[k]
            draw = ImageDraw.Draw(im)
            if vertical:
                for i, char in enumerate(text.replace(" ", "")):
                    draw.text((880, 40 + i * px), char, font=font, fill="#ffffff", anchor="mm")
            else:
                draw.text(spots[k] if spots else (480, 460), text, font=font, fill="#ffffff", anchor="ms")
        frame = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
        out.write(cv2.GaussianBlur(frame, (0, 0), blur) if blur else frame)
    out.release()
    return R.read(tmp_path / "a.mp4")["values"]["text.kind"]


@pytest.mark.parametrize(
    "how",
    [
        {"spans": [(0, 2), (2, 4), (4, 6), (6, 8)], "seconds": 8, "cuts": True},  # they change with the picture
        {"spans": [(0.5, 9.5), (10, 19)], "seconds": 20},  # they stand long
        {"spans": [(0, 9)], "seconds": 10.5},  # one, there from the start
        {"spans": [(5, 10)], "seconds": 10},  # one, there to the end
        {"spans": [(0, 3), (3, 6)], "seconds": 6},  # they fill the video
        {"spans": [(0.5, 2), (2.5, 4), (4.5, 6), (6.5, 8)], "seconds": 9, "spots": [(300, 200), (700, 380), (250, 420), (600, 150)]},
    ],
    ids=["on-cuts", "long", "from-the-start", "to-the-end", "all-of-it", "single-words-in-many-places"],
)  # fmt: skip
def test_however_words_come_and_go_no_words_is_not_sure(how, tmp_path):
    """What an independent check found: each of these was still "No words are on screen", 100 % sure."""
    kind = _drawn(tmp_path, **how)
    assert kind["value"] != "none" or (kind["sure"] < R.SURE and kind["at"]), kind


@pytest.mark.parametrize("script", ["chinese", "korean"])
@pytest.mark.parametrize("px", [34, 44])
def test_vertical_captions_in_a_wide_video(tmp_path, script, px):
    kind = _drawn(tmp_path, [(0.4, 3.2), (4.2, 7.4)], 8, vertical=script, px=px)
    assert kind["value"] != "none" or (kind["sure"] < R.SURE and kind["at"]), kind


def test_a_small_sharp_shape_on_flat_grey_is_not_soft():
    pic = np.random.default_rng(5).integers(127, 130, (540, 960), dtype=np.uint8)
    pic[50:150, 50:150] = 240
    edge = R.picture.soft(cv2.cvtColor(pic, cv2.COLOR_GRAY2RGB))
    assert edge is None or edge <= 1


@pytest.mark.parametrize("blur", [6, 8])
def test_very_blurred_words_on_flat_grey(tmp_path, blur):
    kind = _drawn(tmp_path, [(0.4, 3.2), (4.2, 7.4)], 8, px=44, blur=blur)
    assert kind["value"] != "none" or (kind["sure"] < R.SURE and "soft" in kind["seen"]), kind


def test_captions_that_change_with_the_picture_leave_poor_rows():
    """Where all of the picture changes with them, no thing in it comes or goes: the rows that were no writing are all there is."""

    def track(t0: float, t1: float, x: int, n: int, base: int = 460) -> R.Track:
        shapes = [
            L.Letter(x + 30 * k, base - 26 - 14 * (k % 2), 12, 26 + 14 * (k % 2), np.ones((40, 12), bool), (250.0,) * 3)
            for k in range(n)
        ]
        return R.Track([(t0, L.Row(shapes, True)), (t1, L.Row(shapes, True))])

    on = [track(0, 1.8, 400, 4), track(2, 3.8, 340, 6), track(4, 5.8, 370, 5)]
    assert all(0.3 <= L.worth(k.row) < R.WORDS for k in on)
    assert R._on_one_line(on) and R._on_one_line(on)[0] == 0.9
    out = {"text.kind": {"value": "none", "sure": 1.0, "at": [], "seen": ""}}
    poorer = [track(0, 1.8, 400, 4), track(2, 3.8, 340, 4), track(4, 5.8, 370, 3)]
    assert all(L.worth(k.row) < 1.5 for k in poorer)  # the rule for better rows does not see them
    R._nothing(out, poorer, [0.7], R.Video(None, (1280, 720), 25.0, 6.0, False, ""))  # type: ignore[arg-type]
    assert out["text.kind"]["sure"] < R.SURE and out["text.kind"]["at"]
    same = [track(2 * k, 2 * k + 1.8, 400, 4) for k in range(3)]
    away = [track(2 * k, 2 * k + 1.8, 400 - 20 * k, 4 + k, 460 - 60 * k) for k in range(3)]
    assert R._on_one_line(same) == [] and R._on_one_line(away) == []  # one shape that comes back; rows here and there


@pytest.mark.parametrize("ground", ["#808080", "soft", "busy", "cuts", "rocket-frost.webm", "weld-90.webm"])
def test_a_video_without_words_is_asked_no_more_than_before(ground):
    """Things pass, melt, flicker and are cut in these, and none is a question."""
    for seed in (1, 3):
        c = W.Spoken("", seed, ground=ground, seconds=6.0)
        v = R.Video(None, c.size, 25.0, c.seconds, False, "")
        v.each = lambda *a, c=c, **k: _looks(c)  # type: ignore[method-assign]
        assert passing.seen(v, (960, 540)) == []


@pytest.mark.parametrize("how", ["soft", "pale"])
def test_faint_words_on_a_still_ground_are_asked_about(how):
    """No edge of a blurred copy is steep, and white on light grey hardly differs: where nothing else stirs, less is enough."""
    c = W.Spoken("hebrew", 60, ground="#6b7f8a", seconds=6.0)
    if how == "pale":
        c = W.Spoken("hebrew", 60, ink="#f6f6f6", outline=0, ground="#d2d2d2", seconds=6.0)
    if W.font_of("hebrew")[0] is None:
        pytest.skip(W.font_of("hebrew")[1])
    v = R.Video(None, c.size, 25.0, c.seconds, False, "")  # type: ignore[arg-type]
    v.each = lambda *a, **k: (cv2.GaussianBlur(p, (0, 0), 2.5) if how == "soft" else p for p in _looks(c))  # type: ignore[method-assign]
    assert len(passing.seen(v, (960, 540))) >= 2


def test_a_slow_melt_between_two_still_pictures_is_no_word():
    """Two stills hardly stir, so faint points count: all of the picture melts, and that is another one, not a thing in it."""
    names = ("weld-90.webm", "spacewalk-1200.webm", "engine.mp4", "rocket-frost.webm")
    scene = look_scenes.Scene("melt", "ffmpeg", names, "dissolve", lasts=1.0, size=(540, 960))
    v = R.Video.open(look_scenes.make(scene))
    assert passing.seen(v, v.scaled(R.SIDE)) == []


def test_a_lamp_that_blinks_is_no_word():
    dark = np.full((540, 960, 3), 60, np.uint8)
    lamp = dark.copy()
    for k in range(6):
        cv2.rectangle(lamp, (400 + 18 * k, 440), (406 + 18 * k, 470), (250, 250, 250), -1)
    pics = [lamp if n % 6 in (2, 3) else dark for n in range(40)]
    found = passing.things(pics)
    assert len(found) >= 5 and len(passing.in_turns(found)) == 1


def test_nothing_is_looked_for_again_where_words_were_read(monkeypatch):
    """The second look costs time: only a video that is said to have no words pays it."""
    monkeypatch.setattr(passing, "seen", lambda *a: pytest.fail("looked again"))
    c = look_set.Clip("sure", "pillow", look_set.FONTS_TUNE[0], ground="#303030", seconds=6.0)
    assert R.read(look_set.make(c, look_set.folder()))["values"]["text.kind"]["value"] == "captions"


@pytest.mark.parametrize("speed", [0, 10])
def test_a_wordless_video_is_decoded_once_for_text(monkeypatch, speed):
    """Count colour passes instead of timing a 4K decode. The camera has its own grey pictures."""
    passes = []

    class Clip(R.Video):
        def each(self, a, b, fps, size, gray=False):
            if gray:
                return
            passes.append((a, b))
            w, h = size
            for n in range(round((b - a) * fps)):
                pic = np.full((h, w, 3), 64, np.uint8)
                pic[:, n * speed : n * speed + 200] = 240
                yield pic

    clip = Clip(None, (3840, 2160), 25.0, 8.0, False, "")
    monkeypatch.setattr(R.Video, "open", lambda *args: clip)
    kind = R.read("wide.mp4")["values"]["text.kind"]
    assert kind["value"] == "none" and kind["sure"] >= R.SURE
    assert passes == clip.windows()


@pytest.mark.e2e
def test_the_share_of_needless_questions_does_not_grow():
    """Of the scenes without words and as many made grounds, at most one more is asked about than by the letters alone."""
    from concurrent.futures import ThreadPoolExecutor

    scenes = [s for s in look_scenes.JUDGE if "studio.mp4" not in s.pics]
    made = [W.Spoken("", n, ground=g) for g in ("soft", "busy", "cuts") for n in range(1, 9)]
    files = [look_scenes.make(s) for s in scenes] + [W.make(c) for c in made]

    def again(f) -> bool:
        v = R.Video.open(f)
        return bool(passing.seen(v, v.scaled(R.SIDE)))

    with ThreadPoolExecutor(4) as pool:
        more = [f.name for f, asked in zip(files, pool.map(again, files)) if asked]
    assert len(files) >= 40 and len(more) <= 1, more
