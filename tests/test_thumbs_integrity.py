"""Synthetic source damage, edit boundaries and the final, placed head."""

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.matte import MATTE
from rushes.engines.matte import fake_engine as fake_matte
from rushes.stages import thumbnails as stage
from rushes.thumbs import ideas, integrity, pick, pictures, staged
from rushes.thumbs.creative import headline_fragment

from .test_thumbs import _analysis, _picked, _row, _stage_ctx, ffmpeg_only
from .test_thumbs_rounds import speech
from .test_thumbs_staged import SIZE, _person, _scene


def scenes():
    rng = np.random.default_rng(7)
    left, right = rng.integers(30, 220, (2, 180, 320, 3), dtype=np.uint8)
    left[:, :160, 0] //= 2
    right[:, 160:, 1] //= 2
    return left, right


def test_kept_pictures(tmp_path, monkeypatch):
    left, right = scenes()
    glitch = left.copy()
    glitch[:100, :140] = glitch[40:, 170:] = 0
    frozen = right.copy()
    frozen[20:150, 70:200] = left[20:150, 70:200]
    blend = cv2.addWeighted(left, 0.35, right, 0.65, 0)
    frames = {1: left, 1.2: blend, 1.4: right, 1.6: glitch, 1.8: left, 2: frozen, 2.2: right, 4: right}
    monkeypatch.setattr(
        pick, "grab_many", lambda _, times, *a, **k: (([t], frames.get(t, left if t < 1 else right)) for t in times)
    )
    monkeypatch.setattr(pictures, "samples", lambda *a: {t: (0, 1.0 if t in (1.2, 1.6, 2, 4) else 0) for t in frames})
    # Even a strong story bonus, a faulty sample plan and a second crop cannot let these frames compete.
    rows = pick.pick_frame_scores(_analysis([]), tmp_path / "rush", 8, windows=[(0, 3)], minimum=0)
    assert rows and {row["t"] for row in rows} <= {1, 1.4, 1.8, 2.2}
    assert integrity.broken(integrity.sample(glitch))
    assert integrity.transition(*(integrity.sample(f) for f in (left, frozen, right)))
    assert integrity.transition(*(integrity.sample(f) for f in (left, blend, right)))
    assert not integrity.transition(left, left, left)


def test_isolated_dissolve_cannot_be_pinned_or_suggested(tmp_path, monkeypatch):
    left, right = scenes()
    blend = cv2.addWeighted(left, 0.5, right, 0.5, 0)

    def grab(_rush, times, *a, **kw):
        for t in times:
            yield [t], blend if t == 2 else left if t < 2 else right

    monkeypatch.setattr(pick, "grab_many", grab)
    rush = tmp_path / "rush"
    assert not pick.clean_frame(rush, 2)
    assert not pick.pick_frame_scores(_analysis([]), rush, 1, windows=[(1, 3)], max_candidates=1)
    assert not pick.pick_frame_scores(_analysis([_row(2, 0, 0)]), rush, 1, windows=[(1, 3)], measure=False)


def test_a_pinned_portrait_needs_a_clear_expression(tmp_path, monkeypatch):
    frame, _ = scenes()
    monkeypatch.setattr(pick, "grab_many", lambda _, times, *a, **kw: (([t], frame) for t in times))
    face = [0.4, 0.2, 0.2, 0.36]
    monkeypatch.setattr(pick, "default_measure", lambda: None)
    assert pick.clean_frame(tmp_path, 2) and not pick.clean_frame(tmp_path, 2, face)
    measured = {"ear": 0.3}
    monkeypatch.setattr(pick, "default_measure", lambda: lambda *_: measured)
    assert not pick.clean_frame(tmp_path, 2, face)
    measured.update(mar=0.3)
    assert not pick.clean_frame(tmp_path, 2, face)
    measured.update(mar=0.02)
    assert pick.clean_frame(tmp_path, 2, face)
    measured.update(blink=0.5)
    assert not pick.clean_frame(tmp_path, 2, face)


def test_only_a_clear_gain_earns_an_outtake_notice(tmp_path, monkeypatch):
    frame, _ = scenes()
    monkeypatch.setattr(pick, "_src_fps", lambda _: 10)
    monkeypatch.setattr(pick, "grab_many", lambda _, times, *a, **kw: (([t], frame) for t in times))
    samples = _analysis([_row(i / 2, 0, 0) for i in range(20)], offset=1.5)
    outside = []

    def picks(smile):
        return pick.pick_frame_scores(
            samples,
            tmp_path / "rush",
            2,
            windows=[(1, 4)],
            outside=outside,
            measure=lambda t, _: {"mar": 0.02, "ear": 0.3, "smile": smile if t == 7.5 else 0},
        )

    kept = picks(0.1)
    assert kept and not outside
    assert picks(0.95) == kept and outside == [6.0]  # notice in take time, picks in rush time


