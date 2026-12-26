"""bokeh's torch frame path (#318) against the numpy reference: same composite, same QA proxies, subject bit-exact.

Runs torch on the CPU device, so it needs only ``torch`` installed (skipped otherwise); a GPU runs the same code."""

from __future__ import annotations

import io
import json

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from rushes.picture.bokeh import composite_yuv, composite_yuv_backgrounds, layered_blur  # noqa: E402
from rushes.picture.bokeh_torch import TorchFrames, device_label, torch_device  # noqa: E402
from rushes.picture.plate import resize  # noqa: E402
from rushes.picture.yuv import layout, rgb_to_yuv  # noqa: E402

W, H = 1920, 1080  # k = W // 960 = 2: the block ranges are exercised
WORK = (960, 540)


def _scene(seed: int = 0, bits: int = 8):
    """A textured background, a subject ellipse with a wide soft edge and a darker 'sleeve' inside the band."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    bg = np.stack([0.55 + 0.25 * np.sin(xx / 7.0), 0.5 + 0.2 * np.cos(yy / 5.0), 0.45 + 0.1 * ((xx // 4 + yy // 4) % 2)], -1)
    bg += rng.normal(0, 0.01, bg.shape).astype(np.float32)
    d = np.sqrt(((xx - W * 0.5) / (W * 0.18)) ** 2 + ((yy - H * 0.6) / (H * 0.45)) ** 2)
    a = np.clip((1.04 - d) / 0.04, 0.0, 1.0).astype(np.float32)
    a[a > 0.999] = 1.0
    fg = np.stack([0.8 + 0 * xx, 0.35 + 0.1 * np.sin(yy / 9.0), 0.3 + 0 * xx], -1)
    fg[(d > 0.97) & (xx < W * 0.45)] *= 0.3  # a dark edge the matte half-misses
    frame = np.clip(a[..., None] * fg + (1 - a[..., None]) * bg, 0, 1).astype(np.float32)
    lay = layout("yuv420p" if bits == 8 else "yuv420p10le")
    assert lay is not None
    return rgb_to_yuv(frame, "bt709", "tv", lay), a, resize(bg, WORK), lay


def _numpy_frame(planes, a, plate, blurred, lay, backgrounds):
    from rushes.stages.bokeh import _qa_luma_planes

    out, clipped, _ = composite_yuv(
        planes, a, blurred, plate, (W, H), "bt709", "tv", lay, keep=a >= 1.0, backgrounds=backgrounds,
        return_clipped=True, return_alpha=True,
    )  # fmt: skip
    qa = _qa_luma_planes(out[0], planes[0], backgrounds[0][0], a, clipped, WORK, "tv", lay)
    return out, qa


@pytest.mark.parametrize("bits", [8, 10])
def test_torch_composite_matches_numpy(bits):
    """Stored codes within one of the numpy path's (rounding), nearly all exact; alpha-1 samples bit-exact; the QA
    proxies the gates read agree to float precision."""
    planes, a, plate, lay = _scene(bits=bits)
    blurred = layered_blur(plate, None, 0.8 * 0.025 * WORK[0] / 2)
    backgrounds = composite_yuv_backgrounds(blurred, plate, (W, H), "bt709", "tv", lay)
    ref, (q_out, q_src, q_blur, _, q_clip) = _numpy_frame(planes, a, plate, blurred, lay, backgrounds)
    gpu = TorchFrames(torch.device("cpu"), lay, "bt709", "tv", (W, H), WORK, backgrounds, sigma=0.0)
    got, (t_out, t_src, t_blur, t_clip, t_grain) = gpu.frame(planes, a, seed=0)
    for r, g in zip(ref, got):
        assert g.dtype == r.dtype and g.shape == r.shape
        delta = np.abs(r.astype(np.int32) - g.astype(np.int32))
        assert delta.max() <= 1
        assert (delta > 0).mean() < 1e-3
    one = a >= 1.0
    assert np.array_equal(got[0][one], planes[0][one])
    block = one.reshape(H // 2, 2, W // 2, 2).any(axis=(1, 3))
    assert np.array_equal(got[1][block], planes[1][block]) and np.array_equal(got[2][block], planes[2][block])
    span = 219.0 * (1 << (bits - 8))
    for r, g in ((q_out, t_out), (q_src, t_src), (q_blur, t_blur)):
        assert np.abs(r - g).max() <= 1.0 / span + 1e-5
    assert (q_clip != t_clip).mean() < 1e-3 and not t_grain.any()


def test_torch_recovered_background_expands_like_numpy():
    """A frame whose background was rebuilt: the device expansion matches `composite_yuv_backgrounds`."""
    planes, a, plate, lay = _scene(seed=3)
    blurred = layered_blur(plate, None, 9.6)
    static = composite_yuv_backgrounds(plate, plate, (W, H), "bt709", "tv", lay)  # deliberately not this frame's
    backgrounds = composite_yuv_backgrounds(blurred, plate, (W, H), "bt709", "tv", lay)
    ref, _ = _numpy_frame(planes, a, plate, blurred, lay, backgrounds)
    gpu = TorchFrames(torch.device("cpu"), lay, "bt709", "tv", (W, H), WORK, static, sigma=0.0)
    got, _ = gpu.frame(planes, a, seed=0, recovered=(blurred, plate))
    for r, g in zip(ref, got):
        assert np.abs(r.astype(np.int32) - g.astype(np.int32)).max() <= 1


def test_torch_grain_is_seeded_and_spares_the_subject():
    """Grain: the same seed gives the same frame, another seed another; alpha-1 samples never change; the added noise
    on flat background has the measured strength."""
    planes, a, plate, lay = _scene(seed=5)
    blurred = layered_blur(plate, None, 9.6)
    backgrounds = composite_yuv_backgrounds(blurred, plate, (W, H), "bt709", "tv", lay)
    clean = TorchFrames(torch.device("cpu"), lay, "bt709", "tv", (W, H), WORK, backgrounds, sigma=0.0)
    grainy = TorchFrames(torch.device("cpu"), lay, "bt709", "tv", (W, H), WORK, backgrounds, sigma=2.0)
    y0 = clean.frame(planes, a, seed=11)[0][0].astype(np.float32)
    y1 = grainy.frame(planes, a, seed=11)[0][0]
    assert np.array_equal(y1, grainy.frame(planes, a, seed=11)[0][0])
    assert not np.array_equal(y1, grainy.frame(planes, a, seed=12)[0][0])
    one = a >= 1.0
    assert np.array_equal(y1[one], planes[0][one])
    bg = a == 0
    noise = (y1.astype(np.float32) - y0)[bg]
    assert noise.std() == pytest.approx(2.0 * 219 / 255, rel=0.1)


def test_torch_device_follows_hardware_accel(monkeypatch):
    """``cpu`` and encoder-only accels never pick torch; ``auto`` takes the first available GPU kind."""
    assert torch_device("cpu") is None
    assert torch_device("vaapi") is None
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    if hasattr(torch, "mps"):
        monkeypatch.setattr(torch.mps, "is_available", lambda: True, raising=False)
        dev = torch_device("auto")
        assert dev is not None and dev.type == "mps"
        monkeypatch.setattr(torch.mps, "is_available", lambda: False, raising=False)
    if hasattr(torch, "xpu"):
        monkeypatch.setattr(torch.xpu, "is_available", lambda: False, raising=False)
    assert torch_device("auto") is None
    assert torch_device("cuda") is None
    assert device_label(torch.device("cpu")) == "torch:cpu"


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_stage_on_the_torch_path_passes_every_gate(ctx_factory, tmp_path, monkeypatch):
    """The whole stage with frames composited by torch (the CPU device stands in for a GPU): every gate passes, the
    subject is bit-exact in the delivered file, the record names the device, and the cache key differs from numpy's."""
    import rushes.picture.bokeh_torch as bt
    from rushes.artifacts import read_artifact
    from rushes.events import Events
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages.bokeh import bokeh_gates

    from .test_bokeh import _clip, _ctx

    monkeypatch.setattr(bt, "torch_device", lambda accel="auto": torch.device("cpu"))
    main = _clip(tmp_path / "take.mkv", 30)
    ctx, _ = _ctx(ctx_factory, main, 1.0, [(0.1, 0.5), (0.6, 0.9)])
    buf = io.StringIO()
    ctx.events = Events(sinks=[buf], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["bokeh"], take=str(ctx.take), profile="t")
    assert run_stage(ctx, load_stages()["bokeh"])
    ctx.events.end_run(True, None)
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    for rec in doc["pieces"].values():
        assert rec["frames_on"] == "torch:cpu"
        assert rec["subject_changed"] == 0
        assert rec["band_bad_share"] <= 1e-4 and rec["band_clipped"] == 0
    gates, _ = bokeh_gates(doc)
    assert gates and all(gates.values())
    done = [e for e in map(json.loads, buf.getvalue().splitlines()) if e.get("type") == "done"]
    assert [e["lane"] for e in done if e["stage"] == "bokeh"] == ["cpu + gpu:torch:cpu"]  # the run's lane names the device


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_a_filled_piece_composites_on_the_torch_device_like_numpy(ctx_factory, tmp_path, monkeypatch):
    """#318: a piece without one shared clean plate (its light steps, issue 689; a moving camera) fills each frame's
    background from itself. Those frames composite on the GPU too, not on this machine's CPU: the same gates and
    measurements as the numpy path, codes within one of its, the subject bit-exact."""
    import shutil

    import rushes.picture.bokeh_torch as bt
    from rushes.artifacts import read_artifact
    from rushes.media import count_frames
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages.bokeh import bokeh_gates

    from .test_bokeh import _clip, _ctx, _ff, _yuv

    main = _clip(tmp_path / "take.mkv", 40)
    stepped = tmp_path / "stepped.mkv"
    _ff("-i", main, "-vf", "lutyuv=y=val+50:enable='gte(n,24)'", "-c:v", "ffv1", stepped)

    def run(device):  # noqa: ANN001, ANN202
        monkeypatch.setattr(bt, "torch_device", lambda accel="auto": device)
        ctx, _ = _ctx(ctx_factory, main, 1.3, [(0.1, 1.2)], skin=lambda k: stepped, **{"bokeh.grain": False})
        assert run_stage(ctx, load_stages()["bokeh"])
        doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
        f = ctx.w("mezz") / "0000.mkv"
        out = _yuv(f, count_frames(f))
        shutil.rmtree(ctx.outdir)
        return doc, out

    ref, ref_out = run(None)
    got, got_out = run(torch.device("cpu"))
    r, g = ref["pieces"]["0000"], got["pieces"]["0000"]
    assert r["plate"] == g["plate"] == "fill"
    assert r["frames_on"] == "cpu" and g["frames_on"] == "torch:cpu"
    assert g["subject_changed"] == 0 and g["band_clipped"] == r["band_clipped"] == 0
    assert bokeh_gates(got)[0] == bokeh_gates(ref)[0] and all(bokeh_gates(got)[0].values())
    for key in ("halo", "halo_source", "halo_p90", "plate_flicker", "source_flicker"):
        assert g[key] == pytest.approx(r[key], rel=0.02, abs=1e-4), key
    assert len(got_out) == len(ref_out)
    for fa, fb in zip(got_out, ref_out):
        for pa, pb in zip(fa, fb):
            d = np.abs(pa.astype(np.int32) - pb.astype(np.int32))
            assert d.max() <= 1 and (d > 0).mean() < 1e-3


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("static", [True, False], ids=["plate", "fill"])
@pytest.mark.parametrize("pix", ["yuv420p", "yuv422p10le"])
def test_a_whole_piece_on_the_device_is_the_numpy_piece(tmp_path, monkeypatch, static, pix):
    """#1086: the background is made on the device too. The same piece both ways: the same decisions and measurements,
    the camera's grain as strong, the subject bit-exact, and without grain every code within two."""
    import rushes.stages.bokeh as stage
    from rushes.engines.matte import write_alpha
    from rushes.media import output_colour, probe, video_stream
    from rushes.stages.bokeh import _bokeh_piece, _planes

    from .test_bokeh import _ff

    n, size = 22, (642, 362)
    base, alpha = tmp_path / "base.mkv", tmp_path / "alpha.mkv"
    _ff("-f", "lavfi", "-i", f"testsrc2=s={size[0]}x{size[1]}:r=30", "-vf", "gblur=6,noise=alls=9:allf=t", "-frames:v", n,
        "-pix_fmt", pix, "-c:v", "ffv1", base)  # fmt: skip
    yy, xx = np.mgrid[0 : size[1], 0 : size[0]].astype(np.float32)
    cut = [np.clip((1.05 - np.hypot((xx - 250 - 4 * k) / 90, (yy - 230) / 170)) / 0.08, 0, 1) for k in range(n)]
    write_alpha(alpha, cut, size, 30.0)
    lay = layout(pix)
    fmt = {"size": size, "colour": output_colour(video_stream(probe(base))), "lay": lay, "out_pix": pix, "kind": "ffv1"}
    checked = []
    monkeypatch.setattr(stage, "_subject_changed", lambda *a, _real=stage._subject_changed: checked.append(1) or _real(*a))

    def run(device, grain):  # noqa: ANN001, ANN202
        info = {"static": [static] * n, "track": None, "s0": 5, "t0": 0.0, "threads": 4, "device": device, "damaged": [[9, 10]]}
        dst = tmp_path / f"{device}-{grain}.mkv"
        params = {"strength": 0.8, "keep_sharp": 0.1, "grain": grain, "face_sharpen": 0.0}
        rec = _bokeh_piece(base, 0, n, 30.0, alpha, None, dst, params, fmt, info)
        return rec, [[np.array(q) for q in pl] for pl in _planes(dst, 0, n, 30.0, lay, size)]

    ref, _ = run(None, True)
    checked.clear()
    got, _ = run(torch.device("cpu"), True)
    assert not checked  # the file is the measured frames, so its sources are not decoded again
    assert got["plate"] == ref["plate"] and got["frames_on"] == "torch:cpu"
    assert ref["grain_sigma"] > 1.0 and got["grain_sigma"] == pytest.approx(ref["grain_sigma"], rel=1e-3)
    assert got["subject_changed"] == ref["subject_changed"] == 0 and got["band_px"] == ref["band_px"] > 0
    (ref, ref_out), (got, got_out) = run(None, False), run(torch.device("cpu"), False)
    for key in ("halo", "halo_source", "halo_p90", "halo_p90_source", "source_flicker", "plate_flicker", "band_bad_share"):
        assert (got[key] is None) == (ref[key] is None), key
        assert ref[key] is None or got[key] == pytest.approx(ref[key], rel=0.01, abs=2e-5), key
    assert len(got_out) == len(ref_out) == n
    for a, b in zip(got_out, ref_out):
        for x, y in zip(a, b):
            d = np.abs(x.astype(np.int32) - y.astype(np.int32))
            assert d.max() <= 2 and (d > 0).mean() < 5e-3


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_a_file_that_is_not_what_was_measured_is_checked_in_full(tmp_path):
    """The short way to `bokeh_subject` holds for exactly the written frames: one other code and it does not."""
    import hashlib

    from rushes.picture.yuv import join_planes
    from rushes.stages.bokeh import _holds, _planes

    from .test_bokeh import _ff

    f, lay = tmp_path / "f.mkv", layout("yuv420p")
    _ff("-f", "lavfi", "-i", "testsrc2=s=64x48:r=30", "-frames:v", 5, "-pix_fmt", "yuv420p", "-c:v", "ffv1", f)
    data = [join_planes(*pl) for pl in _planes(f, 0, 5, 30.0, lay, (64, 48))]
    sums = [hashlib.blake2b(d, digest_size=16).digest() for d in data]
    assert _holds(f, sums, 30.0, lay, (64, 48), 1)
    other = bytearray(data[3])
    other[100] ^= 1
    assert not _holds(f, [*sums[:3], hashlib.blake2b(other, digest_size=16).digest(), sums[4]], 30.0, lay, (64, 48), 1)
    assert not _holds(f, [*sums, sums[0]], 30.0, lay, (64, 48), 1)


def test_auto_leaves_an_integrated_gpu_to_the_cpu_path(monkeypatch):
    """``auto`` skips a CUDA/ROCm GPU that shares host RAM (slower than the numpy path on the bench); asking for it by
    name still uses it, and a dedicated GPU is taken as before."""
    import rushes.hardware as hw
    import rushes.picture.bokeh_torch as bt

    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    for kind in ("mps", "xpu"):
        if hasattr(torch, kind):
            monkeypatch.setattr(getattr(torch, kind), "is_available", lambda: False, raising=False)
    monkeypatch.setattr(hw, "shared_memory_gpu", lambda device: True)
    assert torch_device("auto") is None
    assert torch_device("rocm").type == "cuda" and torch_device("cuda").type == "cuda"
    monkeypatch.setattr(bt, "INTEGRATED_SKIP", False)
    assert torch_device("auto").type == "cuda"
    monkeypatch.setattr(bt, "INTEGRATED_SKIP", True)
    monkeypatch.setattr(hw, "shared_memory_gpu", lambda device: False)  # a dedicated GPU
    assert torch_device("auto").type == "cuda"
