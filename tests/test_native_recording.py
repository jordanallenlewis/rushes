"""Differential checks for the recording, synchronization and light decisions."""

import random
import shutil
from pathlib import Path

import numpy as np
import pytest

from rushes import damage, native
from rushes import exposure_match as light
from rushes import sync_probe as sync
from rushes.native import recording as v
from rushes.stages import analyze, ingest
from tests.native_decisions import built, modes, same

FPS = (5.0, 10.0, 24000 / 1001, 30000 / 1001, 60000 / 1001)


@pytest.fixture(autouse=True)
def _mode(monkeypatch):
    native.differences.clear()
    monkeypatch.setenv("RUSHES_NATIVE", "only")


def test_recording_pcm_ranks_and_sample_boundaries():
    from scipy.signal import fftconvolve

    rng = np.random.default_rng(244)
    for size in [1, 7, 199, 200, 201, 1599, 1600, 192001]:
        audio = rng.normal(size=(size, 2)).astype(np.float32)
        for a, b in (audio.T, audio.T[::-1], (audio[:, 0], audio[:, 0]), (audio[:, 0] * 0, audio[:, 1])):
            x, y = [(s - s.mean()) / (s.std() + 1e-9) for s in (a, b)]
            c = fftconvolve(y, x[::-1], mode="full")
            lags = np.arange(1 - len(a), len(b))
            win = abs(lags) <= int(8000 * 0.0125)
            k = int(np.argmax(np.where(win, c, -np.inf)))
            bg = np.sort(abs(c[win]))
            same(
                ingest.xcorr_offset(a, b, 8000, 0.0125), (float(lags[k] / 8000), float(c[k] / (bg[max(0, len(bg) - 200)] + 1e-9)))
            )
        hop = sync.SR / sync.FPS
        slices = [audio[int(i * hop) : int((i + 1) * hop), 0] for i in range(365)]
        want = np.array([float(np.sqrt((s * s).mean())) if len(s) else 0.0 for s in slices])
        assert sync._envelope(audio[:, 0], len(slices)).tobytes() == want.tobytes()


@built
def test_recording_lag_ties_and_lost_faces():
    rng = np.random.default_rng(245)
    signals = [None, (np.zeros(90), np.zeros(90))]
    for n in [45, 46, 63, 64, 127, 128, 129, 360, 8192, *rng.integers(45, 600, 200)]:
        stream = rng.normal(size=n)
        motion = np.roll(stream, int(rng.integers(-15, 16)))
        motion[::8] = np.nan
        signals.append(sync._signals(motion, stream, 15))
    same(v.sync_lags(signals, 15), [sync._peak(pair, 15) for pair in signals])
    assert v.sync_lags([(np.ones(8193), np.ones(8193))], 15) is None


