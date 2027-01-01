"""Thumbnail picking speed: one sequential decode for many frames, the same pixels and picks as one seek per frame."""

from __future__ import annotations

import subprocess
from fractions import Fraction

import numpy as np
import pytest

from .test_thumbs import _analysis, _row, ffmpeg_only


def _full_frame_hand(rgb: np.ndarray, box: list[float] | None) -> float:
    """Cheap skin-area cue for a hand entering the chin/neck region from below or either side."""
    import cv2

    if not box or len(box) < 4:
        return 0.0
    x0, y0, x1, y1 = (float(value) for value in box[:4])
    width, height = x1 - x0, y1 - y0
    if width <= 1 or height <= 1:
        return 0.0
    H, W = rgb.shape[:2]
    left, right = max(0, round(x0 - width)), min(W, round(x1 + width))
    top, bottom = max(0, round(y0 + 0.50 * height)), min(H, round(y1 + 1.25 * height))
    if right <= left or bottom <= top:
        return 0.0
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    skin = (ycc[..., 1] > 133) & (ycc[..., 1] < 180) & (ycc[..., 2] > 77) & (ycc[..., 2] < 135) & (ycc[..., 0] > 45)
    yy, xx = np.mgrid[:H, :W]
    face = ((xx - (x0 + x1) / 2) / max(width * 0.62, 1)) ** 2 + ((yy - (y0 + y1) / 2) / max(height * 0.62, 1)) ** 2 <= 1
    neck = (xx > x0 + 0.31 * width) & (xx < x1 - 0.31 * width) & (yy >= y1) & (yy < y1 + 0.65 * height)
    region = np.zeros((H, W), bool)
    region[top:bottom, left:right] = True
    candidate = (skin & region & ~face & ~neck).astype(np.uint8)
    candidate = cv2.morphologyEx(candidate, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(candidate, connectivity=8)
    area = 0
    for index in range(1, count):
        x, y, w, _h, pixels = stats[index]
        enters = x <= x0 or x + w >= x1 or y <= y1 + 0.25 * height
        if enters and pixels >= 0.008 * width * height:
            area += int(pixels)
    return float(np.clip(area / max(width * height, 1), 0, 1))


def test_hand_occluder_crop_matches_the_full_frame():
    from rushes.thumbs.pick import hand_occluder

    rng = np.random.default_rng(563)
    rgb = rng.integers(0, 256, (97, 262, 3), np.uint8)[::-1, ::2]
    # Two-pixel strips survive the opening at a frame edge, but must disappear at a crop edge.
    rgb[40:60, :2] = rgb[40:60, 20:22] = rgb[40:60, -2:] = [195, 126, 94]
    rgb[51:66, 72:80] = rgb[-2:, 30:42] = [195, 126, 94]
    boxes = [[40, 20, 60, 50], [12, 25, 37, 48], [95, 40, 118, 60], [55.5, -5.1, 73.2, 33.9]]
    for _ in range(60):
        x, y = rng.uniform(-15, 110, 2)
        w, h = rng.uniform(2, 49, 2)
        boxes.append([x, y, x + w, y + h])
    for box in [None, [], [4, 3, 4, 5], *boxes]:
        assert hand_occluder(rgb, box).hex() == _full_frame_hand(rgb, box).hex(), box


def test_cheap_preselection_is_deterministic_and_bounded_per_group():
    from collections import Counter

    from rushes.thumbs.pick import select_cheap_candidates

    rows = [
        {
            "t": i / 10,
            "shot": i // 8,
            "sentence": i // 5,
            "sharpness": 100 - i,
            "motion": i % 4,
            "cheap_score": 100 - i,
        }
        for i in range(80)
    ]
    one = select_cheap_candidates(rows, 17)
    two = select_cheap_candidates(list(reversed(rows)), 17)
    assert [r["t"] for r in one] == [r["t"] for r in two]
    assert len(one) <= 17
    assert max(Counter(r["shot"] for r in one).values()) <= 3
    assert max(Counter(r["sentence"] for r in one).values()) <= 3


def test_cheap_preselection_fills_the_pool_on_a_one_shot_take_and_covers_the_whole_take():
    """A single-shot interview must not be cut to three frames, and a brief moment must not fall outside the pool because
    the sharpest frames of the take were elsewhere (a smile lasts a second or two)."""
    from rushes.thumbs.pick import select_cheap_candidates

    rows = [
        {"t": i / 10, "shot": 0, "sentence": i // 40, "sharpness": 100 - i / 10, "motion": 0, "cheap_score": 100 - i / 10}
        for i in range(600)  # 60 s, sharpest at the start, one shot
    ]
    got = select_cheap_candidates(rows, 60)
    assert len(got) == 60
    ts = sorted(r["t"] for r in got)
    assert max(b - a for a, b in zip(ts, ts[1:])) <= 2.1, ts  # no stretch of the take longer than ~2 slices is skipped
    assert ts[-1] > 55


def _ntsc_clip(tmp_path, seconds: int = 6, gop: int = 59):  # noqa: ANN001, ANN202
    """A 29.97 fps H.264 clip with B-frames and a long GOP (like a camera file): every frame looks different."""
    rush = tmp_path / "ntsc.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30000/1001:duration={seconds}"]
        + ["-c:v", "libx264", "-g", str(gop), "-bf", "2", "-pix_fmt", "yuv420p", rush],
        check=True,
    )
    return rush


