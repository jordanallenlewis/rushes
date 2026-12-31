"""Half see-through patches (#1020): the gap between an arm and the body while the arm moves."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import ndimage as ndi

from rushes.engines.matte import MatteReq, decode_range, read_alpha, run_matte, write_rgb
from rushes.picture import dropout, pockets
from rushes.picture.alpha_health import DIP_FRACTION_LIMIT, interior_dips

from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
H, W, N, FPS = 270, 480, 30, 30.0
OPENING = range(12, 17)  # the five frames over which the gap opens
SKIN, SHIRT, CHAIR, WALL = (200, 140, 110), (70, 90, 150), (28, 24, 22), (175, 178, 182)
HALF = (0.68, 0.65, 0.39, 0.65, 0.52)  # what the model answered in the patch, frame by frame (from the issue)


def _light(at, what, much):
    """Light and shade on the sleeve, in codes, by the place ``at`` on it (px from its middle): it moves with the arm."""
    return much * {"folds": np.sin(at / 4.0), "curve": np.clip(at / 22.0, -1.0, 1.0)}[what]


def _shot(widths, room=CHAIR, sleeve=SKIN, noise=2.0, shade=("folds", 0.0), shirt=SHIRT):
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
        picture[body] = shirt
        picture[arm] = sleeve
        picture[arm] += _light(x - 292.0 - wide, *shade)[arm][:, None]
        pictures.append(np.clip(picture + rng.normal(0, noise, picture.shape), 0, 255).astype(np.uint8))
        mattes.append((body | arm).astype(np.float32))
        gaps.append(gap)
    return pictures, mattes, gaps


def _opening(backwards=False, **kw):
    """The gap opens by 8 px a frame on `OPENING`; before that the arm lies on the body. ``backwards``: it closes."""
    widths = [0 if i < OPENING.start else 8 * min(i - OPENING.start + 1, len(OPENING)) for i in range(N)]
    pictures, mattes, gaps = _shot(widths, **kw)
    unsure = gaps[-1]  # the whole place the gap will take
    model = [np.where(unsure, HALF[i - OPENING.start], m).astype(np.float32) if i in OPENING else m for i, m in enumerate(mattes)]
    if backwards:
        return pictures[::-1], mattes[::-1], gaps[::-1], model[::-1]
    return pictures, mattes, gaps, model


def _low(mattes):
    return [np.rint(m * 65535).astype("<u2") for m in mattes]


def _half(alpha) -> int:
    """Pixels in thick half see-through patches (a soft edge is thinner)."""
    return int(ndi.binary_opening((alpha > 0.1) & (alpha < 0.9), iterations=3).sum())


def _settled(model, pictures):
    return [a.astype(np.float32) / 65535 for a, _ in dropout.recovered(zip(_low(model), pictures))]


def _untouched(model, pictures) -> bool:
    """Nothing was decided: every frame is the model's own, so the final check still reports what it reported."""
    given = _low(model)
    return all(a is m for (a, _), m in zip(dropout.recovered(zip(given, pictures)), given))


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 2, 3])
@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("shade", [("folds", 0), ("folds", 6), ("curve", 12), ("folds", 25)])
def test_an_opening_or_closing_gap_is_never_half_see_through(tmp_path, stride, backwards, shade):
    if stride > 1:
        pytest.importorskip("cv2")
    from rushes.engines import EngineCtx

    pictures, mattes, gaps, model = _opening(backwards, shade=shade)
    unsure = gaps[0] if backwards else gaps[-1]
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
        if backwards or i > OPENING.start:  # and the right answer, at the latest one frame after the first sliver of the chair
            assert np.count_nonzero((a >= 0.5) != (mattes[i] >= 0.5)) <= 0.12 * unsure.sum() + 40, i


def _moving_gap(step=4, noise=1.0, **colours):
    widths = [0] * 12 + [step * k for k in range(1, 6)] + [5 * step] * 13
    pictures, mattes, gaps = _shot(widths, noise=noise, **(colours or {"sleeve": (98, 65, 42), "room": (15, 17, 19)}))
    model = [np.where(gaps[i], HALF[i - 12], m).astype(np.float32) if i in OPENING else m for i, m in enumerate(mattes)]
    return pictures, model, gaps


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 2, 3])
@pytest.mark.parametrize("soft, dark", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("noise, peak", [(1, HALF[3]), (12, HALF[3]), (12, 0.80), (12, (0.70, 0.80))])
def test_the_doubt_moves_with_the_opening(tmp_path, stride, soft, dark, noise, peak):
    colours = {"sleeve": (60, 59, 58), "room": (16, 16, 16), "shirt": (70, 66, 63)} if dark else {}
    pictures, model, gaps = _moving_gap(noise=noise, **colours)
    model[15][gaps[15]] = np.linspace(*peak, gaps[15].sum()) if isinstance(peak, tuple) else peak
    if soft:
        model = [ndi.gaussian_filter(a, 0.65) for a in model]
    out, decoded = _render_gap(tmp_path, stride, pictures, model)
    for i in OPENING:
        assert _half(out[i]) == 0, i
        assert out[i][gaps[i]].mean() < 0.2, i
        assert interior_dips(out[i])["dip_fraction"] <= DIP_FRACTION_LIMIT, i
        assert interior_dips(out[i], decoded[i])["dip_fraction"] <= DIP_FRACTION_LIMIT, i


def test_a_noisy_opening_can_start_with_a_dark_sliver():
    pictures, model, gaps = _moving_gap(step=3, noise=12, sleeve=(60, 59, 58), room=(16, 16, 16), shirt=(70, 66, 63))
    model[12][gaps[12]] = 0.80
    out = _settled([ndi.gaussian_filter(a, 0.65) for a in model], pictures)
    for i in OPENING:
        assert out[i][gaps[i]].mean() < 0.2, i


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 2, 3])
@pytest.mark.parametrize("opening", [[13, 14, 14, 15, 16], [13, 14, 15, 17, 18]])
def test_a_widening_gap_keeps_the_newly_visible_room(tmp_path, stride, opening):
    out, gaps, strip = _widening_gap(tmp_path, stride, opening, 4)
    assert out[OPENING[-1]][gaps[-1] & ~gaps[0]].mean() < 0.2
    assert out[OPENING[-1]][strip].mean() < 0.2
    for i in OPENING:
        assert out[i][gaps[0]].mean() < 0.05


