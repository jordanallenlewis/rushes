"""The look of a finished video read from its picture and sound, on clips made with known properties (#1049)."""

from __future__ import annotations

import json
import shutil

import pytest

from rushes.cache import file_lock
from rushes.contract import RushesError
from rushes.look import read as R
from rushes.look import sound

from . import look_clips as C

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

# short clips: one picture size, a phrase every 2.5 s
CASES = {
    "loud": C.Look(font=C.POSTER, cap=0.085, accent="#ffd400", upper=True, y=0.72, outline=0.1, entrance="pop", shot_s=2.0, music_db=14, hits=True, seconds=13),
    "quiet": C.Look(font=C.SANS, cap=0.04, ink="#e9e9e9", y=0.92, entrance="fade", seconds=13),
    "boxed": C.Look(font=C.SANS_BOLD, ink="#7ce0ff", accent="#ff5a5a", y=0.14, box=0.75, shot_s=4.0, seconds=13),
    "serif": C.Look(font=C.SERIF, large=C.ITALIC, cap=0.056, ink="#f3e6c8", entrance="words", ground="#15120f", music_db=22, seconds=13),
    "rising": C.Look(font=C.SANS_BOLD, cap=0.026, y=0.6, entrance="rise", size=(720, 1280), bars=0.12, stamp=False, seconds=13),
}  # fmt: skip


@pytest.fixture(scope="module", params=list(CASES))
def one(request, look_media):
    """Work stealing may send the three checks of one reading to three workers."""
    look = CASES[request.param]
    folder = look_media / request.param
    reading = folder / "reading.json"
    with file_lock(folder / "reading.lock"):
        if not reading.exists():
            file = C.make(folder / "a-secret-name.mp4", look)
            part = reading.with_suffix(".part")
            part.write_text(json.dumps(R.read(file)), encoding="utf-8")
            part.replace(reading)
    return request.param, look, json.loads(reading.read_text(encoding="utf-8"))


def test_the_look_is_read_right(one):
    """Every property of every clip: the letters, colours with their job, place, entrance, sound and frame."""
    name, look, doc = one
    v = {k: x["value"] for k, x in doc["values"].items()}
    wrong = []

    def check(what: str, ok: bool) -> None:
        if not ok:
            wrong.append((what, {k: x for k, x in doc["values"].items() if k.split(".")[-1].startswith(what.split(" ")[0])}))

    large = look.large is not None
    check("kind", v["text.kind"] == ("large" if large else "captions"))
    check("serif", v["text.serif"] == (look.font == C.SERIF))
    check("bold", v["text.bold"] == (look.font in (C.SANS_BOLD, C.POSTER)))
    check("narrow", v["text.narrow"] == (look.font == C.POSTER))
    check("upper", v["text.upper"] == look.upper)
    check("ink", R.apart(R.rgb_of(v["colour.ink"]), R.rgb_of(look.ink)) < 8)
    check("size", abs(v["text.size"] / look.cap - 1) < 0.15)
    check("entrance", v["text.entrance"] == look.entrance)
    check("music", v["sound.music"] == (look.music_db is not None))
    if look.music_db is not None:
        check("under_db", abs(v["sound.under_db"] - look.music_db) < 4)
    if look.accent:
        check("accent", bool(v["colour.accent"]) and R.apart(R.rgb_of(v["colour.accent"]), R.rgb_of(look.accent)) < 12)
        check("job", v["colour.job"] == "spoken")
    else:
        check("accent", v["colour.accent"] == "")
    if not large:
        check("y", abs(v["text.y"] - look.y) < 0.02)
        check("outline", bool(v["text.outline"]) == bool(look.outline))
        check("box", abs(v["text.box"] - look.box) < 0.15)
        cuts = len([t for t in range(1, 20) if t * look.shot_s < look.seconds - 0.2])
        check("cuts_per_min", abs(v["rhythm.cuts_per_min"] * look.seconds / 60 - cuts) < 1.1)
    check("bars", abs(v["frame.bars"] - look.bars) < 0.02)
    if look.hits:
        check("hits", v["sound.hits"] is True)
    assert not wrong, (name, wrong)


