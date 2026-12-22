"""Montage wall (rushes#299): deterministic layout, tile counts per step, the resolved mark, the hold and the gates."""

from __future__ import annotations

import numpy as np
import pytest

from rushes.picture import montage as M

W, H = 320, 180
FPS = 30.0
SOURCES = [f"out/thumbs/{k}.png" for k in range(7)]


def pictures(n: int = len(SOURCES)) -> list[np.ndarray]:
    out = []
    for k in range(n):
        p = np.zeros((90, 160, 3), np.uint8)
        p[:] = ((k * 37) % 256, (k * 91) % 256, (k * 53 + 40) % 256)
        p[30:60, 60:100] = 255 - p[0, 0]  # a shape, so a misplaced crop would show
        out.append(p)
    return out


def disc(w: int = 400, h: int = 400) -> np.ndarray:
    yy, xx = np.mgrid[:h, :w]
    return (((xx - w / 2) ** 2 + (yy - h / 2) ** 2) <= (0.35 * w) ** 2).astype(np.uint8) * 255


def test_layout_is_deterministic_for_a_seed() -> None:
    a = M.plan(SOURCES, (W, H), FPS, seed=7).as_dict()
    assert a == M.plan(SOURCES, (W, H), FPS, seed=7).as_dict()
    assert a != M.plan(SOURCES, (W, H), FPS, seed=8).as_dict()


def test_tile_count_per_step_matches_the_plan() -> None:
    p = M.plan(SOURCES, (W, H), FPS, max_tiles=64)
    assert [(s.cols, s.rows, len(s.tiles)) for s in p.steps] == [(1, 1, 1), (2, 2, 4), (4, 4, 16), (8, 8, 64)]
    assert [len(s.tiles) for s in M.plan(SOURCES, (W, H), FPS, max_tiles=20).steps] == [1, 4, 16]
    assert {t.src for s in p.steps for t in s.tiles} == set(range(len(SOURCES)))  # every picture used
    caption = (0.0, 0.8, 1.0, 0.2)  # the bottom fifth: a one-line read
    q = M.plan(SOURCES, (W, H), FPS, protect=[caption])
    assert [len(s.tiles) for s in q.steps] == [0, 2, 12, 48]  # each grid's free cells only


def test_steps_land_on_the_beat_grid() -> None:
    p = M.plan(SOURCES, (W, H), FPS, beats=[0.0, 0.5, 1.0, 1.5])
    assert [s.f0 for s in p.steps] == [0, 15, 30, 45]
    p = M.plan(SOURCES, (W, H), FPS, step_s=0.4)  # no beat grid: a steady step
    assert [s.f0 for s in p.steps] == [0, 12, 24, 36]


def test_mark_coverage_matches_the_mask() -> None:
    mask = disc()
    p = M.plan(SOURCES, (W, H), FPS, mask=mask, mark_grid=64)
    mk = p.steps[-1]
    want = float((mask > 127).mean())  # the mask's own coverage of the (stretched) frame
    assert abs(M.coverage([(t.col, t.row) for t in mk.tiles], mk.cols, mk.rows) - want) <= M.COVERAGE_TOLERANCE


def test_final_hold_is_still() -> None:
    p = M.plan(SOURCES, (W, H), FPS, mask=disc(), mark_grid=32, hold_s=1.2)
    pics = pictures()
    assert p.frames - p.hold_f0 == 36
    hold = [M.frame(p, pics, k) for k in range(p.hold_f0, p.frames)]
    assert all(np.array_equal(hold[0], f) for f in hold[1:])  # zero picture change
    fade = M.frame(p, pics, p.mark_f0 + p.fade_frames // 2)
    assert not np.array_equal(fade, hold[0])  # the unused cells are still fading out
    with pytest.raises(ValueError):
        M.plan(SOURCES, (W, H), FPS, mask=disc(), hold_s=2.0)


def test_tiles_show_their_pictures_whole() -> None:
    p = M.plan(SOURCES[:1], (W, H), FPS, max_tiles=4)
    f = M.frame(p, pictures(1), p.steps[1].f0)
    import cv2

    want = cv2.resize(pictures(1)[0], (W // 2, H // 2), interpolation=cv2.INTER_AREA)
    assert np.array_equal(f[: H // 2, : W // 2], want)  # same aspect as the cell: scaled, nothing cropped


def test_gates() -> None:
    caption = (0.0, 0.8, 1.0, 0.2)
    p = M.plan(SOURCES, (W, H), FPS, protect=[caption], mask=disc(), mark_grid=32)
    gates, info = M.gates(p, SOURCES)
    assert gates == {"montage_clear_of_read": True, "montage_inputs_only": True}
    assert info["montage_sources"] == sorted(SOURCES)
    p.steps[2].tiles.append(M.Tile(0, 0, 3))  # a tile in the read area
    p.sources[0] = "/elsewhere/not-supplied.png"
    gates, info = M.gates(p, SOURCES)
    assert not gates["montage_clear_of_read"] and info["montage_over_read"][0]["cell"] == [0, 3]
    assert not gates["montage_inputs_only"] and info["montage_outside_inputs"] == ["/elsewhere/not-supplied.png"]
