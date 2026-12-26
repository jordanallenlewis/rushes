# SPDX-License-Identifier: Apache-2.0
"""Vehicles as small solids: they look right from every side, and turning one never makes the picture jump."""

from __future__ import annotations

import math

import numpy as np
import pytest

from rushes.scenes.tableau import solid
from rushes.scenes.tableau.look import LOOKS

ICONS = ["boat", "sailboat", "airplane", "car", "truck", "bus", "train"]
LOOK = LOOKS["paper"]


def inside(body: solid.Body, p: np.ndarray) -> np.ndarray:
    """Which points are in a body, by the planes of its faces."""
    ok = np.ones(len(p), bool)
    for (ring, _), n in zip(body.faces, body.out):
        ok &= (p - body.points[list(ring)].mean(0)) @ n < -1e-6
    return ok


@pytest.mark.parametrize("icon", ICONS)
def test_the_nearer_covers_the_further(icon):
    """Rays from the eye into the solid: the body met first is painted after every other one on the same ray."""
    m = solid.Model(icon, LOOK)
    rng = np.random.default_rng(3)
    steps = np.linspace(-1.2, 1.2, 1200)
    wrong = seen = 0
    for head in np.arange(0.2, 2 * math.pi, math.pi / 5):
        for pitch in (0.15, 0.6, 1.1):
            rank = {b: i for i, b in enumerate(m.order(head))}
            # the way to the eye in the vehicle's own axes: y looks at the viewer when it points to the right
            eye = np.array([math.sin(head) * math.cos(pitch), math.cos(head) * math.cos(pitch), math.sin(pitch)])
            for _ in range(40):
                b = m.bodies[rng.integers(len(m.bodies))]
                start = rng.dirichlet(np.ones(len(b.points))) @ b.points
                ray = start + steps[:, None] * eye
                near = {i: steps[hit].max() for i, body in enumerate(m.bodies) if (hit := inside(body, ray)).any()}
                if len(near) < 2:
                    continue
                first, *rest = sorted(near, key=near.get, reverse=True)
                seen += 1
                wrong += any(rank[first] < rank[i] for i in rest if near[first] - near[i] > 0.02)
    assert seen > 200
    assert wrong <= 0.02 * seen, (wrong, seen)


@pytest.mark.parametrize("icon", ICONS)
def test_it_turns_without_a_jump(icon):
    m = solid.Model(icon, LOOK)

    def shown(head: float, pitch: float) -> np.ndarray:
        rgba, (x, y) = m.paint(150, head, pitch, 1.0)
        out = np.zeros((420, 420, 4), np.float32)
        x0, y0 = 210 - round(x), 260 - round(y)
        out[y0 : y0 + rgba.shape[0], x0 : x0 + rgba.shape[1]] = rgba
        return out

    size = (shown(0.0, 0.6)[..., 3] > 0).sum()
    for pitch in (0.15, 0.95):
        rows = [shown(h, pitch) for h in np.arange(0, 2 * math.pi, math.radians(6))]
        jumps = [np.abs(a - b).mean(-1).sum() / 255 / size for a, b in zip(rows, rows[1:])]
        assert max(jumps) < 0.5
        assert max(jumps) < 3.5 * np.median(jumps)


def test_it_stands_on_its_foot_and_points_ahead():
    m = solid.Model("boat", LOOK)
    x0, y0, x1, y1 = m.spread(0.0, 0.12)
    assert x1 - x0 == pytest.approx(1.0, abs=0.08) and y1 < 0.1 and y0 < -0.2
    deep = m.spread(math.pi / 2, 1.0)
    assert deep[2] - deep[0] < 0.5 < deep[3] - deep[1]


def test_only_what_has_a_model_is_known():
    assert all(solid.known(i) for i in ICONS)
    assert not any(solid.known(i) for i in ("coffee", "bird", "sun"))
