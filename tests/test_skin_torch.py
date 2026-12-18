"""skin on PyTorch (issue 61): the GPU path computes what the NumPy reference computes, frame for frame.

Runs on PyTorch's CPU device, so CI checks the same code a CUDA, ROCm or MPS run executes."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import ndimage as ndi

torch = pytest.importorskip("torch")

from rushes.picture import skin as ref  # noqa: E402
from rushes.picture import skin_torch as gt  # noqa: E402
from rushes.stages import skin as stage  # noqa: E402

from .test_skin import FW, SIZE, _face, _landmarks  # noqa: E402

CPU = torch.device("cpu")


def _big(scale: int) -> tuple[np.ndarray, np.ndarray]:
    """The synthetic face enlarged ``scale`` times: a face over 480 px exercises the work-scale and FFT-grow paths."""
    frame = _face(seed=1)
    if scale > 1:
        frame = np.repeat(np.repeat(frame, scale, 0), scale, 1)
        frame = np.clip(frame.astype(np.int16) + np.random.default_rng(2).integers(-2, 3, frame.shape), 0, 255).astype(np.uint8)
    return frame, _landmarks() * scale


def _seg(frame: np.ndarray) -> np.ndarray:
    h, w = -(-frame.shape[0] // 4), -(-frame.shape[1] // 4)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    face = np.exp(-(((xx - w / 2) / (w / 3)) ** 2 + ((yy - h / 2) / (h / 2.5)) ** 2))
    return np.stack([face, 1 - face], -1).astype(np.float32)


@pytest.mark.parametrize("sigma", [0.7, 2.3, 5.9, 7.5, 31.0])
def test_filters_match_scipy(sigma):
    x = np.random.default_rng(0).random((3, 41, 57)).astype(np.float32)
    t = torch.from_numpy(x)
    assert np.allclose(gt.gaussian(t, sigma).numpy(), ndi.gaussian_filter(x, (0, sigma, sigma), mode="reflect"), atol=2e-6)
    assert np.allclose(gt.blur(t, sigma).numpy(), np.moveaxis(ref._blur(np.moveaxis(x, 0, -1), sigma), -1, 0), atol=2e-5)
    k = 2 * int(sigma) + 1
    assert np.allclose(gt.uniform(t, k).numpy(), ndi.uniform_filter(x, (1, k, k), mode="reflect"), atol=2e-6)
    assert np.allclose(gt.laplace(t[0]).numpy(), ndi.laplace(x[0]), atol=2e-6)
    assert np.allclose(
        gt.gaussian(t, sigma, "constant").numpy(), ndi.gaussian_filter(x, (0, sigma, sigma), mode="constant"), atol=2e-6
    )


@pytest.mark.parametrize("r", [0.3, 2.5, 7.9, 23.4, 41.2])
def test_grow_is_the_euclidean_distance_grow(r):
    m = np.zeros((90, 70), np.float32)
    m[30:50, 20:25] = 1
    m[70, 60] = 1
    assert np.array_equal(gt.grow(torch.from_numpy(m), r).numpy(), ref._grow(m, r))


@pytest.mark.parametrize("r", [0.7, 2.5, 7.9, 33.2, 41.2, 60.0])
def test_grow_without_fft_is_the_euclidean_distance_grow(monkeypatch, r):
    """Wide grows on a device without FFT kernels (Apple MPS before torch 2.3) take the disc-row path: the same
    pixels as the NumPy reference, here forced on PyTorch's CPU, with the FFT made unavailable."""
    m = np.zeros((150, 130), np.float32)
    m[60:80, 40:45] = 1
    m[140, 120] = 1
    m[0, 0] = 1
    monkeypatch.setattr(gt, "FFT_DEVICES", ())

    def no_fft(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise NotImplementedError("no FFT on this device")

    monkeypatch.setattr(torch.fft, "rfft2", no_fft)
    want = ref._grow(m, r)
    assert np.array_equal(gt.grow(torch.from_numpy(m), r).numpy(), want)
    assert np.array_equal((gt._grow_rows(torch.from_numpy(m > 0.5).float(), r) > 0.5).numpy(), want)


def test_quantile_and_gradient_match_numpy():
    x = np.random.default_rng(3).random((17, 23)).astype(np.float32)
    t = torch.from_numpy(x)
    assert gt._quantile(t, 0.5) == pytest.approx(float(np.median(x)), abs=1e-7)
    assert gt._quantile(t, 0.99) == pytest.approx(float(np.percentile(x, 99)), abs=1e-6)
    gy, gx = gt._gradient(t)
    ry, rx = np.gradient(x)
    assert np.allclose(gy.numpy(), ry) and np.allclose(gx.numpy(), rx)
    assert gt._edge_width(torch.from_numpy(np.dstack([x, x]).transpose(2, 0, 1).copy())) == pytest.approx(
        ref.mask_edge_width(np.dstack([x, x])), rel=1e-5
    )


def test_warp_prev_matches_map_coordinates():
    rng = np.random.default_rng(4)
    prev = rng.random((40, 50, 3)).astype(np.float32)
    pts = _landmarks()
    moved = pts + np.array([1.7, -0.6], np.float32)
    box, pbox = (95, 100, 140, 150), (90, 95, 140, 135)
    want = stage.warp_prev(prev, pbox, pts, box, moved)
    got = gt.warp_prev(torch.from_numpy(prev.transpose(2, 0, 1).copy()), pbox, pts, box, moved).numpy().transpose(1, 2, 0)
    assert np.abs(got - want).max() < 1e-4


@pytest.mark.parametrize(("scale", "beard"), [(1, False), (1, True), (5, False)])
def test_mask_and_retouch_match_the_numpy_reference_over_frames(scale, beard):
    """Three frames with motion, the segmenter map and the temporal blends: mask, change layer, carry, the retouched
    pixels (within one dithered code on a handful of pixels), the YUV splice and every gate measurement."""
    frame0, lm0 = _big(scale)
    H, W = frame0.shape[:2]
    eng = gt.SkinTorch(CPU, (W, H), 255.0)
    seg = _seg(frame0)
    meter_ref, meter_t = stage._Meter(255.0), gt.Meter(255.0)
    mprev_r = mprev_t = state_r = state_t = pts_prev = None
    yuv_np = [frame0[..., 0].copy(), frame0[::2, ::2, 1].copy(), frame0[::2, ::2, 2].copy()]
    kr, kb = 0.2126, 0.0722
    for i, shift in enumerate([(0.0, 0.0), (1.3 * scale, 0.4), (2.1 * scale, -0.5 * scale)]):
        frame = np.roll(frame0, (round(shift[1]), round(shift[0])), (0, 1))
        pts = lm0 + np.array(shift, np.float32)
        fw = ref.face_width(pts)
        m_r = ref.skin_mask(frame, pts, seg, mprev_r, protect_beard=beard)
        ft = eng.upload(frame)
        m_t = eng.mask(ft, pts, seg, mprev_t, protect_beard=beard)
        assert np.abs(m_t.numpy().transpose(1, 2, 0) - m_r).max() < 2e-4, f"mask, frame {i}"
        mprev_r, mprev_t = m_r, m_t

        p_r = ref.retouch_layer_prepare(frame, m_r, fw, 0.5, 0.7)
        p_t = eng.prepare(ft, m_t, fw, 0.5, 0.7)
        assert p_t.box == p_r.box
        assert np.abs(p_t.deltas.numpy().transpose(1, 2, 0) - p_r.deltas).max() < 2e-4, f"deltas, frame {i}"
        res_r, state_r = ref.retouch_layer_resolve(p_r, prev=stage._moved(state_r, pts, pts_prev), carry=ref.CARRY)
        res_t, state_t = eng.resolve(p_t, prev=eng.moved(state_t, pts, pts_prev), carry=ref.CARRY)
        pts_prev = pts
        out_r, layer_r, box = ref.retouch_layer_render(res_r)
        out_t, layer_t = eng.render(res_t, 0.5)
        x0, y0, x1, y1 = box
        assert np.abs(layer_t.numpy().transpose(1, 2, 0) - layer_r).max() < 0.05
        diff = np.abs(out_t.numpy().transpose(1, 2, 0) - out_r[y0:y1, x0:x1].astype(np.float32))
        assert diff.max() <= 1 and (diff > 0).mean() < 0.001, f"pixels, frame {i}"

        planes_r, keep_r = stage.splice(
            yuv_np, layer_r, box, m_r, type("C", (), {"matrix": "bt709", "src_range": "tv"})(), "yuv420p", 255.0
        )
        planes_t, keep_t = eng.splice([eng.upload(p) for p in yuv_np], layer_t, box, m_t, kr, kb, 219.0, 224.0, 255, 2, 2)
        for a, b in zip(planes_t, planes_r, strict=True):
            d = np.abs(a.numpy().astype(np.int32) - b.astype(np.int32))
            assert d.max() <= 1 and (d > 0).mean() < 0.001
        assert keep_t[0] == keep_r[0] and keep_t[2] == keep_r[2]
        assert (keep_t[1] != keep_r[1]).mean() < 1e-3 and (keep_t[3] != keep_r[3]).mean() < 1e-3

        meter_ref.add(frame, out_r, m_r, layer_r, box, pts)
        meter_t.add(ft, out_t, m_t, layer_t, box, pts)
    a, b = meter_t.result(), meter_ref.result()
    assert a.keys() == b.keys()
    for k in a:
        assert a[k] == pytest.approx(b[k], rel=0.02, abs=2e-6), k


def test_no_face_and_zero_strength_change_nothing():
    frame, lm = _big(1)
    eng = gt.SkinTorch(CPU, (SIZE, SIZE), 255.0)
    ft = eng.upload(frame)
    tiny = np.tile(lm.mean(0), (478, 1))  # a face 0 px wide: an empty mask, and half the previous one
    prev = torch.ones((2, SIZE, SIZE))
    assert float(eng.mask(ft, tiny, None, None).abs().sum()) == 0
    assert float(eng.mask(ft, tiny, None, prev).max()) == 0.5
    m = eng.mask(ft, lm, None, None)
    assert eng.render(eng.prepare(ft, m, FW, 0.0, 0.7), 0.0) == (None, None)
    meter = gt.Meter(255.0)
    meter.add(ft, None, None, None, (0, 0, 0, 0))
    assert meter.result()["change_mean"] == 0.0


def test_device_choice():
    assert gt.pick_device("cpu") is None
    expect_gpu = torch.cuda.is_available() or (getattr(torch.backends, "mps", None) and torch.backends.mps.is_available())
    assert (gt.pick_device("auto") is not None) == bool(expect_gpu)
    assert gt.pick_device("torch") is not None


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("work_height", [0, 160], ids=["source-size", "work-height"])
def test_stage_on_torch_writes_the_numpy_frames_and_records(ctx_factory, tmp_path, monkeypatch, work_height):
    """The whole stage with skin.device = torch (here PyTorch's CPU) against skin.device = cpu: every written sample
    within one code (dither rounding), source bytes kept outside the mask, the same gate measurements."""
    import shutil

    from rushes.artifacts import read_artifact
    from rushes.media import count_frames
    from rushes.pipeline import load_stages, run_stage

    from .test_skin import FakeLandmarker, _ctx, _face_clip, _yuv

    monkeypatch.setattr(stage, "open_models", lambda ctx: (FakeLandmarker, None, {"landmarker": "fake", "segmenter": None}))
    main = _face_clip(tmp_path / "take.mkv", 30, blank_from=24)  # the last frames show nobody: the no-face path
    spans = [(0.1, 0.5), (0.6, 1.0)]
    out = {}
    for device in ("cpu", "torch"):
        monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / f"cache-{device}"))
        ctx, _ = _ctx(ctx_factory, main, 1.0, spans, **{"skin.device": device, "skin.work_height": work_height})
        assert run_stage(ctx, load_stages()["skin"])
        doc = read_artifact(ctx.w("skin.json"), "skin")
        files = {f.name: _yuv(f, 0, count_frames(f)) for f in sorted(ctx.w("skin").glob("*.mkv"))}
        out[device] = (doc, files)
        shutil.rmtree(ctx.outdir)
    (doc_c, files_c), (doc_t, files_t) = out["cpu"], out["torch"]
    assert doc_c["device"] == "cpu" and doc_t["device"] == "torch:cpu"
    assert files_c.keys() == files_t.keys() and files_c
    for name in files_c:
        d = np.abs(files_c[name].astype(np.int16) - files_t[name].astype(np.int16))
        assert d.max() <= 1 and (d > 0).mean() < 0.001, name
    for key, rec in doc_c["pieces"].items():
        got = doc_t["pieces"][key]
        assert got["face_frames"] == rec["face_frames"] and got["outside_changed"] == rec["outside_changed"] == 0
        for k in ("change_mean", "texture", "texture_kept", "mask_softness", "patch_gradient", "shimmer"):
            assert got[k] == pytest.approx(rec[k], rel=0.02, abs=2e-6), (key, k)


