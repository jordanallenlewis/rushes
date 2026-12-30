"""Best edge on short, weightless CPU examples."""

from __future__ import annotations

import sys
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import profiles
from rushes.artifacts import read_artifact
from rushes.engines import BoundEngine, EngineCtx, EngineError
from rushes.engines import matte as mt
from rushes.engines import matte_birefnet as mb
from rushes.engines.remote import RemoteEngine
from rushes.picture.best_edge import BestEdge
from rushes.pipeline import cache_key, cancel_run, cancelled, load_stages, run_stage

from .test_matte import _ctx, _two_colour_clip, ffmpeg_only


def _alpha(rgb):
    return (rgb[..., 0] < 128).astype(np.float32)


def _silhouette(height=108, width=192):
    y, x = np.mgrid[:height, :width]
    grey = np.where(np.hypot(x - width / 2, y - height / 2) < height / 3, 40, 210)
    return np.repeat(grey[..., None], 3, axis=2).astype(np.uint8)


@pytest.mark.parametrize("shape", [(108, 192), (193, 109), (63, 63)])
def test_only_the_outline_is_inferred(shape):
    rgb = _silhouette(*shape)
    edge = BestEdge(*shape)
    seen = []

    def infer(views):
        for tile in views:
            assert np.shares_memory(tile, rgb)
            assert tile.shape == (edge.side, edge.side, 3)
            assert tile.min() < 128 < tile.max()
            seen.append(tile)
            yield mt._quant_lo(_alpha(tile))

    low = mt._quant_lo(_alpha(rgb))
    edge.refine(rgb, low, infer, lambda: None)
    assert 1 < len(seen) <= 3
    assert any(np.shares_memory(a, b) for i, a in enumerate(seen) for b in seen[:i])
    boxes = edge.previous.copy()
    edge.refine(rgb, low, infer, lambda: None)
    assert edge.previous == boxes
    for level in [0, 65535]:
        flat = np.full(shape, level, np.uint16)
        got = edge.refine(rgb, flat, lambda _: pytest.fail("no contour"), lambda: None)
        assert np.array_equal(got, flat / 65535)


def test_subject_at_the_camera_border_still_gets_a_closeup():
    rgb = np.full((96, 160, 3), 220, np.uint8)
    rgb[:, :5] = 20
    low = np.zeros((24, 40), np.uint16)
    low[:, 0] = 65535
    edge = BestEdge(*rgb.shape[:2])
    a = edge.refine(rgb, low, lambda views: (mt._quant_lo(_alpha(v)) for v in views), lambda: None)
    assert edge.previous and all(x == 0 for _, x in edge.previous)
    assert a[:, 4].min() > 0.5 > a[:, 5].max()


def test_no_square_seams(monkeypatch):
    """Deliberately offset predictions. Neither a window nor the strip boundary can draw a line."""
    rgb = np.full((260, 352, 3), 128, np.uint8)
    low = np.full(rgb.shape[:2], 30000, np.uint16)
    low[130:] += 4000
    edge = BestEdge(*low.shape)
    assert len(edge.grid) > 3

    def infer(views):
        return (np.full((64, 64), level, np.uint16) for level, _ in zip((22000, 44000, 27000), views))

    a = edge.refine(rgb, low, infer, lambda: None)
    assert a.max() - a.min() > 0.25
    assert np.abs(np.diff(a, axis=1)).max() < 0.04
    monkeypatch.setattr("rushes.picture.best_edge.STRIP", 500)
    b = BestEdge(*low.shape).refine(rgb, low, infer, lambda: None)
    np.testing.assert_allclose(a, b, atol=1 / 65535)


def test_guide_follows_the_camera_and_an_empty_closeup_cannot_erase_a_shirt():
    rgb = np.full((96, 160, 3), 220, np.uint8)
    rgb[:, :81] = 20
    low = np.zeros((24, 40), np.uint16)
    low[:, :20] = 65535

    def empty(crops):
        return (np.zeros((40, 40), np.uint16) for _ in crops)

    def refined(frame):
        return BestEdge(*rgb.shape[:2]).refine(frame, low, empty, lambda: None)

    sharp = refined(rgb)
    flat = refined(np.full_like(rgb, 128))
    assert sharp[:, 80].min() > 0.5 > flat[:, 80].max()
    assert sharp[:, 81].max() < 0.01 < flat[:, 81].min()
    assert sharp[:, :70].min() == 1 and sharp[:, 90:].max() == 0
    assert np.isfinite(sharp).all() and 0 <= sharp.min() <= sharp.max() <= 1


