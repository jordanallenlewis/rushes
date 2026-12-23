"""Only measured or explicitly assigned screens get screen treatments."""

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from rushes.artifacts import write_artifact
from rushes.screen import screen_evidence
from rushes.stages import moves, qa
from rushes.stages.picture import exposure_roles

from .test_moves import make_pieces
from .test_screen_reframe import fake_desktop


def camera(seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    noise = rng.integers(0, 255, (360, 640, 3), dtype=np.uint8)
    frame = Image.fromarray(noise).filter(ImageFilter.GaussianBlur(2))
    # A large frozen background and a soft, filmed display.
    draw = ImageDraw.Draw(frame)
    draw.rectangle((0, 0, 460, 360), fill="#424242")
    draw.rectangle((60, 60, 400, 310), outline="white", width=5)
    for y in range(80, 280, 18):
        draw.text((90, y), "File  Edit  View  Help", fill="white")
    return frame.filter(ImageFilter.GaussianBlur(1.6))


def ui(kind: str, index: int) -> Image.Image:
    if kind == "player":
        frame = Image.fromarray(np.random.default_rng(index).integers(0, 255, (360, 640, 3), dtype=np.uint8))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0, 310, 639, 359), fill="#111111")
        draw.rectangle((15, 320, 624, 323), fill="#bbbbbb")
        draw.rectangle((15, 320, 150 + index, 323), fill="red")
        draw.polygon([(20, 332), (20, 350), (35, 341)], fill="white")
        return frame
    dark = kind == "editor"
    frame = Image.new("RGB", (640, 360), "#202124" if dark else "white")
    draw = ImageDraw.Draw(frame)
    if dark:
        draw.rectangle((0, 0, 130, 359), fill="#303135", outline="#999999")
        for y in range(10, 335, 16):
            draw.text((145, y), "def example(value): return value + 1", fill="#aabbcc")
    else:
        draw.text((45, 30), "Quarterly results", fill="black", font_size=25)
        for y in range(100, 300, 50):
            draw.text((60, y), "A point on this slide", fill="#224488", font_size=18)
    draw.rectangle((255 + index, 150, 260 + index, 165), fill="red")
    return frame


@pytest.mark.parametrize("kind", ["editor", "slide", "player"])
def test_digital_content(kind):
    evidence = screen_evidence(ui(kind, 1), ui(kind, 2))
    assert evidence["screen"]
    if kind == "player":
        assert evidence["still"] < 0.2


def test_noise_frozen_background_and_blurred_text_are_camera():
    a, b = camera(1), camera(2)
    for x, y in ((a, b), (a, a), (b, b)):
        evidence = screen_evidence(x, y)
        assert evidence["still"] > 0.65 and evidence["uniform"] > 0.4
        assert not evidence["screen"]


def plan(ctx, monkeypatch, frames, cam=None):
    source = ctx.take / "take.mp4"
    source.touch()
    calls = []

    def decode(_path, t, _size, proxy=False):  # each frame read from the shared pass, counted
        calls.append(t)
        return frames[int(t / 2)]

    monkeypatch.setattr(moves, "_screen_batch", lambda *_: (decode, {}, {}))
    pieces = [
        dict(src0=2 * i, src1=2 * i + 2, out0=2 * i, out1=2 * i + 2, f0=60 * i, f1=60 * i + 60, rush="main")
        for i in range(len(frames))
    ]
    edl = {"pieces": pieces, "out_fps": 30}
    analysis = {"rushes": {"main": {"face_engine": "test", "faces": [{"t": 1, "box": None}]}}}
    result = moves.screen_plan(ctx, {"main": str(source), "cam": cam}, edl, analysis, [], 1.0, (3840, 2160), 30)
    return *result, calls


def test_mixed_take_never_feeds_camera_to_ocr_or_chrome(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"screen.reframe": "follow"})
    frame = ui("editor", 1)
    seen = []

    def ocr(image):
        seen.append(image)
        return [], "heuristic"

    monkeypatch.setattr(moves, "ocr_boxes", ocr)
    doc, actions, screens, calls = plan(ctx, monkeypatch, [camera(0), frame])
    assert screens == {1} and seen == [frame] and len(calls) == 4
    assert [d["source"] for d in doc["decisions"]] == ["camera", "screen"]
    assert all("still" in d["measures"] for d in doc["decisions"])
    assert actions and {m["piece"] for m in actions + doc["samples"] + doc["segments"]} == {1}
    ctx.work.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    write_artifact(ctx.w("screen.json"), "screen", doc)


@pytest.mark.parametrize(
    ("settings", "cam", "expected"),
    [
        ({}, "sidecar.mp4", True),
        ({"screen.source": "screen"}, None, True),
        ({"screen.source": "camera"}, None, False),
        ({"screen.reframe": "off"}, "sidecar.mp4", False),
    ],
)
def test_explicit_source(ctx_factory, monkeypatch, settings, cam, expected):
    ctx = ctx_factory(**{"screen.reframe": "follow"} | settings)
    monkeypatch.setattr(moves, "ocr_boxes", lambda _: ([], "heuristic"))
    doc, actions, screens, calls = plan(ctx, monkeypatch, [camera(1) if expected else ui("slide", 1)], cam)
    assert bool(screens) == bool(actions) == expected
    assert len(calls) == int(expected)
    assert not doc["decisions"][0]["measures"]