def test_portrait_refinement_and_holds_are_in_take_time(tmp_path, monkeypatch):
    left, _ = scenes()
    offset = 1.5
    windows = [(1, 3), (6, 8)]
    edl = {"fps": 10, "out_fps": 10, "pieces": [{"src0": 1, "hold": [[4, 8]], "cam_hold": [[8, 12]]}]}
    assert stage._holds(edl, "main") == [(1.4, 1.8)]
    excluded = stage._holds(edl, "cam")
    assert excluded == [(1.8, 2.2)]
    monkeypatch.setattr(pick, "_src_fps", lambda _: 10)
    monkeypatch.setattr(pick, "grab_many", lambda _, times, *a, **k: (([t], left) for t in times))
    measured = []

    def measure(t, rgb):
        measured.append(t - offset)
        return {"ear": 0.3, "mar": 0.03, "smile": 0.9 if 3 < t - offset < 6 else 0.1}

    rows = pick.pick_frame_scores(
        _analysis([_row(i / 10, 0, 0) for i in range(90)], offset),
        tmp_path / "rush",
        4,
        measure=measure,
        words=speech("A pause. In the discarded section. Followed by another pause."),
        excluded=excluded,
        windows=windows,
    )
    assert rows and all(pick.kept(t, windows) and pick.clear(t, excluded) for t in measured)
    assert all(1.2 <= row["t"] - offset <= 2.8 or 6.2 <= row["t"] - offset <= 7.8 for row in rows)


@pytest.mark.parametrize("eyes", [{"blink": 0.5}, {"squint": 0.85}, {"ear": 0.12}])
def test_even_the_last_resort_refuses_half_closed_eyes(tmp_path, monkeypatch, eyes):
    frame, _ = scenes()
    monkeypatch.setattr(pick, "grab_many", lambda _, times, *a, **k: (([t], frame) for t in times))
    assert not pick.pick_frame_scores(
        _analysis([_row(1, 0, 0)]),
        tmp_path / "rush",
        1,
        measure=lambda *_: {"mar": 0.02, "ear": 0.3, "smile": 0.8, **eyes},
    )


def test_split_face_and_cut_crown():
    frame, _ = scenes()
    face = [0.4, 0.2, 0.2, 0.36]
    frame[60:70, 120:200] = 0
    assert integrity.broken(integrity.sample(frame), face)
    assert not integrity.whole_crop([0, 18, 200, 120], [[30, 20, 55, 70]])
    result = staged.compose_scene(_scene(), _person(), "", "left", SIZE)
    assert staged.checks(result)["whole_head"]
    y = int(np.nonzero(result.masks["face"])[0].mean())
    result.masks["subject"][y : y + 3] = 0
    assert not staged.checks(result)["whole_head"]


@ffmpeg_only
@pytest.mark.parametrize("spare_passes", [True, False])
def test_retry_head(ctx_factory, tmp_path, monkeypatch, spare_passes):
    def picks(*a, outside, **kw):
        outside.append(9.0)
        return [_picked(9.0), _picked(3.0), _picked(6.0)]

    monkeypatch.setattr(stage, "pick_frame_scores", picks)
    render = stage.render_brief
    attempts = []

    def broken_first(*args, **kwargs):
        result = render(*args, **kwargs)
        if not attempts:
            y = int(np.nonzero(result.masks["face"])[0].mean())
            result.masks["subject"][y : y + 4] = 0
        elif not spare_passes:
            result.metrics["edge_halo"] = 20
        attempts.append(result)
        return result

    monkeypatch.setattr(stage, "render_brief", broken_first)
    engine = fake_matte("disc", id="matte/fake-retry-head")
    monkeypatch.setitem(MATTE._engines, engine.manifest.id, engine)
    ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"thumbnails.count": 1, "matte.engine": engine.manifest.id})
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"][0]["src1"] = 8
    write_artifact(ctx.w("edl.json"), "edl", edl)
    stage.thumbnails(ctx)
    report = json.loads(ctx.o("thumbnails.json").read_text())
    if not spare_passes:
        assert len(attempts) == 2 and not report["items"] and not report["frames"]
        assert not ctx.o("thumbnail_1.jpg").exists()
        return
    (card,) = report["items"]
    assert report["frames"] == [6.0]
    assert any("9 s" in note and "outside the edit" in note for note in card["notices"])
    assert len(attempts) >= 2 and card["source_t"] == 6.0 and card["pass"]
    assert any("Another frame" in note for note in card["notices"])