@ffmpeg_only
@pytest.mark.parametrize("stride", [2, 3])
def test_a_strip_that_narrows_between_blended_frames_stays_open(tmp_path, stride):
    out, _, strip = _widening_gap(tmp_path, stride, [13, 14, 15, 17, 18], 3)
    for i in range(15, 18):
        assert out[i][strip].mean() < 0.2, i


def _widening_gap(tmp_path, stride, opening, width):
    widths = [12] * 12 + opening + [opening[-1]] * 13
    pictures, model, gaps = _shot(widths, sleeve=(98, 65, 42), room=(15, 17, 19), noise=1)
    strip = gaps[-1] & ~gaps[0]
    strip[:, 283 + width :] = False
    for i in OPENING:
        model[i][strip] = HALF[i - OPENING.start]
    out, _ = _render_gap(tmp_path, stride, pictures, model)
    return out, gaps, strip


def _render_gap(tmp_path, stride, pictures, model):
    if stride > 1:
        pytest.importorskip("cv2")
    from rushes.engines import EngineCtx

    clip = tmp_path / "opening.mkv"
    write_rgb(clip, pictures, FPS)
    decoded = list(decode_range(clip, 0, N, FPS))

    def infer(rgb):
        return model[int(np.argmin([np.abs(rgb[::3, ::3].astype(int) - d[::3, ::3]).sum() for d in decoded]))]

    ctx = EngineCtx("cpu", tmp_path, {"temporal": 0.6}, lambda _s: None)
    res = run_matte(MatteReq(clip, 0, N, FPS, stride=stride), ctx, infer, work_width=W)
    return list(read_alpha(res.alpha)), decoded


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("width", [360, W])
def test_the_first_sliver_belongs_to_the_same_gap(backwards, width):
    """The gap starts two pixels wide. A separate thin contour on the shirt never grows into a patch."""
    pictures, model, gaps = _moving_gap(step=2)
    soft = [ndi.gaussian_filter(a[:, :width], 0.8) for a in model]
    line = np.s_[100:145, 170:172]
    for i in OPENING:
        soft[i][line] = 0.6
    way = slice(None, None, -1 if backwards else 1)
    out = _settled(soft[way], [p[:, :width] for p in pictures[way]])[way]
    for i in OPENING:
        assert out[i][gaps[i][:, :width]].mean() < 0.2, i
        np.testing.assert_allclose(out[i][line], soft[i][line], atol=1 / 65535)
    for i in range(OPENING.stop, N):
        np.testing.assert_allclose(out[i], soft[i], atol=1 / 65535)


def test_a_doubted_gap_without_a_sure_answer_is_not_a_lost_hand():
    pictures, model, gaps = _moving_gap()
    for i in range(17, N):
        model[i][gaps[i]] = 0.6
    given, unclear = _low(model), []
    out = dropout.recovered(zip(given, pictures), undecided=unclear.append)
    assert all(a is m for (a, _), m in zip(out, given, strict=True))
    assert set(OPENING) <= set(unclear)
    repairs = {}
    dropout.scan(model, lambda a, b: pictures[a:b], repairs)
    assert not repairs


def test_a_gap_that_closes_and_opens_again_in_doubt_is_left_to_the_model():
    """Doubted on every frame of the move, and the picture changes all the time: only colours could tell, and they can lie."""
    pictures, mattes, gaps = _shot([40] * 8 + [24, 8, 0, 0, 0, 0, 16, 32] + [40] * 2, noise=3.0)
    assert _untouched([np.where(gaps[0], 0.6, m).astype(np.float32) if i >= 8 else m for i, m in enumerate(mattes)], pictures)


