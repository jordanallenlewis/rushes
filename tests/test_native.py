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
