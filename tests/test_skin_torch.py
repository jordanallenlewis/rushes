"""skin on PyTorch (issue 61): the GPU path computes what the NumPy reference computes, frame for frame.

Runs on PyTorch's CPU device, so CI checks the same code a CUDA, ROCm or MPS run executes."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import ndimage as ndi

torch = pytest.importorskip("torch")

from pathlib import Path  # noqa: E402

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
        assert (keep_t[1].numpy() != keep_r[1]).mean() < 1e-3 and (keep_t[3].numpy() != keep_r[3]).mean() < 1e-3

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
    lanes = []
    for device in ("cpu", "torch"):
        monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / f"cache-{device}"))
        ctx, _ = _ctx(ctx_factory, main, 1.0, spans, **{"skin.device": device, "skin.work_height": work_height})
        set_lane = ctx.events.set_lane
        monkeypatch.setattr(ctx.events, "set_lane", lambda lane, d=device, f=set_lane: (lanes.append((d, lane)), f(lane)))
        assert run_stage(ctx, load_stages()["skin"])
        doc = read_artifact(ctx.w("skin.json"), "skin")
        files = {f.name: _yuv(f, 0, count_frames(f)) for f in sorted(ctx.w("skin").glob("*.mkv"))}
        out[device] = (doc, files)
        shutil.rmtree(ctx.outdir)
    (doc_c, files_c), (doc_t, files_t) = out["cpu"], out["torch"]
    assert doc_c["device"] == "cpu" and doc_t["device"] == "torch:cpu"
    assert lanes == [("torch", "cpu + gpu:torch:cpu")]  # the run view shows what ran the frames; the NumPy path stays cpu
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


# ------------------------------------------------------------------------------------------------- issue 61: no waits
def test_device_helpers_match_numpy():
    """The sync-free pieces of the pipelined path: the hair guard's median, the mask box, the keep-map packing."""
    rng = np.random.default_rng(3)
    x = rng.random((37, 53)).astype(np.float32)
    for keep in (rng.random((37, 53)) < 0.3, np.zeros((37, 53), bool), np.eye(37, 53, dtype=bool)):
        got = float(gt._masked_median(torch.from_numpy(x), torch.from_numpy(keep)))
        want = float(np.median(x[keep])) if keep.any() else float("nan")
        assert got == pytest.approx(want, abs=1e-6, nan_ok=True)
    eng = gt.SkinTorch(CPU, (53, 37), 255.0)
    m = np.zeros((2, 37, 53), np.float32)
    assert eng.box_stats(torch.from_numpy(m)).get().tolist()[0] == 0
    m[1, 5:9, 40:44] = 0.2
    m[0, 30, 2] = 0.1
    assert eng.box_stats(torch.from_numpy(m)).get().tolist() == [1, 5, 30, 2, 43]
    bits = rng.random((9, 21)) < 0.5
    assert np.array_equal(gt.pack_bits(torch.from_numpy(bits)).numpy(), np.packbits(bits, axis=1, bitorder="little"))
    assert np.array_equal(stage._unpack(np.packbits(bits, axis=1, bitorder="little"), (0, 0, 21, 9)), bits)


def test_digest_tells_any_changed_sample():
    """The outside check's fingerprints: equal planes give equal rows; one sample off by one changes its row."""
    eng = gt.SkinTorch(CPU, (64, 32), 255.0)
    rng = np.random.default_rng(4)
    planes = [
        rng.integers(0, 256, (32, 64), np.uint8),
        rng.integers(0, 256, (16, 32), np.uint8),
        rng.integers(0, 256, (16, 32), np.uint8),
    ]
    want = eng.digest([eng.upload(p) for p in planes])
    assert torch.equal(eng.digest([eng.upload(p.copy()) for p in planes]), want)
    for plane, (y, x) in ((0, (31, 63)), (2, (0, 0)), (1, (7, 20))):
        changed = [p.copy() for p in planes]
        changed[plane][y, x] ^= 1
        diff = (eng.digest([eng.upload(p) for p in changed]) != want).any(0)
        assert int(diff.sum()) == 1
    deep = [rng.integers(0, 1024, (32, 64)).astype(np.uint16), *(rng.integers(0, 1024, (16, 32)).astype(np.uint16),) * 2]
    assert eng.digest([eng.upload(p) for p in deep]).dtype == torch.int64