@pytest.mark.parametrize("shirt", [SHIRT, CHAIR])
@pytest.mark.parametrize("much", [0, 12])
@pytest.mark.parametrize("wide", [12, 24])
def test_a_gap_that_opens_and_shuts_in_doubt_is_not_filled_in_silence(shirt, much, wide):
    """The sleeve is surely there before and after, and what shows in between looks like a dark shirt near by: no proof."""
    pictures, mattes, gaps = _shot([0] * 12 + [wide - 4, wide, wide, wide - 4] + [0] * 14, shirt=shirt, shade=("folds", much))
    model = [np.where(gaps[13], 0.6, m).astype(np.float32) if 12 <= i < 16 else m for i, m in enumerate(mattes)]
    for i, a in enumerate(_settled(model, pictures)):
        assert a[ndi.binary_erosion(gaps[i], iterations=3)].max(initial=0.0) <= 0.61, i
        assert interior_dips(a)["dip_fraction"] > DIP_FRACTION_LIMIT or not (12 <= i < 16), i


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize(
    ("what", "folds", "off"),
    [
        ("shadow", 0, 2),
        ("chair back", 0, 0),
        *(("shadow", f, o) for f, o in ((3, -6), (3, 2), (6, 2), (12, 4), (12, 6), (20, 6), (20, 12))),
    ],
)
def test_a_gap_whose_room_looks_like_the_sleeve_for_a_moment_is_not_filled_in_silence(what, folds, off, backwards):
    """A shadow on the wall, or a chair back that turns into view, is some steps from the sleeve and only there in the doubt. A
    plain wall is no sleeve with ``folds`` either, though each of its pixels is found somewhere on it."""
    sleeve = np.array((110, 102, 95))
    colours = {"room": tuple((sleeve + off) / 0.75), "sleeve": tuple(sleeve)} if what == "shadow" else {}
    pictures, mattes, gaps = _shot([40] * 12 + [32, 24, 16, 8] + [0] * 14, shade=("folds", folds), **colours)
    for p, gap in zip(pictures[12:16], gaps[12:16]):
        p[gap] = p[gap] * 0.75 if what == "shadow" else (193, 146, 117)
    model = [np.where(gaps[0], 0.6, m).astype(np.float32) if 12 <= i < 17 else m for i, m in enumerate(mattes)]
    way = slice(None, None, -1 if backwards else 1)
    for a, m, gap in zip(_settled(model[way], pictures[way]), model[way], gaps[way]):
        core = ndi.binary_erosion(gap, iterations=3)
        assert np.all(a[core] <= m[core] + 0.01)


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("folds", [0, 3, 12])
@pytest.mark.parametrize(("widths", "shaded"), [([24], 0), ([27, 13], 1), ([32, 24, 16, 8], 1)])
def test_a_shadow_over_the_whole_gap_for_one_frame_is_not_filled_in_silence(widths, shaded, folds, backwards):
    sleeve = np.array((110, 102, 95))
    room = tuple((sleeve + (5 if folds > 3 else 2)) / 0.75)
    pictures, mattes, gaps = _shot([40] * 12 + widths + [0] * 14, room=room, sleeve=tuple(sleeve), shade=("folds", folds))
    k = 12 + shaded
    pictures[k][gaps[k]] = pictures[k][gaps[k]] * 0.75
    model = [np.where(gaps[0], 0.6, m).astype(np.float32) if 12 <= i < 12 + len(widths) else m for i, m in enumerate(mattes)]
    way = slice(None, None, -1 if backwards else 1)
    for a, gap in zip(_settled(model[way], pictures[way]), gaps[way]):
        assert a[ndi.binary_erosion(gap, iterations=2)].max(initial=0.0) <= 0.62


@pytest.mark.parametrize("off", [-10, -4, 2, 3, 5, 7, 10, 12])
def test_a_gap_that_opens_and_shuts_beside_a_sleeve_like_the_room_is_not_filled_in_silence(off):
    pictures, mattes, gaps = _shot(
        [0] * 12 + [10, 20, 20, 20, 10] + [0] * 14, room=(110, 105, 100), sleeve=(110 + off, 105 + off, 100 + off)
    )
    model = [np.where(gaps[13], 0.6, m).astype(np.float32) if 12 <= i < 17 else m for i, m in enumerate(mattes)]
    assert _untouched(model, pictures)


@pytest.mark.parametrize("room", [WALL, (110, 105, 100)])
@pytest.mark.parametrize("folds", [6, 12])
@pytest.mark.parametrize("off", [-3, 4])
@pytest.mark.parametrize("noise", [1.0, 2.0])
def test_a_gap_that_opens_and_shuts_beside_a_folded_sleeve_like_the_room_is_not_filled_in_silence(noise, off, folds, room):
    pictures, mattes, gaps = _shot([0] * 12 + [8, 16, 24, 32, 16, 8] + [0] * 14, room=room, noise=noise,
                                   sleeve=tuple(c + off for c in room), shade=("folds", folds))  # fmt: skip
    model = [np.where(gaps[15], 0.6, m).astype(np.float32) if 12 <= i < 18 else m for i, m in enumerate(mattes)]
    for i, a in enumerate(_settled(model, pictures)):
        assert a[ndi.binary_erosion(gaps[i], iterations=3)].max(initial=0.0) <= 0.61, i


