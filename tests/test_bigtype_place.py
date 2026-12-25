"""Large type (#1047): the side, the framing, the falling light and the clear place."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from rushes.bigtype import place as P

ASPECT = {False: 16 / 9, True: 9 / 16}


@given(
    st.floats(0.15, 0.75),
    st.floats(0.08, 0.35),
    st.floats(0.06, 0.16),
    st.floats(0.18, 0.42),
    st.sampled_from([-1, 1]),
    st.booleans(),
)
def test_the_face_stays_whole_and_lit(x, y, w, h, side, tall):
    if tall:
        w, h = min(0.3, w * 2.4), h * 0.6
        x = min(x, 0.98 - w)  # a wider face still ends inside the picture
    v = P.frame_for((x, y, w, h), side, tall, ASPECT[tall])
    fx, fy, fw, fh = v.box((x, y, w, h))
    assert fx > 0 and fx + fw < 1 and fy > -1e-6 and fy + fh < 1
    dark = P.falloff(320, 180, (fx, fy, fw, fh), side, tall, v, False)
    r0, r1, c0, c1 = int(fy * 180) + 1, int((fy + fh) * 180), int(fx * 320) + 1, int((fx + fw) * 320)
    assert dark[r0:r1, c0:c1].mean() < 0.12


def test_upright_the_dark_falls_off_and_shows_no_border():
    face = (0.4, 0.12, 0.2, 0.22)
    v = P.frame_for(face, -1, True, 9 / 16)
    dark = P.falloff(90, 640, v.box(face), -1, True, v, True)[:, 45]
    top = int(-v.y * v.s * 640)  # the picture's upper border
    assert top > 0 and dark[: top + 1].min() > 0.98
    assert np.abs(np.diff(dark)).max() < 0.02  # a slope at every row, nowhere a step


@pytest.mark.parametrize("side", [-1, 1])
def test_beside_the_speaker_the_border_is_no_line(side):
    """The recording ends inside the shade. The light left there runs out slowly: no upright line, as of a panel."""
    face = (0.2, 0.13, 0.14, 0.33) if side > 0 else (0.66, 0.13, 0.14, 0.33)
    v = P.View(0.24 if side > 0 else -0.153, 0.0, 1.096)
    dark = P.both(0.78 * P.slope(320, 180, face, side, False, v, True), P.border(320, 180, face, v))[90]
    light = (1 - dark)[::side]
    end = int(((1 - v.x) * v.s if side > 0 else 1 + v.x * v.s) * 320)
    assert light[end + 1 :].max() < 0.005  # nothing past the border
    before = light[: end + 1][-int(0.22 * 320) :]
    assert np.max(before[:-8] - before[8:]) < 0.055  # over a fortieth of the width


def test_the_speaker_looks_into_the_words():
    centre = (0.43, 0.2, 0.14, 0.3)
    assert P.side_for(centre, -0.3) == -1 and P.side_for(centre, 0.3) == 1
    assert P.side_for((0.6, 0.2, 0.14, 0.3), 0.0) == -1  # facing the camera: the roomier side
    assert P.side_for(centre, -0.3, "right") == 1
    for side in (-1, 1):
        x, _, w, _ = P.frame_for(centre, side, False, 16 / 9).box(centre)
        assert (x + w / 2 > 0.6) if side < 0 else (x + w / 2 < 0.4)


@given(st.integers(0, 2**32 - 1), st.floats(0.1, 0.5), st.floats(0.08, 0.4))
def test_no_place_over_a_person(seed, w, h):
    rng = np.random.default_rng(seed)
    people = np.zeros((90, 160), np.float32)
    for _ in range(3):
        y, x = rng.integers(0, 70), rng.integers(0, 130)
        people[y : y + 25, x : x + 35] = 1
    spot = P.free_spot(people, np.zeros_like(people), (w, h), (0.05, 0.08, 0.9, 0.8), (0.5, 0.4))
    if spot:
        x, y, bw, bh = spot.box
        assert x >= 0.04 and y >= 0.07 and x + bw <= 0.96 and y + bh <= 0.9
        assert people[int(y * 90 + 0.5) : int((y + bh) * 90), int(x * 160 + 0.5) : int((x + bw) * 160)].mean() < 0.02


def test_a_full_frame_has_no_place():
    assert P.free_spot(np.ones((90, 160)), np.zeros((90, 160)), (0.2, 0.2), (0.05, 0.08, 0.9, 0.8), (0.5, 0.4)) is None


def test_the_light_has_no_edge():
    """No step from one pixel to the next: a straight dark edge would read as a panel."""
    face = (0.65, 0.12, 0.13, 0.31)
    dark = P.falloff(1920, 1080, face, -1, False, P.WHOLE, True)
    assert np.abs(np.diff(dark, axis=1)).max() < 0.01 and dark[:, 0].min() > 0.98 and dark[:, -1].max() < 0.01


def test_the_framing_glides_or_cuts():
    u = [P.glide(f, 100, 200, 16, 15) for f in range(98, 202)]
    assert u[:2] == [0, 0] and u[-2:] == [0, 0] and max(u) == 1
    assert max(abs(b - a) for a, b in zip(u, u[1:])) < 0.12
    assert P.glide(100, 100, 200, 0, 0) == 1 and P.between(P.WHOLE, P.View(0.1, 0, 2), 1.0).s == pytest.approx(2)
