"""The headline-band thumbnail style: headline words, accent colour, band placement, fitting and its gates."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact
from rushes.thumbs import band
from rushes.thumbs.band import (
    BAND_HEIGHT,
    MIN_CONTRAST,
    TEXT_WIDTH,
    choose_position,
    contrast_ratio,
    cover_crop,
    dominant_accent,
    fallback_headlines,
    headline_words,
    lift_for_contrast,
    render_band,
)

from .test_thumbs import _stage_ctx, ffmpeg_only


def _frame(colour=(40, 90, 200), size=(1920, 1080)) -> np.ndarray:  # noqa: ANN001
    rng = np.random.default_rng(1)
    base = np.zeros((size[1], size[0], 3), np.uint8) + np.asarray(colour, np.uint8)
    return np.clip(base + rng.integers(-12, 12, base.shape), 0, 255).astype(np.uint8)


def test_headline_words_join_lines_and_accent_the_emphasized_one():
    words, accent = headline_words([{"text": "Planet warmed"}, {"text": "2 degrees", "emphasis": True}])
    assert words == ["PLANET", "WARMED", "2", "DEGREES"]
    assert accent == {2, 3}


def test_headline_words_keep_at_most_six_words_and_two_accents():
    words, accent = headline_words(
        [{"text": "why the whole planet is", "emphasis": False}, {"text": "warming up 2 degrees now", "emphasis": True}]
    )
    assert words == ["WARMING", "UP", "2", "DEGREES", "NOW"]
    assert accent == {2, 3}  # a number is preferred as the accent of a long emphasized line
    assert len(accent) <= band.MAX_ACCENT


def test_headline_words_never_accent_every_word():
    words, accent = headline_words([{"text": "Climate review", "emphasis": True}])
    assert words == ["CLIMATE", "REVIEW"]
    assert accent == {0}


def test_series_text_wins_and_marks_accent_words_with_asterisks():
    words, accent = headline_words([{"text": "ignored", "emphasis": True}], "this week in *code*")
    assert words == ["THIS", "WEEK", "IN", "CODE"]
    assert accent == {3}


def test_dominant_accent_follows_the_frame_hue_and_skips_grey_frames():
    orange = dominant_accent(_frame((230, 120, 20)))
    assert orange is not None and orange[0] > 200 and orange[2] < 80
    assert dominant_accent(_frame((120, 120, 120))) is None


def test_accent_is_lifted_to_seven_to_one_on_the_band():
    background = (30, 30, 30)
    lifted = lift_for_contrast((40, 40, 220), background)
    assert contrast_ratio(lifted, background) >= MIN_CONTRAST
    assert lifted[2] >= lifted[0]  # still blue, not just white


def test_auto_position_keeps_faces_clear_and_prefers_calm_detail():
    image = _frame((80, 80, 80), (1280, 720))
    face_low = [[560.0, 480.0, 160.0, 200.0]]  # a face in the lower third
    side, costs = choose_position(image, face_low)
    assert side == "top" and costs["bottom"] > costs["top"]
    busy = image.copy()
    busy[:360] = np.random.default_rng(2).integers(0, 255, busy[:360].shape)  # detail in the upper half
    assert choose_position(busy, [])[0] == "bottom"
    assert choose_position(busy, [], "top")[0] == "top"


def test_cover_crop_keeps_canvas_aspect_and_frames_the_face():
    x0, y0, w, h = cover_crop(3840, 2160, (1280, 720), [[2600.0, 300.0, 400.0, 500.0]])
    assert abs(w / h - 16 / 9) < 0.01 and w <= 3840 and h <= 2160
    assert x0 <= 2600 and x0 + w >= 3000 and y0 <= 300 and y0 + h >= 800
    assert h < 2160  # a presenter frame is cropped closer than the whole frame
    assert cover_crop(1080, 1920, (1280, 720), []) == (0, 656, 1080, 608)


@pytest.mark.parametrize("canvas", [(1280, 720), (3840, 2160)])
def test_render_band_fills_the_width_in_one_line_and_passes_its_gates(canvas):
    words, accent = headline_words([{"text": "The year of"}, {"text": "finding out", "emphasis": True}])
    result = render_band(_frame((200, 60, 30)), canvas, words, accent, ocr=False)
    metrics = result.metrics
    assert result.image.size == canvas
    assert metrics["lines"] == 1 and metrics["accent_words"] == 2
    assert TEXT_WIDTH - 0.08 <= metrics["text_width_fraction"] <= TEXT_WIDTH + 0.005
    assert abs(metrics["band_height_fraction"] - BAND_HEIGHT) < 0.01
    assert metrics["text_contrast"] >= MIN_CONTRAST
    assert all(result.gates.values()), result.gates
    x0, y0, x1, y1 = metrics["band_rect"]
    pixels = np.asarray(result.image, np.float32)
    # the band darkens what is under it to about 15 %; outside it the frame keeps its colour
    outside = pixels[y1 + 5 :] if metrics["band_position"] == "top" else pixels[: y0 - 5]
    assert outside[..., 0].mean() > 150
    accent_rgb = tuple(int(metrics["accent"][i : i + 2], 16) for i in (1, 3, 5))
    band_pixels = pixels[y0:y1].reshape(-1, 3)
    near = np.abs(band_pixels - np.asarray(accent_rgb, np.float32)).sum(1) < 30
    assert near.mean() > 0.01  # the accent words are drawn in the accent colour


def test_band_over_a_face_fails_its_gate():
    frame = _frame((60, 60, 60), (1280, 720))
    words, accent = headline_words([{"text": "Big news", "emphasis": True}])
    faces = [[500.0, 40.0, 200.0, 640.0]]  # a face filling the height: no band can avoid it
    result = render_band(frame, (1280, 720), words, accent, faces=faces, ocr=False)
    assert not result.gates["band_clear_of_faces"]


def test_profile_accent_is_used_and_still_lifted():
    words, accent = headline_words([{"text": "Big", "emphasis": True}, {"text": "news"}])
    result = render_band(_frame(), (1280, 720), words, accent, accent="#102040", ocr=False)
    assert result.metrics["accent_source"] == "profile"
    assert result.metrics["text_contrast"] >= MIN_CONTRAST


def test_style_auto_takes_band_without_a_flattering_presenter_frame():
    from rushes.stages.thumbnails import thumbnail_style

    good = {
        "t": 1.0,
        "eye_open": 1.0,
        "expression": {"mouth_open": False, "mar": 0.02},
        "pucker": 0.0,
        "face_sharpness_rel": 1.0,
    }
    assert thumbnail_style("auto", [good], True) == "face"
    assert thumbnail_style("auto", [{**good, "eye_open": 0.5}], True) == "band"
    assert thumbnail_style("auto", [good], False) == "band"
    assert thumbnail_style("band", [good], True) == "band"
    assert thumbnail_style("face", [], False) == "face"


@ffmpeg_only
def test_band_stage_writes_band_cards_with_gates(ctx_factory, tmp_path):
    from rushes.pipeline import load_stages, run_stage

    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "band"})
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert len(cards) == 2  # the test take has two distinct pictures: none is repeated for the third
    assert all(any("only 2 distinct usable frames for 3" in n for n in card["notices"]) for card in cards)
    for card in cards:
        assert card["layout"] == "band" and card["cutout"] is None
        assert {"one_line", "band_clear_of_faces", "text_contrast_7", "legible_at_168"} <= card["gates"].keys()
        assert Image.open(card["file"]).size == (1280, 720)
        assert json.loads(Path(card["brief"]).read_text())["schema"] == "rushes.thumb-band/1"
    assert json.loads(Path(cards[0]["brief"]).read_text())["band"]["opacity"] == band.BAND_OPACITY
    assert cards[0]["text"] and cards[1]["text"] == "", "the title is the only line: one thumbnail carries it"


def test_fallback_headlines_keep_inner_punctuation():
    heads = fallback_headlines([{"kind": "stat-card", "params": {"title": "~10°F", "subtitle": "colder: the last ice age."}}], "")
    assert heads[0] == (["10°F", "COLDER:", "THE", "LAST", "ICE", "AGE"], {0, 1})


def test_fallback_headlines_use_stat_cards_then_title_card_then_title():
    cues = [
        {"kind": "title-card", "params": {"title": "The year of finding out", "subtitle": "How far it warmed"}},
        {"kind": "lower-third", "params": {"title": "Climate scientist"}},
        {"kind": "stat-card", "params": {"title": "+2°F", "subtitle": "since the 1800s"}},
        {"kind": "end-card", "params": {"title": "Thanks", "subtitle": "Footage: public domain"}},
    ]
    heads = fallback_headlines(cues, "Why 2 degrees of warming matters")
    assert [" ".join(words) for words, _ in heads] == [
        "+2°F SINCE THE 1800S",
        "THE YEAR OF FINDING OUT",
        "WHY 2 DEGREES OF WARMING MATTERS",
    ]
    assert heads[0][1] == {0}  # "+2°F", not "+2°F SINCE"
    assert heads[1][1] == {3, 4}
    assert heads[2][1] == {1, 2}
    assert fallback_headlines([], "") == [([], set())]  # nothing to say: the picture stands alone


def test_band_and_score_tables_are_read_as_a_profile_file_loads_them():
    """A profile file's [thumbnails.band] loads flattened (band.series_text); a dict set as a whole still works."""
    from rushes.profiles import load
    from rushes.stages.thumbnails import table

    flat = {"style": "band", "band.series_text": "THIS WEEK IN *CODE*", "band.position": "top", "score.max_words": 4}
    assert table(flat, "band") == {"series_text": "THIS WEEK IN *CODE*", "position": "top"}
    assert table(flat, "score") == {"max_words": 4}
    mixed = {"band": {"position": "bottom"}, "band.accent": "#FF0000"}
    assert table(mixed, "band") == {"position": "bottom", "accent": "#FF0000"}
    assert table({}, "band") == {}
    assert table(load("talking-head").section("thumbnails"), "band")["position"] == "auto"  # base.toml, as loaded