@pytest.mark.parametrize("backwards", [False, True])
def test_a_doubt_that_goes_on_as_an_open_outline_is_left_whole(backwards):
    """Once the arm has closed the gap, the doubted place reaches past its outer edge: it is the same doubt, not its end."""
    pictures, mattes, gaps = _shot([48] * 15 + [0] * 11)
    model = [np.where(gaps[0], 0.6, m).astype(np.float32) if 13 <= i < 18 else m for i, m in enumerate(mattes)]
    way = slice(None, None, -1 if backwards else 1)
    assert _untouched(model[way], pictures[way])


def test_an_arm_that_moves_on_by_more_than_its_width_is_left_to_the_model():
    """Where it goes was room before it came and is room after it: nobody said what passed there."""
    pictures, mattes, gaps = _shot([0] * 12 + [12, 24, 36, 48] + [60] * 14, shade=("folds", 6))
    model = [np.where(gaps[-1], 0.6, m).astype(np.float32) if 12 <= i < 17 else m for i, m in enumerate(mattes)]
    assert _untouched(model, pictures)


def test_an_open_gap_does_not_flicker_either():
    said = (*[0.0] * 9, 0.01, 0.68, 0.65, 0.39, 0.65, 0.8, 0.3, 0.0)
    pictures, mattes, gaps = _shot([40] * len(said))
    out = _settled([np.where(gaps[0], s, m).astype(np.float32) for s, m in zip(said, mattes)], pictures)
    core = ndi.binary_erosion(gaps[0], iterations=3)
    assert max(float(np.abs(b - a)[core].max()) for a, b in zip(out, out[1:])) < 0.05


def test_a_soft_outline_is_left_to_the_model():
    """A wide blurred edge that opens to the room around the person is no patch, however thick it is."""
    pictures, _, _ = _shot([0] * 6)
    y, x = np.mgrid[:H, :W]
    ramp = np.clip((330 - x) / 60.0, 0, 1).astype(np.float32) * (y >= 40) * (x > 110)
    model = _low([ramp] * 6)
    assert all(a is m for (a, _), m in zip(dropout.recovered(zip(model, pictures)), model))


def test_a_settled_gap_is_not_put_back_as_a_lost_part():
    """The frames after it still call the patch mostly subject, so its settling looks like a part that was dropped."""
    pictures, mattes, gaps = _shot([40] * 26)
    for p, m in zip(pictures[:12], mattes[:12]):  # a hand lies on the gap, then it is gone
        p[gaps[-1]], m[gaps[-1]] = SKIN, 1.0
    model = [np.where(gaps[-1], 0.65, m).astype(np.float32) if 12 <= i < 16 else m for i, m in enumerate(mattes)]
    out = _settled(model, pictures)
    room = ndi.binary_erosion(gaps[-1], iterations=3)
    assert all(np.mean(a[room] < 0.05) > 0.99 for a in out[12:])


def test_the_same_picture_answers_where_sleeve_and_chair_look_alike():
    """Doubted on the first frame only. The colours say nothing; the next frame shows the same picture and is sure."""
    pictures, mattes, gaps = _shot([40] * 9, sleeve=CHAIR)
    model = [np.where(gaps[0], 0.6, mattes[0]).astype(np.float32), *mattes[1:]]
    assert np.mean(_settled(model, pictures)[0][ndi.binary_erosion(gaps[0], iterations=3)] < 0.05) > 0.99


def test_the_final_check_fails_without_settling_and_passes_with_it():
    assert DIP_FRACTION_LIMIT == 0.0005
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


def test_a_gap_never_seen_clearly_is_left_to_the_model():
    """It looks like the room beside it. So does a print in the colour of the wall."""
    pictures, mattes, gaps = _shot([40] * N)
    assert _untouched([np.where(gaps[0], 0.3, m).astype(np.float32) for m in mattes], pictures)


def test_a_covered_place_stays_covered():
    """Nothing opens: the model just doubts a sleeve that lies there all the time."""
    pictures, mattes, gaps = _shot([0] * N)
    y, x = np.mgrid[:H, :W]
    spot = (np.abs(x - 285) < 12) & (np.abs(y - 140) < 25)
    model = [np.where(spot, HALF[i - 12], m).astype(np.float32) if i in OPENING else m for i, m in enumerate(mattes)]
    assert all(a[mattes[0] >= 1].min() >= 0.99 for a in _settled(model, pictures))


def test_a_print_on_the_shirt_is_no_gap():
    """Colours unlike the sleeve and unlike anything seen behind it. Nobody is ever sure, so nothing is decided."""
    pictures, mattes, _ = _shot([0] * N)
    y, x = np.mgrid[:H, :W]
    spot = (np.abs(x - 190) < 15) & (np.abs(y - 140) < 15)
    for p in pictures:
        p[spot] = (250, 220, 20)
    assert _untouched([np.where(spot, 0.6, m).astype(np.float32) for m in mattes], pictures)