@built
def test_recording_one_lag_search_only_for_ingest(monkeypatch):
    rng = np.random.default_rng(246)
    au = rng.normal(size=192000).astype(np.float32)
    monkeypatch.setattr(sync, "_audio", lambda *_: au)
    monkeypatch.setattr(sync, "_probe_duration", lambda *_: 60)
    monkeypatch.setattr(sync, "_frames", lambda *_: [])
    monkeypatch.setattr(sync, "_jaw_open", lambda *_: np.roll(sync._envelope(au, 360), 3))
    monkeypatch.setattr(sync, "mediapipe_available", lambda: True)
    seen = []

    def count(*args, **kwargs):
        seen.append(args[0])
        return native.text(*args, **kwargs)

    monkeypatch.setattr(v, "text", count)
    sync.measure(Path("shot"), landmarker=Path("model"))
    assert not seen
    for mode in ("off", "only", "shadow", "auto"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        got = ingest.delay_record("auto", Path("shot"), FPS[3], Path("model"))
        if mode == "off":
            want = got
        same(got, want)
    assert seen == ["sync_lags"] * 3 and native.differences == {"sync_lags": 0.0}


@built
def test_recording_analysis_on_cuts_and_join_frames():
    rng = random.Random(2417)
    for _ in range(320):
        fps = rng.choice(FPS)
        n = rng.randrange(32)
        diffs = np.array([rng.choice([0.0, 0.08, 0.16, 0.24, rng.random()]) for _ in range(n)])
        known = analyze.join_samples([i / 30 for i in (5, 12, 17)], fps, 0, n)
        rows = []
        for i in range(n):
            box = [rng.choice([0.1, 0.7, rng.random()]), rng.random(), 0.2, 0.3, rng.random()]
            rows.append(
                dict(
                    t=i / fps,
                    boxes=rng.choice([[], [box], [box, box]]),
                    yaw=rng.choice([0.35, None, -0.35005]),
                    pitch=rng.choice([None, 0.5, -0.6]),
                )
            )
        for data in (rows, []):
            same(v.analysis_role(data, diffs, fps, known), analyze._analysis_python(data, diffs, fps, known))
    same(v.analysis_role([], np.array([0.0, 0.08]), 5.0, {}), ([1], [0.04], []))
    assert v.analysis_role([], np.array([np.nan]), 5.0, {}) is None


@built
def test_recording_damage_has_no_false_negative():
    from tests.test_damage import broken, tiny

    rng = np.random.default_rng(248)
    frames = tiny(broken())
    assert v.damage_scan(frames, True) and len(damage.detect(frames, 30)) == 2
    for camera in (True, False):
        for _ in range(100):
            frames = rng.integers(40, 64, (9, 180, 32), np.uint8)
            frames[3:5] = rng.choice([0, 10, 30, 55])
            if rng.random() < 0.6:
                frames[5, ::10, :16] = 100
            fps = float(rng.choice(FPS))
            wanted = damage.detect(frames, fps, camera)
            possible = v.damage_scan(frames, camera)
            assert possible is not None
            same(damage.detect(frames, fps, camera) if possible else [], wanted)
            for span in wanted:
                a, b = span["frame"], span["frames"]
                assert damage.on_grid(a, a + b, fps, fps) == (a, a + b)
    assert v.damage_scan(frames[:, :, :31], True) is None


@built
def test_recording_proxy_light_bits_and_subject_loss():
    rng = np.random.default_rng(247)
    for n, h, w in [(1, 1, 1), (4, 36, 64), (129, 90, 160), (7, 27, 31)]:
        frames = list(rng.integers(0, 256, (n, h, w, 3), np.uint8))
        frames[0].fill(255)
        boxes = [None if i % 4 == 0 else [0.23, 0.4, 0.37, 0.3] for i in range(n)]
        got = v.proxy_light(frames, boxes, light._table())
        assert got is not None
        for a, b in zip(got, light._light_python(frames, boxes), strict=True):
            assert a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()
        faces = [dict(t=i / 5, box=b) for i, b in enumerate(boxes)]
        same(light.samples(iter(frames), faces, 5.0, 0.0, compiled=True), light.samples(iter(frames), faces, 5.0, 0.0))
    assert v.proxy_light(frames, [], light._table()) is None


@built
def test_recording_decisions_retry_and_bounds(monkeypatch):
    def tiny(name, data, room=0, *, samples=None):
        return native.text(name, data, 1, samples=samples)

    monkeypatch.setattr(v, "text", tiny)
    diffs = np.array([0.0, 0.08])
    same(v.analysis_role([], diffs, 5.0, {}), ([1], [0.04], []))
    signals = [(np.zeros(45), np.zeros(45))]
    same(v.sync_lags(signals, 15), [(-15, 0.0, 0.0)])
    for name in ("analysis_role", "sync_lags"):
        assert native.text(name, b"[", samples=np.zeros(1)) is None


def test_recording_library_modes(monkeypatch):
    frames = [np.zeros((10, 10, 3), np.uint8)]
    for name, fn in [
        ("analysis_role", lambda: v.analysis_role([], np.zeros(1), 5.0, {})),
        ("sync_lags", lambda: v.sync_lags([None], 15)),
        ("damage_scan", lambda: v.damage_scan(np.zeros((3, 180, 32), np.uint8), True)),
        ("proxy_light", lambda: v.proxy_light(frames, [None], light._table())),
    ]:
        modes(monkeypatch, name, fn)


def test_recording_keys_are_independent():
    from rushes.cache import fingerprint_modules

    for name in ("analyze", "ingest"):
        assert "rushes.native.recording" not in fingerprint_modules("rushes.stages." + name)


@built
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs FFmpeg")
def test_recording_artifact_and_one_document(tmp_path, ctx_factory, monkeypatch):
    from rushes.engines.face import FACE, fake_engine
    from rushes.pipeline import load_stages, run_stage
    from tests.test_analyze import _clip, _ctx

    eng = fake_engine([0.4, 0.2, 0.2, 0.3], outlier_every=7)
    monkeypatch.setitem(FACE._engines, eng.manifest.id, eng)
    path = _clip(tmp_path / "take.mp4", "testsrc2=size=320x180:rate=30", 2)
    ctx = _ctx(ctx_factory, path, 2.0, **{"face.engine": "face/fake"})
    seen = []

    def count(name, *args, **kw):
        seen.append(name)
        return native.text(name, *args, **kw)

    monkeypatch.setattr(v, "text", count)
    monkeypatch.setattr(analyze, "_load_checkpoint", lambda *_: None)
    for mode in ("off", "shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        assert run_stage(ctx, load_stages()["analyze"], force=True)
        data = ctx.w("analysis.json").read_bytes()
        if mode == "off":
            original = data
        assert data == original
    assert seen == ["analysis_role"] * 3
    assert native.differences == dict.fromkeys(["analysis_role", "damage_scan", "proxy_light"], 0.0)


def test_recording_screen_measures_once_across_zoom_retries(monkeypatch):
    from rushes import screen
    from tests.test_screen_reframe import card_canvas

    calls = []
    make = screen._region_scorer

    def counted(*args, **kwargs):
        calls.append(True)
        return make(*args, **kwargs)

    monkeypatch.setattr(screen, "_region_scorer", counted)
    monkeypatch.setattr(screen, "_content_text_height", lambda *_: (0.0137, "edge"))
    image = card_canvas()
    answer = screen.select_readable_region(
        image,
        [0, 0, 960, 540],
        1.6,
        2.5,
        output_size=(960, 540),
        boxes=[{"box": [92, 112, 25, 4], "text": "日本語"}],
        terms=["日本語"],
    )
    assert answer["zoom_evaluations"] > 2 and len(calls) == 1