def test_ahead_runs_ahead_raises_and_stops():
    import time

    pipe = stage._Pipe()
    assert list(pipe.ahead(iter(range(10)), "t")) == list(range(10))

    def boom():  # noqa: ANN202
        yield 1
        raise ValueError("decode failed")

    got = []
    with pytest.raises(ValueError, match="decode failed"):
        for x in pipe.ahead(boom(), "t"):
            got.append(x)
    assert got == [1]

    closed = []

    def endless():  # noqa: ANN202
        try:
            i = 0
            while True:
                yield i
                i += 1
        finally:
            closed.append(True)

    it = pipe.ahead(endless(), "t")
    assert next(it) == 0
    it.close()  # the caller stops early: the thread ends and closes its source, the piece's stop stays clear
    for _ in range(50):
        if closed:
            break
        time.sleep(0.05)
    assert closed and not pipe.stop.is_set()
    it = pipe.ahead(endless(), "t")
    assert next(it) == 0
    pipe.close()  # the whole piece stops: every thread has ended when close returns
    assert not any(t.is_alive() for t in pipe.threads) and len(closed) == 2


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_torch_piece_decodes_the_source_once(ctx_factory, tmp_path, monkeypatch):
    """The outside check compares the written file with fingerprints taken on the device, so the source is decoded
    once per piece (it used to be decoded again for the check); a file that does not decode to what was written is
    still counted sample by sample against a fresh source decode."""
    from rushes.artifacts import read_artifact
    from rushes.pipeline import load_stages, run_stage

    from .test_skin import FakeLandmarker, _ctx, _face_clip

    monkeypatch.setattr(stage, "open_models", lambda ctx: (FakeLandmarker, None, {"landmarker": "fake", "segmenter": None}))
    main = _face_clip(tmp_path / "take.mkv", 20)
    calls: list[str] = []
    real = stage._decode_yuv

    def counted(src, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        calls.append(Path(src).name)
        return real(src, *a, **k)

    monkeypatch.setattr(stage, "_decode_yuv", counted)
    ctx, _ = _ctx(ctx_factory, main, 0.67, [(0.0, 0.6)], **{"skin.device": "torch"})
    assert run_stage(ctx, load_stages()["skin"])
    rec = read_artifact(ctx.w("skin.json"), "skin")["pieces"]["0000"]
    assert rec["outside_changed"] == 0 and rec["face_frames"] == 18
    assert calls.count(main.name) == 1 and len(calls) == 2  # the source once, the written piece once

    # a written file that differs from what was fingerprinted: the exact count runs and finds the changed samples
    eng = gt.SkinTorch(CPU, (SIZE, SIZE), 255.0)
    fmt = {"size": (SIZE, SIZE), "colour": type("C", (), {"src_range": "tv"})(), "ypix": "yuv420p"}
    written = ctx.w("skin") / "0000.mkv"
    digests = [
        eng.digest([eng.upload(p) for p in planes])
        for planes in real(written, 0, 18, None, fmt["colour"], "yuv420p", (SIZE, SIZE))
    ]
    assert stage._outside_changed_torch(eng, written, fmt, digests) == 0
    digests[3] = digests[3] + 1
    assert stage._outside_changed_torch(eng, written, fmt, digests) == 1
    assert stage._outside_changed_torch(eng, written, fmt, digests[:-2]) >= 1  # the file has more frames: counted


def test_hw_decode_needs_cuda_and_identical_frames(monkeypatch, tmp_path):
    import rushes.hardware as hw

    ctx = type("Ctx", (), {"caps": {}, "p": lambda self, k, d=None: "auto"})()
    fmt = {"size": (SIZE, SIZE), "colour": None, "pix": "rgb24", "ypix": "yuv420p"}
    monkeypatch.setattr(hw, "decoder_args", lambda accel, caps: [])
    assert stage._hw_decode(ctx, tmp_path / "x.mkv", fmt, 30.0) == []
    monkeypatch.setattr(hw, "decoder_args", lambda accel, caps: ["-hwaccel", "cuda"])
    # the GPU's RGB frames match the software decode's, its YUV frames do not
    monkeypatch.setattr(stage, "_decode", lambda *a, hwdec=None, **k: [np.zeros(4, np.uint8)])
    monkeypatch.setattr(stage, "_decode_yuv", lambda *a, hwdec=None, **k: [[np.full(4, 1 if hwdec else 0, np.uint8)]])
    assert stage._hw_decode(ctx, tmp_path / "x.mkv", fmt, 30.0) == []
    monkeypatch.setattr(stage, "_decode_yuv", lambda *a, hwdec=None, **k: [[np.zeros(4, np.uint8)]])
    assert stage._hw_decode(ctx, tmp_path / "x.mkv", fmt, 30.0) == ["-hwaccel", "cuda"]


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_pieces_in_processes_write_the_thread_path_bytes(ctx_factory, tmp_path, monkeypatch):
    """Several pieces on a GPU run a process each (`piece_processes`, here forced on PyTorch's CPU): the written pieces
    and the records are the ones the in-process path makes, and a failure in a piece's process fails the stage."""
    import shutil

    from rushes.artifacts import read_artifact
    from rushes.media import count_frames
    from rushes.pipeline import load_stages, run_stage

    from .test_skin import FakeLandmarker, _ctx, _face_clip, _yuv

    monkeypatch.setattr(stage, "open_models", lambda ctx: (FakeLandmarker, None, {"landmarker": "fake", "segmenter": None}))
    monkeypatch.setattr(stage, "piece_concurrency", lambda budget, pieces: min(2, pieces))
    main = _face_clip(tmp_path / "take.mkv", 30)
    spans = [(0.1, 0.5), (0.6, 1.0)]
    out = {}
    for mode, devices in (("threads", ()), ("procs", ("cpu",))):
        monkeypatch.setattr(stage, "PROCESS_DEVICES", devices)
        monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / f"cache-{mode}"))
        ctx, _ = _ctx(ctx_factory, main, 1.0, spans, **{"skin.device": "torch"})
        assert stage.piece_processes(CPU, 2, (FakeLandmarker, None)) == (mode == "procs")
        assert run_stage(ctx, load_stages()["skin"])
        doc = read_artifact(ctx.w("skin.json"), "skin")
        out[mode] = (doc["pieces"], {f.name: _yuv(f, 0, count_frames(f)) for f in sorted(ctx.w("skin").glob("*.mkv"))})
        shutil.rmtree(ctx.outdir)
    (rec_t, files_t), (rec_p, files_p) = out["threads"], out["procs"]
    assert rec_t == rec_p and files_t.keys() == files_p.keys() and len(files_p) == 2
    assert all(np.array_equal(files_t[k], files_p[k]) for k in files_t)

    # the process's failure reaches the stage as its own (a landmarker that cannot open)
    monkeypatch.setattr(stage, "open_models", lambda ctx: (BrokenLandmarker, None, {"landmarker": "x", "segmenter": None}))
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache-broken"))
    ctx, _ = _ctx(ctx_factory, main, 1.0, spans, **{"skin.device": "torch"})
    with pytest.raises(stage.StageFailed, match="RuntimeError: no model here"):
        stage.skin(ctx)