@ffmpeg_only
def test_grab_many_returns_exactly_the_frames_one_seek_each_returns(tmp_path):
    from rushes.thumbs.pick import grab_many, grab_rgb

    rush = _ntsc_clip(tmp_path)
    f = Fraction(1001, 30000)
    exact = [float(k * f) for k in (1, 30, 59, 60, 61, 119)]  # on a frame boundary, at and around keyframes
    times = [0.0, 0.01, 1.0, 1.001, 2.5, 3.3337, 4.9999, 5.85, *exact, *(t + 0.0004 for t in exact), *(t - 0.0004 for t in exact)]
    got: dict[float, np.ndarray] = {}
    for ts, rgb in grab_many(rush, times, w=320):
        assert rgb is not None
        for t in ts:
            got[t] = rgb
    assert sorted(got) == sorted({round(t, 3) for t in times})
    for t, rgb in got.items():
        one = grab_rgb(rush, t, 320)
        assert one is not None and one.shape == rgb.shape
        assert np.array_equal(one, rgb), t


@ffmpeg_only
@pytest.mark.parametrize("fps", ["30000/1001", "25"])
def test_a_few_frames_late_in_the_rush_are_read_from_a_seek_and_are_the_same_frames(tmp_path, monkeypatch, fps):
    """A refinement pass of four frames decoded a minute of 4K from the start: half a minute, up to seven times a take."""
    import subprocess as sp

    from rushes.thumbs import pick as P

    rush = tmp_path / "long.mp4"
    source = f"testsrc2=s=160x90:r={fps}:d=30,format=yuv420p"
    sp.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-g", "60", "-y", str(rush)], check=True)
    commands: list[list[str]] = []
    popen = sp.Popen

    def spy(cmd, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if cmd[0] == "ffmpeg" and "image2pipe" in cmd and "ppm" in cmd:
            commands.append(cmd)
        return popen(cmd, *a, **k)

    monkeypatch.setattr(P.subprocess, "Popen", spy)
    times = [1.0, 1.1, 12.345, 12.4, 12.41, 27.0, 27.51]
    got = {t: rgb for ts, rgb in P.grab_many(rush, times, w=160) for t in ts}
    assert [("-ss" in c) for c in commands] == [True] * 3 and sorted(got) == times
    for t in times:
        assert np.array_equal(got[t], P.grab_rgb(rush, t, 160)), t


@ffmpeg_only
def test_grab_many_reads_hundreds_of_scattered_frames_in_one_decode(tmp_path, monkeypatch):
    """A real pick asks for ~1200 scattered frames: the selection must stay one decode (ffmpeg refuses a flat sum of a
    few hundred terms, which silently fell back to one seek per frame)."""
    from rushes.thumbs import pick as P

    rush = _ntsc_clip(tmp_path, seconds=14)
    fps = Fraction(30000, 1001)
    times = [float(k / fps) + 0.001 for k in range(0, 410, 2)]  # 205 separate frames, no two adjacent
    seeks = []
    monkeypatch.setattr(P, "grab_rgb", lambda *a, **k: seeks.append(a[1]))
    got = list(P.grab_many(rush, times, w=64))
    assert not seeks, f"{len(seeks)} frames fell back to a seek"
    assert len(got) == len(times) and all(rgb is not None for _, rgb in got)


@ffmpeg_only
def test_grab_many_past_the_end_falls_back_to_a_seek(tmp_path):
    from rushes.thumbs.pick import grab_many

    rush = _ntsc_clip(tmp_path, seconds=2)
    out = dict((tuple(ts), rgb) for ts, rgb in grab_many(rush, [0.5, 1.0, 30.0], w=160))
    assert out[(0.5,)] is not None and out[(1.0,)] is not None
    assert out[(30.0,)] is None  # nothing there: what one seek gives


@ffmpeg_only
def test_picker_decodes_the_rush_in_a_few_passes_not_one_seek_per_frame(tmp_path, monkeypatch):
    """The candidate pool of a talking-head take is hundreds of frames (dense pause search, nudges, refinement); each
    ``grab_rgb`` seek decodes a whole GOP, which made thumbnails take 20+ minutes on a 4K minute. The picker now reads
    its frames in batches; the picks stay those of the per-frame path."""
    from rushes.thumbs import pick as P

    rush = _ntsc_clip(tmp_path, seconds=12)
    rows = [_row(i / 2, 0.1, 0.02) for i in range(24)]
    words = [{"w": f"w{i}{'.' if i % 3 == 2 else ''}", "t0": i * 0.8, "t1": i * 0.8 + 0.6} for i in range(14)]

    def measure(t, rgb):  # noqa: ANN001, ANN202 - a pixel-driven measure: the picks depend on the frames read
        v = float(rgb[::8, ::8].mean()) / 255.0
        return {"ear": 0.25 + 0.1 * v, "mar": 0.03 + 0.02 * v, "smile": v, "pucker": 0.0}

    single = P.grab_rgb
    calls = {"seek": 0, "batch": 0}

    def counted(*a, **k):  # noqa: ANN002, ANN003, ANN202
        calls["seek"] += 1
        return single(*a, **k)

    many = P.grab_many

    def batched(*a, **k):  # noqa: ANN002, ANN003, ANN202
        calls["batch"] += 1
        return many(*a, **k)

    monkeypatch.setattr(P, "grab_rgb", counted)
    monkeypatch.setattr(P, "grab_many", batched)
    fast = P.pick_frame_scores(_analysis(rows), rush, 3, words=words, measure=measure)
    assert calls["batch"] >= 1 and calls["seek"] <= 2, calls  # a seek only for what the batches did not cover
    monkeypatch.setattr(
        P, "grab_many", lambda src, times, w=P.MEASURE_W, threads=0, **_k: ([[t], single(src, t, w)] for t in times)
    )
    slow = P.pick_frame_scores(_analysis(rows), rush, 3, words=words, measure=measure)
    assert [r["t"] for r in fast] == [r["t"] for r in slow]
    assert [r["total"] for r in fast] == pytest.approx([r["total"] for r in slow])


@ffmpeg_only
def test_picker_hard_filters_cropped_heads_before_expression_ranking(tmp_path, monkeypatch):
    from rushes.thumbs import pick as P

    rush = _ntsc_clip(tmp_path, seconds=10)
    messages = []
    monkeypatch.setattr(P, "log", messages.append)
    cropped = [_row(i / 2, 0.0, 0.0, box=(0.2, 0.06, 0.3, 0.3)) for i in range(8)]
    whole = [_row(4 + i / 2, 0.0, 0.0, box=(0.2, 0.25, 0.3, 0.3)) for i in range(12)]

    def measure(t, rgb):  # noqa: ANN001, ANN202
        del rgb
        return {"ear": 0.3, "mar": 0.04, "smile": 1.0 if t < 4 else 0.2, "pucker": 0.0}

    picks = P.pick_frame_scores(_analysis([*cropped, *whole]), rush, 3, measure=measure)
    assert picks and all(pick["t"] >= 4 for pick in picks)
    assert all("head_cropped" not in pick for pick in picks)
    assert "thumbnails: 12 of 20 frames pass the whole-head filter" in messages


@ffmpeg_only
def test_picker_marks_every_fallback_when_no_whole_head_frame_passes(tmp_path, monkeypatch):
    from rushes.thumbs import pick as P

    rush = _ntsc_clip(tmp_path, seconds=6)
    messages = []
    monkeypatch.setattr(P, "log", messages.append)
    rows = [_row(i / 2, 0.0, 0.0, box=(-0.02, 0.01, 0.3, 0.3)) for i in range(12)]

    def measure(_t, _rgb):  # noqa: ANN001, ANN202
        return {"ear": 0.3, "mar": 0.04, "smile": 0.4, "pucker": 0.0}

    picks = P.pick_frame_scores(_analysis(rows), rush, 3, measure=measure)
    assert picks and all(pick.get("head_cropped") is True for pick in picks)
    assert "relaxed whole-head filter to step 1" in "\n".join(messages)
    assert "relaxed whole-head filter to step 4" in "\n".join(messages)


@ffmpeg_only
def test_cutout_gives_the_matte_engine_the_stage_threads(tmp_path):
    """The cut-out's local matte ran with one thread (``EngineCtx`` default): over a minute per 4K BiRefNet still."""
    from PIL import Image

    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.engines.ports import BoundEngine
    from rushes.thumbs.cutout import cutout

    frame = tmp_path / "frame.png"
    Image.new("RGB", (320, 180), (90, 120, 150)).save(frame)
    eng = fake_matte("disc", id="matte/fake-thumbs-threads")
    seen = []
    run = eng.run

    def spy(req, ectx):  # noqa: ANN001, ANN202
        seen.append(ectx.threads)
        return run(req, ectx)

    eng.run = spy
    MATTE.register(eng)
    try:
        cutout(frame, BoundEngine(eng, ("cpu",)), threads=7)
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    assert seen == [7]


@ffmpeg_only
def test_cutouts_batch_n_slots_into_one_matte_call(tmp_path):
    from PIL import Image

    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.engines.ports import BoundEngine
    from rushes.thumbs.cutout import cutouts

    frames = []
    for i in range(4):
        frame = tmp_path / f"frame-{i}.png"
        Image.new("RGB", (320, 180), (60 + i * 10, 100, 140)).save(frame)
        frames.append(frame)
    eng = fake_matte("disc", id="matte/fake-thumbs-batch")
    called = []
    run = eng.run

    def spy(req, ectx):  # noqa: ANN001, ANN202
        called.append((req.f0, req.f1))
        return run(req, ectx)

    eng.run = spy
    MATTE.register(eng)
    try:
        got = cutouts(frames, BoundEngine(eng, ("cpu",)))
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    assert called == [(0, 4)]
    assert len(got) == 4 and all(path.is_file() for path, _info in got)


@ffmpeg_only
def test_thumbnail_cutout_keeps_full_source_person_instead_of_head_crop(tmp_path):
    from PIL import Image, ImageDraw

    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.engines.ports import BoundEngine
    from rushes.thumbs.cutout import cutout

    frame = tmp_path / "person.png"
    image = Image.new("RGB", (640, 360), (180, 190, 200))
    draw = ImageDraw.Draw(image)
    draw.ellipse((270, 35, 370, 145), fill=(165, 105, 80))
    draw.rounded_rectangle((145, 125, 495, 360), radius=70, fill=(30, 45, 65))
    image.save(frame)
    eng = fake_matte("disc", id="matte/fake-thumbs-full-person")
    MATTE.register(eng)
    try:
        path, info = cutout(
            frame,
            BoundEngine(eng, ("cpu",)),
            face_box=[270, 45, 100, 100],
            head_crop=True,
        )
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    assert Image.open(path).size == image.size
    assert info["source_size"] == [640, 360]
    assert info["original_source_size"] == [640, 360]
    assert info["head_crop"] is None


@ffmpeg_only
def test_picker_expands_the_reduced_pool_on_the_relax_path(tmp_path, monkeypatch):
    from rushes.thumbs import pick as P

    rush = _ntsc_clip(tmp_path, seconds=18)
    rows = [_row(i / 2, 0.1, 0.02, box=(0.2, 0.1, 0.6, 0.8)) for i in range(36)]
    initial = [(1.0, t) for t in (0.5, 3.0, 5.5)]
    later = [(1.0, t) for t in (9.0, 11.5, 14.0)]
    monkeypatch.setattr(P, "cheap_preselect", lambda *a, **k: (initial, later))

    def measure(t, rgb):  # noqa: ANN001, ANN202
        return {"ear": 0.3, "mar": 0.04, "smile": 0.0, "pucker": 0.5 if t < 8 else 0.0}

    picks = P.pick_frame_scores(_analysis(rows), rush, 3, measure=measure, need=3, max_candidates=3)
    assert len(picks) == 3
    assert all(p["t"] >= 8 and p["relax_step"] > 0 for p in picks)


@ffmpeg_only
def test_thumbnails_stage_reports_progress_through_its_phases(ctx_factory, tmp_path):
    """The stage was silent for 20+ minutes (a stall alarm): it now reports progress while picking frames and for
    every slot attempt, the fraction never running backwards, with an estimate of the time left."""
    import io
    import json

    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.events import Events, check_sequence
    from rushes.pipeline import load_stages, run_stage

    from .test_thumbs import _stage_ctx

    eng = fake_matte("disc", id="matte/fake-progress")
    MATTE.register(eng)
    try:
        ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"matte.engine": "matte/fake-progress"})
        buf = io.StringIO()
        ctx.events = Events(sinks=[buf], throttle_s=0.0, work_file=False)
        ctx.events.start_run(ctx.outdir, ["thumbnails"], take=str(ctx.take), profile="t")
        assert run_stage(ctx, load_stages()["thumbnails"])
        ctx.events.end_run(True, None)
    finally:
        MATTE._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    evs = [json.loads(x) for x in buf.getvalue().splitlines()]
    assert check_sequence(evs) == []
    prog = [e for e in evs if e["type"] == "progress" and e.get("stage") == "thumbnails"]
    fr = [e["fraction"] for e in prog]
    assert len(prog) >= 5 and fr == sorted(fr) and fr[-1] > 0.5, fr
    msgs = [e.get("message") or "" for e in prog]
    assert any("candidate frames" in m for m in msgs) and any(m.startswith("thumbnail ") for m in msgs), msgs
    assert any(e.get("eta_s") is not None for e in prog)
    raw = json.loads(ctx.o("thumbnails.json").read_text())
    assert raw["lane"] == "cpu"
    assert set(raw["timings"]) == {"pick", "score", "cutout", "render"}
    assert {"cheap", "measure", "matte", "finish", "compose"} <= raw["steps"].keys()
    assert raw["steps"]["matte"] > 0
    assert all(v >= 0 for v in raw["timings"].values())
    done = [e for e in evs if e["type"] == "done" and e.get("stage") == "thumbnails"]
    assert done and done[-1]["lane"] == "cpu"


