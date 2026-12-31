"""The stage offers fewer thumbnails rather than a weak one (#922). Drawn scenes only."""

import json
import random
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import thumbnails as stage_module
from rushes.stages.thumbnails import thumbnails
from rushes.storyboard import check, follow, pins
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
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, runtime=4.0 * len(pictures), size=pictures[0].size, **given)
    scenes.film(ctx.take / "take.mp4", pictures)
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
    assert ctx.state["stages"]["thumbnails"]["made"] == ["out/" + name for name in _files(ctx)]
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
@pytest.mark.parametrize(("style", "choice"), [("band", "screen"), ("poster", "approved"), ("poster", "portrait")])
def test_no_thumbnail_when_every_crop_shows_private_text(ctx_factory, tmp_path, monkeypatch, style, choice):
    image, _ = scenes.desktop()
    ctx = _take(ctx_factory, tmp_path, [image], style, **{"thumbnails.count": 1})
    image.save(ctx.o("thumbnail_1.jpg"))  # an earlier run must not leave a thumbnail behind
    if choice == "approved":
        pins.write(ctx.work, {"thumbnails": [{"key": "thumbnail", "id": "", "file": "take.mp4", "at": 2.0}]})
    if choice == "portrait":
        monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", lambda _image: [[0.6, 0.1, 0.3, 0.6, 0.95]])
    monkeypatch.setattr(stage_module, "ocr_lines", lambda im: [("password", 0.98, (0, 0, *im.size))])
    doc = _run(ctx, monkeypatch, screens=(0,))
    assert doc["items"] == [] and _files(ctx) == []
    assert "private" in doc["summary"] and "private" in doc["missing"][0]["reason"]
    assert any(level == "warning" and "private" in text for level, text in ctx.said)
    if choice == "approved":
        rows = read_artifact(ctx.w("followed/thumbnails.json"), "followed")["rows"]
        look = check._Look(
            follow.Clock([], [], 1), {"thumbnails": doc["items"], "run": ctx.outdir}, None, {}, {"parts": []}, {"cut": []}, ""
        )
        state, why = check._compare(look, "thumbnails", pins.asks(ctx, "thumbnails")[0], rows, False)
        assert state == "fault" and "private" in why


@ffmpeg_only
@pytest.mark.parametrize("screen", [True, False])
def test_private_text_seen_by_the_picker_is_not_forgotten(ctx_factory, tmp_path, monkeypatch, screen):
    ctx = _take(ctx_factory, tmp_path, [scenes.boat()], **{"thumbnails.count": 1})
    monkeypatch.setattr("rushes.thumbs.assemble._ocr_rows", lambda im: [("password", 0.98, 1.0)])
    # Even the same number of private lines can refer to different words.
    later = [("passwd", 0.98, (0, 0, 30, 30))] if screen else []
    monkeypatch.setattr(stage_module, "ocr_lines", lambda im: later)
    doc = _run(ctx, monkeypatch, screens=(0,) if screen else ())
    assert not doc["items"] and "private" in doc["summary"] and not _files(ctx)


@ffmpeg_only
@pytest.mark.parametrize("seed", [4, 8])  # some pictures are missing; one the step cannot do without
def test_private_text_stays_out_when_the_computer_drops_decoders(ctx_factory, tmp_path, monkeypatch, seed):
    """On a computer short of memory any ffmpeg can die: the step may fail or say less, but shows nothing private."""
    ctx = _take(ctx_factory, tmp_path, [scenes.boat()], **{"thumbnails.count": 1})
    monkeypatch.setattr("rushes.thumbs.assemble._ocr_rows", lambda im: [("password", 0.98, 1.0)])
    monkeypatch.setattr(stage_module, "ocr_lines", lambda im: [("passwd", 0.98, (0, 0, 30, 30))])
    rnd, start, dead = random.Random(seed), subprocess.Popen.__init__, []

    def dies(self, cmd, *args, **kwargs):  # noqa: ANN001, ANN202
        if str(cmd[0]).endswith("ffmpeg") and rnd.random() < 0.3:
            dead.append(cmd)
            cmd = ["false"]
        return start(self, cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", dies)
    try:
        assert not _run(ctx, monkeypatch, screens=(0,))["items"]
    except subprocess.CalledProcessError:
        pass  # the step fails and is made again
    assert dead and not _files(ctx)


@ffmpeg_only
def test_a_private_screen_cannot_be_the_presenter_picture(ctx_factory, tmp_path, monkeypatch):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, runtime=4, **{"thumbnails.style": "face", "thumbnails.count": 1})
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "thumbnail": {"frame": 2.0}}))
    monkeypatch.setattr(stage_module, "pick_frame_scores", lambda *a, **k: [])
    monkeypatch.setattr(stage_module, "_cutout_engine", lambda ctx: (None, "No cutout available."))
    monkeypatch.setattr(stage_module, "ocr_lines", lambda im: [("password", 0.98, (0, 0, *im.size))])
    doc = _run(ctx, monkeypatch, screens=(0,))
    assert not doc["items"] and "private" in doc["summary"] and not _files(ctx)