@ffmpeg_only
def test_a_series_text_from_a_profile_file_reaches_the_band(ctx_factory, tmp_path):
    from rushes.pipeline import load_stages, run_stage

    flat = {"thumbnails.style": "band", "thumbnails.band.series_text": "THIS WEEK IN *CODE*"}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **flat)
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert {card["text"] for card in cards} == {"THIS WEEK IN CODE"}


def test_a_long_title_gives_a_whole_phrase_or_no_words():
    title = "Used to have the oldest bridge in the valley, now it is gone"
    assert fallback_headlines([], title)[0][0] == ["THE", "OLDEST", "BRIDGE", "IN", "THE", "VALLEY"]
    assert fallback_headlines([], title, 3)[0][0] == ["THE", "OLDEST", "BRIDGE"]
    assert fallback_headlines([], "At the south pole", 3)[0][0] == ["THE", "SOUTH", "POLE"]
    assert headline_words([], fallback="Pumps leak quickly nearly everywhere", max_words=3) == ([], set())
    # the user's own series text is kept whole when no part of it stands alone
    assert headline_words([], "PUMPS LEAK *QUICKLY* NEARLY EVERYWHERE", max_words=3)[0][-1] == "EVERYWHERE"
    r = render_band(_frame(), (1280, 720), [], set(), ocr=False)
    assert r.brief["text"]["words"] == [] and all(r.gates.values())


