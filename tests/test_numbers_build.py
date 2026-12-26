import numpy as np
import pytest

from rushes.scenes import draw
from rushes.scenes import make as M
from rushes.scenes.check import boxes as check_boxes
from rushes.scenes.numbers import base
from tests.number_scenes import CASES, made

PALETTES = [
    {}, {"paper": "#101418", "ink": "#f2efe8", "accent": "#ff8a3c"}, {"paper": "#ffffff", "ink": "#000000", "accent": "#ffee00"},
    {"paper": "#0b1d3a", "ink": "#ffffff", "accent": "#0b2a5a"}, {"paper": "#f4efe4", "ink": "#1b1813", "accent": "#2f6f9f"},
]  # fmt: skip


@pytest.mark.parametrize("style", PALETTES)
def test_colours_are_readable_in_every_profile(style):
    p = base.colours(M.style_of(style))
    assert min(base.contrast(p[t], p[g]) for t in ("ink", "quiet") for g in ("paper", "land", "sea")) >= 4.5
    assert min(base.contrast(p[m], p["paper"]) for m in ("mark", "cool")) >= 3


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("size, floor", [((1920, 1080), 0.8), ((1920, 1080), None), ((1080, 1920), 0.65), ((1080, 1080), 0.8)])
def test_every_kind_in_every_shape_of_frame(tmp_path, name, size, floor):
    got = made(tmp_path, name, size, floor)  # the checks have passed
    assert got.text_px >= 30


@pytest.mark.parametrize("name", CASES)
def test_nothing_moves_before_its_word(tmp_path, name):
    score = made(tmp_path, name).score
    paint = draw.Painter({**score, "camera": {k: [t[0]] for k, t in score["camera"].items()}}, 480, 270)
    for fact in score["facts"]:
        if fact["f"] < 4 or fact is score["facts"][0]:
            continue
        a, b, c = (paint.frame(int(f)).astype(int) for f in (fact["f"] - 1, fact["f"], fact["f"] + 12))
        assert np.abs(a - b).mean() < 0.5 < np.abs(b - c).mean() * 20


def test_paced_never_goes_back():
    at = base.paced(50, 10, 90)
    assert at[0] == 10 and at[-1] == 90 and (np.diff(at) > 0).all()


FOUR = "year,Oslo,Lagos,Lima,Pune\n" + "".join(
    f"{y},{10 + k * 2.0},{'' if k in (3, 4) else 30 - k},{12 + k * 1.1:.1f},{40 - k * 0.4:.1f}\n"
    for k, y in enumerate(range(2000, 2012))
)


@pytest.mark.parametrize("size, floor", [((1920, 1080), 0.8), ((1080, 1920), 0.65)])
def test_four_lines_with_a_gap_and_ends_that_lie_close(tmp_path, size, floor):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "four.csv").write_text(FOUR)
    change = {
        "file": "four.csv",
        "y": ["Oslo", "Lagos", "Lima", "Pune"],
        "marks": [],
        "title": "Four cities",
        "unit": [" °C"] * 4,
    }
    change["note"] = "Made up for this test"
    score = made(tmp_path, "lines", size, floor, **change).score
    assert {n["_text"] for n in score["nodes"] if "_text" in n} >= {"Oslo", "Lagos", "Lima", "Pune", "32.0 °C", "19.0 °C"}
    lines = [d for d in score["_drawn"] if d["how"] == "line"]
    assert sorted(d["column"] for d in lines) == ["Lagos", "Lagos", "Lima", "Oslo", "Pune"]  # the gap in Lagos stays open
    assert [d["rows"] for d in lines if d["column"] == "Lagos"] == [[0, 1, 2], [5, 6, 7, 8, 9, 10, 11]]