def test_profile_and_cache_distinguish_only_the_new_choice(ctx_factory):
    assert profiles.load("base").get("matte.params.edge") == "standard"
    assert profiles.validate(profiles.load("base", overrides=["matte.params.edge=unknown"], validate_it=False))
    assert not profiles.validate(profiles.load("base", overrides=["matte.params.edge=best"]))
    engine = BoundEngine(mb.birefnet, ("cpu",))
    st = load_stages()["matte"]
    ctx = ctx_factory(**{"matte.params.model": "portrait", "matte.enabled": True, "bokeh.enabled": True})
    results = []
    for mode in ("standard", None, "best"):
        if mode is None:
            ctx.profile.values.pop("matte.params.edge")
        else:
            ctx.profile.values["matte.params.edge"] = mode
        results.append((cache_key(ctx, st, engine_fp="same"), engine.params(ctx)))
    standard, before, best = results
    assert standard == before and "edge" not in standard[1]
    assert best[0] != before[0] and best[1] == {**before[1], "edge": "best"}
    for material in (mb._request_cache_material, mb._remote_request_cache_material):
        assert "best_edge" not in material(None, "cpu", standard[1], {})
        assert material(None, "cpu", best[1], {})["best_edge"] == mb.BEST_EDGE_VERSION


def test_best_edge_budget_at_4k(monkeypatch):
    # Only arithmetic here. Doubling the queue depths or keeping a crop per prediction can exhaust the budget.
    monkeypatch.setattr(mt, "matte_budget", lambda: mt.MATTE_FRAME_BUDGET)
    plan = mt._plan(3840, 2160, 8, 32, best=True)
    assert plan.frames * 3840 * 2160 * 3 <= plan.budget == mt.MATTE_FRAME_BUDGET
    assert plan.frames - plan.blend == mt.MIN_FRAMES and plan.blend >= 4
    monkeypatch.setattr(mt, "matte_budget", lambda: mt.MIN_FRAMES * 3840 * 2160 * 3)
    monkeypatch.setattr("rushes.hardware.mem_headroom_bytes", lambda: 0)
    with pytest.raises(EngineError, match="budget"):
        mt._plan(3840, 2160, 1, 1, best=True)


@ffmpeg_only
def test_stage_reuses_the_model_and_keeps_the_standard_range(ctx_factory, tmp_path, monkeypatch):
    """Exercise the BiRefNet preprocessing, sigmoid, range cache, temporal filter and stage artifact."""
    clip = _two_colour_clip(tmp_path / "in.mp4", 0.3)
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    calls = []

    class Session:
        def get_session_options(self):
            return None

        def get_inputs(self):
            return [SimpleNamespace(name="x", shape=[1, 3, 48, 48])]

        def get_outputs(self):
            return [SimpleNamespace(name="y")]

        def run(self, names, inputs, run_options=None):
            assert (run_options is not None) == (ctx.p("matte.params.edge") == "best")
            x = inputs["x"]
            assert x.shape == (1, 3, 48, 48)
            calls.append(x.shape)
            return [-x[:, :1] * 8]

    session = Session()
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(RunOptions=lambda: SimpleNamespace(terminate=False)))
    monkeypatch.setattr(mb, "_model", lambda _: clip)
    monkeypatch.setattr(mb, "_session", lambda *_: session)
    monkeypatch.setattr(mb.birefnet, "_probe", lambda b: b == "cpu")
    opts = {"matte.engine": "matte/birefnet", "matte.params.model": "portrait", "hardware.remote": "off"}
    ctx, _ = _ctx(ctx_factory, clip, 0.3, [(0.0, 0.2)], **opts)

    def run(edge):
        calls.clear()
        ctx.profile.values["matte.params.edge"] = edge
        assert run_stage(ctx, load_stages()["matte"], force=True)
        rec = read_artifact(ctx.w("matte.json"), "matte")["pieces"]["0000"]
        assert rec.get("edge") == ("best" if edge == "best" else None)
        return np.stack(list(mt.read_alpha(ctx.w("matte/0000.mkv"), raw=True)))

    plain = run("standard")
    whole = len(calls)
    best = run("best")
    assert whole < len(calls) <= 4 * whole
    assert best.shape == plain.shape == (6, 90, 160) and not np.array_equal(plain, best)
    assert np.array_equal(run("standard"), plain) and not calls
    assert not ctx._shared["cancel_hooks"]
    from rushes.edge_timing import advice

    assert advice(dict(variant="portrait", backend="cpu", busy=False), {})["ratio"] > 0


