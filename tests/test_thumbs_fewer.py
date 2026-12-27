"""The stage offers fewer thumbnails rather than a weak one (#922). Drawn scenes only."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import thumbnails as stage_module
from rushes.stages.thumbnails import thumbnails
from rushes.thumbs import offer

from . import thumb_scenes as scenes
from .test_thumbs import _stage_ctx, ffmpeg_only


@pytest.fixture(autouse=True)
def _no_reader(monkeypatch):  # noqa: ANN001
    """The headline's own read-back is tested elsewhere, and reading takes seconds."""
    monkeypatch.setattr("rushes.thumbs.assemble._ocr_rows", lambda _image: None)


SIZES = {"wide": (640, 360), "tall": (360, 640)}


def _take(ctx_factory, tmp_path, pictures, style="poster", shape="wide", screens=(), **values):  # noqa: ANN001, ANN003, ANN202
    """A take of one 4 second shot per picture, all of it in the edit."""
    width, height = SIZES[shape]
    text = {"band": "thumbnails.band.series_text", "poster": "thumbnails.poster.text"}[style]
    given = {"thumbnails.style": style, text: "HOW IT WORKS", "thumbnails.width": width, "thumbnails.height": height, **values}
    ctx = _stage_ctx(
        ctx_factory,
        tmp_path,
        face=False,
        runtime=4.0 * len(pictures),
        size=pictures[0].size,
        make_video=lambda path: scenes.film(path, pictures),
        **given,
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=4.0 * i + 0.3, src1=4.0 * i + 3.7) for i in range(len(pictures))]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    ctx.said = []
    ctx.events.notice = lambda level, text, **_k: ctx.said.append((level, text))
    return ctx


def _run(ctx, monkeypatch, screens=()) -> dict:  # noqa: ANN001
    monkeypatch.setattr(stage_module, "_screen_pieces", lambda _ctx, edl, _ingest: [edl["pieces"][i] for i in screens])
    thumbnails(ctx)
    return json.loads(ctx.o("thumbnails.json").read_text(encoding="utf-8"))


def _shots(doc: dict) -> list[int]:
    return [int(card["source_t"] // 4) for card in doc["items"]]


def _files(ctx) -> list[str]:  # noqa: ANN001
    return sorted(path.name for path in ctx.o("thumbnails.json").parent.glob("thumbnail_*.jpg"))


@ffmpeg_only
@pytest.mark.parametrize("shape", SIZES)
@pytest.mark.parametrize("style", ["band", "poster"])
@pytest.mark.parametrize("how", ["dark", "blurred"])
def test_a_weak_picture_is_left_out_and_the_result_says_so(ctx_factory, tmp_path, monkeypatch, style, shape, how):
    monkeypatch.setattr(offer, "MOSTLY", 1.0)  # no other view of the best picture
    pictures = [scenes.boat(), scenes.faint(scenes.mountains(), how), scenes.machine()]
    ctx = _take(ctx_factory, tmp_path, pictures, style, shape)
    doc = _run(ctx, monkeypatch)
    assert sorted(_shots(doc)) == [0, 2]
    assert doc["summary"] == "2 thumbnails: the other picture was too weak"
    assert [row["candidate"] for row in doc["missing"]] == [3] and "too weak" in doc["missing"][0]["reason"]
    assert _files(ctx) == ["thumbnail_1.jpg", "thumbnail_2.jpg"]
    assert any("2 of 3 made: the other picture was too weak" in text for _level, text in ctx.said)


@ffmpeg_only
@pytest.mark.parametrize("shape", SIZES)
def test_strong_pictures_are_all_offered(ctx_factory, tmp_path, monkeypatch, shape):
    ctx = _take(ctx_factory, tmp_path, [scenes.boat(), scenes.mountains(), scenes.machine()], shape=shape)
    doc = _run(ctx, monkeypatch)
    assert sorted(_shots(doc)) == [0, 1, 2]
    assert doc["summary"] == "" and doc["missing"] == []


@ffmpeg_only
@pytest.mark.parametrize("how", ["dim", "blurred"])
def test_weak_pictures_alone_still_give_thumbnails(ctx_factory, tmp_path, monkeypatch, how):
    pictures = [scenes.faint(draw(), how) for draw in (scenes.boat, scenes.mountains, scenes.machine)]
    doc = _run(_take(ctx_factory, tmp_path, pictures), monkeypatch)
    real = [card for card in doc["items"] if card["source_t"] is not None]
    assert len(real) == 3 if how == "dim" else len(doc["items"]) == 1, "weak alike: all stay; nothing usable: one, drawn"


@ffmpeg_only
def test_one_picture_only_gives_one_thumbnail(ctx_factory, tmp_path, monkeypatch):
    doc = _run(_take(ctx_factory, tmp_path, [scenes.boat()]), monkeypatch)
    assert len(doc["items"]) == 1 and len(doc["missing"]) == 2
    assert doc["summary"].startswith("1 thumbnail: ") and "too weak" not in doc["summary"]


@ffmpeg_only
def test_a_profile_that_asks_for_one_gets_the_best_and_no_remark(ctx_factory, tmp_path, monkeypatch):
    pictures = [scenes.faint(scenes.mountains(), "dark"), scenes.boat()]
    ctx = _take(ctx_factory, tmp_path, pictures, **{"thumbnails.count": 1})
    doc = _run(ctx, monkeypatch)
    assert _shots(doc) == [1] and doc["summary"] == "" and doc["missing"] == [] and ctx.said == []


@ffmpeg_only
@pytest.mark.parametrize("shape", SIZES)
@pytest.mark.parametrize("style", ["band", "poster"])
def test_the_persons_own_frame_comes_first_however_weak(ctx_factory, tmp_path, monkeypatch, style, shape):
    pictures = [scenes.boat(), scenes.faint(scenes.mountains(), "dark"), scenes.machine()]
    ctx = _take(ctx_factory, tmp_path, pictures, style, shape)
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "thumbnail": {"frame": 6.0}}), encoding="utf-8")
    doc = _run(ctx, monkeypatch)
    assert doc["items"][0]["source_t"] == pytest.approx(6.0)
    assert sorted(_shots(doc)) == [0, 1, 2], "the other pictures stay beside it"


