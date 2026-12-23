"""Covers of footage without a person on camera: real frames of the edit, all of them, and quickly."""

import json
import subprocess
from dataclasses import replace

import cv2
import numpy as np
import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import thumbnails as stage_module
from rushes.stages.thumbnails import thumbnails
from rushes.thumbs import pick, pictures
from rushes.thumbs.poster import render_poster

from .test_thumbs import _stage_ctx, ffmpeg_only


def _track(boxes: dict[int, dict], samples: int = 100) -> dict:
    faces = [{"t": i / 2, "box": None, "score": None, "frontal": None} for i in range(samples)]
    for index, values in boxes.items():
        faces[index].update(box=[0.4, 0.2, 0.1, 0.15], **values)
    return {"faces": faces, "face_engine": "face/fake", "face_stats": {"jitter": 0.1}}


def test_a_weak_and_rare_glimpse_is_no_presenter():
    edit = [(0, 50)]
    weak = {"score": 0.7, "frontal": True}
    assert pick.presenter_faces(_track({3: weak, 40: weak}), edit, True) == []
    assert pick.presenter_faces(_track({3: weak, 40: {"score": 0.93, "frontal": True}}), edit, True)
    assert pick.presenter_faces(_track({i: weak for i in range(20)}), edit, True)


def test_people_who_never_face_the_camera_are_no_presenter_when_nobody_speaks():
    edit = [(0, 50)]
    aside = {i: {"score": 0.9, "frontal": i < 3} for i in range(40)}
    assert pick.presenter_faces(_track(aside), edit, False) == []
    assert pick.presenter_faces(_track(aside), edit, True), "a speaker seen from the side stays the presenter"
    assert pick.presenter_faces(_track(aside), edit, None), "no transcript says nothing about speech"
    facing = {i: {"score": 0.9, "frontal": True} for i in range(20)}
    assert pick.presenter_faces(_track(facing), edit, False), "a silent person facing the camera stays the presenter"


def _shots(ctx, source: str = "testsrc2=size=320x180:rate=10:duration=12", flips: bool = True) -> None:  # noqa: ANN001
    """Three shots (0-4, 4-8, 8-12 s) that look different, and an edit that uses a part of each."""
    turned = ["-vf", "hflip=enable='between(t,4,7.95)',vflip=enable='gte(t,8)'"] if flips else []
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, *turned, "-pix_fmt", "yuv420p", ctx.take / "take.mp4"],
        check=True,
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"] = [dict(edl["pieces"][0], src0=i + 0.5, src1=i + 3.5) for i in (0, 4, 8)]
    write_artifact(ctx.w("edl.json"), "edl", edl)


def _faces(ctx, change) -> None:  # noqa: ANN001
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    for sample in analysis["rushes"]["main"]["faces"]:
        change(sample)
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)


def _result(ctx) -> dict:  # noqa: ANN001
    return json.loads(ctx.o("thumbnails.json").read_text())


