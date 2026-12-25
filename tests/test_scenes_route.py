"""Made scenes that go over a map: the names, the way, the land, and what travels."""

import cv2
import numpy as np
import pytest

from rushes.scenes import plan
from rushes.scenes import shapes as S
from rushes.scenes.tableau import LOOKS, make, relief, route, vehicles, wanted
from rushes.scenes.tableau import pictures as P
from tests.scene_words import timed

SHIP = "A container ship leaves Shanghai, passes Singapore and reaches Rotterdam in thirty days."
SMALL = (640, 360)


def trip(text, tmp_path, look="paper", size=SMALL, floor=0.85):
    words = timed(text)
    s = plan.choose(words, most=1)[0]
    part = words[s.i0 : s.i1 + 1]
    needs = wanted(s.doc, part, size)
    got = P.make({"generate": {"enabled": False}}, tmp_path, needs, LOOKS[look], "")
    return make(s.doc, part, s.t1, 99.0, 30.0, LOOKS[look], size, tmp_path, needs, got, floor), part


def boxes(t, f):
    v = t.view(f)
    return {n.text: np.array(route._strip(n, v, f)) for n in t.names if f >= n.f}


@pytest.mark.parametrize("size", [SMALL, (360, 640)])
def test_names_are_clear_on_every_frame(tmp_path, size):
    made, _ = trip(SHIP, tmp_path, size=size)
    t = made.film.trip
    assert [n.text for n in t.names] == ["Shanghai", "Singapore", "Rotterdam"]
    for f in range(0, t.frames, 2):
        got = list(boxes(t, f).values())
        for i, a in enumerate(got):
            for b in got[i + 1 :]:
                assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]), f
            if f > t.names[i].f + 8:
                assert a[0] >= 0 and a[2] <= t.wide and a[3] <= 0.85 * t.high, (f, t.names[i].text)


def test_it_points_where_it_goes(tmp_path):
    made, _ = trip(SHIP, tmp_path)
    t = made.film.trip
    xs = [t.view(f)(t.at(t.far(f)))[0][0] - t.view(f)(t.at(max(0.0, t.far(f) - 0.5)))[0][0] for f in range(50, 80, 5)]
    assert all(x < 0 for x in xs)  # to the west
    assert all(t.pose(f).sx < 0 for f in range(50, 80, 5))  # made with its front to the right, so turned round


def test_a_ship_stays_on_the_water(tmp_path):
    made, _ = trip(SHIP, tmp_path)
    t = made.film.trip
    way = t.at(np.linspace(0, t.far(t.frames), 300))
    box = (*(way.min(0) - 5), *(way.max(0) + 5))
    land = relief.rings_in(box, t.middle)
    ashore = [p for p in way if any(cv2.pointPolygonTest(r.astype(np.float32).reshape(-1, 1, 2), p, False) > 0 for r in land)]
    assert len(land) > 20 and len(ashore) <= 0.04 * len(way)  # only the ports and the canal
    assert vehicles.floats("boat") and vehicles.flies("airplane") and not vehicles.flies("car")
    assert made.film.stage is not None and made.film.stage.set.ground == "water"


def test_the_ship_is_drawn_beside_the_coast(tmp_path):
    made, _ = trip(SHIP, tmp_path)
    t = made.film.trip

    def dry(f):
        p = t.pose(f)
        x, y = np.meshgrid(np.linspace(-0.45, 0.45, 9) * t.aspect * p.h + p.x, np.linspace(-0.5, 0.0, 4) * p.h + p.y)
        return relief.dry(t.view(f).back(x.ravel(), y.ravel()), t.middle).mean()

    fs = [f for f in range(30, t.frames, 3) if t.far(f) < 0.85]  # then it turns to its port
    kept = np.mean([dry(f) for f in fs])
    beside, t.beside = t.beside, np.array([[0.0, 0.0, 0.0, 1.0]])
    assert kept < 0.8 * np.mean([dry(f) for f in fs])  # than on its line alone, which goes along the coast
    t.beside = beside
    p, port = t.pose(t.frames - 1), t.view(t.frames - 1)(t.names[-1].at)[0]
    assert np.hypot(p.x - port[0], p.y - port[1]) < 1.1 * p.h * t.aspect  # and in the end it is beside its port


def test_an_upright_map_is_turned_so_that_the_way_fills_it(tmp_path):
    made, _ = trip(SHIP, tmp_path, size=(360, 640))
    t = made.film.trip
    assert abs(t.head) > 0.2
    way = t.view(t.frames - 1)(t.way)[:, :2]
    assert np.ptp(way[:, 1]) > 0.25 * t.high and np.ptp(way[:, 0]) > 0.4 * t.wide


def test_the_land_is_where_it_is():
    paper, per = LOOKS["paper"], 6.0
    box = (-60.0, -70.0, 60.0, 40.0)
    img = relief.sheet(paper, box, 0.0, per, 1.0).astype(int)

    def at(lon, lat):
        x, y = (float(v) for v in S.flat_map(lon, lat))
        return img[int((y - box[1]) * per), int((x - box[0]) * per)]

    for lon, lat in ((9, 50), (25, 12), (-4, 40)):  # Germany, Chad and Sudan, Spain
        r, _, b = at(lon, lat)
        assert r > b
    for lon, lat in ((-30, 30), (-40, 0), (5, 38)):  # the Atlantic, twice, and the Mediterranean
        r, _, b = at(lon, lat)
        assert b > r


@pytest.mark.parametrize("look", sorted(LOOKS))
def test_the_map_scene_is_painted(tmp_path, look):
    made, part = trip(SHIP, tmp_path, look)
    n = made.f1 - made.f0
    frames = [made.film.frame(f) for f in (0, n // 2, n - 1)]
    assert all(f.shape == (360, 640, 3) and f.std() > 10 for f in frames)
    assert np.abs(frames[1].astype(int) - frames[2]).mean() > 3
    for x in made.facts[1:]:
        assert abs(x["f"] - (round(part[x["word"]].t0 * 30) - made.f0)) <= 3
    a, b = made.film.frame(n - 20), made.film.frame(n - 2)  # it never comes to rest
    assert np.abs(cv2.blur(a, (3, 3)).astype(int) - cv2.blur(b, (3, 3))).mean() > 1.0


@pytest.mark.parametrize("look", sorted(LOOKS))
def test_the_number_can_be_read_over_any_ground(tmp_path, look):
    made, _ = trip(SHIP, tmp_path, look)
    t = made.film.trip
    img = made.film.frame(t.frames - 1) / 255
    for w in t.said:
        x0, x1 = (int((w.x + w.box[k]) * img.shape[0] / t.high) for k in (0, 2))
        y0, y1 = (int(y * img.shape[0] / t.high) for y in (w.y - w.size, w.y))
        light = (np.where(img <= 0.04045, img / 12.92, ((img + 0.055) / 1.055) ** 2.4) @ (0.2126, 0.7152, 0.0722))[y0:y1, x0:x1]
        dark, pale = np.percentile(light, (4, 80))
        assert (pale + 0.05) / (dark + 0.05) >= 4.5, w.text