def test_a_reading_holds_no_trace_of_the_video(one):
    _, _, doc = one
    said = json.dumps(doc)
    assert "secret" not in said and "/" not in said.replace(doc["schema"], "") and "mp4" not in said
    assert len(said) < 20_000 and set(doc) == {"schema", "seconds", "size", "phrases", "marks", "values"}


def test_what_is_right_is_also_said_to_be_sure(one):
    _, _, doc = one
    for k in ("text.kind", "text.serif", "colour.ink", "text.entrance", "sound.music"):
        assert doc["values"][k]["sure"] >= R.SURE, (k, doc["values"][k])


def test_a_clock_in_the_footage_is_no_caption(tmp_path):
    doc = R.read(C.make(tmp_path / "a.mp4", C.Look(stamp=True, seconds=10)))
    v = doc["values"]
    assert doc["marks"] >= 1 and v["text.kind"]["value"] == "captions" and abs(v["text.y"]["value"] - 0.88) < 0.02


def test_a_video_without_text_guesses_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "SAID", [" "])
    monkeypatch.setattr(C, "_text", lambda look, *a: C.Image.new("RGBA", look.size, (0, 0, 0, 0)))
    v = R.read(C.make(tmp_path / "a.mp4", C.Look(seconds=9)))["values"]
    assert v["text.kind"]["value"] == "none" and not [k for k in v if k.startswith(("text.s", "colour.i", "text.b"))]


def test_only_a_video_of_this_computer_is_read(tmp_path):
    (tmp_path / "x.mp4").write_text("no video")
    for bad in ("https://example.com/v.mp4", tmp_path / "none.mp4", tmp_path / "x.mp4"):
        with pytest.raises(RushesError) as e:
            R.read(bad)
        assert e.value.kind == "usage"


def test_a_room_is_not_music():
    import numpy as np

    g = np.random.default_rng(1)
    t = np.arange(32000) / 16000
    chord = np.sin(2 * np.pi * 220 * t) + np.sin(2 * np.pi * 330 * t)
    assert sound.flatness(g.normal(0, 0.01, 32000)) > sound.NOISE and sound.flatness(chord) < sound.TONAL