def test_a_screen_profile_measures_a_recording_that_mixes_camera_and_screen(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"picture.layout": "pip", "screen.reframe": "follow"})
    monkeypatch.setattr(moves, "ocr_boxes", lambda _: ([], "heuristic"))
    doc, actions, screens, _calls = plan(ctx, monkeypatch, [camera(0), ui("editor", 1)])
    assert [d["source"] for d in doc["decisions"]] == ["camera", "screen"] and screens == {1}
    assert {m["piece"] for m in actions} == {1}  # the camera shot is never zoomed like a screen


def test_gate_uses_only_visible_screen_even_with_no_transform(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    run = qa.QARun(ctx, {}, ctx.o("master.mp4"), {})
    doc = {"enabled": True, "segments": [], "decisions": [{"source": "camera", "f0": 0, "f1": 60}]}
    run._arts.update(
        {
            "work/screen.json": doc,
            "work/edl.json": {"out_fps": 30},
            "out/master.json": {"intro_frames": 30},
            "work/layout.json": {"appearances": [{"f0": 60, "f1": 90}]},
        }
    )
    times = []

    def sample(path, t):
        times.append(t)
        return ui("slide", 1)

    monkeypatch.setattr(qa, "_screen_sample", sample)
    monkeypatch.setattr(qa, "ocr_boxes", lambda _: ([{"text": "New Tab", "box": [10, 10, 50, 12]}], "test"))
    qa.screen_master_gates(run)
    assert not times and not run.gates
    doc["decisions"].append({"source": "screen", "f0": 60, "f1": 120})
    qa.screen_master_gates(run)
    assert len(times) == 1 and 4 <= times[0] < 5
    assert not run.gates["no_os_chrome"] and "screen_readable" in run.gates


def test_faceless_main_camera_keeps_its_own_light():
    analysis = {"rushes": {"main": {"faces": [{"t": 1, "box": None}]}}}
    assert exposure_roles({"main": "take.mp4"}, analysis, configured_cam=False) == []


@pytest.mark.parametrize(
    ("durations", "expected"),
    [([600], [18]), ([100, 200], [6, 12]), ([2, 600, 2], [1, 16, 1]), ([5, 5.2], [1, 2]), ([12] * 20, [1] * 20)],
)
def test_framing_budget_by_screen_duration(durations, expected):
    pieces = make_pieces([600, *durations])
    points = moves._candidate_points(pieces, set(range(1, len(pieces))))
    assert len(points) == sum(expected)
    for k, count in enumerate(expected, start=1):
        times = [q["out"] for q in points if q["piece"] == k]
        assert len(times) == count
        assert all(b - a >= moves.SCREEN_REFLOW_S for a, b in zip(times, times[1:]))


def test_chrome_vote_spans_only_screens(ctx_factory, monkeypatch):
    frames = [ui("editor", i) for i in range(9)]
    frames.insert(4, camera(1))
    votes = []
    detect = moves.median_chrome_bounds

    def record(images, boxes):
        votes.append(images)
        return detect(images, boxes)

    monkeypatch.setattr(moves, "median_chrome_bounds", record)
    monkeypatch.setattr(moves, "ocr_boxes", lambda _: ([], "heuristic"))
    doc, actions, screens, calls = plan(ctx_factory(**{"screen.reframe": "follow"}), monkeypatch, frames)
    assert len(calls) == 2 * len(frames)
    assert screens == set(range(10)) - {4}
    assert votes == [[frames[i] for i in (0, 1, 3, 5, 6, 8, 9)]]
    assert all(doc["decisions"][k]["content_rect"] == doc["content_rect"] for k in screens)
    assert "content_rect" not in doc["decisions"][4]
    assert all(m["piece"] != 4 for m in actions)


def test_single_usable_target_keeps_its_chrome_detection(ctx_factory, monkeypatch):
    frame = fake_desktop((960, 540))
    monkeypatch.setattr(moves, "ocr_boxes", lambda _: ([], "heuristic"))
    doc, actions, _, _ = plan(ctx_factory(**{"screen.source": "screen", "screen.crop_chrome": True}), monkeypatch, [None, frame])
    assert doc["chrome"]["samples"] == 1
    assert doc["content_rect"] == [0, 304, 3664, 1692]
    assert {m["piece"] for m in actions} == {1}


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("consumer", ["captions", "thumbnails"])
def test_stale_screen_decisions_are_ignored(ctx_factory, monkeypatch, index, consumer):
    from rushes.stages import captions, thumbnails
    from rushes.timeline import from_dicts

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("screen.json").touch()
    doc = {"decisions": [{"piece": index, "source": "screen", "f0": 0, "f1": 60}]}
    pieces = [dict(src0=0, src1=1, out0=0, out1=1, f0=0, f1=30)]
    if consumer == "captions":
        monkeypatch.setattr(captions, "read_artifact", lambda *_: doc)
        assert captions._screen_spans(ctx, from_dicts(pieces)) == []
    else:
        monkeypatch.setattr(thumbnails, "read_artifact", lambda *_: doc)
        monkeypatch.setattr(moves, "classify_pieces", lambda _p, _o, _s, ps, *_: [({"source": "camera"}, None) for _ in ps])
        assert thumbnails._screen_pieces(ctx, {"pieces": pieces}, {"main": "take.mp4"}) == []


def test_screen_decision_tracks_the_source_span(ctx_factory, monkeypatch):
    from rushes.stages import captions
    from rushes.timeline import frame_pieces

    ctx = ctx_factory(**{"screen.source": "screen", "screen.reframe": "off"})
    doc, *_ = plan(ctx, monkeypatch, [ui("editor", 1)])
    ctx.work.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.w("screen.json"), "screen", doc)
    assert captions._screen_spans(ctx, frame_pieces([(0, 2)], 30)) == [(0, 2)]
    assert captions._screen_spans(ctx, frame_pieces([(2, 4)], 30)) == []
