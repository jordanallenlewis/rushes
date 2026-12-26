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
FLY = "The plane leaves Tokyo, stops in Honolulu and lands in Los Angeles after fifteen hours."
ROUTES = {
    "long": SHIP,
    "short": "The ferry leaves Marseille and reaches Algiers after twenty hours.",
    "over the date line": "A container ship leaves Tokyo, passes Honolulu and reaches Los Angeles after fourteen days.",
    "north to south": "A sailboat leaves Lisbon, passes Dakar and reaches Cape Town after forty days.",
    "south to north, no captions": "The container ship leaves Sydney, passes Honolulu and reaches Vancouver after twenty days.",
}


MAPS = sorted(n for n, k in LOOKS.items() if k.maps)


def trip(text, tmp_path, look="paper", size=SMALL, floor=0.85):
    words = timed(text)
    s = plan.choose(words, most=1)[0]
    part = words[s.i0 : s.i1 + 1]
    needs = wanted(s.doc, part, size, LOOKS[look])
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


@pytest.fixture(scope="module", params=sorted(ROUTES))
def routed(request, tmp_path_factory):
    size = (360, 640) if request.param == "north to south" else SMALL
    return trip(
        ROUTES[request.param], tmp_path_factory.mktemp("route"), size=size, floor=1.0 if "no captions" in request.param else 0.85
    )[0].film


def test_it_points_where_it_goes(routed):
    t = routed.trip
    heads = []
    for f in range(int(t.rises[1]) + 1, int(t.comes) - 1):
        p, v = t.pose(f), t.view(f)
        a, b = v(t.at([t.mid(f - 0.5), t.mid(f + 0.5)]))[:, :2]
        gone = np.array([b[0] - a[0], (b[1] - a[1]) / np.sin(v.pitch)])
        heads.append(p.head)
        if np.hypot(*gone) > 0.5:  # its front is where it goes to, also where the way bends under it
            assert np.dot(gone, (np.cos(p.head), np.sin(p.head))) > 0.5 * np.hypot(*gone), f
    turned = np.abs((np.diff(heads) + np.pi) % (2 * np.pi) - np.pi)
    assert len(heads) > 30 and turned.max() < np.radians(40)  # it turns round, it does not flip


def test_a_leg_takes_as_long_as_it_is(routed):
    t = routed.trip
    fs = np.linspace(t.leaves, t.comes, 2000)
    at = np.interp(t.ports, t.far(fs), fs)
    long, time = np.diff(t.ports), np.diff(at)
    for a in range(len(long)):
        for b in range(len(long)):
            if long[a] > 1.5 * long[b]:
                assert time[a] > time[b]
    for n, f in zip(t.names, [t.leaves, *at[1:]]):  # it comes with the word, and no place is left before its name was read
        long_after = route.LAST_S if n is t.names[-1] and len(t.names) > 2 else route.AFTER_S
        assert 0 < f - n.f <= (long_after + 0.05) * t.fps, n.text
    for n, away in zip(t.names[1:-1], at[2:]):
        assert away - n.f > route.READ_S * t.fps


def test_a_named_place_stays_in_the_picture(routed):
    t = routed.trip
    for i, n in enumerate(t.names):
        for f in range(int(n.f) + (3 if i else 14), t.frames, 2):
            x, y = t.view(f)(n.at)[0, :2]
            assert 0.03 * t.wide < x < 0.97 * t.wide and 0.05 * t.high < y < 0.94 * t.high, (n.text, f)


def test_names_are_never_blurred(routed):
    t = routed.trip
    k = routed.k
    speed = {f: np.hypot(*(t.view(f + 1)(t.names[0].at) - t.view(f)(t.names[0].at))[0, :2]) for f in range(45, int(t.comes))}
    f = max(speed, key=speed.get)
    assert speed[f] > 4  # the map goes by
    img = routed.frame(f)
    once = img.copy()
    x0, y0, x1, y1 = (np.array(route._strip(t.names[0], t.view(f + 0.25), f + 0.25)) * k).astype(int)
    x0, y0, x1, y1 = max(0, x0 + 8), max(0, y0 + 5), x1 - 8, y1 - 5
    assert y1 - y0 > 6 and x1 - x0 > 12
    least = 1e9
    for g in np.linspace(
        0, 0.4, 121
    ):  # painted once more over itself at the right moment nothing changes: it was sharp and opaque
        again = once.copy()
        routed._words(again, f + g)
        least = min(least, float(cv2.absdiff(again, once)[y0:y1, x0:x1].mean()))
    assert least < 2.0


