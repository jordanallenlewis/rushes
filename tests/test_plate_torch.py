"""The device versions of the plate, blur and edge measurements against their references (#1086), on PyTorch's CPU."""

from __future__ import annotations

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from rushes.picture import bokeh, halo, plate  # noqa: E402
from rushes.picture import plate_torch as pt  # noqa: E402
from rushes.stages.bokeh import _Flicker  # noqa: E402

H, W, GROW = 271, 481, 3  # odd: the pyramid pads


def up(a):
    a = np.asarray(a)
    return torch.from_numpy(np.ascontiguousarray(a.transpose(2, 0, 1) if a.ndim == 3 else a))


def down(t):
    a = t.numpy()
    return a.transpose(1, 2, 0) if a.ndim == 3 else a


def near(got, want, tol=2e-5):
    got = down(got) if hasattr(got, "numpy") else got
    assert got.shape == want.shape and np.abs(got - want).max() <= tol, np.abs(got - want).max()


def scene(shift=0, gap=False, light=1.0):
    """A person who moves over a wall with a bright window; ``gap``: soft holes in the cut-out, as in hair."""
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    bg = np.stack([0.4 + 0.2 * np.sin(xx / 9), 0.4 + 0.2 * np.cos(yy / 7), 0.3 + 0 * xx], -1) + (xx > 380)[..., None] * 0.3
    bg = bg * light + rng.normal(0, 0.004, bg.shape)
    d = np.hypot((xx - 200 - shift) / 80, (yy - 170) / 120)
    a = np.clip((1.05 - d) / 0.08, 0, 1).astype(np.float32)
    if gap:
        a[120:130, 190:215] = 0.2
    frame = np.clip(a[..., None] * [0.8, 0.5, 0.4] + (1 - a[..., None]) * bg, 0, 1).astype(np.float32)
    if gap:
        frame[120:130, 190:215] = np.clip(bg, 0, 1)[120:130, 190:215]
    return frame, a


def test_the_mask_around_the_subject_is_the_same():
    _, a = scene(gap=True)
    for grow in (0, 1, 2, 3, 4, 7):
        for alpha in (a, np.zeros_like(a), np.ones_like(a), np.roll(a, 250, 1)):  # also touching the frame's border
            assert np.array_equal(pt.hole_mask(up(alpha), grow).numpy(), plate.hole_mask(alpha, grow))


def test_each_step_gives_the_reference_result():
    frame, a = scene(gap=True)
    for size in ((240, 135), (481, 271), (700, 400), (100, 271)):
        near(pt.resize(up(frame), size), plate.resize(frame, size))
        near(pt.resize(up(a), size), plate.resize(a, size))
    shots = [scene(s) for s in (-60, -30, 0, 0, 25)]
    frames, alphas = [f for f, _ in shots], [x for _, x in shots]
    want, unseen = plate.clean_plate(frames, alphas, GROW, return_unseen=True)
    got, got_unseen = pt.clean_plate([up(f) for f in frames], [up(x) for x in alphas], GROW)
    assert unseen.any() and np.array_equal(got_unseen.numpy(), unseen)
    near(got, want, 1e-4)
    seen, changed = plate.recover_unseen_background(frame, a, want, unseen, GROW)
    back, also = pt.recover_unseen_background(up(frame), up(a), up(want), up(unseen), GROW)
    assert changed and also
    near(back, seen, 1e-4)
    none = np.zeros_like(unseen)
    assert pt.recover_unseen_background(up(frame), up(a), up(want), up(none), GROW)[1] is False
    near(pt.fill_background(up(frame), up(a), GROW), plate.fill_background(frame, a, None, GROW), 1e-4)
    near(pt.fill_background(up(frame), up(a * 0), GROW), frame)
    for r in (0.2, 3.3, 9.6, 41.0):
        near(pt.layered_blur(up(want), r), bokeh.layered_blur(want, None, r), 1e-4)
    for weight in (np.zeros_like(a), (a > 0.999).astype(np.float32), np.ones_like(a)):
        near(pt.push_pull(up(frame), up(weight)), plate.push_pull(frame, weight), 1e-4)


def test_the_measurements_are_the_reference_ones():
    frame, a = scene()
    y, blurred = frame.mean(-1), bokeh.layered_blur(frame, None, 6.0).mean(-1)
    out = y.copy()
    out[140:150, 100:135] = 0.0  # a dark rim on the edge
    clipped = np.zeros(a.shape, bool)
    clipped[170:180, 100:140] = True
    want = bokeh.band_range_luma(out, a, blurred, y, quantum=1 / 219, clipped=clipped)
    got = pt.band_range_luma(up(out), up(a), up(blurred), up(y), 1 / 219, up(clipped))
    assert tuple(got.tolist()) == want and want[0] > want[2] > 0  # both kinds are in the scene
    # grain in black on black and white on white is left out, beside anything else it counts
    rng = np.random.default_rng(8)
    ends = rng.choice([0.0, 0.02, 0.05, 0.08, 0.1, 0.5, 0.9, 0.96, 0.99, 1.0], (3, 40, 50)).astype(np.float32)
    soft, noisy = np.full((40, 50), 0.4, np.float32), rng.random((40, 50)) > 0.3
    want = bokeh.band_range_luma(ends[0], soft, ends[1], ends[2], grain=noisy, clipped=noisy & (ends[0] == 0.5))
    got = pt.band_range_luma(*(up(x) for x in (ends[0], soft, ends[1], ends[2])), 0.0, up(noisy & (ends[0] == 0.5)), up(noisy))
    assert tuple(got.tolist()) == want and 0 < want[2] < np.count_nonzero(noisy)
    for g, luma in zip(pt.halo_deviations(up(a), up(out), up(y)), (out, y)):
        w = halo.halo_deviations(a, luma)
        assert g is not None and w is not None and g.shape == w.shape and np.abs(g - w).max() < 1e-3
    assert pt.halo_deviations(up(np.ones_like(a)), up(y)) == [None]


def test_the_decisions_are_the_reference_ones():
    steady = [scene(s) for s in (-20, 0, 20)]
    stepped = [*steady, scene(0, light=1.4)]
    for shots in (steady, stepped):
        f, a = [x for x, _ in shots], [x for _, x in shots]
        assert pt.lighting_steady([up(x) for x in f], [up(x) for x in a], GROW) == plate.lighting_steady(f, a, GROW)
    assert not plate.lighting_steady([x for x, _ in stepped], [x for _, x in stepped], GROW)
    wall, _ = scene(400)
    for patch in (0, 4, 40):  # nothing, a sliver, a duplicate of the person
        ghost = wall.copy()
        ghost[20 : 20 + 2 * patch, 20 : 20 + patch] += 0.5
        f, a = steady[0]
        want = plate.frame_agrees(f, a, ghost, GROW)
        assert pt.frame_agrees(up(f), up(a), up(ghost), GROW) == want


def test_the_flicker_is_the_reference_one():
    ref, got = _Flicker(), pt.Flicker()
    rng = np.random.default_rng(0)
    still = rng.random((20, 30, 3), np.float32)
    bg = rng.random((20, 30)) > 0.3
    for k in range(6):
        img = still if k in (2, 3) else rng.random((20, 30, 3), np.float32)
        mask = bg if k != 4 else bg & False
        ref.add(img, mask, k != 1)
        got.add(up(img) if k != 3 else got.prev, up(mask), k != 1)
    assert got.value() == pytest.approx(ref.value(), abs=1e-6)
    assert pt.Flicker().value() is None
