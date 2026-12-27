"""Ways over water."""

import numpy as np
import pytest

from rushes.scenes import sea

PORTS = {
    "Shanghai": (121.4, 31.2), "Singapore": (103.8, 1.3), "Suez": (32.5, 29.9), "Rotterdam": (4.5, 51.9),
    "Cape Town": (18.4, -33.9), "Los Angeles": (-118.2, 33.9), "Istanbul": (29.0, 41.0), "Mumbai": (72.8, 19.0),
}  # fmt: skip


@pytest.mark.parametrize(
    "a, b",
    [
        ("Shanghai", "Singapore"),
        ("Singapore", "Suez"),
        ("Suez", "Rotterdam"),
        ("Los Angeles", "Shanghai"),
        ("Istanbul", "Mumbai"),
    ],
)
def test_a_sea_way_stays_on_the_water(a, b):
    way = sea.way(PORTS[a], PORTS[b])
    assert way and all(sea.wet(*p) for p in way)
    assert max(abs(q[0] - p[0]) for p, q in zip(way, way[1:])) < 5  # it runs on over the date line


def test_a_way_goes_round_what_is_in_the_way():
    lats = [y for x, y in sea.way(PORTS["Singapore"], PORTS["Suez"]) if 78 < x < 83]
    assert max(lats) < 7  # south of Sri Lanka
    assert min(y for _, y in sea.way(PORTS["Singapore"], PORTS["Cape Town"])) < -34


def test_no_way_to_an_inland_place():
    assert sea.way(PORTS["Shanghai"], (37.6, 55.8)) is None  # Moscow


def test_land_between_two_places():
    assert sea.dry((2.35, 48.85), (13.4, 52.5))  # Paris, Berlin
    assert not sea.dry((-0.1, 51.5), (-74.0, 40.7))  # London, New York


def test_a_way_over_the_open_sea_is_straight():
    a, b = (-157.86, 21.31), (-118.24, 34.05)  # Honolulu, Los Angeles
    at = np.array(sea.way(a, b))
    long = np.hypot(*np.diff(at, axis=0).T).sum()
    assert long < 1.02 * np.hypot(*(at[-1] - at[0]))