@ffmpeg_only
def test_missing_thumbnail_explains_why_a_frame_was_skipped(ctx_factory, tmp_path, monkeypatch):
    ctx = _take(ctx_factory, tmp_path, [scenes.boat(), scenes.machine()], **{"thumbnails.count": 2})
    monkeypatch.setattr(stage_module, "ocr_lines", lambda im: [("password", 0.98, None)])
    doc = _run(ctx, monkeypatch, screens=(1,))
    assert _shots(doc) == [0]
    assert "private" in doc["summary"] and "private" in doc["missing"][0]["reason"]


@ffmpeg_only
@pytest.mark.parametrize("private_first", [True, False])
def test_a_private_screen_is_neither_a_first_choice_nor_a_spare(ctx_factory, tmp_path, monkeypatch, private_first):
    from dataclasses import replace

    from rushes.thumbs import poster

    ctx = _take(ctx_factory, tmp_path, [scenes.boat(), scenes.machine()], **{"thumbnails.count": 1})
    # A strong but private picture must not disqualify the only safe one as too weak.
    # A discarded frame cannot rule out a nearby one for being too close in time either.
    safe, private = (3.5, 4.5) if private_first else (2.0, 6.0)
    rows = [{"t": safe, "strength": 0.1}, {"t": private, "strength": 0.9, "screen": True}]
    monkeypatch.setattr(stage_module, "pick_frame_scores", lambda *a, **k: rows[::-1] if private_first else rows)
    monkeypatch.setattr(stage_module, "ocr_lines", lambda im: [("password", 0.98, (0, 0, *im.size))])
    render = poster.render_poster
    first = True

    def hard_to_read_once(*args, **kwargs):
        nonlocal first
        result = render(*args, **kwargs)
        if not first:
            return result
        first = False
        return replace(result, gates={**result.gates, "legible_at_168": False})

    if not private_first:  # make the stage look for a better frame
        monkeypatch.setattr(poster, "render_poster", hard_to_read_once)
    assert _shots(_run(ctx, monkeypatch, screens=(1,))) == [0]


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
@pytest.mark.parametrize("manual", [False, True])
def test_a_screen_stays_whole_without_a_text_reader(ctx_factory, tmp_path, monkeypatch, manual):
    image, _lines = scenes.desktop()
    monkeypatch.setattr(stage_module, "ocr_lines", lambda _image: None)
    ctx = _take(ctx_factory, tmp_path, [image], **{"thumbnails.count": 1, "thumbnails.poster.crop": "detail"})
    if manual:
        monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", lambda _image: [[0.1, 0.1, 0.05, 0.1, 0.95]])
        (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "thumbnail": {"frame": 2.0}}))
    card = _run(ctx, monkeypatch, screens=(0,))["items"][0]
    if manual:
        assert card["source_t"] == pytest.approx(2.0)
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


@ffmpeg_only
@pytest.mark.parametrize("approved", [False, True])
def test_a_taste_without_thumbnails(ctx_factory, tmp_path, monkeypatch, approved):
    ctx = _take(ctx_factory, tmp_path, [scenes.desktop()[0]], **{"thumbnails.count": 0})
    if approved:
        pins.write(ctx.work, {"thumbnails": [{"key": "thumbnail", "id": "", "file": "take.mp4", "at": 2.0}]})
    assert _run(ctx, monkeypatch)["items"] == []
    said = ctx.w("followed/thumbnails.json")
    assert said.is_file() == approved
    assert not approved or "turned off" in read_artifact(said, "followed")["rows"][0]["why"]
