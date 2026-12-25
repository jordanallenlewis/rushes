"""Half see-through patches (#1020): the gap between an arm and the body while the arm moves."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import ndimage as ndi

from rushes.engines.matte import MatteReq, decode_range, read_alpha, run_matte, write_rgb
from rushes.picture import dropout
from rushes.picture.alpha_health import DIP_FRACTION_LIMIT, interior_dips

from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
H, W, N, FPS = 270, 480, 30, 30.0
OPENING = range(12, 17)  # the five frames over which the gap opens
SKIN, SHIRT, CHAIR, WALL = (200, 140, 110), (70, 90, 150), (28, 24, 22), (175, 178, 182)
HALF = (0.68, 0.65, 0.39, 0.65, 0.52)  # what the model answered in the patch, frame by frame (from the issue)


def _shot(widths, room=CHAIR, sleeve=SKIN, noise=2.0):
    """Pictures, true mattes and each frame's gap. A seated body and a bent arm that closes a loop with it; the gap
    between them is ``widths[i]`` px wide and shows ``room`` (a chair); the wall is behind everything else."""
    y, x = np.mgrid[:H, :W]
    rng = np.random.default_rng(0)
    body = (np.abs(x - 190) <= 80) & (y >= 40)
    behind = np.full((H, W, 3), WALL, float)
    behind[70:240, 230:400] = room
    pictures, mattes, gaps = [], [], []
    for wide in widths:
        gap = (x > 270) & (x <= 270 + wide) & (y > 105) & (y < 185)
        arm = (x > 270) & (x <= 270 + wide + 45) & (y > 75) & (y < 215) & ~gap
        picture = behind.copy()
        picture[body] = SHIRT
        picture[arm] = sleeve
        pictures.append(np.clip(picture + rng.normal(0, noise, picture.shape), 0, 255).astype(np.uint8))
        mattes.append((body | arm).astype(np.float32))
        gaps.append(gap)
    return pictures, mattes, gaps


def _opening(**kw):
    """The gap opens by 8 px a frame on `OPENING`; before that the arm lies on the body."""
    widths = [0 if i < OPENING.start else 8 * min(i - OPENING.start + 1, len(OPENING)) for i in range(N)]
    pictures, mattes, gaps = _shot(widths, **kw)
    unsure = gaps[-1]  # the whole place the gap will take
    model = [np.where(unsure, HALF[i - OPENING.start], m).astype(np.float32) if i in OPENING else m for i, m in enumerate(mattes)]
    return pictures, mattes, gaps, model


def _low(mattes):
    return [np.rint(m * 65535).astype("<u2") for m in mattes]


def _half(alpha) -> int:
    """Pixels in thick half see-through patches (a soft edge is thinner)."""
    return int(ndi.binary_opening((alpha > 0.1) & (alpha < 0.9), iterations=3).sum())


def _settled(model, pictures):
    return [a.astype(np.float32) / 65535 for a, _ in dropout.recovered(zip(_low(model), pictures))]


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 2, 3])
def test_an_opening_gap_is_never_half_see_through(tmp_path, stride):
    if stride > 1:
        pytest.importorskip("cv2")
    from rushes.engines import EngineCtx

    pictures, mattes, gaps, model = _opening()
    clip = tmp_path / "arm.mkv"
    write_rgb(clip, pictures, FPS)
    decoded = list(decode_range(clip, 0, N, FPS))

    def infer(rgb):
        return model[int(np.argmin([np.abs(rgb[::3, ::3].astype(int) - d[::3, ::3]).sum() for d in decoded]))]

    assert max(_half(m) for m in model) > 1000  # what the model says is the fault
    logs = []
    ctx = EngineCtx("cpu", tmp_path, {"temporal": 0.6}, logs.append)
    res = run_matte(MatteReq(clip, 0, N, FPS, stride=stride), ctx, infer, work_width=W)
    out = list(read_alpha(res.alpha))
    assert len(out) == N and any("half see-through" in s for s in logs)
    for i, a in enumerate(out):
        assert _half(a) == 0, i
        assert interior_dips(a)["dip_fraction"] <= DIP_FRACTION_LIMIT, i
        assert np.count_nonzero((a >= 0.5) != (mattes[i] >= 0.5)) <= 0.12 * gaps[-1].sum() + 40, i  # and the right answer


def test_the_final_check_fails_without_settling_and_passes_with_it():
    pictures, _, _, model = _opening()
    before = [interior_dips(a)["dip_fraction"] for a in model]
    after = [interior_dips(a)["dip_fraction"] for a in _settled(model, pictures)]
    assert sum(d > DIP_FRACTION_LIMIT for d in before) == len(OPENING)
    assert max(after) <= DIP_FRACTION_LIMIT


@pytest.mark.parametrize("room", [CHAIR, (240, 240, 235), (120, 130, 60)])
def test_a_gap_that_shows_the_room_stays_open(room):
    """Open all along and seen clearly, then half sure for five frames: the room is still there."""
    pictures, mattes, gaps = _shot([40] * N, room=room)
    model = [np.where(gaps[0], HALF[i - 12], m).astype(np.float32) if i in OPENING else m for i, m in enumerate(mattes)]
    for i, a in enumerate(_settled(model, pictures)):
        core = ndi.binary_erosion(gaps[0], iterations=3)
        assert a[core].max() < 0.05, i
        assert a[mattes[i] >= 1].min() >= 0.5, i


def test_a_gap_the_model_never_sees_clearly_opens_on_its_leaning():
    pictures, mattes, gaps = _shot([40] * N)
    out = _settled([np.where(gaps[0], 0.3, m).astype(np.float32) for m in mattes], pictures)
    assert all(_half(a) == 0 and a[ndi.binary_erosion(gaps[0], iterations=3)].max() < 0.05 for a in out)


def test_a_covered_place_stays_covered():
    """Nothing opens: the model just doubts a sleeve that lies there all the time."""
    pictures, mattes, gaps = _shot([0] * N)
    y, x = np.mgrid[:H, :W]
    spot = (np.abs(x - 285) < 12) & (np.abs(y - 140) < 25)
    model = [np.where(spot, HALF[i - 12], m).astype(np.float32) if i in OPENING else m for i, m in enumerate(mattes)]
    assert all(a[mattes[0] >= 1].min() >= 0.99 for a in _settled(model, pictures))


def test_a_print_on_the_shirt_is_no_gap():
    """Colours unlike the sleeve and unlike anything seen behind it: without a view of the room the model's leaning."""
    pictures, mattes, _ = _shot([0] * N)
    y, x = np.mgrid[:H, :W]
    spot = (np.abs(x - 190) < 15) & (np.abs(y - 140) < 15)
    for p in pictures:
        p[spot] = (250, 220, 20)
    out = _settled([np.where(spot, 0.6, m).astype(np.float32) for m in mattes], pictures)
    assert all(a[spot].min() >= 0.99 for a in out)


