"""Hair edge (#116): the cut-out keeps strands crisp without a halo or a hard cut, and changes only the hair band."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from scipy import ndimage as ndi

from rushes.thumbs.matte_head import HAIR_EYE_SHARE, refine_alpha

SIZE = 720
FACE = [250.0, 360.0, 220.0, 260.0]  # x, y, w, h px


def _scene(hair=(0.16, 0.11, 0.08), background=(0.78, 0.82, 0.86), seed=0):
    """A head with ~90 thin, anti-aliased strands over a plain background, and a model matte that, like a ~1 MP model
    scaled up, smears them into a soft ramp."""
    rng = np.random.default_rng(seed)
    ss = 4
    big = np.zeros((SIZE * ss, SIZE * ss), np.uint8)
    cx, cy, rx, ry = 360 * ss, 420 * ss, 150 * ss, 190 * ss
    cv2.ellipse(big, (cx, cy), (rx, ry), 0, 0, 360, 255, -1)
    cv2.rectangle(big, (cx - 260 * ss, cy + 150 * ss), (cx + 260 * ss, SIZE * ss), 255, -1)
    for _ in range(90):
        t = rng.uniform(np.pi * 1.05, np.pi * 1.95)
        x0, y0 = cx + rx * np.cos(t), cy + ry * np.sin(t)
        length, bend = rng.uniform(15, 55) * ss, rng.uniform(-0.5, 0.5)
        points = [(x0 + np.cos(t + bend * s) * length * s, y0 + np.sin(t + bend * s) * length * s) for s in np.linspace(0, 1, 12)]
        cv2.polylines(big, [np.int32(points)], False, 255, int(rng.uniform(1.0, 2.2) * ss), cv2.LINE_AA)
    truth = cv2.resize(big, (SIZE, SIZE), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    plate = np.empty((SIZE, SIZE, 3), np.float32)
    plate[:] = background  # one colour, or a whole picture
    plate += rng.normal(0, 0.01, plate.shape).astype(np.float32)
    rgb = truth[..., None] * np.asarray(hair, np.float32) + (1 - truth[..., None]) * plate
    small = cv2.resize(truth, (SIZE // 4, SIZE // 4), interpolation=cv2.INTER_AREA)
    raw = ndi.gaussian_filter(cv2.resize(small, (SIZE, SIZE), interpolation=cv2.INTER_LINEAR), 1.5).astype(np.float32)
    return np.uint8(np.clip(rgb * 255, 0, 255)), raw, truth


def _foliage(seed=1):
    """Dark leaves against a bright sky, as behind someone filmed outdoors: near-hair colours next to near-white ones."""
    rng = np.random.default_rng(seed)
    leaves = ndi.gaussian_filter(rng.normal(size=(SIZE, SIZE)), 5) > 0
    plate = np.where(leaves[..., None], np.float32((0.14, 0.13, 0.09)), np.float32((0.62, 0.80, 0.95)))
    return ndi.gaussian_filter(plate, (0.8, 0.8, 0)).astype(np.float32)


def _hair_band(truth):
    head = ndi.binary_opening(truth > 0.5, iterations=8)
    band = (ndi.distance_transform_edt(~head) < 60) & (ndi.distance_transform_edt(head) < 6)
    band[int(FACE[1] + HAIR_EYE_SHARE * FACE[3]) :] = False
    return band


def _measure(alpha, truth):
    band = _hair_band(truth)
    clear = (truth < 0.02) & band & (ndi.distance_transform_edt(truth < 0.02) > 3)
    return {
        "error": float(np.abs(alpha - truth)[band].mean()),
        "leak": float(alpha[clear].mean()),
        "translucent": float(((alpha > 0.05) & (alpha < 0.95))[band].mean()),
        "crisp": float(np.hypot(*np.gradient(alpha))[band & (np.abs(truth - 0.5) < 0.45)].mean()),
    }


def test_hair_strands_are_crisp_without_halo_or_hard_cut():
    rgb, raw, truth = _scene()
    before = _measure(refine_alpha(rgb, raw, pull_px=0), truth)  # no face: the model matte, as before #116
    after = _measure(refine_alpha(rgb, raw, pull_px=0, face=FACE), truth)
    reference = _measure(truth, truth)
    assert after["error"] < 0.5 * before["error"]
    assert after["crisp"] > 2.0 * before["crisp"]
    assert after["crisp"] <= 1.1 * reference["crisp"]  # no harder than the true edge: no hard cut
    assert after["leak"] <= before["leak"]  # no veil or halo past the strands
    assert after["translucent"] >= 0.7 * reference["translucent"]  # strand edges keep their partial cover


def test_only_the_hair_band_changes():
    rgb, raw, truth = _scene()
    before = refine_alpha(rgb, raw, pull_px=0)
    after = refine_alpha(rgb, raw, pull_px=0, face=FACE)
    eye_line = int(FACE[1] + HAIR_EYE_SHARE * FACE[3])
    np.testing.assert_array_equal(after[eye_line:], before[eye_line:])  # face, neck and shoulders keep the model matte
    changed = np.abs(after - before) > 1e-6
    assert changed.any()
    far = ndi.distance_transform_edt(raw < 0.02) > 40
    assert not (changed & far).any()


@pytest.mark.parametrize("hair", [(0.74, 0.79, 0.83)])
def test_hair_that_matches_the_background_keeps_the_model_matte(hair):
    rgb, raw, _truth = _scene(hair=hair)
    np.testing.assert_allclose(refine_alpha(rgb, raw, pull_px=0, face=FACE), refine_alpha(rgb, raw, pull_px=0), atol=1e-3)


def test_a_dark_background_object_never_joins_the_matte():
    rgb, raw, _truth = _scene()
    rgb = rgb.copy()
    rgb[40:120, 40:140] = 30  # a dark lamp in the corner, well clear of the head
    after = refine_alpha(rgb, raw, pull_px=0, face=FACE)
    assert float(after[40:120, 40:140].max()) == pytest.approx(0.0, abs=1e-6)


def _loose_specks(alpha):
    """Solid pieces cut off from the subject."""
    labels, n = ndi.label(alpha > 0.5)
    return n - 1 if n else 0


def test_leaves_and_sky_behind_the_hair_leave_no_torn_edge():
    """Two colours cannot describe a background of leaves and sky: unmixing against their average keeps the leaves as
    loose specks and tears holes into the hair. There the model matte is the better edge."""
    rgb, raw, truth = _scene(background=_foliage())
    model = refine_alpha(rgb, raw, pull_px=0)
    after = refine_alpha(rgb, raw, pull_px=0, face=FACE)
    assert _measure(after, truth)["error"] <= 1.05 * _measure(model, truth)["error"]
    assert _measure(after, truth)["leak"] <= 1.05 * _measure(model, truth)["leak"]
    assert _loose_specks(after) <= _loose_specks(model)


def test_skin_and_hair_side_by_side_leave_no_hole_in_the_skin():
    """At the hairline the sure foreground is hair and skin: their average is neither, and unmixing against it would
    make the skin next to a light wall see-through."""
    rgb, raw, truth = _scene(hair=(0.80, 0.62, 0.52))
    stripes = (np.arange(SIZE) // 24 % 2 == 0)[None, :] & (raw > 0.5)
    rgb = np.where((stripes & (truth > 0.98))[..., None], np.uint8((30, 24, 20)), rgb)
    model = refine_alpha(rgb, raw, pull_px=0)
    after = refine_alpha(rgb, raw, pull_px=0, face=FACE)
    skin = (truth > 0.98) & ~stripes & _hair_band(truth)
    assert float(after[skin].mean()) >= float(model[skin].mean()) - 0.02
