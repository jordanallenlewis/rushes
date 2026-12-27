"""Covers of footage nobody presents, and text burned into it (#975). Drawn scenes only."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from rushes.artifacts import read_artifact, write_artifact
from rushes.phrases import needs_context
from rushes.stages import thumbnails as stage_module
from rushes.stages.thumbnails import thumbnails
from rushes.thumbs import burned, creative, pictures
from rushes.thumbs.band import FONT, render_band
from rushes.thumbs.poster import render_poster

from . import thumb_scenes as scenes
from .test_thumbs import _stage_ctx, ffmpeg_only


@pytest.fixture(autouse=True)
def _no_reader(monkeypatch):  # noqa: ANN001
    monkeypatch.setattr("rushes.thumbs.assemble._ocr_rows", lambda _image: None)


def _counter(image: Image.Image, text: str = "00:12 933", at: tuple[float, float] = (0.7, 0.06)) -> Image.Image:
    """White figures with a dark edge, as a camera writes them into its picture."""
    out = image.copy()
    size = round(out.height * 0.09)
    spot = (at[0] * out.width, at[1] * out.height)
    ImageDraw.Draw(out).text(
        spot, text, font=ImageFont.truetype(str(FONT), size), fill="white", stroke_width=max(1, size // 14), stroke_fill="black"
    )
    return out


def _found(image: Image.Image) -> list[burned.Box]:
    return burned.text_boxes(np.asarray(image.convert("RGB"), np.uint8))


@pytest.mark.parametrize("draw", [scenes.boat, scenes.machine, scenes.mountains])
def test_a_row_of_characters_is_text_and_a_pattern_is_not(draw):
    picture = draw()
    assert _found(picture) == []
    boxes = _found(_counter(picture))
    assert boxes and all(x > 0.6 * picture.width and y < 0.25 * picture.height for x, y, _w, _h in boxes)
    ladder = picture.copy()  # rungs, a chequered marker and sparks
    pen = ImageDraw.Draw(ladder)
    rng = np.random.default_rng(1)
    for i in range(14):
        pen.line((40, 20 + 22 * i, 90, 20 + 22 * i), fill="white", width=3)
    for i in range(4):
        pen.rectangle((300 + 20 * (i % 2), 40 + 10 * i, 320 + 20 * (i % 2), 50 + 10 * i), fill="black")
    for x, y in rng.integers(0, 340, (60, 2)):
        pen.ellipse((x + 200, y, x + 203, y + 3), fill="white")
    assert _found(ladder) == []


def test_text_stays_in_its_place_and_a_glint_does_not():
    counter, glint = (500.0, 20.0, 60.0, 20.0), (100.0, 200.0, 40.0, 12.0)
    moved = (502.0, 21.0, 40.0, 20.0)
    assert burned.steady([[counter, glint]]) == [counter, glint], "one frame alone cannot tell"
    assert burned.steady([[counter, glint], [], [moved]]) == [counter, moved]


def test_a_closer_view_leaves_the_text_out_and_the_subject_in():
    picture = _counter(scenes.boat())
    rgb = np.asarray(picture.convert("RGB"), np.uint8)
    whole = (0, 0, picture.width, picture.height)
    text = burned.text_boxes(rgb)
    where = pictures.subject_map(rgb)
    x, y, w, h = burned.clear_view(whole, text, where)
    assert burned.inside(text, (x, y, w, h)) == [] and h >= burned.CLOSEST * picture.height
    assert abs(w / h - picture.width / picture.height) < 0.02
    assert burned.clear_view(whole, [(0, 0, *picture.size)], where) is None, "text everywhere: the whole view stays"


@pytest.mark.parametrize("render", [render_band, render_poster])
def test_the_words_go_to_the_edge_without_burned_in_text(render):
    rgb = np.asarray(scenes.mountains().convert("RGB"), np.uint8)
    height, width = rgb.shape[:2]
    for edge, free in ((0.12, "bottom"), (0.8, "top")):
        text = [(0.4 * width, edge * height, 0.2 * width, 0.07 * height)]
        made = render(rgb, (640, 360), ["LONG", "WAY", "UP"], set(), text_boxes=text, ocr=False)
        assert made.metrics.get("band_position", made.metrics.get("position")) == free
        assert made.gates["clear_of_burned_in_text"]
    both = [(0.4 * width, y * height, 0.2 * width, 0.07 * height) for y in (0.12, 0.8)]
    assert not render(rgb, (640, 360), ["LONG", "WAY", "UP"], set(), text_boxes=both, ocr=False).gates["clear_of_burned_in_text"]


@pytest.mark.parametrize(
    "line",
    [
        "GLS is go for core stage",
        "25",
        "Roger that tower",
        "so we tried it again",
        "This one works better",
        "The big one",
        "Copy the ALS check",
    ],
)
def test_a_line_of_talk_needs_its_context(line):
    assert needs_context(line)


@pytest.mark.parametrize(
    "line",
    [
        "Down the north face",
        "The rocket leaves the pad",
        "3 trees survived",
        "One perfect wave",
        "NASA tests a booster",
        "How to bake sourdough bread",
    ],
)
def test_a_line_that_names_its_topic_stands_alone(line):
    assert needs_context(line) is None


def _cut(t: float) -> dict:
    return {"t": t, "frame": int(t * 10), "score": 0.9}


def _take(ctx_factory, tmp_path, drawn, title="GLS is go for core stage", tier="rules", **values):  # noqa: ANN001, ANN003, ANN202
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, runtime=4.0 * len(drawn), size=drawn[0].size, **values)
    scenes.film(ctx.take / "take.mp4", drawn)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=4.0 * i + 0.3, src1=4.0 * i + 3.7) for i in range(len(drawn))]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    analysis["rushes"]["main"]["scenes"] = [_cut(4.0 * i) for i in range(1, len(drawn))]
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    meta = json.loads(ctx.o("meta.json").read_text()) if ctx.o("meta.json").exists() else {}
    ctx.o("meta.json").parent.mkdir(parents=True, exist_ok=True)
    ctx.o("meta.json").write_text(json.dumps({**meta, "snippet": {"title": title}}))
    write_artifact(ctx.w("copy.json"), "copy", {"title_source": {"tier": tier, "why": "", "title": title}})
    return ctx


def _cards(ctx, monkeypatch) -> list[dict]:  # noqa: ANN001
    monkeypatch.setattr(stage_module, "_screen_pieces", lambda *_a: [])
    thumbnails(ctx)
    return read_artifact(ctx.o("thumbnails.json"), "thumbnails")


SCENES = (scenes.boat, scenes.machine, scenes.mountains)


@ffmpeg_only
def test_footage_nobody_presents_fills_three_different_covers_without_a_model(ctx_factory, tmp_path, monkeypatch):
    """The default (face-led) design has nobody to cut out: no frame on a drawn background, no line of talk three times."""
    ctx = _take(ctx_factory, tmp_path, [_counter(draw()) for draw in SCENES])
    write_artifact(ctx.w("words.json"), "words", [])  # footage with no line of talk
    cards = _cards(ctx, monkeypatch)
    assert sorted(int(card["source_t"] // 4) for card in cards) == [0, 1, 2], "each camera shot once"
    for card in cards:
        assert card["text"] == "" and not card["needs_a_look"], card["needs_a_look_reasons"]
        assert [plate["kind"] for plate in card["plates"]] == ["presenter"], "a real picture, edge to edge"
        assert _found(Image.open(card["file"])) == [], "closer, without the counter"
        assert stage_module.NO_LINE in card["notices"]


@ffmpeg_only
def test_a_clear_line_is_on_one_cover_only(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [draw() for draw in SCENES], title="Down the north face")
    words = [{"w": "Blue", "t0": 0.5, "t1": 0.7}, {"w": "water.", "t0": 0.8, "t1": 1.0}]
    write_artifact(ctx.w("words.json"), "words", words)
    texts = [card["text"] for card in _cards(ctx, monkeypatch)]
    assert sorted(texts) == ["", "", "BLUE WATER"]


@ffmpeg_only
def test_two_views_of_one_camera_shot_come_after_the_other_shots(ctx_factory, tmp_path, monkeypatch):
    """An edit cuts one camera shot into many pieces: they are no other pictures."""
    ctx = _take(ctx_factory, tmp_path, [scenes.boat(), scenes.boat(), scenes.machine(), scenes.mountains()])
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    analysis["rushes"]["main"]["scenes"] = [_cut(8.0), _cut(12.0)]
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    assert sorted(max(1, int(card["source_t"] // 4)) for card in _cards(ctx, monkeypatch)) == [1, 2, 3]


@ffmpeg_only
def test_words_that_would_lie_over_burned_in_text_are_left_out(ctx_factory, tmp_path, monkeypatch):
    rows = [(0.05, y) for y in np.arange(0.02, 0.95, 0.1)]

    def covered(image: Image.Image) -> Image.Image:
        for at in rows:
            image = _counter(image, "CAM 12 933 T-0045", at)
        return image

    ctx = _take(
        ctx_factory,
        tmp_path,
        [covered(draw()) for draw in SCENES],
        title="Down the north face",
        **{"thumbnails.style": "band", "thumbnails.band.series_text": "DOWN THE NORTH FACE"},
    )
    cards = _cards(ctx, monkeypatch)
    assert cards and all(card["text"] == "" for card in cards)
    assert any(stage_module.WORDS_OVER_WRITING in card["needs_a_look_reasons"] for card in cards)


def test_the_loud_moment_and_the_most_movement_are_moments():
    pieces = [{"src0": 0, "src1": 10}, {"src0": 20, "src1": 30, "loud": True}]
    still = [{"t": t, "value": 0.01} for t in range(30)]
    still[6]["value"], still[3]["value"] = 0.2, 0.3
    rush = {"activity": still, "scenes": [{"t": 3.2}]}
    assert stage_module._peaks(pieces, rush) == [(20.0, 30.0), (5.5, 6.5)], "a camera cut is no movement"
    assert stage_module._peaks(pieces[:1], {"activity": [{"t": t, "value": 0.01} for t in range(30)]}) == []


REQUEST = creative.CreativeRequest(
    title="A rocket leaves the pad",
    transcript_excerpt="GLS is go for core stage. The rocket engines light and the rocket leaves the pad in 8 minutes.",
    onscreen_text=[],
    frame_notes="",
    canvas={"width": 1280, "height": 720},
    person=False,
    earlier_candidates=[{"headline": "ROCKET ENGINES LIGHT"}],
)


def _option(*lines: str) -> dict:
    rows = [{"text": text, "emphasis": i == 0, "color": "white"} for i, text in enumerate(lines)]
    return {"lines": rows, "claim": "the rocket engines light", "subject_side": "left", "mood": "warm"}


def test_a_models_headline_on_a_picture_is_clear_alone_and_new():
    from dataclasses import replace

    def wrong(*lines: str, request=REQUEST) -> str:  # noqa: ANN001
        return " ".join(creative._option_errors(_option(*lines), request))

    assert "abbreviation" in wrong("GLS", "IS GO CORE")
    assert "earlier candidate" in wrong("ENGINES LIGHT")
    assert not wrong("PAD IN", "8 MINUTES")
    assert "abbreviation" not in wrong("GLS", "IS GO CORE", request=replace(REQUEST, person=True)), "a presenter explains it"
    asked = creative.build_prompt(REQUEST)[0]
    assert "nobody presents" in asked and "nobody presents" not in creative.build_prompt(replace(REQUEST, person=True))[0]


def test_the_model_reads_what_the_picture_shows():
    row = {"t": 4.0, "shot": 0, "headline_position": "top", "tones": ["orange", "black"], "subject_at": [0.8, 0.7], "loud": True}
    notes = stage_module._frame_notes(row, ["ENGINES LIGHT"], True)
    assert "nobody presents" in notes and "bottom right" in notes and "orange, black" in notes and "loudest" in notes
    assert "ENGINES LIGHT" in notes
    words = [{"w": w, "t0": t} for w, t in (("rocket", 0.0), ("ignition", 60.0))]
    assert stage_module._transcript_excerpt(words, 60.0) == "ignition"
    assert stage_module._transcript_excerpt(words, 60.0, whole=True) == "rocket ignition"


@ffmpeg_only
def test_a_picture_the_person_chose_stays_first(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [draw() for draw in SCENES])
    monkeypatch.setattr(type(ctx), "edits", lambda self: {"thumbnail": {"frame": 6.0}})
    cards = _cards(ctx, monkeypatch)
    assert cards[0]["source_t"] == 6.0 and len({Path(card["file"]).read_bytes() for card in cards}) == len(cards)


def test_a_small_subject_is_shown_closer_and_a_large_one_is_not():
    small, large = np.zeros((90, 160)), np.zeros((90, 160))
    small[40:46, 118:126] = 1 / 48
    large[10:80, 20:140] = 1 / 8400
    x, y, w, h = pictures.closer_view((0, 0, 1600, 900), small)
    assert (w, h) == (1040, 585) and x <= 1180 and x + w >= 1260 and y <= 400 and y + h >= 460, "all of it is in view"
    assert x + w <= 1600 and y + h <= 900
    assert pictures.closer_view((0, 0, 1600, 900), large) is None


def test_a_second_picture_of_one_shot_has_another_framing():
    rng = np.random.default_rng(3)
    looks = rng.uniform(0, 255, (4, 14, 24, 3))

    def rows(wide: float) -> list[dict]:
        return [
            {"shot": 0, "t": 1.0, "total": 0.9, "close": True, "instead": ({"total": 0.8, "close": False}, looks[2])},
            {"shot": 0, "t": 4.0, "total": 0.8, "close": True, "instead": ({"total": wide, "close": False}, looks[3])},
        ]

    def framings(wide: float) -> list[bool]:
        return [row["close"] for row in pictures.distinct(rows(wide), {1.0: looks[0], 4.0: looks[1]}, 2, 1)]

    assert framings(0.7) == [True, False]
    assert framings(0.2) == [True, True], "a much weaker framing is no gain"


def test_a_dull_shot_does_not_go_before_another_view_of_a_striking_one():
    looks = np.random.default_rng(4).uniform(0, 255, (4, 14, 24, 3))
    looks[2] = 0.8 * looks[1] + 0.2 * looks[2]
    rows = [
        {"shot": 0, "camera": 0, "t": 1.0, "total": 0.4},
        {"shot": 0, "camera": 1, "t": 3.0, "total": 0.7},
        {"shot": 0, "camera": 1, "t": 3.4, "total": 0.69},
        {"shot": 0, "camera": 1, "t": 9.0, "total": 0.6},
    ]
    got = pictures.distinct(rows, {row["t"]: look for row, look in zip(rows, looks, strict=True)}, 3, 1)
    assert [row["t"] for row in got] == [3.0, 9.0, 1.0], "the dull shot last, but before a near copy of a chosen one"
