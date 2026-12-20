"""Regression checks against human-labelled camera and studio footage."""

import shutil
import subprocess
import tomllib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes import exposure, highlights, media
from rushes.engines import face
from rushes.engines.ports import EngineCtx
from rushes.models import models_dir
from rushes.stages import analyze, moves
from rushes.thumbs.pick import pick_frame_scores

ROOT = Path(__file__).parent / "fixtures" / "real"
FACTS = tomllib.loads((ROOT / "facts.toml").read_text())
FILMS = [name for name, facts in FACTS.items() if "views" in facts]


@pytest.fixture(scope="module")
def decoders():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Real footage needs FFmpeg and ffprobe")
    return subprocess.check_output(["ffmpeg", "-hide_banner", "-decoders"], text=True)


@pytest.fixture
def clip(name, decoders):
    path = ROOT / name
    facts = FACTS[name]
    info = media.probe(path)
    video = media.video_stream(info)
    assert video and not media.audio_streams(info)
    codec = video["codec_name"]
    if not any(line.split()[1:2] == [codec] or f"(codec {codec})" in line for line in decoders.splitlines()):
        pytest.skip(f"FFmpeg lacks a {codec} decoder")
    return path, facts, media.format_duration(info, path)


@pytest.mark.parametrize("name", FACTS)
def test_screen_plan(clip, ctx_factory):
    path, facts, duration = clip
    views = facts.get("views", [{"start": 0, "end": duration}])
    pieces = []
    for view in views:
        a, b = view["start"], view["end"]
        pieces.append(dict(src0=a, src1=b, out0=a, out1=b, f0=round(a * 24), f1=round(b * 24)))
    analysis = {"rushes": {"main": {"face_engine": "face/yunet", "faces": []}}}
    report, reframes, screens = moves.screen_plan(
        ctx_factory(), {"main": str(path)}, {"pieces": pieces}, analysis, [], 1.0, face.display_size(path), 24
    )
    expected = set(range(len(pieces))) if facts["kind"] == "screen" else set()
    assert screens == expected, (screens, [m["scale0"] for m in reframes])
    # A screen piece may be too short to zoom. Camera footage is never reframed as a screen.
    assert expected or not reframes
    # A failed decode defaults to camera. It must never count as a correct decision.
    assert len(report["decisions"]) == len(pieces)
    for decision in report["decisions"]:
        assert decision["measures"] and decision["source"] == facts["kind"], decision


@pytest.fixture(scope="module")
def installed_models():
    # Capture the model location before the per-test cache isolation in conftest.
    return models_dir()


@pytest.mark.parametrize("name", FACTS)
def test_faces(clip, installed_models, monkeypatch, tmp_path):
    path, facts, _ = clip
    monkeypatch.setenv("RUSHES_MODELS", str(installed_models))
    engines = face.FACE.engines()
    engine = next((engines[key] for key in ("face/yunet", "face/mediapipe") if engines[key].probe("cpu")), None)
    if engine is None:
        pytest.skip(face.unavailable_reason())
    ctx = EngineCtx(backend="cpu", scratch=tmp_path, params=engine.manifest.param_defaults(), log=lambda _: None)
    result = engine.run(face.FaceReq(path, fps=5, width=960), ctx)
    rows = analyze.read_rows(result.path)
    track = analyze.build_track(rows, 5)
    assert track and any(row["box"] for row in track) == facts["faces"], track


@pytest.mark.parametrize("name", [name for name, facts in FACTS.items() if facts.get("keep_exposure")])
def test_lone_setup(clip):
    path, _, _ = clip
    measured = exposure.measure_arrays(list(face.decode(path, 3, 480)))
    assert measured["samples"] >= 2
    decision = exposure.decide(measured)
    assert not decision["applied"] and exposure.filter_for(decision) == "", decision


@pytest.fixture
def film(clip):
    path, facts, duration = clip
    frames = np.stack(list(face.decode(path, 1 / highlights.STEP, highlights.LOOK_SIZE[0])))
    diffs = analyze.frame_diffs(np.asarray(Image.fromarray(frame).convert("L")) for frame in frames)
    activity = [{"t": i, "value": value} for i, value in enumerate(analyze.activity_per_second(diffs, 1 / highlights.STEP))]
    return path, facts, duration, frames, activity, diffs


def view_at(facts, t):
    return next((v["name"] for v in facts["views"] if v["start"] <= t < v["end"]), None)


@pytest.mark.parametrize("name", FILMS)
def test_thumbnail_views(film):
    path, facts, _, _, activity, _ = film
    picks = pick_frame_scores({"rushes": {"main": {"activity": activity}}}, path, 3)
    times = [row["t"] for row in picks]
    views = [view_at(facts, t) for t in times]
    assert len(views) == len(set(views)) == 3 and None not in views, (times, views)
    assert views[0] == facts["lead"], (times, views)


@pytest.mark.parametrize("name", FILMS)
def test_highlights(film):
    _, facts, duration, frames, activity, diffs = film
    picture = highlights.look(frames)
    score, _ = highlights.scores(highlights.signals(duration, activity=activity))
    shots = highlights.choose(
        duration,
        score,
        target_s=2.25,
        shot_min_s=0.75,
        shot_max_s=0.75,
        picture=picture,
        scenes=[i * highlights.STEP for i in analyze.cut_samples(diffs)],
    )
    for start, end in facts.get("fades", []):
        assert picture["fade"][round((start + end) / 2 / highlights.STEP)]
        assert all(s["src1"] <= start or s["src0"] >= end for s in shots), shots
    views = [view_at(facts, (s["src0"] + s["src1"]) / 2) for s in shots]
    assert len(views) == len(set(views)) == 3 and None not in views, (shots, views)