def test_north_is_up_in_a_wide_picture(routed):
    t = routed.trip
    assert t.high > t.wide or t.head == 0


def test_a_place_is_in_the_picture_when_it_is_named(routed):
    t = routed.trip
    for n in t.names:
        f = n.f + 0.1 * t.fps
        x, y = t.view(f)(n.at)[0, :2]
        assert 0.08 * t.wide < x < 0.92 * t.wide and 0.08 * t.high < y < 0.85 * t.high, n.text


def test_it_stops_beside_its_port(routed):
    t = routed.trip
    f = t.frames - 1
    p, port = t.pose(f), t.view(f)(t.names[-1].at)[0, :2]
    bow = np.array([p.x + 0.5 * p.long * np.cos(p.head), p.y + 0.5 * p.long * np.sin(p.head) * np.sin(t.steep)])
    assert 4 < np.hypot(*(port - bow)) < 0.6 * p.long  # near, and the place can be seen
    own = (port - (p.x, p.y)) @ np.array([np.cos(p.head), np.sin(p.head) / np.sin(t.steep)])
    assert own > 0.5 * p.long  # it lies before its bow, not under it
    assert 0.05 * t.wide < port[0] < 0.95 * t.wide and p.long < (0.15 if t.high > t.wide else 0.08) * t.wide


def test_the_number_comes_in_firmly_and_can_be_read_on_a_phone(routed):
    t = routed.trip
    big, unit = t.said
    assert big.role == "number" and unit.role == "label"
    assert unit.size / min(t.wide, t.high) * 390 * (9 / 16 if t.wide > t.high else 1) > 13  # pixels of a capital on a phone
    assert unit.f - big.f <= 0.7 * t.fps and t.frames - unit.f >= 0.8 * t.fps  # on its own word, and long enough
    x, y = int(big.x * routed.k), int((big.y - big.size / 2) * routed.k)
    late = routed.frame(int(big.f) + 30)[y - 12 : y + 12, x : x + 24].astype(int)
    soon = routed.frame(int(big.f) + 6)[y - 12 : y + 12, x : x + 24].astype(int)
    assert abs(late.mean() - soon.mean()) < 14  # a fifth of a second after its word it is there, not a ghost


def test_a_way_over_land_is_refused(routed):
    t = routed.trip
    assert not relief.ashore(t.way, t.middle)
    if not {"Honolulu", "Algiers"} & {n.text for n in t.names}:  # straight from place to place there is land between
        straight = np.vstack([np.linspace(a.at, b.at, 50) for a, b in zip(t.names, t.names[1:])])
        assert relief.ashore(straight, t.middle)


def test_the_scene_is_not_made_when_the_way_would_cross_land(tmp_path, monkeypatch):
    monkeypatch.setattr(relief, "by_water", lambda way, middle: np.linspace(way[0], way[-1], 50))
    with pytest.raises(P.NoPictures, match="cross land"):
        trip(SHIP, tmp_path)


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


def test_an_upright_map_is_turned_so_that_the_way_fills_it(tmp_path):
    made, _ = trip(SHIP, tmp_path, size=(360, 640))
    t = made.film.trip
    assert abs(t.head) > 0.2
    way = t.view(t.frames - 1)(t.way)[:, :2]
    assert np.ptp(way[:, 1]) > 0.25 * t.high and np.ptp(way[:, 0]) > 0.4 * t.wide


def test_a_map_is_only_made_in_a_style_that_has_maps():
    words = timed(SHIP)
    s = plan.choose(words, most=1)[0]
    part = words[s.i0 : s.i1 + 1]
    assert MAPS == ["paper"] and wanted(s.doc, part, SMALL, LOOKS["paper"])
    with pytest.raises(P.NoPictures, match="maps are not made"):  # before any picture is asked for
        wanted(s.doc, part, SMALL, LOOKS["ink"])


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