@ffmpeg_only
def test_the_persons_own_frame_is_not_exchanged_when_its_words_are_hard_to_read(ctx_factory, tmp_path, monkeypatch):
    from dataclasses import replace

    from rushes.thumbs import poster

    ctx = _take(ctx_factory, tmp_path, [scenes.boat(), scenes.machine()], **{"thumbnails.count": 1})
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "thumbnail": {"frame": 6.0}}), encoding="utf-8")
    render = poster.render_poster
    monkeypatch.setattr(
        poster,
        "render_poster",
        lambda *a, **k: (lambda made: replace(made, gates={**made.gates, "legible_at_168": False}))(render(*a, **k)),
    )
    assert _shots(_run(ctx, monkeypatch)) == [1]


@ffmpeg_only
@pytest.mark.parametrize("shape", SIZES)
@pytest.mark.parametrize("draw", [scenes.boat, scenes.machine])
def test_another_view_of_the_best_picture_takes_a_weak_ones_place(ctx_factory, tmp_path, monkeypatch, draw, shape):
    pictures = [draw(), scenes.faint(scenes.mountains(), "dark"), scenes.faint(scenes.mountains(), "fog")]
    ctx = _take(ctx_factory, tmp_path, pictures, shape=shape)
    doc = _run(ctx, monkeypatch)
    assert set(_shots(doc)) == {0} and len(doc["items"]) == 2, "one more view at most"
    one, two = (Image.open(Path(card["file"])) for card in doc["items"])
    assert offer.difference(one, two) > offer.MOSTLY
    assert doc["items"][1]["pass"] and any("another view" in text for text in doc["items"][1]["notices"])
    assert doc["summary"] == "2 thumbnails: the other picture was too weak"


@ffmpeg_only
def test_a_fixed_place_for_the_words_holds_for_another_view(ctx_factory, tmp_path, monkeypatch):
    pictures = [scenes.boat(), scenes.faint(scenes.mountains(), "dark")]
    ctx = _take(ctx_factory, tmp_path, pictures, **{"thumbnails.poster.position": "top"})
    assert {card["compositor"]["position"] for card in _run(ctx, monkeypatch)["items"]} == {"top"}