@ffmpeg_only
@pytest.mark.parametrize("style", ["band", "poster"])
def test_faces_that_never_look_up_in_a_silent_take_give_three_frames_of_the_edit(ctx_factory, tmp_path, monkeypatch, style):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": style, "thumbnails.poster.text": "TEST"})
    _shots(ctx)
    _faces(ctx, lambda sample: sample.update(frontal=False, yaw=0.9))
    write_artifact(ctx.w("words.json"), "words", [])
    monkeypatch.setattr(pick, "_pick_faces", lambda *_a, **_k: pytest.fail("no portrait search without a presenter"))
    thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    times = [card["source_t"] for card in cards]
    assert len(times) == 3 and all(any(a <= t < b for a, b in ((0.5, 3.5), (4.5, 7.5), (8.5, 11.5))) for t in times)
    assert {int(t // 4) for t in times} == {0, 1, 2}, "each cover shows another shot"
    assert _result(ctx)["missing"] == []


@ffmpeg_only
def test_covers_without_a_good_portrait_come_from_shots_without_a_face(ctx_factory, tmp_path, monkeypatch):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.style": "poster", "thumbnails.poster.text": "TEST"})
    _shots(ctx)
    _faces(ctx, lambda s: s["t"] >= 3 and s.update(box=None, score=None, frontal=False, n=0))
    portraits = stage_module.pick_frame_scores

    def none_flattering(analysis, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if analysis["rushes"]["main"]["faces"]:
            return [{"t": 1.0, "eye_open": 0.1, "face_sharpness_rel": 1.0}]
        return portraits(analysis, *args, **kwargs)

    monkeypatch.setattr(stage_module, "pick_frame_scores", none_flattering)
    thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert {int(card["source_t"] // 4) for card in cards} == {1, 2}, "never the shot with the bad portrait"


@ffmpeg_only
def test_footage_with_no_usable_frame_says_why_it_got_a_drawn_cover(ctx_factory, tmp_path):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "poster", "thumbnails.poster.text": "TEST"})
    _shots(ctx, "color=black:size=320x180:rate=10:duration=12", flips=False)
    notices = []
    ctx.events.notice = lambda level, text, **_k: notices.append((level, text))
    thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert len(cards) == 1 and cards[0]["source_t"] is None
    assert any("no usable real frame (the rest of the edit" in text and "drawn" in text for text in cards[0]["notices"])
    missing = _result(ctx)["missing"]
    assert [row["candidate"] for row in missing] == [2, 3] and all("dark" in row["reason"] for row in missing)
    assert [text for level, text in notices if level == "warning" and "1 of 3 made" in text]


@ffmpeg_only
def test_a_fixed_headline_asks_no_model(ctx_factory, tmp_path, monkeypatch):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "poster", "thumbnails.poster.text": "TEST"})
    monkeypatch.setattr(stage_module, "write_creative", lambda *_a, **_k: pytest.fail("the words are already given"))
    thumbnails(ctx)
    assert {card["text"] for card in read_artifact(ctx.o("thumbnails.json"), "thumbnails")} == {"TEST"}


def test_the_words_leave_the_subject_free_and_blur_loses():
    rng = np.random.default_rng(3)
    frame = np.full((360, 640, 3), 70, np.uint8)
    frame[220:330, 240:400] = rng.integers(0, 255, (110, 160, 3))
    frame[220:330, 240:400, 0] = 230

    def score(rgb):  # noqa: ANN001, ANN202
        return pictures.picture(rgb, pick.quality(rgb), "auto")[0]

    assert score(frame)["headline_position"] == "top"
    assert score(frame[::-1].copy())["headline_position"] == "bottom"
    blurred = np.asarray(pictures.Image.fromarray(frame).resize((32, 18)).resize((640, 360)))
    assert score(blurred)["total"] < score(frame)["total"] / 2


def _person(light: int = 150, blur: float = 0) -> tuple[np.ndarray, dict]:
    """A textured face-sized patch at the left of a soft background, and its face sample."""
    rng = np.random.default_rng(5)
    frame = np.full((360, 640, 3), (90, 110, 140), np.uint8)
    skin = np.clip(rng.normal(light, light / 4, (130, 100, 1)) * (1.15, 0.9, 0.75), 0, 255)
    frame[110:240, 120:220] = skin
    if blur:
        frame = np.asarray(cv2.GaussianBlur(frame, (0, 0), blur))
    return frame, {"box": [120, 110, 100, 130], "yaw": 0.0}


def _total(frame: np.ndarray, face: dict, looks: dict | None = None, position: str = "auto") -> dict:
    return pictures.picture(frame, pick.quality(frame), position, [face], looks)[0]


def test_a_portrait_may_look_past_the_camera_but_not_be_soft_hidden_or_blinking():
    frame, face = _person()
    best = _total(frame, face)["total"]
    assert _total(frame, {**face, "yaw": 0.5})["total"] == pytest.approx(best)
    plain = pictures.picture(frame, pick.quality(frame), "auto")[0]["total"]
    assert best > plain, "a strong portrait beats the same picture without a person"
    assert _total(*_person(blur=5))["total"] < best / 2
    assert _total(frame, face, {"blink": 0.9})["total"] < best * 0.7
    calm, talking = ({"blink": 0.05, "mar": mar, "smile": 0.0} for mar in (0.02, 0.19))
    assert _total(frame, face, talking)["total"] < _total(frame, face, calm)["total"], "mid-word loses to calm"
    assert _total(frame, face, {})["total"] < best, "the landmarks found no face there"


def test_dark_skin_or_shade_does_not_make_a_portrait_worse():
    dark, face = _person(light=60)
    light, _face = _person(light=150)
    assert pictures.face_quality(dark, face) == pytest.approx(pictures.face_quality(light, face), abs=0.05)


def test_the_words_go_beside_the_subject_and_off_what_may_be_a_face():
    frame, face = _person()
    assert _total(frame, face, position="wide")["headline_position"] == "right"
    assert _total(frame[:, ::-1].copy(), {**face, "box": [420, 110, 100, 130]}, position="wide")["headline_position"] == "left"
    even = np.random.default_rng(1).integers(60, 200, (360, 640, 3), np.uint8)

    def place(clear):  # noqa: ANN001, ANN202
        return pictures.picture(even, pick.quality(even), "side", keep_clear=clear)[0]["headline_position"]

    assert place([[20, 100, 150, 150]]) == "right" and place([[450, 100, 150, 150]]) == "left"


def test_large_words_in_the_picture_lose_and_the_headlines_own_words_lose_most():
    size, title = (640, 360), ["Building", "Orion"]
    sign = pictures.words_in_picture([("WELCOME", 0.95, 0.03)], size, title)
    ours = pictures.words_in_picture([("ORION", 0.95, 0.03)], size, title)
    assert ours < sign < 1
    assert pictures.words_in_picture([("small print on a label", 0.9, 0.002)], size, title) == 1
    assert pictures.words_in_picture([("ORION", 0.3, 0.03)], size, title) == 1, "an uncertain reading counts for nothing"
    assert pictures.words_in_picture(None, size, title) == 1, "no reader installed"


def test_a_frame_with_words_is_passed_over_for_the_next_best():
    rng = np.random.default_rng(2)
    rows = [{"t": float(i), "shot": i, "total": total, "motion_clarity": 1.0} for i, total in enumerate((0.8, 0.6, 0.5))]
    previews = {row["t"]: rng.integers(0, 255, (14, 24, 3)).astype(np.float32) for row in rows}
    got = pictures.distinct(rows, previews, 3, 1, lambda row: 0.3 if row["t"] == 0 else 1.0)
    assert [row["t"] for row in got] == [1.0, 2.0, 0.0]


@ffmpeg_only
def test_a_strong_portrait_beside_the_edit_comes_first_and_never_from_an_excluded_span(tmp_path, monkeypatch):
    frame, face = _person()
    view = np.random.default_rng(4).normal(90, 12, (360, 640, 3)).clip(0, 255).astype(np.uint8)
    video = tmp_path / "take.mp4"
    video.write_bytes(b"")

    def grabbed(_rush, times, *_a, **_k):  # noqa: ANN001, ANN002, ANN003, ANN202
        for t in times:
            yield [t], frame if 20 <= t < 22 else view

    monkeypatch.setattr(pick, "grab_many", grabbed)
    box = [face["box"][0] / 640, face["box"][1] / 360, face["box"][2] / 640, face["box"][3] / 360]
    faces = [{"t": t / 2, "box": box if 40 <= t < 44 else None, "score": 0.9, "yaw": 0.4} for t in range(80)]
    analysis = {"fps": 2, "rushes": {"main": {"rush": "take.mp4", "faces": faces, "scenes": [{"t": 10.0}]}}}

    def picks(excluded):  # noqa: ANN001, ANN202
        return pick.pick_frame_scores(
            analysis, video, 3, measure=None, windows=[(0, 5)], excluded=excluded, pictures_only=True
        )  # fmt: skip

    first = picks([])[0]
    assert 20 <= first["t"] < 22 and first["in_edit"] is False
    assert all(row["t"] < 5 and row["in_edit"] for row in picks([(19.9, 22.1)]))


def test_a_headline_over_a_portrait_shrinks_to_the_free_edge():
    frame = np.full((1920, 1080, 3), 120, np.uint8)
    face = [300, 560, 480, 620]
    kwargs = dict(faces=[face], position="top", ocr=False)
    chosen = render_poster(frame, (1080, 1920), ["BUILDING", "ORION"], {1}, box=(0, 0, 1080, 1920), **kwargs)
    assert chosen.gates["clear_of_faces"] and chosen.metrics["position"] in ("top", "bottom")
    assert not render_poster(frame, (1080, 1920), ["BUILDING", "ORION"], {1}, **kwargs).gates["clear_of_faces"]


@ffmpeg_only
def test_words_hard_to_read_on_one_edge_take_the_other_edge_of_the_same_portrait(ctx_factory, tmp_path, monkeypatch):
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "poster", "thumbnails.poster.text": "TEST"})
    _shots(ctx)
    tried = []

    def picky(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        result = render_poster(*args, **kwargs)
        tried.append(result.metrics["position"])
        return replace(result, gates={**result.gates, "legible_at_168": len(tried) > 1})

    monkeypatch.setattr("rushes.thumbs.poster.render_poster", picky)
    best = stage_module.pick_frame_scores
    ranked = []

    def noted(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        rows = [{**row, "headline_position": "top", "portrait": 0.9} for row in best(*args, **kwargs)]
        ranked.extend(rows)
        return rows

    monkeypatch.setattr(stage_module, "pick_frame_scores", noted)
    thumbnails(ctx)
    card = read_artifact(ctx.o("thumbnails.json"), "thumbnails")[0]
    assert card["source_t"] == pytest.approx(ranked[0]["t"]) and tried[:2] == ["top", "bottom"]
    assert any("other edge" in text for text in card["notices"])