def _row(text: str, x0: float = 100.0, font=C.SANS):
    """A row of letters as the reader finds it."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    from rushes.look import letters as L

    im = Image.new("RGB", (960, 540), "#404040")
    ImageDraw.Draw(im).text((x0, 300), text, font=ImageFont.truetype(str(font), 40), fill="#ffffff", anchor="ls")
    return max(L.rows(np.asarray(im)), key=L.worth)


def test_captions_of_one_length_are_no_mark():
    """Lines that start and end in the same places were taken for a logo, and a video full of words had none."""
    one, two, three = _row("people walk to the pier"), _row("before the storm came"), _row("somebody left the light")
    looks = [(k / 5, [(one, two, three)[k // 16]]) for k in range(48)]
    tracks = R.tracks_of(looks)
    assert max(t.row.x0 for t in tracks) - min(t.row.x0 for t in tracks) <= 1 and len(tracks) == 3
    assert R.without_marks(tracks, len(looks), 540) == (tracks, 0)
    still = R.tracks_of([(k / 5, [one] if k % 16 else []) for k in range(48)])
    assert R.without_marks(still, 48, 540)[0] == []


def test_captions_flush_left_are_no_clock():
    """They all start in one place: taken for a camera's clock, a video full of words had none, 100 % sure."""
    said = ("people walk to the pier", "nobody moved it", "before the storm came down again", "a light")
    looks = [(k / 5, [_row(said[k // 12])]) for k in range(48)]
    assert R.without_clock(looks, 540) == (looks, 0)
    clock = [(k / 5, [_row(f"00:{k // 5:02d}:{7 * k % 30:02d}")]) for k in range(48)]
    left, n = R.without_clock(clock, 540)
    assert n == 1 and not any(rows for _, rows in left)


def test_nothing_is_not_sure_where_a_long_line_was_left_out(tmp_path):
    out = {"text.kind": {"value": "none", "sure": 1.0, "at": [], "seen": ""}}
    line = _row("the same long line all the time")
    v = R.Video(tmp_path, (1280, 720), 25.0, 10.0, False, "")
    R._nothing(out, [], [0.7], v, [line])
    assert out["text.kind"]["sure"] < R.SURE


def _around(under: list, back=(90.0, 90.0, 90.0), light: bool = True, rings=None) -> dict:
    return {
        "rings": rings or [back] * 8, "under": under, "ink": (255.0, 255.0, 255.0), "step": 0.03, "away": 90.0, "even": 3.0, "out": 90.0,
        "behind": back, "beyond": back, "dim": 90.0, "light": light,
    }  # fmt: skip


def test_a_box_that_moves_behind_the_words_is_told_from_a_patch_of_the_picture():
    grey, violet = (90.0, 90.0, 90.0), (124.0, 58.0, 237.0)

    def row(at: int) -> dict:
        return _around([(violet if at <= x < at + 4 else grey, float(x), 3.0) for x in range(24)])

    got = R.pill_of([row(at) for at in (0, 6, 12, 18, 9)])
    assert got and R.apart(got[0], violet) < 5
    assert R.pill_of([row(6) for _ in range(5)]) is None  # always in one place: the picture
    assert R.pill_of([_around([(grey, float(x), 3.0) for x in range(24)]) for _ in range(5)]) is None


def test_an_outline_has_a_colour_and_an_end():
    grey, pink, dark = (120.0, 120.0, 120.0), (225.0, 29.0, 116.0), (8.0, 8.0, 8.0)
    for hue in (pink, dark):
        width, sure, _, seen = R.outline_of([_around([], grey, rings=[hue] * 4 + [grey] * 8)] * 5)
        assert 0.1 <= width <= 0.17 and sure >= R.SURE and R.apart(seen, hue) < 5
    fading = [tuple(120.0 - 100 * 0.8**k for _ in range(3)) for k in range(14)]
    width, sure, _, _ = R.outline_of([_around([], grey, rings=fading)] * 5)
    assert sure < R.SURE  # a shadow


def test_the_colours_of_an_hdr_video_are_asked(tmp_path):
    import subprocess

    f = C.make(tmp_path / "a.mp4", C.Look(seconds=8))
    hdr = tmp_path / "hdr.mp4"
    tag = "h264_metadata=colour_primaries=9:transfer_characteristics=18:matrix_coefficients=9"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-c", "copy", "-bsf:v", tag, str(hdr)], check=True)
    v = R.read(hdr)["values"]
    assert v["text.kind"]["sure"] >= R.SURE and v["colour.ink"]["sure"] < R.SURE and v["colour.accent"]["sure"] < R.SURE


def test_a_colour_that_goes_on_is_told_from_one_that_stays():
    """A word with a box of its own was "the word being said", and a spoken word that also grows was "single words"."""
    times = [[1.0, 2.0]] * 5
    goes = [(k, t, 4.0 + 6 * (t - 1)) for k in range(5) for t in (1.0, 2.0)]
    stays = [(k, t, 4.0 + 3 * k) for k in range(5) for t in (1.0, 2.0)]
    assert R._goes(goes, times) == (True, 1.0) and R._goes(stays, times) == (False, 1.0)
    assert R._goes(goes[:2], times)[1] < R.SURE  # one phrase proves nothing


def test_small_letters_of_one_height_are_no_capitals(tmp_path, monkeypatch):
    """Most small letters of some scripts are as high as each other: such captions were "everything in capitals"."""
    monkeypatch.setattr(
        C,
        "SAID",
        [
            "нам нужно купить три новых стула",
            "а потом вернуться сюда вместе",
            "погода сегодня очень хорошая",
            "куда ушли все наши друзья",
            "просто спросите у соседа",
        ],
    )
    v = R.read(C.make(tmp_path / "a.mp4", C.Look(outline=0.1, seconds=12)))["values"]
    assert v["text.kind"]["value"] == "captions" and (v["text.upper"]["value"] is False or v["text.upper"]["sure"] < R.SURE)


def test_a_patch_of_the_picture_behind_the_words_is_no_box():
    """A green patch that was always in one place overruled the yellow word that had been read right."""
    assert not R._elsewhere_too([(k, 1.0, 15.0 + 0.3 * k) for k in range(4)])
    assert R._elsewhere_too([(k, 1.0, 5.0 + 4 * k) for k in range(4)])