@ffmpeg_only
@pytest.mark.parametrize("shape", SIZES)
def test_a_screen_shows_one_readable_part(ctx_factory, tmp_path, monkeypatch, shape):
    image, lines = scenes.desktop()
    monkeypatch.setattr(stage_module, "ocr_lines", lambda _image: lines)
    ctx = _take(ctx_factory, tmp_path, [image], shape=shape, **{"thumbnails.count": 1})
    card = _run(ctx, monkeypatch, screens=(0,))["items"][0]
    x, y, w, h = card["compositor"]["crop"]
    heading = next(box for text, _sure, box in lines if text == "3 tests failed")
    assert w <= 0.5 * 1920
    assert x <= heading[0] and y <= heading[1] and x + w >= heading[2] and y + h >= heading[3]


@ffmpeg_only
@pytest.mark.parametrize("height", [0.15, 0.25, 0.6])
def test_a_person_who_fills_a_recorded_screen_is_a_picture_of_them(ctx_factory, tmp_path, monkeypatch, height):
    image, _lines = scenes.desktop()
    face = [0.6, 0.1, height * 0.45, height, 0.95]
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", lambda _image: [face])
    ctx = _take(ctx_factory, tmp_path, [image], **{"thumbnails.count": 1})
    card = _run(ctx, monkeypatch, screens=(0,))["items"][0]
    assert bool(card["frame_scores"].get("screen")) == (height < 0.19), "a small face leaves it a screen"


@ffmpeg_only
def test_a_screen_stays_whole_without_a_text_reader(ctx_factory, tmp_path, monkeypatch):
    image, _lines = scenes.desktop()
    monkeypatch.setattr(stage_module, "ocr_lines", lambda _image: None)
    ctx = _take(ctx_factory, tmp_path, [image], **{"thumbnails.count": 1})
    card = _run(ctx, monkeypatch, screens=(0,))["items"][0]
    assert card["compositor"]["crop"] == [0, 0, 1920, 1080]
    assert any("text reader" in text for text in card["notices"])


def _design(tmp_path: Path, totals: list[float]) -> list[dict]:
    cards = []
    for i, total in enumerate(totals, 1):
        path = tmp_path / f"thumbnail_{i}.jpg"
        path.write_bytes(bytes([i]))
        score = {"total": total, "gates": {"subject_contrast": total > 0.6}}
        cards.append({"file": str(path), "source_t": float(i), "score": score})
    return cards


def test_a_composed_design_far_behind_is_left_out_and_the_names_close_up(tmp_path):
    cards = _design(tmp_path, [0.97, 0.5, 0.9])
    said = stage_module._leave_out_weak(cards, lambda _card: False)
    assert said == ["it misses subject contrast"]
    assert [Path(card["file"]).name for card in cards] == ["thumbnail_1.jpg", "thumbnail_2.jpg"]
    assert [Path(card["file"]).read_bytes()[0] for card in cards] == [1, 3]
    assert sorted(path.name for path in tmp_path.glob("*.jpg")) == ["thumbnail_1.jpg", "thumbnail_2.jpg"]


def test_the_persons_own_composed_design_and_even_ones_stay(tmp_path):
    assert stage_module._leave_out_weak(_design(tmp_path, [0.97, 0.5]), lambda card: card["source_t"] == 2) == []
    assert stage_module._leave_out_weak(_design(tmp_path, [0.5, 0.45, 0.4]), lambda _card: False) == []
    assert stage_module._leave_out_weak(_design(tmp_path, [0.3]), lambda _card: False) == []


def test_previews_find_the_persons_own_picture_again(tmp_path):
    from rushes.thumbs.pictures import alike

    paths = [tmp_path / f"{i}.png" for i in range(2)]
    scenes.boat().save(paths[0])
    scenes.machine().save(paths[1])
    boat, machine = (stage_module._preview(path) for path in paths)
    assert alike(boat, boat + 1, 10) and not alike(boat, machine, 10)
    assert np.asarray(boat).shape == (14, 24, 3)


def test_another_view_never_leads(tmp_path):
    cards = _design(tmp_path, [0.9, 0.9, 0.9])
    for card, readable in zip(cards, (False, True, True), strict=True):
        card["gates"] = {"legible_at_168": readable}
    cards[1]["frame_scores"] = {"other_view": True}
    stage_module._readable_first(cards)
    assert [card["source_t"] for card in cards] == [3.0, 2.0, 1.0]