def test_columns_in_two_units_have_one_scale(tmp_path):
    """There is never a second axis: both lines are measured on the same scale."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "two.csv").write_text("year,a,b\n1,1,100\n2,2,300\n3,3,200\n")
    score = made(tmp_path, "lines", file="two.csv", y=["a", "b"], marks=[], title="Two", note="Made up", unit=[" a", " b"]).score
    assert set(score["_scale"]) == {"zero", "one", "x0", "x1", "first", "last"}


def test_every_land_is_as_large_as_it_is():
    """Equal Earth: a square degree takes as much room at the equator as its share further north."""
    from rushes.scenes.numbers.places import equal_earth

    def area(lat):
        x, y = equal_earth([0, 1, 1, 0], [lat, lat, lat + 1, lat + 1])
        return abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2

    assert area(60) / area(0) == pytest.approx(np.cos(np.radians(60.5)), rel=0.01)
    assert equal_earth(180, 0)[0] == pytest.approx(2.7066, abs=1e-3)


def test_dots_come_and_go(tmp_path):
    from rushes.scenes import play

    def there(**change):
        score = made(tmp_path, "map", marks=[], **change).score
        dots = next(n for n in score["nodes"] if n["kind"] == "many")
        return [int((play.formation(play.ready(score) and dots, f)[:, 2] > 1).sum()) for f in range(score["frames"])]

    all_of_them = there(stay=0, trail=False)
    assert all_of_them[-1] == 47 and all_of_them == sorted(all_of_them)
    some = there(stay=15, trail=False)
    assert 0 < some[-1] < max(some) < 47
    assert there(stay=15, trail=True)[-1] == 47


def test_a_part_of_the_world_is_shown_large(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "near.csv").write_text("year,lat,lon\n2001,60,10\n2005,55,12\n2009,59,18\n")
    change = {"file": "near.csv", "title": "In the north", "note": "Made up", "y": None, "marks": None, "name": None}
    near, far = (made(tmp_path, "map", **c).score["_scale"]["one"] for c in (change, {}))
    assert near > 2 * far


def small(tmp_path, raw, kind="bars", /, size=(1920, 1080), floor=0.8, **change):
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "small.csv").write_text(raw, encoding="utf-8")
    change = {"file": "small.csv", "title": "A small table", "note": None, "unit": None, "marks": None} | change
    return made(tmp_path, kind, size, floor, **change).score


def texts(score):
    return [n["_text"] for n in score["nodes"] if "_text" in n]


COUNTRIES = [
    ("Germany", 84.5), ("United States of America", 334.9), ("United Kingdom", 68.3), ("Bosnia and Herzegovina", 3.2), ("France", 68.1),
    ("Papua New Guinea", 10.3),
]  # fmt: skip


@pytest.mark.parametrize("size, floor", [((1920, 1080), 0.8), ((1080, 1920), 0.65), ((1080, 1080), 0.8)])
def test_every_name_is_there_or_none(tmp_path, size, floor):
    raw = "country,people\n" + "".join(f"{c},{v}\n" for c, v in COUNTRIES)
    said = " ".join(texts(small(tmp_path, raw, size=size, floor=floor)))
    for name, value in COUNTRIES:
        assert all(w in said for w in name.split()) and str(value) in said
    many = "country,people\n" + "".join(
        f"The very long name of country {'abcdefgh'[k // 10]}{'jklmnopqrs'[k % 10]},{k + 1}.5\n" for k in range(60)
    )
    with pytest.raises(M.Refused, match="no room to name all 60 rows"):
        small(tmp_path, many, size=size, floor=floor)


def test_an_empty_year_keeps_its_place(tmp_path):
    for raw in ("year,v\n2000,5\n2002,7\n2004,9\n2010,15\n", "year,v\n2000,5\n2001,\n2002,7\n2004,9\n2005,n/a\n2010,15\n"):
        score = small(tmp_path, raw)
        left = [n["pairs"][0][1][-2] for n in score["nodes"] if n["id"].startswith("bar")]
        a, b, c, d = (x - left[0] for x in left)
        assert b == pytest.approx(a + d / 5, abs=0.1) and c == pytest.approx(2 * d / 5, abs=0.1)
    months = small(tmp_path, "month,v\n2020-01,5\n2020-02,7\n2020-03,9\n2020-05,15\n")
    left = [n["pairs"][0][1][-2] for n in months["nodes"] if n["id"].startswith("bar")]
    assert np.diff(left) == pytest.approx([(left[1] - left[0]) * k for k in (1, 1, 2)], abs=0.1)  # as wide as one another


@pytest.mark.parametrize(
    "cells, shown",
    [
        (["2.9e-8", "3.1e-8"], ["0.000000029", "0.000000031"]), (["14%", "7%"], ["14%", "7%"]), (["$1200", "-$5"], ["+$1,200", "\u2212$5"]),
        (["1.5M", "12M"], ["1.5M", "12.0M"]), (["12 km", "3.5 km"], ["12.0 km", "3.5 km"]), (['"1,234,567"', "950000"], ["1,234,567", "950,000"]),
        (["2.5e13", "1e13"], ["25,000,000,000,000", "10,000,000,000,000"]),
    ],
)  # fmt: skip
def test_a_value_is_written_as_the_file_means_it(tmp_path, cells, shown):
    score = small(tmp_path, "year\tv\n" + "".join(f"{2001 + k}\t{c}\n" for k, c in enumerate(cells)))
    assert set(shown) <= set(texts(score))


def test_fewer_decimals_never_make_a_zero(tmp_path):
    raw = "year,v\n2001,0.04\n2002,2.5\n2003,1.5\n"
    with pytest.raises(M.Refused, match="0.04 would read as 0"):
        small(tmp_path, raw, decimals=0)
    assert {"0.0", "2.5"} & set(texts(small(tmp_path, raw.replace("0.04", "0.14"), decimals=1))) == {"2.5"}


def test_averages_of_whole_numbers(tmp_path):
    raw = "year,v\n2001,1\n2002,2\n2003,2\n2004,3\n"
    groups = [{"from": 2001, "to": 2002, "word": "1900"}, {"from": 2003, "to": 2004, "word": "thirty"}]
    assert {"1.5", "2.5"} <= set(texts(small(tmp_path, raw, "averages", groups=groups, decimals=None)))
    assert {"2", "3"} <= set(texts(small(tmp_path, raw, "averages", groups=groups, decimals=0)))


@pytest.mark.parametrize(
    "change", [{"title": "\u5730\u7403"}, {"title": "It is hot \U0001f525"}, {"note": "\u6c17\u6e29"}, {"unit": " \u5ea6"}]
)
def test_letters_the_style_does_not_have_are_refused(tmp_path, change):
    with pytest.raises(M.Refused, match="the letters of this style have no"):
        small(tmp_path, "year,v\n2001,1\n2002,2\n", **change)


@pytest.mark.parametrize("title", ["Größer als früher", "Ça a changé", "Žlutý kůň", "Łódź rośnie", "Стало теплее", "Θερμότερα"])
def test_letters_of_europe_are_there(tmp_path, title):
    assert any(title.split()[0] in t for t in texts(small(tmp_path, "year,v\n2001,1\n2002,2\n", title=title)))


def test_ten_thousand_rows_are_shown_in_part(tmp_path):
    raw = "n,v\n" + "".join(f"{n},{n % 97 + 0.5}\n" for n in range(10_000))
    with pytest.raises(AssertionError, match="10,000 rows are too many"):  # left out before anything is drawn
        small(tmp_path, raw)
    with pytest.raises(M.Refused, match="too many for bars"):
        small(tmp_path, raw, to=1500)
    assert len([d for d in small(tmp_path, raw, **{"from": 100, "to": 300})["_drawn"] if d["how"] == "bar"]) == 201


def test_a_last_row_without_a_value_is_not_the_last_value(tmp_path):
    score = small(tmp_path, "year,v\n" + "".join(f"{2001 + k},{k * 3 + 1}\n" for k in range(15)) + "2016,\n")
    assert "43" in texts(score) and "2015" in texts(score) and "2016" not in texts(score)


def test_no_dot_is_there_before_its_year(tmp_path):
    """On every frame the map shows the earthquakes up to the year beside it, and no later one."""
    from rushes.scenes import play

    score = play.ready(made(tmp_path, "map", marks=[]).score)
    dots, clock = (next(n for n in score["nodes"] if n["kind"] == kind) for kind in ("many", "number"))
    rows = [(d["copy"], d["row"]) for d in score["_drawn"] if d["how"] == "spot"]
    years = [int(r.split(",")[0]) for r in (tmp_path / "data" / "earthquakes.csv").read_text().split("\n")[1:] if r]
    for f in range(0, score["frames"], 5):
        size, now = play.formation(dots, f)[:, 2], play.value(clock["value"], f)
        assert not [years[r] for n, r in rows if size[n] > 1 and years[r] > now + 1], f


def test_a_dot_whose_size_says_something_keeps_it(tmp_path):
    from rushes.scenes import play

    for change, small in (({}, False), ({"y": None, "note": None}, True)):
        score = play.ready(made(tmp_path, "map", marks=[], **change).score)
        dots = next(n for n in score["nodes"] if n["kind"] == "many")
        size = play.formation(dots, score["frames"] - 1)[:, 2]
        assert (size.min() < 0.5 * size.max()) == small


@pytest.mark.parametrize("size, floor", [((1920, 1080), 0.8), ((1080, 1920), 0.65)])
def test_a_line_has_its_first_and_its_last_value(tmp_path, size, floor):
    assert {"315.98 ppm", "427.35 ppm"} <= set(texts(made(tmp_path, "lines", size, floor).score))


def test_a_figure_on_a_map_says_what_it_is(tmp_path):
    assert {"9.5", "magnitude, Chile, 1960", "1905 to 2025"} <= set(texts(made(tmp_path, "map").score))
    said = " ".join(texts(made(tmp_path, "globe").score))
    assert "778 km" in said and "from the centre" in said and "22 October to 29 October 2012" in said


def test_the_example_places_on_a_globe(tmp_path):
    """The first place is in sight on the first frame, wherever the last one is."""
    data = {"file": "earthquakes.csv", "reach": None, "to": None, "trail": None, "stay": None, "marks": None, "title": "Quakes"}
    assert made(tmp_path, "globe", **data).score["frames"] > 100
    far = "year,lat,lon\n" + "".join(f"{2000 + k},{(-1) ** k * 10},{(k * 77 + 100) % 360 - 180}\n" for k in range(9))
    small(tmp_path, far, "globe", reach=None, to=None, trail=None, stay=None)


def test_no_size_at_all_is_said_in_words(tmp_path):
    with pytest.raises(M.Refused, match="every value of 'v' is zero"):
        small(tmp_path, "year,lat,lon,v\n2001,1,1,0\n2002,2,2,0\n", "map", y=["v"], name=None)


def test_many_days_that_lie_close_are_a_record(tmp_path):
    import datetime as dt

    day = dt.date(2018, 1, 1)
    raw = "day,v\n" + "".join(f"{day + dt.timedelta(k)},{(k * k) % 977 / 10}\n" for k in range(1500))
    assert len(small(tmp_path, raw, "record")["_drawn"]) > 1500
    small(tmp_path, "year,v\n1,5\n1000,6\n1001,7\n2020,8\n", "record")


def test_too_many_places_are_said(tmp_path):
    raw = "year,lat,lon\n" + "".join(f"{1900 + k // 50},{k % 80},{k % 170}\n" for k in range(5000))
    with pytest.raises(AssertionError, match="5,000 rows are too many"):
        small(tmp_path, raw, "map", y=None, name=None, stay=None, trail=None)


def test_hours_of_a_day_are_told_apart(tmp_path):
    raw = "time,v\n" + "".join(f"2020-01-01 {h:02d}:00,{h + 1}\n" for h in range(6))
    assert "1 January 2020, 05:00" in " ".join(texts(small(tmp_path, raw)))


def test_an_average_is_never_written_as_a_zero_it_is_not(tmp_path):
    groups = [{"from": 1, "to": 2, "word": "1900"}, {"from": 3, "to": 4, "word": "thirty"}]
    with pytest.raises(M.Refused, match="would read as 0"):
        small(tmp_path, "year,v\n1,0.1\n2,-0.02\n3,1\n4,2\n", "averages", groups=groups, decimals=1)


@pytest.mark.parametrize("name", CASES)
def test_every_kind_is_painted_in_4k(tmp_path, name):
    score = made(tmp_path, name, (3840, 2160)).score
    frame = draw.Painter(score, 3840, 2160).frame(score["frames"] - 1)
    assert (
        frame.shape == (2160, 3840, 3)
        and (np.abs(frame.astype(int) - draw.rgb(score["palette"]["paper"])).max(2) > 24).mean() > 0.01
    )


@pytest.mark.parametrize("size, floor", [((1920, 1080), 0.8), ((1080, 1920), 0.65), ((1080, 1080), 0.8)])
@pytest.mark.parametrize(
    "title, note",
    [
        ("Sandy", None),
        (
            "A title that is long and takes the room of the words",
            "And a note that is as long as a note may be, so that it takes up all the lines there are",
        ),
    ],
)
def test_what_is_told_never_lies_on_the_reach(tmp_path, size, floor, title, note):
    from rushes.scenes import play

    try:
        score = made(tmp_path, "globe", size, floor, title=title, note=note).score
    except M.Refused as e:
        assert "room" in str(e)
        return
    last = score["frames"] - 1
    globe = next(op for op in play.moment(play.ready(score), last) if op["kind"] == "globe")
    x, y, *_, km, _ = globe["spots"][-1]
    far = globe["s"] * np.sin(km / play.EARTH_KM)
    for n, _, box in check_boxes(score, last):
        if "_text" in n and n["on"][0] > 1:
            assert not (box[0] < x + far and x - far < box[2] and box[1] < y + 0.9 * far and y - 0.9 * far < box[3]), n["_text"]


@pytest.mark.parametrize("values", [(5, 2, 1), (9, 4, 4, 2, 1), (3, 9, 5, 2, 1)])
@pytest.mark.parametrize("size, floor", [((1920, 1080), 0.8), ((1080, 1920), 0.65)])
def test_a_line_that_falls(tmp_path, values, size, floor):
    raw = "year,v\n" + "".join(f"{2001 + k},{v}\n" for k, v in enumerate(values))
    assert small(tmp_path, raw, "lines", size, floor)["frames"] > 100


@pytest.mark.parametrize("first, last, mark", [(2000, 2011, 2006), (1990, 1991, 1990), (2000, 2007, 2003)])
def test_a_place_on_a_map_that_is_not_the_last(tmp_path, first, last, mark):
    raw = "year,lat,lon\n" + "".join(f"{y},{y % 9 * 5},{(y * 37) % 300 - 150}\n" for y in range(first, last + 1))
    for stay in (None, 1):
        for trail in (None, True):
            marks = [{"x": mark, "word": "Chile"}]
            score = small(tmp_path, raw, "map", y=None, name=None, stay=stay, trail=trail, marks=marks)
            assert f"{first} to {last}" in texts(score)


def test_products_with_numbers_in_their_names_are_all_named(tmp_path):
    raw = "product,v\n" + "".join(f"Model {k},{k}.5\n" for k in range(1, 16))
    said = " ".join(texts(small(tmp_path, raw))).split()  # on two lines each
    assert said.count("Model") >= 15 and {str(k) for k in range(1, 16)} <= set(said)
    weeks = "week,v\n" + "".join(f"Week {k},{k}.5\n" for k in range(1, 16))
    assert "Week 15" in texts(small(tmp_path, weeks)) and "Week 7" not in texts(small(tmp_path, weeks))