def test_skin_device_setting(monkeypatch):
    import importlib.util

    assert stage.skin_device("cpu") == (None, "cpu")
    assert stage.skin_device("auto", accel="cpu") == (None, "cpu")
    dev, name = stage.skin_device("torch")
    assert dev is not None and name == f"torch:{dev.type}"
    monkeypatch.setattr(gt, "pick_device", lambda setting: None)
    assert stage.skin_device("auto") == (None, "cpu")
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: None if n == "torch" else real(n, *a))
    assert stage.skin_device("auto") == (None, "cpu")
    with pytest.raises(stage.StageFailed, match="needs PyTorch"):
        stage.skin_device("torch")


def test_cached_device_tensors_are_kept_per_queue(monkeypatch):
    """The small cached tensors (reflect indices, the Laplace kernel) are made per queue: pieces on CUDA streams of
    their own never read one made on another stream (streams do not order each other)."""
    import threading

    local = threading.local()
    monkeypatch.setattr(gt, "_queue", lambda device: getattr(local, "q", 0))
    gt._reflect_index_on.cache_clear()
    gt._laplace_kernel_on.cache_clear()
    a = gt._reflect_index(17, 4, CPU)
    assert gt._reflect_index(17, 4, CPU) is a and gt._laplace_kernel(CPU) is gt._laplace_kernel(CPU)
    got = {}

    def other() -> None:
        local.q = 7
        got["idx"], got["lap"] = gt._reflect_index(17, 4, CPU), gt._laplace_kernel(CPU)

    t = threading.Thread(target=other)
    t.start()
    t.join()
    assert got["idx"] is not a and torch.equal(got["idx"], a)
    assert got["lap"] is not gt._laplace_kernel(CPU) and torch.equal(got["lap"], gt._laplace_kernel(CPU))


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize(
    "device", ["torch", pytest.param("cuda", marks=pytest.mark.skipif(not torch.cuda.is_available(), reason="needs CUDA"))]
)
def test_pieces_retouched_at_once_match_the_numpy_frames(ctx_factory, tmp_path, monkeypatch, device):
    """Three pieces of the same size retouched at once (a thread each; on CUDA a stream each, sharing the cached
    tensors' shapes) write the NumPy path's frames and measurements, piece by piece."""
    import shutil

    from rushes.artifacts import read_artifact
    from rushes.media import count_frames
    from rushes.pipeline import load_stages, run_stage

    from .test_skin import FakeLandmarker, _ctx, _face_clip, _yuv

    monkeypatch.setattr(stage, "open_models", lambda ctx: (FakeLandmarker, None, {"landmarker": "fake", "segmenter": None}))
    monkeypatch.setattr(stage, "piece_concurrency", lambda budget, pieces: pieces)
    main = _face_clip(tmp_path / "take.mkv", 36)
    spans = [(0.0, 0.3), (0.4, 0.7), (0.8, 1.1)]
    out = {}
    for name in ("cpu", device):
        monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / f"cache-{name}"))
        ctx, _ = _ctx(ctx_factory, main, 1.2, spans, **{"skin.device": "cpu" if name == "cpu" else "torch"})
        assert run_stage(ctx, load_stages()["skin"])
        doc = read_artifact(ctx.w("skin.json"), "skin")
        out[name] = (doc, {f.name: _yuv(f, 0, count_frames(f)) for f in sorted(ctx.w("skin").glob("*.mkv"))})
        shutil.rmtree(ctx.outdir)
    (doc_c, files_c), (doc_t, files_t) = out["cpu"], out[device]
    assert files_c.keys() == files_t.keys() and len(files_c) == 3
    for name in files_c:
        d = np.abs(files_c[name].astype(np.int16) - files_t[name].astype(np.int16))
        assert d.max() <= 1 and (d > 0).mean() < 0.001, name
    for key, rec in doc_c["pieces"].items():
        got = doc_t["pieces"][key]
        assert got["face_frames"] == rec["face_frames"] and got["outside_changed"] == rec["outside_changed"] == 0
        for k in ("change_mean", "texture", "texture_kept", "mask_softness", "patch_gradient", "shimmer"):
            assert got[k] == pytest.approx(rec[k], rel=0.02, abs=2e-6), (key, k)