def test_interview_headlines():
    from rushes.thumbs.concept import concept_errors
    from rushes.thumbs.creative import CreativeRequest, select_creative, transcript_headline

    from .test_thumbs_concept import _concept
    from .test_thumbs_creative import _lines, _option, _response

    sentence = "The last ice age was only 10 degrees in the other direction."
    script = sentence + " We started from a higher baseline."
    request = CreativeRequest("Climate", script, [], "", {})
    pool = ideas.propose(request.title, speech(script), [], [(0, 10)], bool)
    assert [(i["words"], i["evidence"]) for i in pool if i["words"]] == [("ONLY 10 DEGREES", sentence)]
    assert transcript_headline(request, taken=lambda _: False)["claim"] == "ONLY 10 DEGREES"
    for line in ("other direction", "higher baseline", "last ice age", "only 10 degrees"):
        good = line == "only 10 degrees"
        assert ideas.adds(line, request.title) == good
        assert (not concept_errors(_concept(words=line, claim=line), request)) == good
        option = _option(lines=_lines(*line.upper().split(" ", 1)), claim=line)
        assert (select_creative(_response(option), request) is not None) == good


def test_standalone_hook_from_a_kept_question():
    for fragment in ("Natural variability", "Warmed a fifth", "Cooled two thirds", "Higher baseline"):
        assert headline_fragment(fragment.split()) and not ideas.adds(fragment, "Climate")
    for script, hook in [("The lake rose a quarter of a metre.", "LAKE ROSE"), ("Only 10 degrees.", "ONLY 10 DEGREES")]:
        assert ideas.propose("Climate", speech(script), [], [(0, 10)], bool)[0]["words"] == hook
    script = "Natural variability. Warmed a fifth. What warmed Earth? The oceans absorbed heat."
    pool = ideas.propose("Climate", speech(script), [], [(0, 10)], bool)
    assert pool[0]["words"] == "WHAT WARMED EARTH?"
    assert pool[0]["evidence"] == "What warmed Earth?"
    assert {idea["words"] for idea in pool} == {"", "WHAT WARMED EARTH?", "OCEANS ABSORBED HEAT"}
    assert not any(idea["words"] for idea in ideas.propose("Climate", speech(script), [], [(0, 2.2)], bool))


def test_moving_dissolves_and_clean_pans(tmp_path, monkeypatch):
    from .thumb_scenes import boat, machine

    a, b = np.asarray(boat()), np.asarray(machine())

    def frames(_, times, *args):
        for t in times:
            shift = round((t - 2) * 100)
            left, right = np.roll(a, shift, axis=1), np.roll(b, -shift, axis=1)
            mix = np.clip((t - 1.25) / 1.5, 0, 1)
            yield [t], cv2.addWeighted(left, 1 - mix, right, mix, 0)

    monkeypatch.setattr(pick, "grab_many", frames)
    assert pick.clean_frame(tmp_path, 1) and pick.clean_frame(tmp_path, 3)
    assert not pick.clean_frame(tmp_path, 2)


def test_moving_dissolve_with_a_large_uniform_background():
    from .thumb_scenes import machine

    left = np.asarray(machine())
    video = cv2.VideoCapture(str(Path(__file__).parent / "fixtures/real/studio.mp4"))
    ok, frame = video.read()
    video.release()
    assert ok
    right = cv2.resize(frame[:, :, ::-1], left.shape[1::-1])

    def pan(image, dx):
        return cv2.warpAffine(image, np.float32([[1, 0, dx], [0, 1, 0]]), left.shape[1::-1], borderMode=cv2.BORDER_REFLECT)

    for speed in (60, 100, 140):
        frames = []
        for t in (-0.2, 0, 0.2):
            mix = 0.5 + t / 1.5
            frames.append(integrity.sample(cv2.addWeighted(pan(left, speed * t), 1 - mix, pan(right, -speed * t), mix, 0)))
        assert integrity.transition(*frames)


