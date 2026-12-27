"""Words and frame of each thumbnail, changed on its own (#1075)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.stages import thumbnails as stage
from rushes.thumbs import context, offer, pick, screen_part

from .test_thumbs import _stage_ctx, _three_scenes, ffmpeg_only


def _edit(ctx, thumbnail: dict | None) -> None:  # noqa: ANN001
    write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": thumbnail} if thumbnail else {})


def _doc(ctx) -> dict:  # noqa: ANN001
    return json.loads(ctx.o("thumbnails.json").read_text())


def _pictures(ctx) -> list[bytes]:  # noqa: ANN001
    return [Path(card["file"]).read_bytes() for card in _doc(ctx)["items"]]


def _no_reading(monkeypatch) -> None:  # noqa: ANN001
    """From here on no frame of the recording is read to measure it, and no model is asked."""

    def fail(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        pytest.fail("a frame was measured again")

    for name in ("grab_many", "grab_rgb"):
        monkeypatch.setattr(pick, name, fail)
    monkeypatch.setattr(stage, "frame_fault", fail)
    monkeypatch.setattr(stage, "write_creative", fail)
    monkeypatch.setattr(stage, "judge_promises", fail)
    monkeypatch.setattr(context, "frame_stats", fail)
    monkeypatch.setattr(offer, "measure", fail)
    monkeypatch.setattr(screen_part, "measure", fail)
    monkeypatch.setattr(stage, "ocr_lines", fail)


def _made(ctx_factory, tmp_path, style: str, face: bool, **more):  # noqa: ANN001, ANN003, ANN202
    ctx = _stage_ctx(ctx_factory, tmp_path, face=face, **{"thumbnails.style": style, **more})
    _three_scenes(ctx.take / "take.mp4")
    stage.thumbnails(ctx)
    assert len(_doc(ctx)["items"]) == 3
    return ctx


STYLES = [("band", False), ("poster", False), ("face", True), ("poster", True)]


@ffmpeg_only
@pytest.mark.parametrize("style, face", STYLES)
def test_new_words_on_the_second_leave_the_others_and_measure_nothing(ctx_factory, tmp_path, monkeypatch, style, face):
    ctx = _made(ctx_factory, tmp_path, style, face)
    first, before = _doc(ctx), _pictures(ctx)
    _no_reading(monkeypatch)
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "WHY IT RAINS"}]})
    stage.thumbnails(ctx)
    now, after = _doc(ctx), _pictures(ctx)
    assert now["items"][1]["text"] == "WHY IT RAINS" and now["items"][1]["own"] == ["text"]
    assert now["items"][1]["source_t"] == first["items"][1]["source_t"]
    assert after[1] != before[1] and after[0] == before[0] and after[2] == before[2]
    for n in (0, 2):
        assert now["items"][n]["text"] == first["items"][n]["text"] and "own" not in now["items"][n]
    _edit(ctx, None)
    stage.thumbnails(ctx)
    assert _pictures(ctx) == before, "taking the change back brings the first picture back"


@ffmpeg_only
@pytest.mark.parametrize("style", ["poster", "face"])
def test_new_words_with_video_broll_reuse_the_picture(ctx_factory, tmp_path, monkeypatch, style):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=style == "face", **{"thumbnails.style": style})
    _three_scenes(ctx.take / "take.mp4")
    clip = ctx.take / "insert.mp4"
    clip.write_bytes((ctx.take / "take.mp4").read_bytes())
    span = {"insert": "view", "clip_f0": 0, "clip_f1": 30, "out0": 1.0, "out1": 4.0}
    ctx.w("broll.json").write_text(json.dumps({"fps": 10, "inserts": {"view": {"file": str(clip)}}, "spans": [span]}))
    stage.thumbnails(ctx)
    before = _pictures(ctx)
    _no_reading(monkeypatch)
    _edit(ctx, {"candidates": [{"candidate": 2, "text": "SNOW FELL"}]})
    stage.thumbnails(ctx)
    assert _doc(ctx)["items"][1]["text"] == "SNOW FELL" and _pictures(ctx)[::2] == before[::2]


@ffmpeg_only
def test_new_words_on_an_unlisted_frame_reuse_its_measurements(ctx_factory, tmp_path, monkeypatch):
    ctx = _made(ctx_factory, tmp_path, "poster", False)
    chosen = {"candidate": 2, "frame": 1.333}
    assert all(abs(row["t"] - chosen["frame"]) > 0.02 for row in _doc(ctx)["frames"])
    _edit(ctx, {"candidates": [chosen]})
    stage.thumbnails(ctx)
    before = _doc(ctx)["items"][1]
    assert before["take_t"] == chosen["frame"]
    _no_reading(monkeypatch)
    _edit(ctx, {"candidates": [{**chosen, "text": "SNOW FELL"}]})
    stage.thumbnails(ctx)
    after = _doc(ctx)["items"][1]
    assert after["text"] == "SNOW FELL" and after["frame_scores"] == before["frame_scores"]


def _screens(ctx_factory, tmp_path, monkeypatch):  # noqa: ANN001, ANN202
    from PIL import ImageOps

    from .thumb_scenes import desktop, film

    image, lines = desktop()
    ctx = _stage_ctx(
        ctx_factory,
        tmp_path,
        face=False,
        runtime=4,
        size=image.size,
        **{"thumbnails.style": "poster", "thumbnails.count": 2, "thumbnails.max_candidates": 4},
    )
    film(ctx.take / "take.mp4", [image, ImageOps.invert(image)], seconds=2)
    monkeypatch.setattr(stage, "_screen_pieces", lambda _ctx, edl, _ingest: edl["pieces"])
    return ctx, lines


@ffmpeg_only
def test_a_new_text_reader_checks_previously_unread_screens(ctx_factory, tmp_path, monkeypatch):
    from rushes.pipeline import load_stages, run_stage

    ctx, lines = _screens(ctx_factory, tmp_path, monkeypatch)
    thumbnails = load_stages()["thumbnails"]
    monkeypatch.setattr(stage, "ocr_lines", lambda _image: None)
    assert run_stage(ctx, thumbnails)
    assert all(stage.SCREEN_UNREAD in card["notices"] for card in _doc(ctx)["items"])
    read = []
    monkeypatch.setattr(stage, "ocr_lines", lambda image: read.append(image.getpixel((0, 0))) or lines)
    assert run_stage(ctx, thumbnails, force=True)
    assert len(set(read)) == 2
    for card in _doc(ctx)["items"]:
        assert stage.SCREEN_UNREAD not in card["notices"]
        assert card["compositor"]["crop"][2] < 1920


@ffmpeg_only
def test_a_new_text_reader_leaves_a_chosen_screen_alone_when_another_card_changes(ctx_factory, tmp_path, monkeypatch):
    from rushes.pipeline import load_stages, run_stage

    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    ctx, lines = _screens(ctx_factory, tmp_path, monkeypatch)
    thumbnails = load_stages()["thumbnails"]
    monkeypatch.setattr(stage, "ocr_lines", lambda _image: None)
    assert run_stage(ctx, thumbnails)
    at = next(row["t"] for row in _doc(ctx)["frames"] if row["t"] < 2)
    choice = {"candidate": 1, "frame": at}
    _edit(ctx, {"candidates": [choice]})
    assert run_stage(ctx, thumbnails)
    first = _doc(ctx)["items"][0]
    assert first["take_t"] == at and stage.SCREEN_UNREAD in first["notices"]
    before, brief = _pictures(ctx), Path(first["brief"]).read_bytes()

    monkeypatch.setattr(stage, "ocr_lines", lambda _image: lines)
    # Undo the second change and try another one on top of the restored set.
    for text in ("Can we fix it?", "Why did it fail?", "Can we fix it?", "How it works"):
        _edit(ctx, {"candidates": [choice, {"candidate": 2, "text": text}]})
        assert run_stage(ctx, thumbnails)
        one, two = _doc(ctx)["items"]
        assert two["text"] == text and _pictures(ctx)[1] != before[1]
        assert one["compositor"]["crop"] == first["compositor"]["crop"]
        assert _pictures(ctx)[0] == before[0] and Path(one["brief"]).read_bytes() == brief
        assert stage.SCREEN_UNREAD in one["notices"]
    assert run_stage(ctx, thumbnails, force=True)
    refreshed = _doc(ctx)["items"][0]
    assert refreshed["take_t"] == at and stage.SCREEN_UNREAD not in refreshed["notices"]
    assert refreshed["compositor"]["crop"][2] < first["compositor"]["crop"][2]


@ffmpeg_only
def test_new_words_on_a_chosen_screen_reuse_its_measurements(ctx_factory, tmp_path, monkeypatch):
    ctx, lines = _screens(ctx_factory, tmp_path, monkeypatch)
    read = []
    monkeypatch.setattr(stage, "ocr_lines", lambda image: read.append(image.getpixel((0, 0))) or lines)
    stage.thumbnails(ctx)
    doc = _doc(ctx)
    assert len(set(read)) == 2
    other = next(row["t"] for row in doc["frames"] if (row["t"] < 2) != (doc["items"][0]["take_t"] < 2))
    choice = {"candidate": 1, "frame": other}
    _edit(ctx, {"candidates": [choice]})
    stage.thumbnails(ctx)
    before = _doc(ctx)["items"][0]
    assert before["frame_scores"]["screen"] and before["take_t"] == other
    _no_reading(monkeypatch)
    for text in ("FIX THE TESTS", "HOW TO DRAW"):
        _edit(ctx, {"candidates": [{**choice, "text": text}]})
        stage.thumbnails(ctx)
        after = _doc(ctx)["items"][0]
        assert after["text"] == text and after["frame_scores"] == before["frame_scores"]


@ffmpeg_only
@pytest.mark.parametrize("style, face", STYLES[1:3])
def test_another_frame_for_the_third_keeps_its_words_and_the_others(ctx_factory, tmp_path, style, face):
    ctx = _made(ctx_factory, tmp_path, style, face)
    first, before = _doc(ctx), _pictures(ctx)
    _edit(ctx, {"candidates": [{"candidate": 3, "frame": 1.3}, {"candidate": 1, "text": "SNOW FELL"}]})
    stage.thumbnails(ctx)
    now, after = _doc(ctx), _pictures(ctx)
    assert now["items"][2]["source_t"] == 1.3 and now["items"][2]["own"] == ["frame"]
    assert now["items"][2]["text"] == first["items"][2]["text"]
    assert now["items"][0]["text"] == "SNOW FELL"
    assert after[1] == before[1] and after[2] != before[2] and after[0] != before[0]


@ffmpeg_only
@pytest.mark.parametrize("style, face", STYLES[1:3])
def test_the_single_entry_keeps_working_and_new_words_measure_nothing(ctx_factory, tmp_path, monkeypatch, style, face):
    ctx = _made(ctx_factory, tmp_path, style, face)
    _edit(ctx, {"text": "OLD WORDS WIN", "frame": 9.5})
    stage.thumbnails(ctx)
    cards = _doc(ctx)["items"]
    assert {card["text"] for card in cards} == {"OLD WORDS WIN"} and cards[0]["source_t"] == 9.5
    for name in ("grab_many", "grab_rgb"):
        monkeypatch.setattr(pick, name, lambda *_a, **_k: pytest.fail("a frame was measured again"))
    monkeypatch.setattr(stage, "frame_fault", lambda *_a, **_k: pytest.fail("a frame was measured again"))
    _edit(ctx, {"text": "NEW WORDS WIN", "frame": 9.5})
    stage.thumbnails(ctx)
    again = _doc(ctx)["items"]
    assert {card["text"] for card in again} == {"NEW WORDS WIN"}
    assert [card["source_t"] for card in again] == [card["source_t"] for card in cards]


@ffmpeg_only
def test_saved_words_work_without_a_usable_title(ctx_factory, tmp_path):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, runtime=4, **{"thumbnails.style": "face", "thumbnails.count": 1})
    _edit(ctx, {"text": "WHY IT MATTERS"})
    for title in ("A day in the life of a bus driver", "A walk in the park with my dog", ""):
        ctx.o("meta.json").write_text(json.dumps({"snippet": {"title": title}}))
        stage.thumbnails(ctx)
        card = _doc(ctx)["items"][0]
        assert card["layout"] not in ("poster", "band") and card["text"] == "WHY IT MATTERS"


@ffmpeg_only
def test_a_change_to_one_goes_over_the_single_entry(ctx_factory, tmp_path):
    ctx = _made(ctx_factory, tmp_path, "poster", False)
    _edit(ctx, {"text": "RAIN FELL", "candidates": [{"candidate": 2, "text": "SNOW FELL"}]})
    stage.thumbnails(ctx)
    assert [card["text"] for card in _doc(ctx)["items"]] == ["RAIN FELL", "SNOW FELL", "RAIN FELL"]


@ffmpeg_only
def test_a_new_recording_or_a_forced_run_makes_them_again(ctx_factory, tmp_path, monkeypatch):
    ctx = _made(ctx_factory, tmp_path, "poster", False)
    asked = []
    real = stage.pick_frame_scores
    monkeypatch.setattr(stage, "pick_frame_scores", lambda *a, **k: asked.append(1) or real(*a, **k))
    stage.thumbnails(ctx)
    assert asked == [], "nothing changed"
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src1=8.0)]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    stage.thumbnails(ctx)
    assert asked and all(card["source_t"] < 8 for card in _doc(ctx)["items"])


@ffmpeg_only
def test_a_forced_run_asks_for_new_words_but_measures_nothing(ctx_factory, tmp_path, monkeypatch):
    from rushes.pipeline import load_stages, run_stage

    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "poster"})
    _three_scenes(ctx.take / "take.mp4")
    assert run_stage(ctx, load_stages()["thumbnails"])
    asked = []
    real = stage.write_creative
    monkeypatch.setattr(stage, "write_creative", lambda *a, **k: asked.append(1) or real(*a, **k))
    monkeypatch.setattr(pick, "grab_many", lambda *_a, **_k: pytest.fail("a frame was measured again"))
    assert run_stage(ctx, load_stages()["thumbnails"], force=True)
    assert asked


@ffmpeg_only
def test_good_frames_are_offered_with_a_small_picture(ctx_factory, tmp_path):
    ctx = _made(ctx_factory, tmp_path, "poster", False)
    doc = _doc(ctx)
    assert len(doc["frames"]) >= 3
    for frame in doc["frames"]:
        assert 0 <= frame["t"] <= 12 and (ctx.outdir / frame["picture"]).stat().st_size < 200_000
    assert {card["take_t"] for card in doc["items"]} <= {frame["t"] for frame in doc["frames"]}


@ffmpeg_only
def test_a_private_moment_is_not_taken_and_the_card_says_why(ctx_factory, tmp_path):
    ctx = _made(ctx_factory, tmp_path, "poster", False)
    ctx.w("scan.json").write_text(json.dumps({"enabled": True, "hits": [], "review": [], "prohibited": [[5.0, 6.0, "scan"]]}))
    _edit(ctx, {"candidates": [{"candidate": 1, "frame": 5.5}, {"candidate": 9, "text": "NOBODY SEES THIS"}]})
    stage.thumbnails(ctx)
    card = _doc(ctx)["items"][0]
    assert card["source_t"] != 5.5 and any("private" in why for why in card["needs_a_look_reasons"])


@ffmpeg_only
def test_a_seek_cannot_show_a_private_picture(ctx_factory, tmp_path):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "poster", "thumbnails.count": 1})
    ctx.w("scan.json").write_text(json.dumps({"enabled": True, "hits": [], "review": [], "prohibited": [[11.0, 11.9, "scan"]]}))
    stage.thumbnails(ctx)
    before = _pictures(ctx)
    for at in (12.0, 11.97, 10.99):
        assert "private" in (stage.moment_fault(ctx, at) or "")
        for edit in ({"frame": at}, {"candidates": [{"candidate": 1, "frame": at}]}):
            _edit(ctx, edit)
            stage.thumbnails(ctx)
            assert _pictures(ctx) == before
            assert any("private" in why for why in _doc(ctx)["items"][0]["needs_a_look_reasons"])


@ffmpeg_only
def test_a_private_last_picture_leaves_earlier_pictures_available(ctx_factory, tmp_path):
    ctx = _stage_ctx(
        ctx_factory, tmp_path, face=False, runtime=4, **{"thumbnails.style": "poster", "thumbnails.max_candidates": 8}
    )
    scan = {"enabled": True, "hits": [], "review": [], "prohibited": [[3.99, 4, "scan"]]}
    ctx.w("scan.json").write_text(json.dumps(scan))
    stage.thumbnails(ctx)
    assert _doc(ctx)["frames"]
    assert stage.moment_fault(ctx, 1) is None
    assert stage.moment_fault(ctx, 3.9) == stage.PRIVATE_MOMENT
    _edit(ctx, {"candidates": [{"candidate": 1, "frame": 1}]})
    stage.thumbnails(ctx)
    assert _doc(ctx)["items"][0]["take_t"] == 1


def test_a_wrong_entry_is_refused(ctx_factory):
    ctx = ctx_factory()
    for bad in ({"candidate": 0, "text": "A"}, {"text": "A"}, {"candidate": 1, "words": "A"}):
        with pytest.raises(RushesError):
            write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"candidates": [bad]}})


@ffmpeg_only
def test_a_staged_scene_keeps_its_picture_and_asks_nobody(ctx_factory, tmp_path, monkeypatch):
    """The generated scene is not drawn again for other words, and its idea is not thought of again."""
    from rushes.engines.matte import MATTE, fake_engine

    from .test_thumbs import _CONCEPTS, _staged_run

    _cards, _prompts, _seen, ctx = _staged_run(ctx_factory, tmp_path, monkeypatch, _CONCEPTS)
    first, before = _doc(ctx), _pictures(ctx)
    for name in ("write_concepts", "generate_image", "judge_promises"):
        monkeypatch.setattr(stage, name, lambda *_a, **_k: pytest.fail("asked again"))
    engine = fake_engine("disc", id="matte/fake-staged")
    MATTE.register(engine)
    # the scene model is gone by now: no reason to make the others again
    try:
        _edit(ctx, {"candidates": [{"candidate": 1, "text": "SNOW FELL"}]})
        stage.thumbnails(ctx)
    finally:
        MATTE._engines.pop(engine.manifest.id, None)  # noqa: SLF001
    now, after = _doc(ctx), _pictures(ctx)
    assert now["items"][0]["text"] == "SNOW FELL"
    assert now["items"][0]["staged"]["scenes"] == first["items"][0]["staged"]["scenes"]
    assert after[1:] == before[1:] and after[0] != before[0]


def test_long_words_go_on_balanced_lines():
    lines = [
        [row["text"] for row in stage._own_lines(text)]
        for text in ("SNOW FELL", "WHY THE ICE MELTS", "ONLY 10 DEGREES COLDER THAN NOW")
    ]  # noqa: SLF001
    assert lines[0] == ["SNOW FELL"] and " ".join(lines[1]) == "WHY THE ICE MELTS" and len(lines[1]) == 2
    assert len(lines[2]) == 3 and max(map(len, lines[2])) <= 14
    assert [row["emphasis"] for row in stage._own_lines("ONLY 10 DEGREES COLDER")].count(True) == 1  # noqa: SLF001