@pytest.mark.parametrize("cuda", [False, True])
@pytest.mark.parametrize("when", ["before", "interrupted", "completed"])
def test_cancel_stops_the_active_onnx_call(ctx_factory, monkeypatch, when, cuda):
    from rushes.hardware import _ArenaShrinkSession

    ctx = ctx_factory()
    hooks = ctx._shared.setdefault("cancel_hooks", set())

    class Options:
        terminate = False

        def add_run_config_entry(self, key, value):
            raise RuntimeError("Unsupported run option for arena shrinkage")

    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(RunOptions=Options))

    def run(names, inputs, run_options):
        assert when != "before"
        assert not run_options.terminate
        cancel_run(ctx)
        assert run_options.terminate
        if when == "completed":
            return [np.zeros((1, 1, 4, 4), np.float32)]
        raise RuntimeError("Interrupted")

    session = SimpleNamespace(get_session_options=lambda: None, run=run)
    if cuda:
        binding = SimpleNamespace(bind_cpu_input=lambda *_: None, bind_output=lambda *_: None)
        binding.copy_outputs_to_cpu = lambda: [np.zeros((1, 1, 4, 4), np.float32)]
        session.io_binding = lambda: binding
        session.run_with_iobinding = lambda b, opts: run(None, None, opts)
        session = _ArenaShrinkSession(session)
    token = mt.INFERENCE_HOOKS.set((hooks, lambda: cancelled(ctx)))
    try:
        if when == "before":  # Between the first model call and a second precision check.
            cancel_run(ctx)
        with pytest.raises(EngineError, match="cancelled"):
            mb._ort_run(session, "input", "output", _silhouette(), io_binding=cuda)
        assert not hooks
    finally:
        mt.INFERENCE_HOOKS.reset(token)