def test_the_answer_does_not_flicker_while_the_picture_stands_still():
    """`0.99, 1.00, 1.00, 0.52, 0.29, 0.26, 1.00` inside the person (the issue's second case)."""
    pictures, mattes, _ = _shot([0] * 7)
    y, x = np.mgrid[:H, :W]
    spot = (np.abs(x - 285) < 12) & (np.abs(y - 140) < 25)
    said = (0.99, 1.0, 1.0, 0.52, 0.29, 0.26, 1.0)
    out = _settled([np.where(spot, s, m).astype(np.float32) for s, m in zip(said, mattes)], pictures)
    assert [round(float(a[spot].mean()), 1) for a in out] == [1.0] * 7


def test_a_dark_sleeve_over_a_dark_chair_settles_too():
    pictures, _, _, model = _opening(sleeve=(52, 48, 50))
    assert max(_half(a) for a in _settled(model, pictures)) == 0


def test_a_clean_matte_is_left_alone():
    pictures, mattes, _, _ = _opening()
    soft = _low([ndi.gaussian_filter(m, 0.7) for m in mattes])
    alive = most = 0

    def source():
        nonlocal alive, most
        for item in zip(soft, pictures):
            alive += 1
            most = max(most, alive)
            yield item

    for i, (a, _) in enumerate(dropout.recovered(source())):
        alive -= 1
        assert a is soft[i]
    assert most == 1  # nothing was read ahead


def test_a_patch_waits_for_at_most_the_usual_look_ahead():
    pictures, _, _, model = _opening()
    alive = most = 0

    def source():
        nonlocal alive, most
        for item in zip(_low(model), pictures):
            alive += 1
            most = max(most, alive)
            yield item

    for _ in dropout.recovered(source()):
        alive -= 1
    assert most <= dropout.REACH + 1


def test_a_matte_that_is_faint_all_over_is_not_a_patch():
    from rushes.picture.pockets import half_open

    assert half_open(np.full((H, W), 0.55, np.float32)) is None
    faint = np.zeros((H, W), np.float32)
    faint[60:, 100:380] = 0.6
    assert half_open(faint) is None