@pytest.mark.parametrize("since", [0, 5])
@pytest.mark.parametrize("said", [0.88, 0.7, 0.45])
@pytest.mark.parametrize("colour", [WALL, (250, 220, 20)])
def test_a_print_the_model_always_doubts_never_becomes_a_hole(colour, said, since):
    """In the wall's own colour too, there all along or turning up later: nothing ever showed the room there."""
    pictures, mattes, _ = _shot([0] * 12)
    y, x = np.mgrid[:H, :W]
    spot = (np.abs(x - 150) < 15) & (np.abs(y - 140) < 15)
    for p in pictures[since:]:
        p[spot] = colour
    model = [np.where(spot & (i >= since), said, m).astype(np.float32) for i, m in enumerate(mattes)]
    assert _untouched(model, pictures)


@pytest.mark.parametrize("said", [0.8, 0.6, 0.45])
def test_a_cup_in_the_colour_of_the_wall_stays_whole_while_it_moves(said):
    pictures, mattes, _ = _shot([0] * 20)
    y, x = np.mgrid[:H, :W]
    model, cups = [], []
    for i, p in enumerate(pictures):
        cup = (np.abs(x - 130 - 6 * i) < 14) & (np.abs(y - 170) < 16) & (x < 268)
        p[cup] = WALL
        cups.append(cup)
        model.append(np.where(cup, said if 8 <= i < 13 else 1.0, mattes[i]).astype(np.float32))
    assert all(a[c].min() >= m[c].min() - 0.01 for a, m, c in zip(_settled(model, pictures), model, cups))


def _hand(speed, said, skin=SKIN, wall=WALL, shade=0.0, n=34):
    """The wall is seen first, then an arm in a dark jacket comes in from the right with a hand lying on it, and rests.
    ``speed``: px a frame (4 times that at 1080p). ``said``: what the model answers on the hand. ``shade``: its light
    and shade, in codes."""
    y, x = np.mgrid[:H, :W]
    rng = np.random.default_rng(1)
    body = (np.abs(x - 110) <= 70) & (y >= 40)
    pictures, model, hands = [], [], []
    for i in range(n):
        left = max(250, 430 - speed * i)
        arm = (x > left - 90) & (y > 110) & (y < 215)
        hand = ((x - left + 20) / 34.0) ** 2 + ((y - 162) / 26.0) ** 2 < 1
        p = np.empty((H, W, 3))
        p[:], p[body], p[arm] = wall, SHIRT, (30, 30, 36)
        p[hand] = (np.array(skin, float) + shade * np.sin((x - left) / 4.0)[..., None])[hand]
        pictures.append(np.clip(p + rng.normal(0, 2, p.shape), 0, 255).astype(np.uint8))
        model.append(np.where(hand, said, body | arm).astype(np.float32))
        hands.append(hand)
    return pictures, model, hands


@pytest.mark.parametrize("said", [0.85, 0.6, 0.45])
@pytest.mark.parametrize("speed", [2.25, 4.5, 9.0])
@pytest.mark.parametrize(
    ("skin", "wall", "shade"),
    [(SKIN, WALL, 0), (SKIN, (195, 150, 120), 25), ((120, 80, 60), (120, 95, 75), 10), ((225, 180, 155), (210, 190, 170), 18)],
)
def test_a_hand_in_front_of_a_sleeve_is_no_hole(speed, said, skin, wall, shade):
    """The wall was seen there before and the model never gets sure of the hand: it stays as the model made it, moving and at
    rest, whatever its colour is close to."""
    pictures, model, hands = _hand(speed, said, skin, wall, shade)
    for i, (a, hand) in enumerate(zip(_settled(model, pictures), hands)):
        assert a[ndi.binary_erosion(hand, iterations=2)].min() > said - 0.01, i


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 2, 3])
def test_a_hand_in_front_of_a_sleeve_is_no_hole_at_any_stride(tmp_path, stride):
    if stride > 1:
        pytest.importorskip("cv2")
    from rushes.engines import EngineCtx

    pictures, model, hands = _hand(9.0, 0.85, shade=10)
    clip = tmp_path / "hand.mkv"
    write_rgb(clip, pictures, FPS)
    decoded = list(decode_range(clip, 0, len(pictures), FPS))

    def infer(rgb):
        return model[int(np.argmin([np.abs(rgb[::3, ::3].astype(int) - d[::3, ::3]).sum() for d in decoded]))]

    ctx = EngineCtx("cpu", tmp_path, {"temporal": 0.6}, lambda _s: None)
    out = list(read_alpha(run_matte(MatteReq(clip, 0, len(pictures), FPS, stride=stride), ctx, infer, work_width=W).alpha))
    for i, (a, hand) in enumerate(zip(out, hands, strict=True)):
        assert a[ndi.binary_erosion(hand, iterations=4)].min() > 0.84, i
    assert interior_dips(out[-1])["dip_fraction"] > DIP_FRACTION_LIMIT  # in doubt to the end, and the final check says so