@pytest.mark.parametrize("look", MAPS)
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


@pytest.mark.parametrize("look", MAPS)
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


def test_a_name_keeps_its_place_and_never_covers_its_own(routed):
    t = routed.trip
    for n in t.names:
        fs = np.arange(n.f, t.frames)
        off = n.off(fs)
        assert (np.abs(off) - n.half).max(1).min() > 15, n.text  # the place itself stays free
        moved = np.hypot(*np.ptp(off, axis=0))
        assert moved < 100, (n.text, moved)  # beside it all the time, not from one side to the other


def test_the_unit_comes_on_its_own_word(tmp_path):
    t = trip(SHIP, tmp_path)[0].film.trip
    number, unit = (next(w for w in t.said if w.role == r) for r in ("number", "label"))
    assert unit.f >= number.f + 5


def test_the_light_has_run_before_the_scene_ends(routed):
    t = routed.trip
    assert t.comes <= t.said[0].f + 1  # it has arrived when the number is said
    assert t.comes < t.flash and t.flash + 1.25 * t.runs <= t.frames - 0.5 * t.fps


@pytest.mark.parametrize("text", [SHIP, FLY], ids=["ship", "plane"])
def test_the_map_grows_out_of_the_ground_and_nothing_shows_through(tmp_path, text):
    film = trip(text, tmp_path)[0].film
    a, b = film.trip.rises
    much = []
    for u in (0.3, 0.45, 0.6, 0.75, 0.95):
        f = a + u * (b - a)
        v = film.trip.view(f)
        img, land = film._rise(v, f).astype(int), film._land(v).astype(int)
        plain = np.zeros_like(img, np.uint8)
        film._plain(plain, film.stage.set.camera(f), v, f)
        low = int((max(0.0, v.horizon) + 40) * film.k) + 1
        new, old = (np.abs(img - q.astype(int)).mean(-1)[low:] for q in (land, plain))
        much.append(float((new < 6).mean()))
        # each point is the map or the ground it comes out of; only at its edge something else (its shadow)
        assert (np.minimum(new, old) < 14).mean() > 0.93, u
    assert much[0] < much[-1] and much[-1] > 0.97


@pytest.mark.parametrize(
    "text",
    ["The ferry leaves Stockholm and reaches Helsinki after sixteen hours.",
     "The container ship leaves Mumbai, passes Mombasa and reaches Cape Town after eighteen days."],
    ids=["short", "over another ocean"],
)  # fmt: skip
def test_far_land_does_not_come_in_a_straight_line(tmp_path, text):
    film = trip(text, tmp_path)[0].film
    a, b = film.trip.rises
    for u in (0.35, 0.5, 0.6):
        f = a + u * (b - a)
        v = film.trip.view(f)
        plain = np.zeros((film.h, film.w, 3), np.uint8)
        film._plain(plain, film.stage.set.camera(f), v, f)
        img = plain.copy()
        film._grows(img, v, f)
        land = np.abs(img.astype(int) - plain).max(-1) > 40
        top = land.argmax(0)[land.any(0)]
        top = top[top > max(0.0, v.horizon) * film.k + 3]  # there it goes on out of the picture
        steep = np.abs(top[8:] - top[:-8]) if len(top) > 60 else np.array([9])
        assert (steep <= 0).mean() < 0.6, u  # its far edge goes up and down


def test_a_name_that_can_stay_never_moves(routed):
    still = [len({tuple(q) for q in np.round(n.track[:, 1:], 1).tolist()}) == 1 for n in routed.trip.names]
    assert sum(still) >= len(still) - 1


def test_a_ship_has_room_in_the_waters_it_goes_through(tmp_path):
    narrow = trip(SHIP, tmp_path / "a", size=(1280, 720))[0].film.trip
    broad = trip(ROUTES["over the date line"], tmp_path / "b", size=(1280, 720))[0].film.trip
    assert narrow.long[1] < 0.9 * broad.long[1]  # the Red Sea and the Channel, and an ocean