@ffmpeg_only
def test_picker_marks_only_expression_separated_picks_as_distinct(tmp_path):
    """Review F1: the fill pass keeps frames apart only in time, so only first-pass picks say their expression was
    measured apart (``expression_distinct``); the stage still checks the picture of the others."""
    from rushes.thumbs import pick as P

    rush = _ntsc_clip(tmp_path, seconds=10)
    rows = [_row(i / 2, 0.0, 0.0, box=(0.2, 0.25, 0.3, 0.3)) for i in range(20)]

    def same(_t, _rgb):  # noqa: ANN001, ANN202
        return {"ear": 0.3, "mar": 0.04, "smile": 0.4, "pucker": 0.0}

    picks = P.pick_frame_scores(_analysis(rows), rush, 3, measure=same)
    assert len(picks) == 3
    assert [pick["expression_distinct"] for pick in picks] == [True, False, False]

    def varied(t, _rgb):  # noqa: ANN001, ANN202
        return {"ear": 0.3, "mar": 0.04, "smile": [0.0, 0.5, 1.0][min(2, int(t // 3.4))], "pucker": 0.0}

    picks = P.pick_frame_scores(_analysis(rows), rush, 3, measure=varied)
    assert len(picks) == 3 and all(pick["expression_distinct"] for pick in picks)


def test_picker_uses_the_hardware_decoder_for_both_sizes(tmp_path, monkeypatch):
    from rushes.thumbs import pick

    decoded = []
    rgb = np.random.default_rng(0).integers(0, 256, (90, 160, 3), dtype=np.uint8)

    def grab(_src, times, w, threads, decode_args=None, work_height=0):
        decoded.append((w, decode_args))
        for t in sorted(set(times)):
            yield [t], rgb

    monkeypatch.setattr(pick, "grab_many", grab)
    monkeypatch.setattr(pick, "_cfr", lambda _: Fraction(5))
    rows = [_row(i / 2, 0, 0) for i in range(60)]
    args = ["-hwaccel", "cuda"]
    steps = {}
    picks = pick.pick_frame_scores(
        _analysis(rows),
        tmp_path / "take",
        3,
        measure=lambda t, _rgb: {"ear": 0.3, "mar": 0.04, "smile": 0.4, "pucker": 0.0},
        decode_args=args,
        steps_s=steps,
    )
    assert len(picks) == 3
    assert {w for w, _ in decoded} == {pick.PRESELECT_W, pick.MEASURE_W}
    assert all(used == args for _, used in decoded)
    assert steps.keys() == {"cheap", "measure"}


@ffmpeg_only
def test_cache_batches_only_unique_misses_in_slot_order(tmp_path):
    from PIL import Image

    from rushes.engines.matte import fake_engine
    from rushes.engines.ports import BoundEngine
    from rushes.thumbs.cutout import cached_cutouts

    frames = [tmp_path / f"{i}.png" for i in range(3)]
    for i, path in enumerate(frames):
        Image.new("RGB", (160, 90), (50 * i, 70, 90)).save(path)
    engine = fake_engine("disc", id="matte/fake-cache")
    bound = BoundEngine(engine, ("cpu",))
    calls = []
    run = engine.run

    def spy(req, ctx):
        calls.append(req.f1)
        return run(req, ctx)

    engine.run = spy
    cache = tmp_path / "cache"
    box = [40, 15, 30, 30]
    first = cached_cutouts([frames[1]], bound, cache, face_boxes=[box], head_crop=True)
    results = cached_cutouts([*frames, frames[0]], bound, cache, face_boxes=[box] * 4, head_crop=True)
    assert calls == [1, 2]
    assert results[1][0] == first[0][0]
    assert results[0][0] == results[3][0] != results[2][0]
    assert [info["cache"] for _, info in results] == ["miss", "hit", "miss", "hit"]


def test_rejected_duplicate_never_decodes_full_size(tmp_path, monkeypatch):
    from PIL import Image

    from rushes.stages import thumbnails

    full = []

    def grab(src, t, dst, exposure, work_height=0):
        if not work_height:
            full.append(t)
        Image.new("RGB", (64, 36)).save(dst)
        return dst

    monkeypatch.setattr(thumbnails, "_grab", grab)
    rows = [{"t": 1.0}, {"t": 4.0}]
    got = thumbnails._distinct_frames(rows, tmp_path / "clip", tmp_path, 2, 10)
    assert [r["t"] for r in got] == [1.0]
    assert full == [1.0]


@ffmpeg_only
@pytest.mark.budget
def test_4k_thumbnail_budget(ctx_factory, tmp_path, monkeypatch):
    """Run with -s for a cold CPU stage breakdown. Synthetic faces and matte isolate the picture work."""
    import json
    import time

    from rushes.engines.matte import MATTE, fake_engine
    from rushes.pipeline import load_stages, run_stage
    from rushes.thumbs import pick

    from .test_thumbs import _stage_ctx

    engine = fake_engine("disc", id="matte/fake-thumbnail-bench")
    calls, measured = [], []
    run = engine.run

    def spy(req, ctx):
        calls.append(req.f1 - req.f0)
        return run(req, ctx)

    def measure(t, rgb):
        measured.append(t)
        return {"ear": 0.3, "mar": 0.04, "pucker": 0.0, "smile": float(rgb[::8, ::8].mean()) / 255}

    monkeypatch.setattr(engine, "run", spy)
    monkeypatch.setattr(pick, "default_measure", lambda: measure)
    MATTE.register(engine)
    try:
        ctx = _stage_ctx(
            ctx_factory,
            tmp_path,
            True,
            runtime=60.0,
            size=(3840, 2160),
            **{"matte.engine": engine.manifest.id, "thumbnails.min_phash_distance": 0},
        )
        stage = load_stages()["thumbnails"]
        start = time.monotonic()
        assert run_stage(ctx, stage)
        elapsed = time.monotonic() - start
    finally:
        MATTE._engines.pop(engine.manifest.id, None)  # noqa: SLF001
    raw = json.loads(ctx.o("thumbnails.json").read_text())
    print(
        json.dumps(
            {
                "seconds": elapsed,
                "measurements": len(measured),
                "batches": calls,
                "winners": [r["source_t"] for r in raw["items"]],
                **raw["timings"],
                **raw["steps"],
            }
        )
    )
    assert calls == [3]
    assert elapsed < 300