@pytest.mark.parametrize("said", [0.85, 0.6, 0.35])
@pytest.mark.parametrize("speed", [1.0, 2.0, 4.0, 8.0])
@pytest.mark.parametrize(("skin", "wall"), [(SKIN, WALL), ((200, 150, 125), (205, 180, 155)), ((230, 195, 175), (235, 220, 200))])
def test_a_hand_that_slides_over_an_open_gap_is_no_hole(skin, wall, speed, said):
    """The gap is open and the model sure of it. Then a hand slides over it, however slowly, and the model doubts it: the
    answer of the frame before does not travel along with the hand."""
    y, x = np.mgrid[:H, :W]
    pictures, mattes, gaps = _shot([60] * 6 + [60] * min(40, int(70 / speed)), room=wall, sleeve=skin)
    model, hands = [], []
    for i, (p, m, gap) in enumerate(zip(pictures, mattes, gaps)):
        hand = gap & (x > 330 - speed * max(0, i - 5)) & (abs(y - 145) < 30)
        p[hand] = np.clip(np.array(skin) + np.random.default_rng(i).normal(0, 2, (np.count_nonzero(hand), 3)), 0, 255)
        model.append(np.where(gap, said if i > 5 else 0.0, m).astype(np.float32))
        hands.append(hand)
    for i, (a, hand) in enumerate(zip(_settled(model, pictures), hands)):
        core = ndi.binary_erosion(hand, iterations=5)
        assert not core.any() or np.mean(a[core] > said - 0.01) > 0.97, (i, float(np.mean(a[core] > said - 0.01)))


@pytest.mark.parametrize("speed", [1.0, 2.0, 4.0])
@pytest.mark.parametrize(("skin", "wall"), [((110, 75, 58), (125, 95, 70)), ((200, 150, 125), (205, 180, 155))])
def test_the_soft_edge_of_a_slow_hand_close_to_the_walls_colour_is_no_hole(skin, wall, speed):
    """The model is sure of the open gap and doubts the hand alone; from one frame to the next its edge hardly changes."""
    y, x = np.mgrid[:H, :W].astype(float)
    pictures, mattes, gaps = _shot([60] * int(10 + 44 / speed), room=wall, sleeve=(30, 30, 36))
    model, hands = [], []
    for i, (p, m, gap) in enumerate(zip(pictures, mattes, gaps)):
        tip = 330 - speed * max(0, i - 5)
        hand = gap & (((x - tip - 30).clip(None, 0) / 30) ** 2 + ((y - 145) / 28) ** 2 < 1) & (i > 5)
        soft = (ndi.gaussian_filter(hand.astype(float), max(0.7, speed / 4)) * gap)[..., None]
        pictures[i] = np.rint(p * (1 - soft) + np.array(skin, float) * soft).astype(np.uint8)
        model.append(np.where(hand, 0.6, m).astype(np.float32))
        hands.append(hand)
    for i, (a, hand) in enumerate(zip(_settled(model, pictures), hands)):
        core = ndi.binary_erosion(hand, iterations=4)
        assert np.count_nonzero(core) < 150 or np.mean(a[core] > 0.5) > 0.97, i


@pytest.mark.parametrize("what", ["pumping", "drop", "window darker", "window brighter"])
def test_an_open_gap_stays_open_while_the_light_changes(what):
    """The camera adjusts its exposure, or only a window that fills most of the visible room changes and the wall does not."""
    x = np.mgrid[:H, :W][1]
    pictures, mattes, gaps = _shot([40] * 34, room=(150, 150, 150))
    window = (x < 110) | (x > 356)
    out = []
    for i, p in enumerate(pictures):
        slow = min(1.0, max(0, i - 7) / 7)
        gain = {"pumping": 1 + 0.08 * np.sin(i / 3), "drop": 1 - 0.3 * slow}.get(what)
        there = {"window darker": 1 - 0.15 * slow, "window brighter": 1 + 0.12 * slow}.get(what, 1.0)
        out.append(np.clip(p * np.where(window, gain or there, gain or 1.0)[..., None], 0, 255).astype(np.uint8))
    model = [np.where(gaps[0], 0.6, m).astype(np.float32) if 9 < i < 15 else m for i, m in enumerate(mattes)]
    core = ndi.binary_erosion(gaps[0], iterations=2)
    shares = [round(float(np.mean(a[core] < 0.5)), 2) for a in _settled(model, out)]
    assert min(shares) > 0.97, shares


@pytest.mark.parametrize(("colour", "said"), [(WALL, 0.85), (WALL, 0.45), ((200, 200, 200), 0.6), ((250, 220, 20), 0.45)])
def test_a_print_that_comes_in_front_of_the_wall_is_no_hole(colour, said):
    """The wall was seen at every place the print passes. In exactly its colour too, that is no answer for the print."""
    y, x = np.mgrid[:H, :W]
    pictures, model, prints = [], [], []
    for i in range(22):
        middle = 60 + min(130, 14 * i)
        body = (np.abs(x - middle) <= 80) & (y >= 40)
        spot = (np.abs(x - middle) < 16) & (np.abs(y - 140) < 15)
        p = np.empty((H, W, 3))
        p[:], p[body], p[spot] = WALL, SHIRT, colour
        pictures.append(np.clip(p + np.random.default_rng(i).normal(0, 2, p.shape), 0, 255).astype(np.uint8))
        model.append(np.where(spot, said, body).astype(np.float32))
        prints.append(spot)
    assert all(a[s].min() > said - 0.01 for a, s in zip(_settled(model, pictures), prints))


