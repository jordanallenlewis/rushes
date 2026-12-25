import numpy as np
import pytest

from rushes.scenes import draw
from rushes.scenes import make as M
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
    change = {"file": "four.csv", "y": ["Oslo", "Lagos", "Lima", "Pune"], "marks": [], "title": "Four cities", "unit": " °C"}
    change["note"] = "Made up for this test"
    score = made(tmp_path, "lines", size, floor, **change).score
    assert {n["_text"] for n in score["nodes"] if "_text" in n} >= {"Oslo", "Lagos", "Lima", "Pune", "32.0 °C", "19.0 °C"}
    assert len([d for d in score["_drawn"] if d["how"] == "line"]) == 4


def test_columns_in_two_units_have_one_scale(tmp_path):
    """There is never a second axis: both lines are measured on the same scale."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "two.csv").write_text("year,a,b\n1,1,100\n2,2,300\n3,3,200\n")
    score = made(tmp_path, "lines", file="two.csv", y=["a", "b"], marks=[], title="Two", note="Made up").score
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
    assert all_of_them[-1] == 46 and all_of_them == sorted(all_of_them)
    some = there(stay=15, trail=False)
    assert 0 < some[-1] < max(some) < 46
    assert there(stay=15, trail=True)[-1] == 46


def test_a_part_of_the_world_is_shown_large(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "near.csv").write_text("year,lat,lon\n2001,60,10\n2005,55,12\n2009,59,18\n")
    change = {"file": "near.csv", "title": "In the north", "note": "Made up", "y": None, "marks": None, "name": None}
    near, far = (made(tmp_path, "map", **c).score["_scale"]["one"] for c in (change, {}))
    assert near > 2 * far
