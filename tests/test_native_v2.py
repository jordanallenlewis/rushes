"""The CPU picture path, including the arrays on the two sides of the chroma resize."""

import os
from types import SimpleNamespace

import numpy as np
import pytest
from scipy import ndimage as ndi
from scipy import signal

from rushes import native
from rushes.engines import matte
from rushes.native import v2
from rushes.picture import alpha_health, bokeh, dropout, plate, pockets, refine, skin, yuv
from rushes.stages import bokeh as blur
from rushes.stages import skin as stage
from tests.test_skin import _landmarks

built = pytest.mark.skipif(not os.environ.get("RUSHES_NATIVE_LIB"), reason="build the Blood library first")


@pytest.fixture(autouse=True)
def _fresh_v2(monkeypatch):
    monkeypatch.delenv("RUSHES_NATIVE", raising=False)
    native.differences.clear()


def _same(got, want):
    assert got is not None
    assert got.dtype == want.dtype and got.shape == want.shape
    assert got.tobytes() == want.tobytes()


def _edges(y, alpha, old, black, white):
    used = bokeh.consistent_alpha_yuv(y, alpha, old, black, white)
    band = (used >= bokeh.EDGE_LO) & (used < 1)
    if not band.any():
        return used, np.empty(0, np.float32), np.empty(0, np.float32)
    limits = bokeh.subject_luma_range(
        y, used, band, black, white, fallback=old[band].astype(np.float32), fallback_mask=used[band] < 0.5, background=old
    )
    return used, *limits