@pytest.mark.parametrize("noise", [2.0, 8.0])
@pytest.mark.parametrize("room", [CHAIR, WALL, (110, 75, 58)])
@pytest.mark.parametrize("doubted", [5, 24])
def test_a_doubt_is_settled_on_all_its_frames_or_on_none(doubted, room, noise):
    """The gap is open and known, then doubted. A short doubt is settled from its first frame to its last; of one that is
    longer than the look-ahead every frame is left to the model. It never comes and goes."""
    pictures, mattes, gaps = _shot([40] * (20 + doubted), room=room, noise=noise)
    model = [
        np.where(g, 0.6, m).astype(np.float32) if 10 <= i < 10 + doubted else m for i, (m, g) in enumerate(zip(mattes, gaps))
    ]
    if doubted > pockets.AHEAD:
        assert _untouched(model, pictures)
        return
    core = ndi.binary_erosion(gaps[0], iterations=2)
    assert all(np.mean(a[core] < 0.05) > 0.97 for a in _settled(model, pictures))


def test_an_opening_stays_open_while_the_picture_stands():
    """A patterned wall. The model was sure of it for some frames, then doubts it for ten: the gap never shuts."""
    y, x = np.mgrid[:H, :W]
    pattern = (25 * np.sign(np.sin(x / 6) + np.sin(y / 9)))[..., None]
    pictures, mattes, gaps = _shot([40] * 29, room=WALL)
    pictures = [np.where(g[..., None], np.clip(p + pattern, 0, 255), p).astype(np.uint8) for p, g in zip(pictures, gaps)]
    model = [np.where(gaps[0], 0.6, m).astype(np.float32) if 9 <= i < 14 else m for i, m in enumerate(mattes)]
    first = ndi.binary_erosion(gaps[0], iterations=3)
    assert first.any() and all(a[first].max() < 0.5 for a in _settled(model, pictures))


@ffmpeg_only
@pytest.mark.parametrize("lead", [0, 12])
@pytest.mark.parametrize("wall", [(150, 155, 160), (30, 30, 33)])
def test_a_title_card_before_the_shot_answers_nothing(tmp_path, lead, wall):
    """A real engine is given half a second before the piece: a black card there is not the room behind a black shirt."""
    from rushes.engines import EngineCtx

    y, x = np.mgrid[:H, :W]
    body = ((np.abs(x - 160) <= 80) & (y >= 40)).astype(np.float32)
    spot = (np.abs(x - 150) < 15) & (np.abs(y - 140) < 15)
    pictures, model = [], []
    for i in range(24):
        p = np.full((H, W, 3), (22, 22, 24), float)
        if i < 12:
            p[100:120, 300:420] = 235
        else:
            p[:] = wall
            p[body > 0] = (28, 27, 30)
        pictures.append(np.clip(p + np.random.default_rng(i).normal(0, 1.5, p.shape), 0, 255).astype(np.uint8))
        model.append(np.zeros((H, W), np.float32) if i < 12 else np.where(spot & (i < 14), 0.8, body).astype(np.float32))
    clip = tmp_path / "card.mkv"
    write_rgb(clip, pictures, FPS)
    decoded = list(decode_range(clip, 0, 24, FPS))

    def infer(rgb):
        return model[int(np.argmin([np.abs(rgb[::3, ::3].astype(int) - d[::3, ::3]).sum() for d in decoded]))]

    req = MatteReq(clip, 12 - lead, 24, FPS, stride=1, temporal_reset=lead)
    res = run_matte(req, EngineCtx("cpu", tmp_path, {"temporal": 0.6}, lambda _s: None), infer, work_width=W)
    assert all(a[ndi.binary_erosion(spot, iterations=2)].min() > 0.95 for a in list(read_alpha(res.alpha))[lead:])


def test_the_answer_does_not_flicker_while_the_picture_stands_still():
    """`0.99, 1.00, 1.00, 0.52, 0.29, 0.26, 1.00` inside the person (the issue's second case)."""
    said = (*[1.0] * 8, 0.99, 1.0, 1.0, 0.52, 0.29, 0.26, 1.0)
    pictures, mattes, _ = _shot([0] * len(said))
    y, x = np.mgrid[:H, :W]
    spot = (np.abs(x - 285) < 12) & (np.abs(y - 140) < 25)
    out = _settled([np.where(spot, s, m).astype(np.float32) for s, m in zip(said, mattes)], pictures)
    assert [round(float(a[spot].mean()), 1) for a in out] == [1.0] * len(said)


@pytest.mark.parametrize("speed", [1, 3, 6])
def test_a_folded_sleeve_that_slides_under_a_doubt_stays_whole(speed):
    """No gap at all: the model doubts a part of the sleeve while its folds move, and is sure of it before and after."""
    pictures, mattes, _ = _shot([0] * 30, noise=0.0)
    y, x = np.mgrid[:H, :W]
    arm, spot = (x > 270) & (x <= 315) & (y > 75) & (y < 215), (np.abs(x - 290) < 12) & (np.abs(y - 140) < 25)
    model = [np.where(spot, 0.6, m).astype(np.float32) if 12 <= i < 16 else m for i, m in enumerate(mattes)]
    for i, p in enumerate(pictures):
        folds = np.where(arm, 12 * np.sin((y - speed * i) / 5.0 + x / 9.0), 0)[..., None]
        pictures[i] = np.clip(p + folds + np.random.default_rng(i).normal(0, 2, p.shape), 0, 255).astype(np.uint8)
    assert min(float(a[spot].min()) for a in _settled(model, pictures)) > 0.95


