"""The compiled maths (blood/kernels) against the Python it stands in for."""

import ctypes
import os

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import native
from rushes.contract import RushesError
from rushes.picture import alpha as A

LIB = os.environ.get("RUSHES_NATIVE_LIB", "")
built = pytest.mark.skipif(not LIB, reason="RUSHES_NATIVE_LIB is not set (blood/build.sh makes the library)")
LEVEL = 1 / 65535  # one step of the 16-bit matte


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("RUSHES_NATIVE", raising=False)
    native.differences.clear()


def test_off_by_default(monkeypatch):
    monkeypatch.setattr(native, "_load", lambda path: pytest.fail("loaded a library"))
    assert native.mode() == "off" and native.library() is None
    assert native.pick("x", lambda: pytest.fail("ran compiled code"), lambda: np.ones(1)).tolist() == [1]


def test_an_unknown_setting_is_named(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "fast")
    with pytest.raises(RushesError, match="fast"):
        native.mode()


def test_a_library_that_does_not_load(monkeypatch, tmp_path):
    bad = tmp_path / "bad.so"
    bad.write_bytes(b"not a library")
    monkeypatch.setenv("RUSHES_NATIVE_LIB", str(bad))
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    rgb = np.full((2, 2, 3), 255, np.uint8)
    assert native.library() is None and A._luma_rgb(rgb).shape == (2, 2)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match="cannot be used"):
        native.library()


class _Refuses:
    """A library whose calls all stop early."""

    @staticmethod
    def rushes_luma_rgb(*_):
        return 0

    @staticmethod
    def blood_last_trap_code():
        return 7


def test_a_refused_call_is_not_an_answer(monkeypatch):
    monkeypatch.setattr(native, "_load", lambda path: _Refuses)
    rgb = np.full((2, 2, 3), 255, np.uint8)
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    np.testing.assert_allclose(A._luma_rgb(rgb), 1.0, atol=1e-6)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match="code 7"):
        A._luma_rgb(rgb)


@built
def test_luma_has_the_same_bits(monkeypatch):
    v = np.arange(0, 256, 5, dtype=np.uint8)
    rgb = np.stack(np.meshgrid(v, v, v), axis=-1)
    want = A._luma_rgb(rgb)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    np.testing.assert_array_equal(A._luma_rgb(rgb), want)
    np.testing.assert_array_equal(A._luma_rgb(rgb[::2, 1::3]), want[::2, 1::3])