def test_a_coast_has_a_sharp_edge_from_its_first_picture(tmp_path):
    film = trip(SHIP, tmp_path, size=(1280, 720))[0].film
    a, b = film.trip.rises
    for u in (0.16, 0.18, 0.2, 0.22, 0.25, 0.3, 0.4):
        f = a + u * (b - a)
        v = film.trip.view(f)
        plain = np.zeros((film.h, film.w, 3), np.uint8)
        film._plain(plain, film.stage.set.camera(f), v, f)
        img = plain.copy()
        film._grows(img, v, f)
        new = film._land(v).astype(int)
        low = int((max(0.0, v.horizon) + 60) * film.k)
        far = np.abs(new - plain).max(-1)[low:]
        come = np.abs(img.astype(int) - plain).max(-1)[low:]
        on = far > 60  # there the land differs clearly from the water
        if on.sum() < 50:
            continue
        part = come[on] / far[on]
        seen = (part > 0.25).mean()
        assert ((part > 0.25) & (part < 0.75)).mean() < 0.06 + 0.12 * seen, u  # it is there or not, and never half


def test_a_number_and_its_unit_lie_on_cards_of_one_width(routed):
    big, unit = (next(w for w in routed.trip.said if w.role == r) for r in ("number", "label"))
    assert big.half[0] == unit.half[0]
    middle = [w.x + (w.box[0] + w.box[2]) / 2 for w in (big, unit)]
    assert abs(middle[0] - middle[1]) < 0.01
    for w in (big, unit):
        assert (w.box[2] - w.box[0]) / 2 < w.half[0]  # the words stay on their card


def test_a_ship_never_hides_the_dot_of_a_place(routed, monkeypatch):
    t, k = routed.trip, routed.k
    hidden = 0
    for f in range(round(t.names[0].f + 0.25 * t.fps), t.frames, 3):
        shown = routed.frame(f).astype(int)
        with monkeypatch.context() as m:
            m.setattr(routed, "_ride", lambda *_: None)
            bare = routed.frame(f).astype(int)
        for n in t.names:
            if f < n.f + 0.25 * t.fps:
                continue
            x, y, _ = t.view(f + 0.25)(n.at)[0] * k
            r = max(1, round(5 * k))
            a, b = (q[round(y) - r : round(y) + r + 1, round(x) - r : round(x) + r + 1] for q in (shown, bare))
            assert np.abs(a - b).mean() <= 8, (f, n.text)
            p = t.pose(f + 0.25)
            hidden += p.box[0] < x / k < p.box[2] and p.box[1] < y / k < p.box[3]
    assert hidden  # it does pass one


def test_the_number_lies_in_the_open_sea_when_there_is_room(tmp_path):
    t = trip(SHIP, tmp_path)[0].film.trip
    big = next(w for w in t.said if w.role == "number")
    v = t.view(t.frames - 1)
    x, y = np.meshgrid(big.x + np.linspace(0, big.box[2], 9), big.y - np.linspace(0, big.size, 9))
    assert relief.dry(v.back(x.ravel(), y.ravel()), t.middle).mean() < 0.45  # letters are a pixel wider on some systems


@pytest.mark.parametrize("name", ["long", "over the date line"])
def test_the_land_only_grows_while_the_camera_rises(tmp_path, name):
    film = trip(ROUTES[name], tmp_path)[0].film
    a, b = film.trip.rises
    much = []
    for u in np.linspace(0.14, 0.75, 9):
        f = a + u * (b - a)
        v = film.trip.view(f)
        img = np.full((film.h, film.w, 3), 0, np.uint8)
        film._plain(img, film.stage.set.camera(f), v, f)
        plain, first = img.copy(), int((max(0.0, v.horizon) + 40) * film.k)
        film._grows(img, v, f)
        full = np.abs(film._land(v).astype(int) - plain).max(-1)[first:] > 40
        much.append(float((np.abs(img.astype(int) - plain).max(-1)[first:] > 40)[full].mean()) if full.any() else 0.0)
    assert all(y > x - 0.06 for x, y in zip(much, much[1:])), much