def test_a_dark_sleeve_over_a_dark_chair_settles_too():
    pictures, _, _, model = _opening(sleeve=(52, 48, 50))
    assert max(_half(a) for a in _settled(model, pictures)) == 0


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("what", ["smeared", "turning", "compressed", "turning, narrow"])
def test_a_gap_beside_an_arm_that_moves_as_arms_do_settles_too(what, backwards):
    """The edge smeared by the movement, an arm that also turns, and a recording that was compressed (block by block)."""
    y, x = np.mgrid[:H, :W]
    body, pictures, mattes, places = (np.abs(x - 190) <= 80) & (y >= 40), [], [], []
    for i in range(N):
        many = []
        for part in range(4 if what == "smeared" else 1):  # the shutter is open for half a frame
            wide = min(40.0, 8 * max(0.0, i - OPENING.start + part / 8))
            edge = 270 + np.maximum(0, wide + (0.15 * (y - 145) * wide / 40 if "turning" in what else 0))
            gap = (x > 270) & (x <= edge) & (y > 105) & (y < 185)
            arm = (x > 270) & (x <= (315 if "narrow" in what else 330) + wide) & (y > 75) & (y < 215) & ~gap
            p = np.full((H, W, 3), WALL, float)
            p[70:240, 230:400], p[body] = CHAIR, SHIRT
            p[arm] = (np.array(SKIN) + 12 * np.sin((x - edge) / 5.0)[..., None])[arm]
            many.append((p, (body | arm).astype(np.float32), gap))
        p = np.mean([one[0] for one in many], axis=0) + np.random.default_rng(i).normal(0, 2, (H, W, 3))
        if what == "compressed":  # an even error for each block, another one on each frame
            p += np.kron(np.random.default_rng(100 + i).normal(0, 0.8, (H // 5, W // 5, 3)), np.ones((5, 5, 1)))
        pictures.append(np.clip(p, 0, 255).astype(np.uint8))
        mattes.append(np.mean([one[1] for one in many], axis=0))
        places.append(many[-1][2])
    place = np.any(places, axis=0)
    model = [np.where(place, 0.6, m).astype(np.float32) if i in OPENING else m for i, m in enumerate(mattes)]
    if backwards:
        pictures, mattes, model = pictures[::-1], mattes[::-1], model[::-1]
    if "narrow" in what:  # the turning gap is wider than the arm in one corner
        assert _untouched(model, pictures)
        return
    for i, (a, m) in enumerate(zip(_settled(model, pictures), mattes)):
        assert interior_dips(a)["dip_fraction"] <= DIP_FRACTION_LIMIT, i
        assert not ndi.binary_opening((np.abs(a - m) > 0.6) & place, iterations=2).any(), i


@pytest.mark.parametrize(("noise", "shadow"), [(1.0, False), (2.0, False), (8.0, False), (1.0, True), (2.0, True)])
@pytest.mark.parametrize("then", ["ends", "hand"])
@pytest.mark.parametrize("covered", [0.15, 0.25, 1.0])
@pytest.mark.parametrize("off", [2, 3, 4])
def test_a_dark_sleeve_over_a_dark_room_is_no_silent_hole(off, covered, then, noise, shadow):
    """The chair is known, then a sleeve that is hardly brighter lies over it and the model doubts that. Then the piece ends, or
    a hand lies there: what the picture surely showed is the chair, and only over the whole area is it another one. Nor does a
    ``shadow`` that flits over the chair before that make it look like the sleeve."""
    x = np.mgrid[:H, :W][1]
    pictures, mattes, gaps = _shot([40] * (17 if then == "ends" else 29), noise=0.0)
    gap, rng = gaps[0], np.random.default_rng(0)
    sleeve = gap & (x > 270 + 40 * (1 - covered))
    model = []
    for i, (p, m) in enumerate(zip(pictures, mattes)):
        p = p.astype(float)
        if shadow and i in (6, 9):
            p[gap] -= 5
        if i >= 12:
            p[sleeve] = np.array(CHAIR) + off
        if i >= 17:
            p[gap] = SKIN
        pictures[i] = np.clip(p + rng.normal(0, noise, p.shape), 0, 255).astype(np.uint8)
        model.append(np.where(gap, 0.0 if i < 12 else 0.6 if i < 17 else 1.0, m).astype(np.float32))
    assert _untouched(model, pictures)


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


def test_a_patch_waits_for_at_most_its_look_ahead():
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
    assert most <= pockets.AHEAD + 1


def test_a_matte_that_is_faint_all_over_is_not_a_patch():
    assert pockets.half_open(np.full((H, W), 0.55, np.float32)) is None
    faint = np.zeros((H, W), np.float32)
    faint[60:, 100:380] = 0.6
    assert pockets.half_open(faint) is None