@built
def test_v2_corrected_edge_is_used_for_the_final_range(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    src = np.array([[0, 25, 80]], np.uint8)
    old = np.array([[255, 255, 255]], np.uint8)
    alpha = np.array([[0.5, 0.1, 1]], np.float32)
    used, low, high = v2.edge_ranges(src, alpha, old, 0.0, 255.0)
    _same(used, np.array([[bokeh.A_MAX, 0.1, 1]], np.float32))
    _same(low, np.zeros(2, np.float32))
    _same(high, np.full(2, 80, np.float32))
    assert alpha[0, 0] == 0.5


@built
def test_v2_luma_edges_match_the_python_ranges(monkeypatch):
    rng = np.random.default_rng(44801)
    levels = np.array([-0.0, 0, 0.02, 0.5, 0.95, 0.999, 1], np.float32)
    around = np.concatenate([levels, np.nextafter(levels, np.float32(0)), np.nextafter(levels, np.float32(2))])
    statuses = []

    def record(lib, name, status):
        statuses.append(status)
        return native._done(lib, name, status)

    monkeypatch.setattr(v2, "_done", record)
    nonempty = 0
    for i in range(400):
        h, w = rng.integers(1, 35, 2).tolist()
        if i % 10 == 0:
            w = (1919, 1921, 2883, 3847)[i // 10 % 4]
        bits = (8, 9, 10, 12, 16)[(i + i // 10) % 5]
        dtype = np.uint8 if bits == 8 else np.uint16
        scale = 1 << (bits - 8)
        black, white = (16.0 * scale, 235.0 * scale) if (i + i // 10) % 2 else (0.0, float((1 << bits) - 1))
        src, old = rng.integers(0, 1 << bits, (2, h, w * 2), dtype=dtype)[:, ::-1, ::2]
        alpha = rng.choice(around, (h, 2 * w))[:, ::-2]
        if i % 3 == 1:
            alpha[:] = rng.random(alpha.shape, np.float32)
        if i % 10 == 0:
            alpha[:] = 1
            alpha[:, w // 3 : w // 2 + 1] = 0.9
            alpha[:, -2:] = 0.02
        if i % 7 == 0:
            alpha[0, : min(w, 3)] = [np.inf, -np.inf, np.nan][:w]
        alpha.flags.writeable = src.flags.writeable = old.flags.writeable = False
        args = src, alpha, old, black, white
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        want = _edges(*args)
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        got = v2.edge_ranges(*args)
        assert got is not None, i
        nonempty += int(bool(want[1].size))
        for actual, expected in zip(got, want, strict=True):
            _same(actual, expected)
    assert statuses == [native.DONE] * nonempty


@built
def test_v2_edge_empty_and_uniform_frames(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    y = np.full((7, 19), 100, np.uint8)
    for value in (0.0, 1.0, 0.5, 0.02, 0.95):
        alpha = np.full(y.shape, value, np.float32)
        used, low, high = v2.edge_ranges(y, alpha, y, 0, 255)
        _same(used, alpha)
        length = 0 if value in (0.0, 1.0) else y.size
        _same(low, np.full(length, 0 if value == 0.5 else 100, np.float32))
        _same(high, np.full(length, 255 if value == 0.5 else 100, np.float32))


def _blur_frame(a):
    lay = yuv.layout("yuv420p")
    h, w = a.shape
    cw, ch = lay.chroma_size(w, h)
    base, new, old = [
        tuple(np.full(shape, value, np.uint8) for shape in (a.shape, (ch, cw), (ch, cw))) for value in (32, 114, 230)
    ]
    return bokeh.composite_yuv(
        base,
        a,
        None,
        None,
        (w, h),
        "bt709",
        "tv",
        lay,
        keep=a == 1,
        backgrounds=(new, old),
        return_alpha=True,
        return_clipped=True,
    )


@built
def test_v2_composite_switch_discards_partial_answers(monkeypatch):
    a = np.full((13, 37), 0.5, np.float32)
    a[0] = 0
    a[:, -1] = 1
    want = _blur_frame(a)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    lib = native.library()
    original = lib.rushes_edge_u8
    calls = []

    def record(*args):
        calls.append(original(*args))
        return calls[-1]

    monkeypatch.setattr(lib, "rushes_edge_u8", record)
    for mode in ("off", "shadow", "auto", "only"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        got = _blur_frame(a)
        for x, y in zip((*got[0], *got[1:]), (*want[0], *want[1:]), strict=True):
            _same(x, y)
    assert calls == [native.DONE] * 3
    assert native.differences["composite_yuv"] == 0

    def disagree(*args):
        status = original(*args)
        args[4][0] = 0.005
        return status

    monkeypatch.setattr(lib, "rushes_edge_u8", disagree)
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    _same(_blur_frame(a)[2], want[2])
    assert native.differences["composite_yuv"] > 0

    def partial(*args):
        args[4][0] = 0.75
        return native.PYTHON

    monkeypatch.setattr(lib, "rushes_edge_u8", partial)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(native.RushesError, match="composite_yuv"):
        _blur_frame(a)
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    _same(_blur_frame(a)[2], want[2])
    assert a[0, 0] == 0
    monkeypatch.setattr(lib, "rushes_edge_u8", lambda *_: 0)
    monkeypatch.setattr(lib, "blood_last_trap_code", lambda: 7)
    _same(_blur_frame(a)[2], want[2])
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(native.RushesError, match="edge_ranges stopped with code 7"):
        _blur_frame(a)


def test_v2_no_library_or_wrong_interface(monkeypatch):
    a = np.full((2, 3), 0.5, np.float32)
    want = _blur_frame(a)
    monkeypatch.setattr(native.ctypes, "CDLL", lambda _: SimpleNamespace(rushes_abi=lambda: native.ABI - 1))
    for path in ("", "v2-other-interface"):
        monkeypatch.setenv("RUSHES_NATIVE_LIB", path)
        monkeypatch.setenv("RUSHES_NATIVE", "auto")
        _same(_blur_frame(a)[2], want[2])
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(native.RushesError, match="cannot be used"):
            _blur_frame(a)


@built
def test_v2_guard_plane_geometry_before_packing(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    a = np.full((3, 5), 0.5, np.float32)
    y = np.zeros_like(a, np.uint8)
    for src, alpha, old in [(y.T, a, y), (y, a.T, y), (y, a, y.astype(np.uint16)), (y, a.astype(float), y), (y, a, y.T)]:
        assert v2.edge_ranges(src, alpha, old, 0, 255) is None
    assert v2.edge_ranges(y, a, y, 0, 256) is None
    assert v2.edge_ranges(y[:0], a[:0], y[:0], 0, 255) is None
    lib = native.library()
    call = lib.rushes_edge_u8

    def invalid_block(*args):
        status = call(*args[:-1], 0)
        assert status == native.PYTHON
        return status

    monkeypatch.setattr(lib, "rushes_edge_u8", invalid_block)
    assert v2.edge_ranges(y, a, y, 0, 255) is None


def test_v2_picture_checks_are_independent(monkeypatch):
    from rushes.cache import _CODE_FINGERPRINT_EXCLUDE, fingerprint_modules
    from rushes.stages import qa

    assert "rushes.native.v2" in _CODE_FINGERPRINT_EXCLUDE
    for module in ("rushes.stages.matte", "rushes.stages.bokeh", "rushes.stages.skin"):
        assert "rushes.native.v2" not in fingerprint_modules(module)
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("picture check loaded the library"))
    a = np.ones((45, 80), np.float32)
    a[20:25, 39:44] = 0.6
    _blur_frame(a)  # default off
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    rows = qa._alpha_health_rows("映像", [a], 1, workers=1)
    assert rows == [{"file": "映像", "frame": 0, **alpha_health.interior_dips(a)}]
    assert alpha_health.fragment_residue([a, a])
    assert alpha_health.added_edge_steps(a, a)
    assert refine.refine_checks(a, a)["area_loss"] == 0.0
    assert blur._pair_difference(a[..., None], a[..., None], a > 0.5) == 0.0


def test_v2_shallow_decisions_match_label_minima():
    rng = np.random.default_rng(32)
    values = np.array([0.0, 0.05, 0.5, 0.6, 0.89, 0.9, 0.99, 1.0, -np.inf, np.inf, np.nan], np.float32)
    for i in range(200):
        h, w = rng.integers(1, 65, size=2)
        a = rng.choice(values, (h, w))
        if i % 2:
            a[:] = 1
            a[: h // 2, w // 3] = 0.6
            a[h // 2 :, -1] = 0.7
            a[h // 2, w // 3] = rng.choice(values)
        labels, count = ndi.label(a < 0.99)
        want = a.copy()
        if count:
            minima = ndi.minimum(a, labels, np.arange(1, count + 1))
            want[np.r_[False, minima >= 0.6][labels]] = 1
        _same(alpha_health.solidify_shallow_interior(a), want)
        labels, opening = alpha_health.soft_components(a, max(1.0, 0.015 * min(a.shape)))
        share = 0.0
        if len(opening) > 1:
            minima = ndi.minimum(a, labels, np.arange(1, len(opening)))
            kept = ~opening[1:] & (minima >= alpha_health.CLEAR_ALPHA)
            share = float(np.bincount(labels.ravel())[1:][kept].sum()) / max(1, np.count_nonzero(a >= 0.5))
        assert repr(matte._pocket_share(a)) == repr(share)


def test_v2_sampling_keeps_grid_centres_and_owns_its_history():
    rng = np.random.default_rng(802)
    for _ in range(100):
        h, w = rng.integers(1, 31, 2)
        height, width = rng.integers(1, 6, 2) * [h, w] + rng.integers(0, 2, 2)
        rows = ((np.arange(h) + 0.5) * height / h).astype(np.intp)
        cols = ((np.arange(w) + 0.5) * width / w).astype(np.intp)
        rgb = rng.integers(0, 256, (height, width, 3), np.uint8)[::-1]
        raw = rng.integers(0, 65536, (height, width), np.uint16)[:, ::-1]
        sampled = dropout.sample(rgb, (h, w))
        assert not np.shares_memory(sampled, rgb)
        _same(sampled, rgb[rows[:, None], cols])
        _same(dropout.sample_alpha(raw, (h, w)), raw[rows[:, None], cols].astype(np.float32) / np.float32(65535))
        _same(blur._alpha_float(raw), raw.astype(np.float32) / np.float32(65535))


def test_v2_pocket_labels_keep_their_spatial_and_temporal_bounds(monkeypatch):
    rng = np.random.default_rng(37)
    for _ in range(45):
        h, w = 32, 71
        patches = []
        x = rng.integers(0, w - 16)
        for i in range(8):
            patch = np.zeros((h, w), bool)
            patch[4:12, x + i : x + i + 2] = True  # a moving gap
            patch[1, x] = i <= 4
            patch[-1, -1] = i == 0
            patches.append(patch if i != 3 else None)
        alphas = [np.ones((h, w), np.float32)] * 8
        pictures = [np.zeros((h, w, 3), np.uint8)] * 8
        plans = [pockets.Plan.empty((h, w)) for _ in patches]
        plans[2].left[1, x] = True
        labels, _ = ndi.label(np.stack([np.zeros((h, w), bool) if p is None else p for p in patches]))
        want = set(np.unique(labels[0])) - {0, labels[2, 1, x]}
        calls = []

        def decide(_alphas, _rgbs, _i, doubt, bounds, _open, calls=calls):
            calls.append((bounds, doubt.copy()))
            return np.full(doubt.shape, 0.75, np.float32)

        monkeypatch.setattr(pockets, "_decide", decide)
        pockets.plan(alphas, pictures, patches, 0, plans)
        assert len(calls) == len(want)
        for (bounds, doubt), k in zip(calls, sorted(want), strict=True):
            time, *box = ndi.find_objects(labels)[k - 1]
            assert bounds == tuple(box)
            _same(doubt, labels[time, *box] == k)
        for t, plan in enumerate(plans):
            kept = np.isin(labels[t], list(want))
            _same(plan.where, kept)
            _same(plan.alpha, kept.astype(np.float32) * np.float32(0.75))
            _same(plan.left, labels[t] == labels[2, 1, x])


def test_v2_skin_history_follows_the_face_and_the_fading_mask():
    rng = np.random.default_rng(31)
    prev = extent = None
    for i, cx in enumerate((40, 110, 230, 339, 10, 33)):
        if i == 4:
            prev = extent = None
        frame = rng.integers(65, 77, (251, 373, 3), np.uint8)
        subject = rng.random(frame.shape[:2], np.float32)
        subject[:, :3] = 0
        pts = _landmarks(cx, 90)
        extent = stage._mask_extent(pts, frame.shape, 0.015, extent)
        want = skin.skin_mask(frame, pts, None, prev) * subject[..., None]
        mask = skin.skin_mask(frame, pts, None, prev, extent=extent)
        x, y, r, b = extent
        mask[y:b, x:r] *= subject[y:b, x:r, None]
        _same(mask, want)
        full = skin.retouch_layer_prepare(frame, want, 120.0, 0.21, 0.7)
        part = skin.retouch_layer_prepare(frame, mask, 120.0, 0.21, 0.7, extent=extent)
        assert repr(part.box) == repr(full.box)
        _same(part.deltas, full.deltas)
        prev = mask


def test_v2_skin_measurements_gather_the_same_rgb_triples():
    rng = np.random.default_rng(562)
    for dtype in (np.uint8, np.uint16):
        full = float(np.iinfo(dtype).max)
        meter = stage._Meter(full)
        change = shimmer = 0.0
        n = 0
        prev = None
        for _ in range(14):
            src, out = rng.integers(0, int(full) + 1, (2, 49, 87, 3), dtype=dtype)[:, :, ::-1]
            mask = rng.random((49, 87, 2), np.float32)
            mask[::4] = 0.5
            on = mask.max(-1) >= 0.5
            n += int(on.sum())
            layer = rng.random(src.shape, np.float32)
            change += float(np.abs(out.astype(np.float32) - src)[on].sum()) / (3 * full)
            if prev is not None:
                shimmer += float(np.abs(layer - prev)[on].sum()) / (3 * full)
            meter.add(src, out, mask, layer, (0, 0, 87, 49))
            assert repr(meter.change) == repr(change)
            assert repr(meter.shim) == repr(meter.shim_static) == repr(shimmer)
            assert repr(meter.n_skin) == repr(n)
            prev = layer


def test_v2_flat_blur_and_plate_cutoff_keep_the_filter_and_reductions():
    rng = np.random.default_rng(370)
    for h, w in [(1, 3), (37, 45), (122, 241)]:
        frames = rng.random((3, h, w, 3), np.float32)[:, ::-1]
        alphas = rng.integers(0, 2, (3, h, w)).astype(np.float32)
        alphas[..., -1] = 0
        levels = [float(f[a == 0].mean(-1).mean()) for f, a in zip(frames, alphas, strict=True)]
        limit = (max(levels) - min(levels)) / max(float(np.median(levels)), 1e-3)
        assert plate.lighting_steady(frames, alphas, grow_px=0, spread=limit)
        assert not plate.lighting_steady(frames, alphas, grow_px=0, spread=np.nextafter(limit, -np.inf))
        k = bokeh.disc_kernel(3.2)
        p = k.shape[0] // 2
        lin = np.clip(frames[0], 0, 1) ** bokeh.GAMMA
        pad = np.pad(lin, ((p, p), (p, p), (0, 0)), mode="reflect" if h > p else "edge")
        blurred = signal.fftconvolve(pad, k[..., None], mode="valid", axes=(0, 1)).astype(np.float32)
        want = (np.clip(blurred, 0, 1) ** (1 / bokeh.GAMMA)).astype(np.float32)
        _same(bokeh.layered_blur(frames[0], None, 3.2), want)


def test_v2_delivered_chroma_counts_and_flicker_stay_in_python(monkeypatch):
    rng = np.random.default_rng(45)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda _: pytest.fail("delivery check used the library"))
    for i in range(50):
        h, w = rng.integers(1, 46, size=2).tolist()
        lay = yuv.layout(("yuv420p", "yuv422p10le", "yuv444p16le")[i % 3])
        cw, ch = lay.chroma_size(w, h)
        src, dst = [tuple(rng.integers(0, 4, shape, lay.dtype) for shape in [(h, w), (ch, cw), (ch, cw)]) for _ in range(2)]
        raw = rng.choice(np.array([0, 65534, 65535], np.uint16), (h, w))
        keep = raw == 65535
        cells = np.zeros((ch, cw), bool)
        for y, x in zip(*np.nonzero(keep), strict=True):
            cells[y >> lay.sy, x >> lay.sx] = True
        want = sum(int(np.count_nonzero(a[m] != b[m])) for a, b, m in zip(src, dst, (keep, cells, cells), strict=True))
        monkeypatch.setattr(blur, "_planes", lambda *args, dst=dst, **kw: [dst])
        monkeypatch.setattr(blur, "_shown_planes", lambda *args, src=src, **kw: [src])
        monkeypatch.setattr(blur, "read_alpha", lambda *args, frame=raw, **kw: [frame])
        fmt = {"kind": "ffv1", "lay": lay, "size": (w, h)}
        got = blur._subject_changed("映像", "元", 0, 1, 30000 / 1001, "マット", fmt, {"face_sharpen": 0}, None, 0.0, 1)
        assert type(got) is int and got == want
        assert yuv.join_planes(*src) == b"".join(p.tobytes() for p in src)
        if keep.any():
            a, b = rng.random((2, h, w, 3), np.float32)[:, ::-1]
            assert repr(blur._pair_difference(a, b, keep)) == repr(float(np.abs(a - b)[keep].mean()))