class BrokenLandmarker:
    def __init__(self):
        raise RuntimeError("no model here")


def test_cached_device_tensors_are_kept_per_queue(monkeypatch):
    """The cached Laplace kernel is made per queue: pieces on CUDA streams of their own never read one made on another
    stream (streams do not order each other). Reflect indices are made on the device per call, on the caller's queue."""
    import threading

    local = threading.local()
    monkeypatch.setattr(gt, "_queue", lambda device: getattr(local, "q", 0))
    gt._laplace_kernel_on.cache_clear()
    a = gt._laplace_kernel(CPU)
    assert gt._laplace_kernel(CPU) is a
    got = {}

    def other() -> None:
        local.q = 7
        got["lap"] = gt._laplace_kernel(CPU)

    t = threading.Thread(target=other)
    t.start()
    t.join()
    assert got["lap"] is not a and torch.equal(got["lap"], a)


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


@pytest.mark.parametrize("r", [2.5, 7.9, 23.4, 33.2, 41.2])
def test_rocm_grows_by_disc_rows_past_a_small_radius(monkeypatch, r):
    """On ROCm a wide direct convolution asks MIOpen for an im2col workspace of many GB (6.8 GB for a 4K face): past
    `ROCM_DIRECT_GROW_R` the grow takes the disc-row path, which needs none, with the same pixels as the reference."""
    m = np.zeros((150, 130), np.float32)
    m[60:80, 40:45] = 1
    m[140, 120] = 1
    rocm = torch.device("cuda")
    monkeypatch.setattr(torch.version, "hip", "7.2", raising=False)
    assert gt._direct_grow(rocm, 3) and not gt._direct_grow(rocm, 5)
    assert gt._direct_grow(torch.device("cpu"), 30) and not gt._direct_grow(torch.device("cpu"), 33)
    assert gt._rocm(rocm) and not gt._rocm(torch.device("cpu"))
    monkeypatch.setattr(gt, "_direct_grow", lambda device, R: R <= gt.ROCM_DIRECT_GROW_R)  # as on ROCm, on the CPU
    monkeypatch.setattr(gt, "_rocm", lambda device: True)

    def no_conv(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("a wide grow ran as a direct convolution or through the FFT")

    if int(np.floor(r)) > gt.ROCM_DIRECT_GROW_R:
        monkeypatch.setattr(gt.F, "conv2d", no_conv)
        monkeypatch.setattr(torch.fft, "rfft2", no_conv)
    assert np.array_equal(gt.grow(torch.from_numpy(m), r).numpy(), ref._grow(m, r))


@pytest.mark.parametrize("mode", ["reflect", "constant", "nearest"])
def test_rocm_filters_by_band_products_match_the_convolution(monkeypatch, mode):
    """On ROCm the separable filters run as band-matrix products, not through MIOpen (a new algorithm search for every face-box shape):
    the same planes as the convolution path, which is never called."""
    rng = np.random.default_rng(3)
    x = torch.from_numpy(rng.random((2, 3, 37, 29), dtype=np.float32))
    k, k5 = gt._gauss_kernel(2.0, x.device), gt._gauss_kernel(5.0, x.device)
    want = (
        gt._sep(x, k, k, mode),
        gt._sep(x, k5, None, mode),
        gt._sep(x, None, k5, mode),
        gt.uniform(x[0], 5),
        gt.laplace(x[0, 0]),
    )
    tiny = x[0, :, :3, :4]  # a plane shorter than the kernel: the padding wraps more than once
    want_tiny = gt._sep(tiny, k5, k5, mode)
    monkeypatch.setattr(torch.version, "hip", "7.2", raising=False)
    monkeypatch.setattr(gt, "_rocm", lambda device: True)

    def no_conv(*a, **kw):  # noqa: ANN002, ANN003, ANN202
        raise AssertionError("a separable filter ran through the convolution library on ROCm")

    monkeypatch.setattr(gt.F, "conv2d", no_conv)
    got = (
        gt._sep(x, k, k, mode),
        gt._sep(x, k5, None, mode),
        gt._sep(x, None, k5, mode),
        gt.uniform(x[0], 5),
        gt.laplace(x[0, 0]),
    )
    for g, w in zip(got, want, strict=True):
        assert g.shape == w.shape
        torch.testing.assert_close(g, w, rtol=0, atol=2e-6)
    torch.testing.assert_close(gt._sep(tiny, k5, k5, mode), want_tiny, rtol=0, atol=2e-6)


def test_a_finished_piece_leaves_its_cuda_stream_to_the_next_one(monkeypatch):
    """PyTorch keeps freed memory per stream: a new stream per piece took 500 MB more of the GPU with every piece."""
    import contextlib
    from types import SimpleNamespace

    from rushes.stages import skin

    made = []

    def new(device):
        made.append(SimpleNamespace(device=torch.device("cuda", device.index or 0), wait_stream=lambda other: None))
        return made[-1]

    monkeypatch.setattr(skin, "_IDLE_STREAMS", {})
    monkeypatch.setattr(torch.cuda, "Stream", new)
    monkeypatch.setattr(torch.cuda, "current_stream", lambda device: None)
    monkeypatch.setattr(torch.cuda, "stream", lambda s: contextlib.nullcontext())
    monkeypatch.setattr(torch.cuda, "current_device", lambda: 0)
    cuda = torch.device("cuda")  # as `skin_device` names it: without a number, while a real stream has one
    for _ in range(5):
        with skin.stream_scope(skin.torch_stream(cuda)):
            pass
    with pytest.raises(RuntimeError), skin.stream_scope(skin.torch_stream(cuda)):
        raise RuntimeError("a piece that failed gives its stream back too")
    assert len(made) == 1
    first, second = skin.torch_stream(cuda), skin.torch_stream(cuda)  # two pieces at once never share one
    assert first is not second and len(made) == 2
    with skin.stream_scope(skin.torch_stream(torch.device("cuda:1"))):  # another GPU's streams are its own
        pass
    assert len(made) == 3 and skin.torch_stream(torch.device("cuda:1")) is made[2]
    assert skin.torch_stream(torch.device("cpu")) is None
    with skin.stream_scope(None):
        pass