def _clip(seed: int, n: int, h: int, w: int) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """A soft-edged subject that moves over noise, with a still half."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[:h, :w].astype(np.float32)
    base = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
    rgbs, alphas = [], []
    for i in range(n):
        a = np.clip((w / 4 - np.hypot(x - w / 3 - 5 * i, y - h / 2)) / 6 + 0.5, 0, 1).astype(np.float32)
        rgb = base.copy()
        rgb[:, : w // 2] = np.clip(rgb[:, : w // 2].astype(int) + rng.integers(-9, 10, (h, w // 2, 3)), 0, 255)
        rgbs.append(rgb)
        alphas.append(np.clip(a + rng.normal(0, 0.02, a.shape), 0, 1).astype(np.float32))
    return alphas, rgbs


def _post(alphas, rgbs, strength, px=0.0):
    post = A.MattePost(rgbs[0].shape[:2], alphas[0].shape, 4, 1e-4, strength, px)
    return [post.push(a, rgb).astype(int) for a, rgb in zip(alphas, rgbs)]


@built
@settings(max_examples=25, deadline=None)
@given(st.integers(0, 2**32 - 1), st.sampled_from([0.0, 1e-300, 0.4, 1.0]), st.sampled_from([(70, 131), (64, 64), (97, 80)]))
def test_a_whole_matte_is_within_two_levels(seed, strength, shape):
    alphas, rgbs = _clip(seed, 4, *shape)
    with pytest.MonkeyPatch.context() as mp:
        want = _post(alphas, rgbs, strength)
        mp.setenv("RUSHES_NATIVE", "only")
        got = _post(alphas, rgbs, strength)
    assert max(int(np.abs(a - b).max()) for a, b in zip(want, got)) <= 2


@built
@settings(max_examples=15, deadline=None)
@given(st.integers(0, 2**32 - 1), st.sampled_from([0.4, 0.8, 1.6]), st.sampled_from([(140, 262), (128, 128), (97, 330)]))
def test_a_smaller_matte_made_large_is_within_two_levels(seed, px, shape):
    alphas, rgbs = _clip(seed, 4, *shape)
    small = [a[::3, ::3] for a in alphas]
    with pytest.MonkeyPatch.context() as mp:
        want = _post(small, rgbs, 0.6, px)
        mp.setenv("RUSHES_NATIVE", "only")
        got = _post(small, rgbs, 0.6, px)
    assert max(int(np.abs(a - b).max()) for a, b in zip(want, got)) <= 2


@built
@settings(max_examples=25, deadline=None)
@given(st.integers(0, 2**32 - 1), st.sampled_from([0, 1, 4, 20]), st.sampled_from([(1, 1), (1, 9), (7, 2), (40, 33), (60, 128)]))
def test_the_guided_maps_have_the_same_bits(seed, r, shape):
    rng = np.random.default_rng(seed)
    a, g = (rng.random(shape, np.float32) for _ in range(2))
    with pytest.MonkeyPatch.context() as mp:
        want = A._guided_maps(a, g, r, 1e-4)
        mp.setenv("RUSHES_NATIVE", "only")
        np.testing.assert_array_equal(A._guided_maps(a, g, r, 1e-4), want)


@built
@settings(max_examples=25, deadline=None)
@given(
    st.integers(0, 2**32 - 1),
    st.sampled_from([(70, 131), (97, 80), (16, 200), (300, 40)]),
    st.sampled_from([(1, 1), (9, 14), (33, 64)]),
)
def test_the_maps_at_full_size_have_the_same_bits(seed, shape, small):
    rng = np.random.default_rng(seed)
    p = A.MattePost(shape, small, 2, 1e-3, 1.0, 0.8)
    maps = rng.random((*small, 4), np.float32)
    keys = [(i, j) for i in range(len(p.ys)) for j in range(len(p.xs))]
    iy, ix = p._idx(keys, 0)
    light = rng.random((len(keys), p.tile, p.tile), np.float32)
    with pytest.MonkeyPatch.context() as m:
        got = {}
        for mode in ("off", "only"):
            m.setenv("RUSHES_NATIVE", mode)
            got[mode] = p._guided_tiles(maps, keys, iy, ix, light)
    np.testing.assert_array_equal(got["only"], got["off"])


@built
@settings(max_examples=25, deadline=None)
@given(st.integers(0, 2**32 - 1), st.sampled_from([0.0, 0.05, 0.4, 0.8, 1.6, 5.0]), st.sampled_from([1, 16, 64]))
def test_the_soft_edge_is_within_one_level(seed, px, side):
    rng = np.random.default_rng(seed)
    rad = int(4.0 * px + 0.5)
    x = rng.random((3, side + 2 * rad, side + 2 * rad), np.float32) * 1.2 - 0.1
    x[1] = 1.0
    with pytest.MonkeyPatch.context() as m:
        got = {}
        for mode in ("off", "only"):
            m.setenv("RUSHES_NATIVE", mode)
            got[mode] = A._soft_tiles(x, px, rad, side).astype(int)
    assert np.abs(got["only"] - got["off"]).max() <= (1 if rad else 0)


@built
@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1), st.integers(1, 21), st.sampled_from([(1, 1, 3), (70, 131, 3), (33, 128, 1), (5, 300, 3)]))
def test_the_median_over_time_has_the_same_bits(seed, n, shape):
    from rushes.picture import dropout, plate

    rng = np.random.default_rng(seed)
    F = rng.integers(0, 12, (n, *shape)).astype(np.float32) / np.float32(7)  # few values: many are the same
    hide = rng.random((n, *shape[:2])) < 0.6
    sure = hide & ~hide.all(0)  # the plate leaves every pixel one picture
    alphas = [h.astype(np.float32) for h in hide]
    with pytest.MonkeyPatch.context() as mp:
        want = plate._hidden_median(F, sure), dropout._background(list(F), alphas)
        mp.setenv("RUSHES_NATIVE", "only")
        got = plate._hidden_median(F, sure), dropout._background(list(F), alphas)
        mp.setenv("RUSHES_NATIVE", "shadow")
        dropout._background(list(F), alphas)
    np.testing.assert_array_equal(got[0], want[0])
    np.testing.assert_array_equal(got[1], want[1])  # NaN where a pixel never was background, in both
    assert native.differences["median"] == 0


@built
@settings(max_examples=60, deadline=None)
@given(
    st.integers(0, 2**32 - 1),
    st.one_of(st.integers(1, 90), st.floats(0.5, 40), st.sampled_from([2**0.5, 5**0.5, 13**0.5])),
    st.sampled_from([(1, 1), (1, 200), (131, 1), (90, 131)]),
    st.sampled_from([0.0002, 0.01, 0.5, 1.0]),
)
def test_a_grown_mask_has_the_same_pixels(seed, r, shape, share):
    from rushes.picture import plate, skin

    rng = np.random.default_rng(seed)
    alpha = (rng.random(shape) < share).astype(np.float32)
    alpha.flat[rng.integers(alpha.size)] = 1.0
    with pytest.MonkeyPatch.context() as mp:
        want = plate.hole_mask(alpha, r), skin._grow(alpha, r)
        mp.setenv("RUSHES_NATIVE", "only")
        got = plate.hole_mask(alpha, r), skin._grow(alpha, r)
    for a, b in zip(got, want):
        assert a.dtype == b.dtype
        np.testing.assert_array_equal(a, b)


@built
@settings(max_examples=60, deadline=None)
@given(
    st.integers(0, 2**32 - 1),
    st.sampled_from([(1, 1, 3), (1, 40, 1), (70, 131, 3)]),
    st.sampled_from([0.0, 0.01, 0.5]),
    st.one_of(st.integers(-6, 6), st.floats(-80, 80)),
)
def test_a_layer_moved_with_the_face_has_the_same_bits(seed, shape, turn, shift):
    from rushes.stages import skin

    rng = np.random.default_rng(seed)
    prev = rng.normal(0, 30, shape).astype(np.float32)
    A = np.array([[1, 0], [0, 1], [shift, -shift]], np.float64)
    A[:2] += turn * rng.normal(size=(2, 2))
    pbox, box = (5, 7, 5 + shape[1], 7 + shape[0]), (3, 6, 3 + shape[1], 15 + shape[0])
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("RUSHES_NATIVE", "only")
        got = native.warp(prev, A, pbox[:2], box)
    np.testing.assert_array_equal(got, skin._warp_python(prev, A, pbox, box))


@built
@settings(max_examples=40, deadline=None)
@given(
    st.integers(0, 2**32 - 1),
    st.sampled_from([(1, 1), (1, 90), (54, 96), (120, 131)]),
    st.sampled_from([64, 960, 1920]),
    st.sampled_from([0.001, 0.05, 0.6]),
)
def test_strands_lose_exactly_the_same(seed, shape, width, share):
    from rushes.picture import strands

    rng = np.random.default_rng(seed)
    alpha = np.where(rng.random(shape) < 0.6, 0, rng.random(shape) * 0.5).astype(np.float32)
    alpha[rng.random(shape) < share] = 0.9
    alpha.flat[rng.integers(alpha.size)] = 1.0  # a subject somewhere
    rgb = (rng.integers(100, 130, (*shape, 3)) / 255).astype(np.float32)
    matte = np.round(alpha * 65535).astype(np.uint16)
    with pytest.MonkeyPatch.context() as mp:
        want = strands._evidence(alpha, rgb, width), strands.drop_strands(matte, rgb)
        mp.setenv("RUSHES_NATIVE", "only")
        got = strands._evidence(alpha, rgb, width), strands.drop_strands(matte, rgb)
        mp.setenv("RUSHES_NATIVE", "shadow")
        strands.drop_strands(matte, rgb)
    for a, b in zip((*got[0], got[1]), (*want[0], want[1])):
        assert a.dtype == b.dtype
        np.testing.assert_array_equal(a, b)
    assert native.differences.get("strand_evidence", 0) == native.differences.get("strand_thin", 0) == 0


@built
def test_shadow_returns_python_and_notes_the_difference(monkeypatch):
    alphas, rgbs = _clip(3, 3, 80, 90)
    want = _post(alphas, rgbs, 1.0)
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    for a, b in zip(want, _post(alphas, rgbs, 1.0)):
        np.testing.assert_array_equal(a, b)
    assert native.differences["luma_rgb"] == 0 and native.differences["temporal"] <= 2 * LEVEL


@built
def test_sizes_that_do_not_fit_are_refused():
    lib = ctypes.CDLL(LIB)
    out = (ctypes.c_float * 2)()
    assert lib.rushes_luma_rgb((ctypes.c_uint8 * 3)(), ctypes.c_size_t(3), out, ctypes.c_size_t(2)) == 0


@built
def test_many_calls_keep_the_memory_flat(monkeypatch):
    resource = pytest.importorskip("resource")
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    small, big = np.zeros((4, 64, 64), np.float32), np.zeros((4, 72, 72), np.float32)
    for _ in range(200):
        native.temporal(big, big, small, small, 1.0)
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    for _ in range(10_000):
        native.temporal(big, big, small, small, 1.0)
    grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
    assert grown < 8 * (1 << 20 if os.uname().sysname == "Darwin" else 1 << 10)  # 8 MiB; KiB on Linux, bytes on a Mac


def _library(monkeypatch, tmp_path, content=b"one", mode="auto"):
    f = tmp_path / "kernels.so"
    f.write_bytes(content)
    native._content.cache_clear()
    monkeypatch.setenv("RUSHES_NATIVE_LIB", str(f))
    monkeypatch.setenv("RUSHES_NATIVE", mode)
    monkeypatch.setattr(native, "_load", lambda path: _Refuses())


def test_the_mattes_key_names_the_library(monkeypatch, tmp_path):
    from rushes.engines import BoundEngine
    from rushes.engines.matte_birefnet import birefnet

    key = BoundEngine(birefnet, ("cpu",)).fingerprint
    python = key()
    _library(monkeypatch, tmp_path)
    one = key()
    _library(monkeypatch, tmp_path, b"two")
    two = key()
    assert len({python, one, two}) == 3
    _library(monkeypatch, tmp_path, mode="shadow")  # Python's answers are used
    assert key() == python
    _library(monkeypatch, tmp_path)
    monkeypatch.setattr(native, "_load", lambda path: "it does not load")
    assert key() == python


def test_only_the_steps_that_use_it_carry_the_loader():
    from rushes.cache import fingerprint_modules

    for stage, uses in {"ingest": False, "matte": True}.items():  # else a change to the loader makes every step again
        assert ("rushes.native" in fingerprint_modules(f"rushes.stages.{stage}")) is uses


def test_a_workers_matte_is_named_after_the_workers_library(monkeypatch, tmp_path):
    from rushes.engines import BoundEngine
    from rushes.engines import remote as rm
    from rushes.engines.matte import MatteReq
    from rushes.engines.matte_birefnet import birefnet
    from rushes.engines.ports import compiled_material

    class Client(rm.Client):
        def __init__(self, material):
            super().__init__(rm.RemoteConfig("http://worker.invalid"))
            self.material = material

        def health(self, max_age=float("inf"), *, wait_s=0):  # noqa: ARG002
            info = {"version": birefnet.manifest.version, "backends": ["cuda"], "cache_material": {"cuda": self.material}}
            return {"engines": {birefnet.manifest.id: info}}

    def key(material, req=None):
        return BoundEngine(rm.RemoteEngine(birefnet, Client(material)), ("remote:cuda",)).fingerprint(req=req)

    req = MatteReq(tmp_path / "take.mp4", 0, 6, 25.0)
    monkeypatch.setattr("rushes.engines.matte_birefnet.INPUT_SIZE", {})  # no picture size to look up
    plain, theirs = {"precision": "fp16"}, {"precision": "fp16", "native": "blood-theirs"}
    python = key(plain), key(plain, req)
    named = key(theirs), key(theirs, req)
    assert python[0] != named[0] and python[1] != named[1]
    _library(monkeypatch, tmp_path)  # what this computer has does not matter to them
    assert (key(plain), key(plain, req)) == python and (key(theirs), key(theirs, req)) == named
    assert compiled_material(birefnet) == {"native": native.made_by()}  # what a worker with this library says


def _readonly(x):
    x.setflags(write=False)
    return x


@built
@pytest.mark.parametrize("shape", [(1, 19), (37, 1), (53, 77), (81, 129)])
def test_tile_edges_and_fill_decisions(monkeypatch, shape):
    from concurrent.futures import ThreadPoolExecutor

    rng = np.random.default_rng(17)
    h, w = shape
    rgb = _readonly(rng.integers(0, 256, (h, 2 * w, 3), np.uint8)[::-1, ::2])
    a = rng.random((h, 2 * w), np.float32)[:, ::2]
    a[:, :16] = 0.0
    a[:, 16:32] = 1.0
    a[:, 32:48] = rng.integers(253, 258, a[:, 32:48].shape) / 65535
    _readonly(a)
    small = A.MattePost(shape, (9, 13), 2, 1e-4, 0.6, 0.8)
    expected = small.g_lo(a)
    with ThreadPoolExecutor(3) as pool:

        def run(mode):
            monkeypatch.setenv("RUSHES_NATIVE", mode)
            p = A.MattePost(shape, shape, 2, 1e-4, 0.6, 0.8, pool, tile=16, near=4 / 65535)
            np.testing.assert_array_equal(small.g_lo(a), expected)
            prepared = p.prepare(a, a)
            frames = [p.push_guided(a, rgb), p.push(a, rgb, prepared=prepared), p.push_guided(a, rgb, reset=True)]
            return frames, (prepared[1], p.prev_c, p.computed, p.tiles)

        want, counts = run("off")
        for mode in ("only", "shadow"):
            got, actual = run(mode)
            assert actual == counts
            for q, ref in zip(got, want):
                assert q.dtype == np.uint16 and np.abs(q.astype(int) - ref).max() <= (0 if mode == "shadow" else 2)
    for name in ("guide", "flat", "fills"):
        assert native.differences[name] == 0
    if w > 48:
        for name in ("indices", "tile_light", "apply", "gather", "tile_values"):
            assert native.differences[name] == 0


@built
def test_temporal_step_boundary_and_nonfinite_inputs(monkeypatch):
    zero = np.zeros((16, 16), np.float32)
    now = zero + np.nextafter(np.float32(A._STEP_MOTION), np.float32(1))

    def step():
        post = A.MattePost(zero.shape, zero.shape, 2, 1e-3, 1, 0)
        post.push_guided(zero, zero)
        return post.push_guided(zero + 1, now)

    want = step()
    a = np.array([[1.0, 0.1, np.nan, 0.3]], np.float32)
    maps = A._guided_maps(a, np.ones_like(a), 1, 1e-3)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    np.testing.assert_array_equal(step(), want)
    np.testing.assert_array_equal(A._guided_maps(a, np.ones_like(a), 1, 1e-3), maps)
    big, small = zero[None, :9, :9], zero[None, :1, :1]
    assert np.isnan(A._temporal_tiles(big, big, small + np.nan, small, 1)).all()
    taps = (small[0].astype(int), small[0].astype(int), small[0])
    assert np.isnan(native.enlarge(np.array([[[0, 0.8, 0.5, 1]]], np.float32), small + np.nan, taps, taps)).all()


def test_shadow_reports_a_missing_value_or_different_shape(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    want = np.zeros(1)
    for got in (np.array([np.nan]), np.zeros(2)):
        native.differences.clear()
        assert native.pick("mask", lambda got=got: got, lambda: want) is want
        assert native.differences["mask"] == float("inf")


@built
@pytest.mark.parametrize("shape", [(1, 1), (1, 17), (19, 1), (37, 131)])
def test_dropout_masks_and_background_are_exact(monkeypatch, shape):
    from rushes.picture import dropout

    rng = np.random.default_rng(102)
    h, w = shape
    pictures = rng.random((5, h, 2 * w, 3), np.float32)[:, ::-1, 1::2]
    _readonly(pictures)
    alpha = rng.choice(np.array([0, 0.05, 0.05001, np.nan], np.float32), (5, h, 2 * w))[:, :, ::-2]
    for masks in (np.zeros_like(alpha), np.ones_like(alpha), alpha):
        _readonly(masks)
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        hidden = [dropout._hide(a) for a in masks]
        want = dropout._background(iter(pictures), iter(masks))
        for mode in ("only", "shadow"):
            monkeypatch.setenv("RUSHES_NATIVE", mode)
            for a, mask in zip(masks, hidden):
                got = dropout._hide(a)
                assert got.dtype == bool and got.tobytes() == mask.tobytes()
            np.testing.assert_array_equal(dropout._background(iter(pictures), iter(masks)), want)
    assert native.differences["dropout_hide"] == native.differences["median"] == 0


@built
def test_dropout_nan_and_broadcast_are_left_to_python(monkeypatch):
    from rushes.picture import dropout

    pictures = np.array([np.nan, 0, 1], np.float32).reshape(3, 1, 1, 1)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    np.testing.assert_array_equal(dropout._background(pictures, np.zeros((3, 1, 1), np.float32)), [[[0.5]]])
    assert dropout._background([np.ones((1, 2, 3), np.float32)], [np.zeros((2, 1), np.float32)]).shape == (2, 2, 3)
    assert native.median(np.zeros((1, 4, 2, 3), np.float32), np.zeros((1, 4, 2), bool), slice(None, None, 2)) is None


@built
@pytest.mark.parametrize("shape", [(31, 73), (51, 1003), (76, 1920), (132, 3840)])
def test_strand_boxes_keep_factors_and_counts_are_exact(monkeypatch, shape):
    from rushes.picture import strands

    rng = np.random.default_rng(433)
    h, w = shape
    a = np.zeros((h, w * 2), np.uint16)[:, ::-2]
    a[:, w // 4 : w // 2] = 65535
    a[1 : h // 3, 3 * w // 4 : 3 * w // 4 + 9] = 13000
    a[-6:, -6:] = 9000
    rgb = _readonly(rng.integers(105, 119, (h, 2 * w, 3), np.uint8)[::-1, ::2])
    for q in (np.zeros_like(a), np.full_like(a, 65535), np.full_like(a, 9000), a):
        _readonly(q)
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        expected = strands._drop_box(q, rgb)
        counts = strands.strand_residue(strands._unit(q), rgb)
        assert (expected is not None) == (q is a)
        for mode in ("only", "shadow"):
            monkeypatch.setenv("RUSHES_NATIVE", mode)
            got = strands._drop_box(q, rgb)
            if expected is None:
                assert got is None and strands.drop_strands(q, rgb) is q
            else:
                assert got[0] == expected[0]
                np.testing.assert_array_equal(got[1], expected[1])
            assert strands.strand_residue(strands._unit(q), rgb) == counts
    assert native.differences["strand_drops"] == 0


@built
def test_nan_colour_uses_the_installed_python_filters(monkeypatch):
    from rushes.picture import strands

    a = np.array([[1, 0, 0, 0, 0.1, 0, 0, 0]], np.float32)
    rgb = np.zeros((*a.shape, 3), np.float32)
    rgb[0, 4, 0] = np.nan
    want = strands._evidence(a, rgb, 8)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    for got, expected in zip(strands._evidence(a, rgb, 8), want):
        np.testing.assert_array_equal(got, expected)
    assert strands._drop_box(a, rgb) is None


@built
@pytest.mark.parametrize(
    "name",
    [
        "guide",
        "constants",
        "indices",
        "gather",
        "tile_light",
        "apply",
        "fills",
        "dropout_hide",
        "strand_candidates",
        "strand_drops",
    ],
)
def test_new_calls_discard_refused_answers(monkeypatch, name):
    from rushes.picture import dropout, strands

    a = np.zeros((17, 39), np.float32)
    a[:, 2:11] = 1.0
    a[6:11, 30] = 0.2
    rgb = np.zeros((*a.shape, 3), np.uint8)

    def run():
        if name == "dropout_hide":
            return dropout._background([rgb.astype(np.float32)], [a])
        if name.startswith("strand"):
            return strands.drop_strands(np.rint(a * 65535).astype(np.uint16), rgb)
        if name == "guide":
            return A.MattePost(a.shape, (5, 12), 1, 1e-3, 1, 0).g_lo(a)
        p = A.MattePost(a.shape, a.shape, 1, 1e-3, 1, 0)
        if name == "gather":
            return p.push_guided(a, rgb)
        return p.push(a, rgb)

    want = run()
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    lib = native.library()
    monkeypatch.setattr(lib, "rushes_" + name, lambda *_: 0)
    monkeypatch.setattr(lib, "blood_last_trap_code", lambda: 7)
    np.testing.assert_array_equal(run(), want)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match=f"{name} stopped with code 7"):
        run()


@built
def test_shapes_are_checked_before_flattening(monkeypatch):
    from rushes.picture import strands

    monkeypatch.setenv("RUSHES_NATIVE", "only")
    a = np.zeros((1, 1, 2), np.float32)
    luma = np.zeros((1, 9, 10), np.float32)
    assert native.temporal(luma, luma.transpose(0, 2, 1), a, a, 1.0) is None
    assert native.guided(a[0], a[0].astype(np.float64), 1, 1e-3) is None
    assert native.strand_evidence(a[0], a[0], *strands._limits(2)) is None
    assert native.tiles(a[0], np.zeros((1, 2), int), np.zeros((2, 1), int)) is None
    for empty in (np.empty((0, 7), np.float32), np.empty((3, 0), np.float32)):
        assert native.dropout_hide(empty, 0.05) is None
        assert native.strand_candidates(empty, *strands._limits(7)) is None
        assert native.guide(empty, (1, 1)) is None


def _same_pixels(got, want):
    assert got.dtype == want.dtype and got.shape == want.shape
    np.testing.assert_array_equal(got, want)
    assert got.tobytes() == want.tobytes()


@built
@pytest.mark.parametrize("shape", [(1, 1), (1, 91), (41, 1), (25, 67)])
def test_skin_pixel_steps_have_the_same_bits(monkeypatch, shape):
    from rushes.picture import skin

    rng = np.random.default_rng(491)
    h, w = shape
    x = _readonly(rng.standard_normal((h, w * 2, 3), np.float32)[::-1, ::2])
    points = rng.random((478, 2)) * shape[::-1]
    points[skin.FEATURES["lips"], 1] += h / 4

    def run():
        return (
            skin.dither_round(x, 13, 47),
            skin.dither_round(x[..., 0], 1, 3),
            skin._mix(x, skin._M),
            skin._mix(x[0], skin._M_INV),
            skin.luma(x),
            skin._beard(shape, points),
            skin._beard(shape, points.astype(np.float32)),
            skin._beard(shape, np.zeros_like(points)),
        )

    want = run()
    for mode in ("only", "shadow", "auto"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        for a, b in zip(run(), want, strict=True):
            _same_pixels(a, b)
    assert native.differences == {"dither": 0, "mix": 0, "beard": 0}


@built
@pytest.mark.parametrize("ypix", ["yuv420p", "yuv422p10le", "yuv444p", "yuv420p16le"])
@pytest.mark.parametrize("shape", [(1, 1), (1, 47), (17, 1), (33, 2), (53, 79)])
def test_retouched_planes_and_keep_masks_are_exact(monkeypatch, shape, ypix):
    from types import SimpleNamespace

    from rushes.picture import skin
    from rushes.stages import skin as stage

    rng = np.random.default_rng(726)
    h, w = shape
    depth = stage.yuv_layout(ypix)[1]
    dtype, full = (np.uint16, 65535.0) if depth > 8 else (np.uint8, 255.0)
    frame = _readonly(rng.integers(0, int(full) + 1, (h, w * 2, 3), dtype)[::-1, ::2])
    planes = [_readonly(rng.integers(0, 2**depth, s, dtype)[:, ::-1]) for s in stage._plane_shapes(ypix, (w, h))]
    before = [p.copy() for p in (frame, *planes)]

    def run():
        out, layer, where = skin.retouch_layer_render(prepared)
        # A nonzero change even outside the mask exercises the keep maps.
        yuv, (b, keep, cbox, keep_c) = stage.splice(planes, layer + spread, box, mask, colour, ypix, full)
        return (out, layer, *yuv, keep, keep_c), (where, b, cbox)

    for share, matrix, src_range in [(0, "bt709", "tv"), (0.03, "bt2020", "tv"), (1, "smpte170m", "pc")]:
        colour = SimpleNamespace(matrix=matrix, src_range=src_range)
        box = x0, y0, x1, y1 = (int(w > 3), int(h > 3), w, h)
        mask = rng.random((h, 2 * w, 2), np.float32)[:, ::-2]
        mask[rng.random(shape) >= share] = 0
        m = _readonly(mask)[y0:y1, x0:x1]
        deltas = rng.standard_normal((*m.shape[:2], 6), np.float32)[:, ::-1]
        roi = frame[y0:y1, x0:x1].astype(np.float32)
        prepared = skin.PreparedRetouch(frame, roi, m[..., :1], m[..., 1:], deltas, box, full, 0.6)
        spread = rng.standard_normal(roi.shape, np.float32) * (0.02 * full)
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        want, boxes = run()
        for mode in ("only", "shadow", "auto"):
            monkeypatch.setenv("RUSHES_NATIVE", mode)
            got, actual = run()
            assert actual == boxes
            for a, b in zip(got, want, strict=True):
                _same_pixels(a, b)
    for a, b in zip((frame, *planes), before, strict=True):
        _same_pixels(a, b)
    assert native.differences == {"retouch": 0, "splice": 0}


@built
@pytest.mark.filterwarnings("ignore:invalid value:RuntimeWarning")
def test_a_retouch_that_is_not_a_number_is_left_to_python(monkeypatch):
    from types import SimpleNamespace

    from rushes.picture import skin
    from rushes.stages import skin as stage

    frame, mask = np.full((8, 8, 3), 90, np.uint8), np.ones((8, 8, 2), np.float32)
    deltas = np.zeros((8, 8, 6), np.float32)
    deltas[3, 4, 1] = np.nan
    box, roi = (0, 0, 8, 8), frame.astype(np.float32)
    prepared = skin.PreparedRetouch(frame, roi, mask[..., :1], mask[..., 1:], deltas, box, 255.0, 0.6)
    planes = [np.full(s, 90, np.uint8) for s in ((8, 8), (4, 4), (4, 4))]
    colour = SimpleNamespace(matrix="bt709", src_range="tv")
    got = {}
    for mode in ("off", "auto"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        out, layer, _ = skin.retouch_layer_render(prepared)
        got[mode] = [out, layer, *stage.splice(planes, layer, box, mask, colour, "yuv420p", 255.0)[0]]
    for a, b in zip(got["auto"], got["off"], strict=True):
        _same_pixels(a, b)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match="retouch"):
        skin.retouch_layer_render(prepared)
    with pytest.raises(RushesError, match="splice"):
        stage.splice(planes, layer, box, mask, colour, "yuv420p", 255.0)
    with pytest.raises(RushesError, match="dither"):
        skin.dither_round(roi, -1, 0)


@built
@pytest.mark.parametrize("shape", [(1, 1), (1, 97), (51, 1), (49, 71), (31, 1921), (29, 2883), (25, 3841)])
@pytest.mark.parametrize("dtype", [np.uint8, np.uint16, np.float32])
def test_masked_ranges_have_the_same_bits(monkeypatch, shape, dtype):
    from rushes.picture import bokeh

    rng = np.random.default_rng(359)
    h, w = shape
    y = _readonly((rng.random((h, w * 2)) * 255).astype(dtype)[::-1, ::2])
    for share, reach in [(0, 1), (0.02, 7), (1, 13)]:
        mask = _readonly((rng.random((h, w * 2)) < share)[:, ::-2])
        band = (rng.random((h, w * 2)) < 0.15)[:, ::2]
        if share == 0:
            band[:] = True
        elif share == 1:
            # The crop begins on a block boundary but ends partway through the last block.
            band[:] = False
        band[h // 2, w // 2] = True
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        want = bokeh._masked_range(y, mask, _readonly(band), reach)
        for mode in ("only", "shadow", "auto"):
            monkeypatch.setenv("RUSHES_NATIVE", mode)
            got = bokeh._masked_range(y, mask, band, reach)
            for a, b in zip(got, want, strict=True):
                _same_pixels(a, b)
    assert native.differences == {"range_near": 0}


@built
@pytest.mark.parametrize("shape", [(1, 1), (1, 19), (33, 1), (17, 53), (23, 1031), (515, 69)])
def test_luma_band_counts_are_exact(monkeypatch, shape):
    from rushes.picture import bokeh

    rng = np.random.default_rng(69)
    h, w = shape
    out, src, blur = rng.random((3, h, 2 * w), np.float32)[:, ::-1, ::2]
    src[:] = 0.2 + 0.5 * src
    blur[:] = 0.3 + 0.4 * blur
    alpha = rng.choice(np.array([0.0, 0.019, 0.02, 0.49, 0.5, 0.999, 1.0], np.float32), (h, 2 * w))[:, ::-2]
    clipped, grain = (rng.random((2, h, w)) < 0.2)[:, :, ::-1]
    # A clamped grain sample whose change is invisible at black or white.
    out[0, ::2] = src[0, ::2] = blur[0, ::2] = 0.0
    out[0, 1::2] = src[0, 1::2] = blur[0, 1::2] = 1.0
    clipped[0], grain[0] = False, True
    for a in (np.zeros(shape), np.ones(shape), np.full(shape, 0.5), alpha):
        for flags in ({}, {"clipped": clipped, "grain": grain, "quantum": 1 / 219}):
            monkeypatch.setenv("RUSHES_NATIVE", "off")
            want = bokeh.band_range_luma(out, a, blur, src, **flags)
            for mode in ("only", "shadow", "auto"):
                monkeypatch.setenv("RUSHES_NATIVE", mode)
                got = bokeh.band_range_luma(out, a, blur, src, **flags)
                assert got == want and all(type(n) is int for n in got)
    assert native.differences == {"band_range_luma": 0}


@built
@pytest.mark.parametrize("shape", [(1, 1), (1, 31), (19, 1), (39, 61), (9, 1921)])
@pytest.mark.parametrize("ypix", ["yuv420p", "yuv422p10le", "yuv444p16le"])
def test_yuv_background_planes_clips_and_alpha_are_exact(monkeypatch, shape, ypix):
    from rushes.picture import bokeh, yuv

    rng = np.random.default_rng(23)
    h, w = shape
    lay = yuv.layout(ypix)
    cw, ch = lay.chroma_size(w, h)

    def planes():
        return tuple(
            _readonly(rng.integers(0, 2**lay.bits, (ph, pw * 2), lay.dtype)[::-1, 1::2]) for ph, pw in (shape, (ch, cw), (ch, cw))
        )

    base, new, old = planes(), planes(), planes()
    alpha = rng.random((h, 2 * w), np.float32)[:, ::-2]
    alpha[0, ::2] = 1
    keep = (rng.random((h, 2 * w)) < 0.1)[:, ::2]
    keep[-1, -1] = True
    empty = np.zeros(shape, bool)

    def run(a, kept, colour_range):
        result, background, clipped, used = bokeh.composite_yuv(
            base,
            a,
            None,
            None,
            (w, h),
            "bt709",
            colour_range,
            lay,
            keep=kept,
            backgrounds=(new, old),
            return_background=True,
            return_clipped=True,
            return_alpha=True,
        )
        assert background is new
        return *result, clipped, used

    for a, kept, colour_range in [
        (np.zeros(shape), empty, "tv"),
        (np.ones(shape), ~empty, "pc"),
        (np.full(shape, 0.5), None, "tv"),
        (_readonly(alpha), _readonly(keep), "tv"),
        (alpha, None, "pc"),
    ]:
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        want = run(a, kept, colour_range)
        for mode in ("only", "shadow", "auto"):
            monkeypatch.setenv("RUSHES_NATIVE", mode)
            for x, y in zip(run(a, kept, colour_range), want, strict=True):
                _same_pixels(x, y)
    assert native.differences == {"range_near": 0, "composite_yuv": 0}


@built
@pytest.mark.parametrize("value", [-0.0, np.nan])
def test_ambiguous_range_values_stay_with_scipy(monkeypatch, value):
    from rushes.picture import bokeh

    y = np.array([[0, value]], np.float32)
    band = np.ones_like(y, bool)
    want = bokeh._masked_range(y, band, band, 1)
    for mode in ("auto", "shadow"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        for got, expected in zip(bokeh._masked_range(y, band, band, 1), want, strict=True):
            _same_pixels(got, expected)
    assert "range_near" not in native.differences
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match="range_near"):
        bokeh._masked_range(y, band, band, 1)


@built
def test_a_refused_chroma_plane_discards_the_whole_composite(monkeypatch):
    from rushes.picture import bokeh, yuv

    lay = yuv.layout("yuv444p")
    a = np.full((3, 5), 0.5, np.float32)
    base, new, old = [tuple(np.full(a.shape, v, np.uint8) for _ in range(3)) for v in (41, 120, 51)]

    def run():
        return bokeh.composite_yuv(base, a, None, None, (5, 3), "bt709", "tv", lay, backgrounds=(new, old))

    want = run()
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    lib = native.library()
    call = lib.rushes_composite_yuv_u8
    calls = 0

    def refuse_second(*args):
        nonlocal calls
        calls += 1
        return native.PYTHON if calls % 2 == 0 else call(*args)

    monkeypatch.setattr(lib, "rushes_composite_yuv_u8", refuse_second)
    for got, expected in zip(run(), want, strict=True):
        _same_pixels(got, expected)
    assert calls == 2
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match="composite_yuv"):
        run()


@built
@pytest.mark.parametrize("sub", ["420", "422", "444"])
@pytest.mark.parametrize("depth", ["", "10le", "16le"])
@pytest.mark.parametrize("shape", [(1, 1), (1, 31), (19, 1), (37, 73), (52, 108)])
def test_yuv_conversions_have_the_same_bits(monkeypatch, sub, depth, shape):
    from rushes.picture import yuv

    rng = np.random.default_rng(268)
    lay = yuv.layout(f"yuv{sub}p{depth}")
    h, w = shape
    cw, ch = lay.chroma_size(w, h)
    small = max(1, w // 4), max(1, h // 4)
    planes = tuple(
        _readonly(rng.integers(0, 2**lay.bits, (ph, 2 * pw), lay.dtype)[::-1, ::2]) for ph, pw in (shape, (ch, cw), (ch, cw))
    )
    rgb = _readonly(rng.uniform(-0.1, 1.1, (small[1], small[0] * 2, 3)).astype(np.float32)[:, ::-2])

    def run(matrix, levels):
        return (
            yuv.yuv_to_rgb(*planes, matrix, levels, lay),
            yuv.yuv_to_rgb_resized(*planes, matrix, levels, lay, small),
            *yuv.rgb_to_yuv_resized(rgb, (w, h), matrix, levels, lay),
        )

    for matrix in (*yuv._K, "unknown"):
        for levels in ("pc", "tv"):
            monkeypatch.setenv("RUSHES_NATIVE", "off")
            want = run(matrix, levels)
            for mode in ("only", "auto", "shadow"):
                monkeypatch.setenv("RUSHES_NATIVE", mode)
                for got, expected in zip(run(matrix, levels), want, strict=True):
                    _same_pixels(got, expected)
    names = {"yuv_to_rgb", "yuv_to_rgb_resized", "yuv_planes", "yuv_codes"}
    if shape == (52, 108):
        names.add("quarter")
    assert native.differences == dict.fromkeys(names, 0)


@built
@pytest.mark.parametrize("pillow", [False, True])
@pytest.mark.parametrize("fmt", ["yuv420p", "yuv422p10le", "yuv444p16le"])
@pytest.mark.parametrize("size", [(1, 1), (21, 13)])
def test_yuv_resize_keeps_the_installed_filters(monkeypatch, pillow, fmt, size):
    import sys

    from rushes.picture import yuv

    if pillow:
        monkeypatch.setitem(sys.modules, "cv2", None)
    lay = yuv.layout(fmt)
    rng = np.random.default_rng(398)
    w, h = size
    cw, ch = lay.chroma_size(w * 4, h * 4)
    y = rng.integers(0, 2**lay.bits, (h * 4, w * 8), lay.dtype)[:, ::-2]
    y[:4, :4] = 2**lay.bits - 1
    y[0, 0] -= 1
    u, v = rng.integers(0, 2**lay.bits, (2, ch, cw), lay.dtype)

    def run():
        proxy = yuv.yuv_to_rgb_resized(y, u, v, "bt601", "pc", lay, (w, h))
        return yuv._resize(y, (w, h), area=True), proxy, *yuv.rgb_to_yuv_resized(proxy, (4 * w, 4 * h), "bt601", "tv", lay)

    monkeypatch.setenv("RUSHES_NATIVE", "off")
    want = run()
    assert want[0][0, 0] == 2**lay.bits - 1 - 1 / 16
    for mode in ("only", "auto", "shadow"):
        monkeypatch.setenv("RUSHES_NATIVE", mode)
        for got, expected in zip(run(), want, strict=True):
            _same_pixels(got, expected)
    assert native.differences["quarter"] == 0


@built
@pytest.mark.parametrize("bits", [8, 9, 10, 12, 14, 16])
def test_yuv_codes_round_every_half_to_even(monkeypatch, bits):
    dtype = np.dtype(np.uint8 if bits == 8 else np.uint16)
    full = 2**bits - 1
    half = np.arange(-1, full + 1, dtype=np.float32) + 0.5
    plane = _readonly(np.stack([np.nextafter(half, -np.inf), half, np.nextafter(half, np.inf)])[:, ::-1])
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    _same_pixels(native.yuv_codes(plane, dtype, 0, 1, full), np.clip(np.rint(plane), 0, full).astype(dtype))


@built
def test_yuv_refusal_and_shadow_return_the_python_pixels(monkeypatch):
    from rushes.picture import yuv

    lay = yuv.layout("yuv444p")
    p = np.full((1, 1), 128, np.uint8)

    def run():
        return yuv.yuv_to_rgb(p, p, p, "bt709", "tv", lay)

    want = run()
    monkeypatch.setenv("RUSHES_NATIVE", "shadow")
    monkeypatch.setattr(native, "yuv_to_rgb", lambda *args: np.zeros_like(want))
    _same_pixels(run(), want)
    assert native.differences["yuv_to_rgb"] > 0
    monkeypatch.setattr(native, "yuv_to_rgb", lambda *args: None)
    monkeypatch.setenv("RUSHES_NATIVE", "auto")
    _same_pixels(run(), want)
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    with pytest.raises(RushesError, match="yuv_to_rgb"):
        run()
    with pytest.raises(RushesError, match="yuv_codes"):
        yuv.rgb_to_yuv_resized(np.full((1, 1, 3), np.nan, np.float32), (1, 1), "bt709", "tv", lay)


@built
def test_yuv_shapes_are_checked_before_flattening(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    y = np.zeros((4, 8), np.uint8)
    u = np.zeros((2, 4), np.uint8)
    assert native.yuv_to_rgb((y, u.T, u.T), (1.0,) * 9, 1, 1) is None
    assert native.yuv_to_rgb((y, u, u.astype(np.uint16)), (1.0,) * 9, 1, 1) is None
    assert native.yuv_planes(np.zeros((4, 8, 4), np.float32), (1.0,) * 5) is None
    assert native.quarter(y.reshape(2, 16)) is None
    assert native.yuv_codes(y, y.dtype, 0.0, 255.0, 255) is None