def test_tilting_across_a_sky_is_not_a_fade():
    from .thumb_scenes import boat, machine, mountains, person

    for draw in (boat, mountains):
        a = np.asarray(draw())
        for distance in (20, 36, 50, 60):
            assert not integrity.transition(*(integrity.sample(np.roll(a, dy, axis=0)) for dy in (-distance, 0, distance)))
    a, b = np.asarray(machine()), np.asarray(person())
    frames = [
        integrity.sample(cv2.addWeighted(np.roll(a, dy, axis=0), 1 - mix, np.roll(b, -dy, axis=0), mix, 0))
        for dy, mix in ((-28, 0.37), (0, 0.5), (28, 0.63))
    ]
    assert integrity.transition(*frames)


@pytest.mark.parametrize("preview", [True, False])
def test_face_first_found_on_the_chosen_frame(tmp_path, monkeypatch, preview):
    from .thumb_scenes import PERSON_FACE, person

    image = person()
    box = [v / s for v, s in zip(PERSON_FACE, image.size * 2)]
    monkeypatch.setattr(stage, "_grab", lambda _, t, path, *a: image.save(path))
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    monkeypatch.setattr(stage, "detect_faces", lambda _: [box])
    monkeypatch.setattr(pick, "grab_many", lambda _, times, *a: (([t], np.asarray(image)) for t in times))
    edl = {"pieces": [{"src0": 4.3, "src1": 7.7}], "fps": 10}
    for expression, ok in [(None, False), ({"ear": 0.08, "blink": 0.95, "mar": 0.01}, False), ({"ear": 0.3, "mar": 0.02}, True)]:
        monkeypatch.setattr(pick, "default_measure", lambda expression=expression: lambda *_: expression)
        photo = stage.chosen_photo(None, 6, tmp_path / "frame.png", edl, {"main": "film"}, "main", {}, [], 0, preview=preview)
        assert bool(photo) == ok


@pytest.mark.parametrize("preview", [True, False])
def test_a_face_track_does_not_clear_another_face(tmp_path, monkeypatch, preview):
    from PIL import ImageOps

    from .thumb_scenes import PERSON_FACE, person

    image = person()
    image.paste(ImageOps.mirror(image).crop((480, 0, 960, 540)), (480, 0))
    image.paste("white", (480, 0, 960, 40))
    left = [v / s for v, s in zip(PERSON_FACE, image.size * 2)]
    right = [1 - left[0] - left[2], *left[1:]]
    presenter = {"faces": [_row(6, 0, 0, box=left)]}
    monkeypatch.setattr(stage, "_grab", lambda _, t, path, *a: image.save(path))
    monkeypatch.setattr(stage, "_screen_pieces", lambda *_: [])
    monkeypatch.setattr(stage, "detect_faces", lambda _: [left, right])
    monkeypatch.setattr(pick, "grab_many", lambda _, times, *a: (([t], np.asarray(image)) for t in times))
    edl = {"pieces": [{"src0": 4.3, "src1": 7.7}], "fps": 10}
    opened = {"ear": 0.3, "mar": 0.02}

    def measure(t, rgb):
        return other if rgb[0, :, 0].mean() > 200 else opened

    monkeypatch.setattr(pick, "default_measure", lambda: measure)
    for other in ({"ear": 0.08, "blink": 0.95, "mar": 0.01}, None, opened):
        photo = stage.chosen_photo(
            None, 6, tmp_path / "frame.png", edl, {"main": "film"}, "main", presenter, [], 0, preview=preview
        )
        assert bool(photo) == (other == opened)


@ffmpeg_only
@pytest.mark.parametrize("manual", [False, True])
def test_a_blink_first_seen_on_the_full_picture_cannot_be_published(ctx_factory, tmp_path, monkeypatch, manual):
    from .test_thumbs_burned import _cards, _take
    from .thumb_scenes import PERSON_FACE, person

    image = person()
    box = [v / s for v, s in zip(PERSON_FACE, image.size * 2)]
    monkeypatch.setattr("rushes.thumbs.cutout.detect_faces", lambda _: [box])
    monkeypatch.setattr(pick, "default_measure", lambda: lambda *_: {"ear": 0.08, "blink": 0.95, "mar": 0.01})
    ctx = _take(ctx_factory, tmp_path, [image], **{"thumbnails.count": 1, "thumbnails.score.ocr": "off"})
    if manual:
        write_artifact(ctx.take / "edits.json", "edits", {"thumbnail": {"frame": 2}})
    assert not _cards(ctx, monkeypatch)
    assert "eyes" in json.loads(ctx.o("thumbnails.json").read_text())["summary"]