def test_worker_closeups_cannot_overwrite_the_whole_picture(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_REMOTE_TINY_FRAMES", "48")
    worker = RemoteEngine(mb.birefnet, SimpleNamespace())
    ctx = EngineCtx("remote:cuda", tmp_path, {"model": "portrait"}, lambda _: None)

    def download(req, ctx, wait_s, timings):
        # Each job supplies the same filename, opened for writing by Client.get_file.
        path = ctx.scratch / "alpha-lo.mkv"
        path.write_bytes(req.proxy.name.encode())
        return mt.MatteLowRes(path, 1)

    monkeypatch.setattr(worker, "_send_one", download)
    timing = SimpleNamespace(frames=1)
    first = worker._send(mt.MatteLowReq(tmp_path / "frame", 64, 36, 24), ctx, 0, timing)
    whole = first.alpha.replace(tmp_path / "whole.mkv")
    close = worker._send(mt.MatteLowReq(tmp_path / "crop", 64, 64, 24), ctx, 0, timing)
    assert close.alpha.read_bytes() == b"crop"
    assert whole.read_bytes() == b"frame"


@ffmpeg_only
def test_incompatible_fallback_cannot_pass_for_best_edge(ctx_factory, tmp_path, monkeypatch):
    from rushes.stages.matte import matte

    monkeypatch.setitem(mt.MATTE._engines, "matte/fake", mt.fake_engine())
    clip = _two_colour_clip(tmp_path / "in.mp4", 0.3)
    ctx, _ = _ctx(ctx_factory, clip, 0.3, [(0.0, 0.2)], **{"matte.params.edge": "best"})
    with pytest.raises(EngineError, match="needs BiRefNet"):
        matte(ctx)


@ffmpeg_only
def test_stop_during_first_closeup_runs_no_more_models(tmp_path):
    frame = _silhouette()
    clip = tmp_path / "moving.mkv"
    mt.write_rgb(clip, [frame] * 4, 24)
    calls = []

    def infer(rgb):
        calls.append(rgb.shape)
        return _alpha(rgb)

    ctx = EngineCtx("cpu", tmp_path, {"edge": "best"}, lambda _: None, cancelled=lambda: len(calls) >= 2)
    with pytest.raises(EngineError, match="cancelled"):
        mt.run_matte(mt.MatteReq(clip, 0, 4, 24), ctx, infer, 64)
    assert calls == [frame.shape, (72, 72, 3)]


@ffmpeg_only
def test_stop_at_the_last_preview_does_not_publish_a_cancelled_range(tmp_path, monkeypatch):
    clip = tmp_path / "still.mkv"
    mt.write_rgb(clip, [_silhouette()], 24)
    shown = []
    monkeypatch.setattr(mt, "tick", lambda done, **kw: shown.append(done))
    ctx = EngineCtx("cpu", tmp_path, {"edge": "best"}, lambda _: None, cancelled=lambda: bool(shown))
    with pytest.raises(EngineError, match="cancelled"):
        mt.run_matte(mt.MatteReq(clip, 0, 1, 24), ctx, _alpha, 64)
    assert shown == [1]


def test_movement_refreshes_the_closeups_even_when_the_same_squares_still_fit():
    rgb = _silhouette()
    low = mt._quant_lo(_alpha(rgb))
    edge = BestEdge(*low.shape)
    calls = []

    def infer(views):
        calls.append(len(views))
        return (mt._quant_lo(_alpha(v)) for v in views)

    for change in [0, 1, 80]:
        frame = rgb.copy()
        frame[30:45, 90:105] += change
        edge.refine(frame, low, infer, lambda: None, guide=mt.luma(frame), refresh=False)
    assert len(calls) == 2


def test_zero_temporal_keeps_each_key_pictures_own_edge(tmp_path, monkeypatch):
    # Both pictures are keys at any stride. A slight change at the boundary leaves the same squares selected.
    first = np.full((96, 160, 3), 210, np.uint8)
    first[:, :76] = 40
    first[:, 76:80] = 127
    last = first.copy()
    last[:, 76:80] = 131
    monkeypatch.setattr(mt, "display_size", lambda _: (160, 96))
    monkeypatch.setattr(mt, "decode_range", lambda *a, **kw: iter((first, last)))

    def infer(rgb):
        red = rgb[..., 0]
        return np.interp(red, [40, 127, 131, 210], [1, 0.52, 0.88, 0]).astype(np.float32)

    def run(stride):
        masks = []

        def write(path, frames, *args, **kwargs):
            masks.extend(frames)
            return len(masks)

        monkeypatch.setattr(mt, "write_alpha", write)
        ctx = EngineCtx("cpu", tmp_path, {"edge": "best", "temporal": 0}, lambda _: None, threads=1)
        mt.run_matte(mt.MatteReq(tmp_path / "clip", 0, 2, 24, stride=stride), ctx, infer, 160)
        return masks

    every = run(1)
    assert every[1][45, 77] > every[0][45, 77]
    np.testing.assert_array_equal(run(3), every)


@ffmpeg_only
def test_stride_reuses_still_closeups_only_until_the_next_key_picture(tmp_path):
    rgb = _silhouette()
    clip = tmp_path / "still.mkv"
    mt.write_rgb(clip, [rgb] * 10, 24)
    calls = []

    def infer(x):
        calls.append(x.shape)
        return _alpha(x)

    ctx = EngineCtx("cpu", tmp_path, {"edge": "best"}, lambda _: None)
    res = mt.run_matte(mt.MatteReq(clip, 0, 10, 24, stride=3), ctx, infer, 64, lambda w, h: (64, 64))
    masks = list(mt.read_alpha(res.alpha, raw=True))
    assert len(masks) == 10 and all(np.array_equal(masks[0], a) for a in masks)
    assert 4 < len(calls) <= 4 * 4  # four whole pictures and at most three close-ups each


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 3])
def test_worker_sees_only_small_proxies_and_matches_local_even_with_motion(tmp_path, monkeypatch, stride):
    frame = _silhouette()
    clip = tmp_path / "motion.mkv"
    mt.write_rgb(clip, [frame, frame, np.roll(frame, 35, axis=1)], 24)
    req = mt.MatteReq(clip, 0, 3, 24, stride=stride)
    ctx = EngineCtx("cpu", tmp_path, {"edge": "best"}, lambda _: None, threads=2)
    calls = []

    def size(w, h):
        return (64, 64)

    def send(low, wire, wait_s, timings):
        assert "edge" not in wire.params
        assert low.proxy != clip and mt.display_size(low.proxy) == (64, 64)
        calls.append((low.width, low.height))
        return mt.run_matte_low(low, ctx, _alpha, (64, 64))

    local = mt.run_matte(req, ctx, _alpha, 64, size)
    expected = list(mt.read_alpha(local.alpha, raw=True))
    worker = RemoteEngine(mb.birefnet, SimpleNamespace())
    monkeypatch.setattr(worker, "cache_material", lambda backend: {})
    monkeypatch.setitem(mb.INPUT_SIZE, "portrait", 64)
    monkeypatch.setattr(worker, "_send", send)
    context = replace(ctx, backend="remote:cuda", params={"edge": "best", "model": "portrait", "precision": "fp32"})
    remote = worker._run_remote(req, context, 0)
    got = list(mt.read_alpha(remote.alpha, raw=True))
    assert len(got) == 3 and calls.count((64, 64)) == (3 if stride == 1 else 2)
    assert np.array_equal(expected, got)
    assert got[0][54, 74] > 65000 and got[-1][54, 74] < 100
    assert got[0][54, 150] < 100 and got[-1][54, 150] > 65000