@pytest.mark.parametrize(
    "title",
    [
        "Other direction and the future",
        "Higher baseline and global warming",
        "Natural variability and climate change",
        "Warmed a fifth of a degree",
    ],
)
def test_shortening_a_title_or_card_never_leaves_a_scrap(title):
    assert fallback_headlines([], title, 3) == [([], set())]
    cue = {"kind": "title-card", "params": {"title": title}}
    assert fallback_headlines([cue], "Only 10 degrees", 3)[0][0] == ["ONLY", "10", "DEGREES"]


def test_fallback_headlines_skip_filler_repeats_and_split_contractions():
    cues = [
        {"kind": "stat-card", "params": {"title": "that", "subtitle": "there"}},
        {"kind": "stat-card", "params": {"title": "there", "subtitle": "there"}},
        {"kind": "stat-card", "params": {"title": "we re", "subtitle": "we right"}},
        {"kind": "stat-card", "params": {"title": "ice ice", "subtitle": "age"}},
        {"kind": "title-card", "params": {"title": "Ice ages return"}},
    ]
    heads = fallback_headlines(cues, "Interview with a glaciologist")
    assert [" ".join(words) for words, _ in heads] == ["ICE AGES RETURN", "INTERVIEW WITH A GLACIOLOGIST"]


def test_fallback_headlines_use_title_when_nothing_qualifies():
    cues = [{"kind": "stat-card", "params": {"title": "there", "subtitle": "there"}}]
    assert [" ".join(w) for w, _ in fallback_headlines(cues, "The Big Thaw")] == ["THE BIG THAW"]


def test_fallback_headline_ending_on_a_function_word_is_skipped():
    from rushes.thumbs.band import _usable_headline

    assert not _usable_headline(["ARE", "TIED", "THAT"])
    assert not _usable_headline(["THERE", "THERE"])
    assert not _usable_headline(["WE", "RE", "WE", "RIGHT"])
    assert _usable_headline(["TREE", "RINGS"])
    assert _usable_headline(["EARLY", "CLIMATE", "MEASUREMENTS"])


@ffmpeg_only
def test_band_settings_from_a_profile_file_reach_the_render(ctx_factory, tmp_path):
    """#472: colour and position set under [thumbnails.band] in a profile file are used, not the defaults."""
    from rushes.pipeline import load_stages, run_stage
    from rushes.profiles import load

    profile = tmp_path / "channel.toml"
    profile.write_text(
        'extends = "talking-head"\n\n[thumbnails]\nstyle = "band"\n\n[thumbnails.band]\naccent = "#00ff00"\nposition = "top"\n'
    )
    values = {key: value for key, value in load(str(profile)).values.items() if key.startswith("thumbnails.band.")}
    assert values == {"thumbnails.band.accent": "#00ff00", "thumbnails.band.position": "top", "thumbnails.band.series_text": ""}
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "band", **values})
    assert run_stage(ctx, load_stages()["thumbnails"])
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    briefs = [json.loads(Path(card["brief"]).read_text()) for card in cards if card["text"]]
    assert briefs
    for brief in briefs:
        assert brief["band"]["position"] == "top"
        rgb = tuple(int(brief["text"]["accent"][i : i + 2], 16) for i in (1, 3, 5))
        assert rgb[1] >= 0xF0 and rgb[1] > rgb[0] and rgb[1] > rgb[2], brief["text"]["accent"]  # green, lifted to 7:1
